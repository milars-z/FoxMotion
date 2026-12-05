import { useEffect, useState } from "react";
import { api } from "../types";
import { pathFor, post, Recipe, Version } from "./GameStudio";

type Meta = {
  frame_count: number;
  frame_width: number;
  frame_height: number;
  fps: number;
  loop: boolean;
  frame_order: number[];
  frame_durations: number[];
  source_times: number[];
  bounds: ([number, number, number, number] | null)[];
  pivot: [number, number];
  events: Record<number, string>;
  references?: { name: string; mime: string }[];
  context?: { references?: { label: string }[] };
  postprocess?: { offsets?: Record<number, [number, number]> };
  quality: {
    seam_difference: number;
    duplicates: number[];
    empty_frames: number[];
    jitter_frames?: number[];
    size_changes?: number[];
    opaque_key_fractions?: number[];
  };
};
type Frame = {
  file: number;
  origin: number;
  ms: number;
  event: string;
  dx: number;
  dy: number;
};
export function Editor({
  version,
  ready,
  onSaving,
  report,
}: {
  version: Version;
  ready: (id: string) => void;
  onSaving: (saving: boolean) => void;
  report: (s: string) => void;
}) {
  const [meta, setMeta] = useState<Meta | null>(null),
    [frames, setFrames] = useState<Frame[]>([]);
  const [pos, seek] = useState(0),
    [playing, play] = useState(false),
    [loop, setLoop] = useState(true),
    [fps, setFps] = useState(12);
  const [onion, setOnion] = useState(false),
    [bounds, setBounds] = useState(false),
    [track, setTrack] = useState(false),
    [bg, setBg] = useState("");
  const [showReference, setShowReference] = useState(false);
  const [pivot, setPivot] = useState<[number, number]>([0.5, 1]),
    [busy, setBusy] = useState(false);
  const [first, setFirst] = useState(1),
    [last, setLast] = useState(1);
  useEffect(() => {
    let alive = true;
    api<Meta>("game/assets/" + version.id + "/animation.json")
      .then((m) => {
        if (!alive) return;
        setMeta(m);
        setFrames(
          m.frame_order.map((origin, i) => ({
            file: i,
            origin,
            ms: m.frame_durations[i],
            event: m.events[i] || "",
            dx: m.postprocess?.offsets?.[i]?.[0] || 0,
            dy: m.postprocess?.offsets?.[i]?.[1] || 0,
          })),
        );
        seek(0);
        play(false);
        setLast(m.frame_count);
        setFirst(1);
        setLoop(m.loop);
        setFps(m.fps);
        setPivot(m.pivot);
      })
      .catch((e) => {
        if (alive) report(e.message);
      });
    return () => {
      alive = false;
    };
  }, [version.id, report]);
  const frame = frames[pos];
  useEffect(() => {
    if (!playing || !frame) return;
    const t = setTimeout(() => {
      if (pos + 1 < frames.length) seek(pos + 1);
      else if (loop) seek(0);
      else play(false);
    }, frame.ms);
    return () => clearTimeout(t);
  }, [playing, pos, frames.length, loop, frame]);
  if (!meta || !frame) return <p>读取时间轴…</p>;
  const img = (f: Frame) =>
    pathFor(
      version.id,
      "frames/frame_" + String(f.file).padStart(3, "0") + ".png",
    );
  const delta = (f: Frame) => [
    f.dx - (meta.postprocess?.offsets?.[f.file]?.[0] || 0),
    f.dy - (meta.postprocess?.offsets?.[f.file]?.[1] || 0),
  ];
  const transform = (f: Frame) => ({
    transform: `translate(${(100 * delta(f)[0]) / meta.frame_width}%,${(100 * delta(f)[1]) / meta.frame_height}%)`,
  });
  const box = meta.bounds[frame.file]?.map((v, i) => v + delta(frame)[i % 2]);
  function update(change: Partial<Frame>) {
    setFrames(frames.map((f, i) => (i === pos ? { ...f, ...change } : f)));
  }
  function reorder(list: Frame[], next: number) {
    play(false);
    setFrames(list);
    seek(next);
    setFirst(1);
    setLast(list.length);
  }
  function move(d: number) {
    const list = frames.slice();
    [list[pos], list[pos + d]] = [list[pos + d], list[pos]];
    reorder(list, pos + d);
  }
  async function save() {
    setBusy(true);
    onSaving(true);
    try {
      const events = Object.fromEntries(
        frames.flatMap((f, i) => (f.event ? [[i, f.event]] : [])),
      );
      const recipe = {
        ...version.recipe,
        order: frames.map((f) => f.origin),
        durations: frames.map((f) => f.ms),
        offsets: Object.fromEntries(
          frames.flatMap((f, i) => (f.dx || f.dy ? [[i, [f.dx, f.dy]]] : [])),
        ),
        events,
        loop,
        fps,
        pivot,
        remove_loop_duplicate: false,
      };
      const r = await api<{ id: string }>(
        "game/jobs/" + version.job_id + "/process",
        post(recipe),
      );
      ready(r.id);
    } catch (e) {
      report((e as Error).message);
    } finally {
      setBusy(false);
      onSaving(false);
    }
  }
  return (
    <>
      <div className="g-canvas" style={bg ? { background: bg } : undefined}>
        <div
          className="g-stage"
          style={{ aspectRatio: meta.frame_width + "/" + meta.frame_height }}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            setPivot([
              Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)),
              Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)),
            ]);
          }}
          title="单击画面设置锚点"
        >
          {onion && pos > 0 && (
            <img
              className="ghost"
              style={transform(frames[pos - 1])}
              src={img(frames[pos - 1])}
              alt="上一帧"
            />
          )}
          <img
            src={img(frame)}
            style={transform(frame)}
            alt={"当前帧 " + (pos + 1)}
          />
          {onion && pos + 1 < frames.length && (
            <img
              className="ghost"
              style={transform(frames[pos + 1])}
              src={img(frames[pos + 1])}
              alt="下一帧"
            />
          )}
          <svg
            viewBox={`0 0 ${meta.frame_width} ${meta.frame_height}`}
            aria-label="锚点与包围框"
          >
            {bounds && box && (
              <rect
                x={box[0]}
                y={box[1]}
                width={box[2] - box[0]}
                height={box[3] - box[1]}
                fill="none"
                stroke="#abef7b"
                vectorEffect="non-scaling-stroke"
              />
            )}
            {track && (
              <polyline
                points={frames
                  .map((f) => meta.bounds[f.file])
                  .filter((b) => b !== null)
                  .map((b) => (b[0] + b[2]) / 2 + "," + b[3])
                  .join(" ")}
                fill="none"
                stroke="#ffc784"
                vectorEffect="non-scaling-stroke"
              />
            )}
            <circle
              cx={pivot[0] * meta.frame_width}
              cy={pivot[1] * meta.frame_height}
              r={meta.frame_width / 90}
              fill="#ffcc76"
              stroke="#333"
            />
          </svg>
        </div>
      </div>
      <div className="g-tools">
        <button onClick={() => play(!playing)}>
          {playing ? "暂停" : "播放"}
        </button>
        <button
          disabled={!pos}
          onClick={() => {
            play(false);
            seek(pos - 1);
          }}
        >
          上一帧
        </button>
        <span>
          {pos + 1} / {frames.length}
        </span>
        <button
          disabled={pos + 1 === frames.length}
          onClick={() => {
            play(false);
            seek(pos + 1);
          }}
        >
          下一帧
        </button>
        <label className="g-check">
          <input
            type="checkbox"
            checked={loop}
            onChange={(e) => setLoop(e.target.checked)}
          />
          循环
        </label>
      </div>
      <div className="g-strip">
        {frames.map((f, i) => (
          <button
            key={i}
            className={i === pos ? "active" : ""}
            title={"第 " + (i + 1) + " 帧"}
            onClick={() => {
              play(false);
              seek(i);
            }}
          >
            <img src={img(f)} alt="" />
            {i + 1}
          </button>
        ))}
      </div>
      <div className="g-tools">
        <button disabled={!pos} onClick={() => move(-1)}>
          向前移
        </button>
        <button disabled={pos === frames.length - 1} onClick={() => move(1)}>
          向后移
        </button>
        <button
          disabled={frames.length === 1}
          onClick={() =>
            reorder(
              frames.filter((_, i) => i !== pos),
              Math.min(pos, frames.length - 2),
            )
          }
        >
          删除此帧
        </button>
        <button
          onClick={() =>
            reorder([...frames].reverse(), frames.length - 1 - pos)
          }
        >
          逆序
        </button>
      </div>
      <div className="g-pair">
        <label>
          播放 FPS
          <input
            type="number"
            min="1"
            max="60"
            value={fps}
            onChange={(e) => {
              const n = +e.target.value;
              if (n >= 1 && n <= 60) {
                setFrames(
                  frames.map((f) => ({
                    ...f,
                    ms: Math.max(
                      10,
                      Math.min(60000, Math.round((f.ms * fps) / n)),
                    ),
                  })),
                );
                setFps(n);
              }
            }}
          />
        </label>
        <label>
          此帧毫秒
          <input
            type="number"
            min="10"
            max="60000"
            value={frame.ms}
            onChange={(e) => update({ ms: +e.target.value })}
          />
        </label>
        <label>
          此帧事件
          <input
            value={frame.event}
            placeholder="如：命中"
            onChange={(e) => update({ event: e.target.value })}
          />
        </label>
        {(["dx", "dy"] as const).map((k, i) => (
          <label key={k}>
            此帧{["水平", "垂直"][i]}偏移
            <input
              type="number"
              value={frame[k]}
              onChange={(e) => update({ [k]: +e.target.value })}
            />
          </label>
        ))}
      </div>
      <div className="g-tools">
        {[
          { n: "洋葱皮", v: onion, set: setOnion },
          { n: "包围框", v: bounds, set: setBounds },
          { n: "运动轨迹", v: track, set: setTrack },
        ].map((o) => (
          <label className="g-check" key={o.n}>
            <input
              type="checkbox"
              checked={o.v}
              onChange={(e) => o.set(e.target.checked)}
            />
            {o.n}
          </label>
        ))}
        <button onClick={() => setBg("")}>棋盘</button>
        <button onClick={() => setBg("#000000")}>黑底</button>
        <button onClick={() => setBg("#ffffff")}>白底</button>
        <input
          aria-label="预览底色"
          type="color"
          value={bg || "#333333"}
          onChange={(e) => setBg(e.target.value)}
        />
      </div>
      <details>
        <summary>截取循环区间与质量检查</summary>
        <div className="g-pair">
          <label>
            首帧
            <input
              type="number"
              value={first}
              onChange={(e) => setFirst(+e.target.value)}
            />
          </label>
          <label>
            尾帧
            <input
              type="number"
              value={last}
              onChange={(e) => setLast(+e.target.value)}
            />
          </label>
        </div>
        <button
          disabled={first < 1 || last > frames.length || first > last}
          onClick={() => reorder(frames.slice(first - 1, last), 0)}
        >
          保留这段帧
        </button>
        <p>
          已保存版本 · 首尾差异{" "}
          {(meta.quality.seam_difference * 100).toFixed(1)}% · 疑似重复{" "}
          {meta.quality.duplicates.length} 帧 · 全透明{" "}
          {meta.quality.empty_frames.length} 帧 · 位置跳变{" "}
          {meta.quality.jitter_frames?.length ?? 0} 帧 · 尺寸突变{" "}
          {meta.quality.size_changes?.length ?? 0} 帧
        </p>
        {!!meta.quality.opaque_key_fractions?.length && (
          <p>
            当前帧近似背景色的不透明像素占比{" "}
            {(
              (meta.quality.opaque_key_fractions[frame.file] ?? 0) * 100
            ).toFixed(1)}
            %。角色服装与背景同色时也会计入。
          </p>
        )}
        <img
          className="g-diff"
          src={pathFor(version.id, "seam.png")}
          alt="首尾差异图"
        />
      </details>
      <details>
        <summary>对照原始视频</summary>
        <video
          controls
          preload="none"
          src={"/api/jobs/" + version.job_id + "/result"}
        />
      </details>
      {meta.references?.some((r) => r.mime.startsWith("image/")) && (
        <details onToggle={(e) => setShowReference(e.currentTarget.open)}>
          <summary>对照本版本的参考原画</summary>
          {showReference && (
            <div className="g-reference-compare">
              <figure>
                <img src={img(frame)} alt="当前角色画面" />
                <figcaption>当前帧 {pos + 1}</figcaption>
              </figure>
              {meta.references.map(
                (r, i) =>
                  r.mime.startsWith("image/") && (
                    <figure key={r.name + i}>
                      <img
                        src={pathFor(
                          version.id,
                          "references/" + encodeURIComponent(r.name),
                        )}
                        alt={"参考原画 " + (i + 1)}
                      />
                      <figcaption>
                        {meta.context?.references?.[i]?.label ||
                          "参考图 " + (i + 1)}
                      </figcaption>
                    </figure>
                  ),
              )}
            </div>
          )}
        </details>
      )}
      <button className="g-primary" disabled={busy} onClick={save}>
        保存时间轴为新版本
      </button>
    </>
  );
}

export function ProcessingOptions({
  recipe,
  setRecipe,
}: {
  recipe: Recipe;
  setRecipe: (r: Recipe) => void;
}) {
  const field = (k: string, v: unknown) => setRecipe({ ...recipe, [k]: v });
  const [times, setTimes] = useState(
    ((recipe.times as number[]) || []).join(","),
  );
  return (
    <details>
      <summary>抽样、定位与图集布局</summary>
      <div className="g-pair">
        {[
          ["start", "开始秒", 0],
          ["end", "结束秒", ""],
          ["sample_fps", "抽样 FPS", ""],
          ["tolerance", "色差容差", 64],
          ["softness", "边缘过渡", 32],
          ["square_size", "方形单帧边长（像素）", ""],
          ["despill", "边缘去溢色（0–1）", 0],
          ["columns", "图集列数", ""],
          ["rows", "图集行数", ""],
          ["padding", "边距像素", 0],
        ].map(([k, l, d]) => (
          <label key={k}>
            {l}
            <input
              type="number"
              step="any"
              value={String(recipe[String(k)] ?? d)}
              onChange={(e) =>
                field(
                  String(k),
                  e.target.value === "" ? null : Number(e.target.value),
                )
              }
            />
          </label>
        ))}
      </div>
      <label>
        指定抽帧秒数
        <input
          value={times}
          placeholder="0, 0.25, 0.7"
          onChange={(e) => {
            setTimes(e.target.value);
            field(
              "times",
              e.target.value.trim()
                ? e.target.value.split(/[,，]/).map(Number)
                : [],
            );
          }}
        />
      </label>
      <label>
        位置修正
        <select
          value={String(recipe.align || "none")}
          onChange={(e) => field("align", e.target.value)}
        >
          <option value="none">保留原始位移</option>
          <option value="root_x">固定水平中心 · 保留跳跃</option>
          <option value="feet">水平中心与脚底对齐</option>
        </select>
      </label>
      <label>
        去底方法
        <select
          value={String(recipe.segmentation || "color")}
          onChange={(e) => field("segmentation", e.target.value)}
        >
          <option value="color">纯色背景 / 色键</option>
          <option value="u2netp">AI 前景分割 · U2NETP</option>
          <option value="u2netp_color">AI 前景分割后去除底色</option>
          <option value="light_matte">浅底去白边与地面投影</option>
        </select>
      </label>
      {recipe.segmentation === "light_matte" && (
        <label>
          地面投影清理强度
          <input
            type="number"
            min="0"
            max="1"
            step="0.1"
            value={Number(recipe.floor_cleanup ?? 1)}
            onChange={(e) => field("floor_cleanup", +e.target.value)}
          />
        </label>
      )}
      <label>
        静态区域 Alpha 平滑
        <input
          type="number"
          min="0"
          max="1"
          step=".1"
          value={Number(recipe.temporal || 0)}
          onChange={(e) => field("temporal", +e.target.value)}
        />
      </label>
      <div className="g-pair">
        {(["sheet_width", "sheet_height"] as const).map((k, i) => (
          <label key={k}>
            图集{["宽", "高"][i]}度
            <input
              type="number"
              value={String(recipe[k] || "")}
              placeholder="自动"
              onChange={(e) =>
                field(k, e.target.value ? +e.target.value : null)
              }
            />
          </label>
        ))}
      </div>
      {(
        [
          ["mirror", "左右镜像", false],
          ["border_only", "保护角色内部同色区域", true],
          ["remove_loop_duplicate", "去除相同的循环尾帧", true],
        ] as const
      ).map(([k, label, d]) => (
        <label className="g-check" key={k}>
          <input
            type="checkbox"
            checked={Boolean(recipe[k] ?? d)}
            onChange={(e) => field(k, e.target.checked)}
          />
          {label}
        </label>
      ))}
    </details>
  );
}
