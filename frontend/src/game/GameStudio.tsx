import { useCallback, useEffect, useRef, useState } from "react";
import { Film, Layers3, Download } from "lucide-react";
import { api, Job, statusName } from "../types";
import "../style.css";
import "./game.css";
import { Generator } from "./Generator";
import { Editor, ProcessingOptions } from "./Editor";
import { Production } from "./Production";

export type Recipe = {
  animation_name: string;
  count: number;
  fps: number;
  key: string | null;
  width: number;
  loop: boolean;
  [key: string]: unknown;
};
export type Version = {
  id: string;
  job_id: string;
  character_id: string | null;
  accepted: number;
  recipe: Recipe;
  status: string;
  stage: string;
  created: string;
  seconds: number | null;
  summary: { frame_count?: number };
};
export const initial: Recipe = {
  animation_name: "idle",
  count: 16,
  fps: 12,
  key: "#00ff00",
  width: 256,
  loop: true,
};
export const pathFor = (id: string, file: string) =>
  "/api/game/assets/" + id + "/" + file;
export const post = (body: unknown) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function GameStudio() {
  const [jobs, setJobs] = useState<Job[]>([]),
    [versions, setVersions] = useState<Version[]>([]);
  const [source, setSource] = useState(""),
    [selected, select] = useState(
      new URLSearchParams(location.search).get("asset") || "",
    ),
    [error, setError] = useState("");
  const [recipe, setRecipe] = useState<Recipe>(initial),
    [busy, setBusy] = useState(false);
  const [comparison, compare] = useState("");
  const [savingTimeline, setSavingTimeline] = useState(false);
  const loadedRecipe = useRef("");
  const latestRefresh = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++latestRefresh.current;
    const [j, v] = await Promise.all([
      api<Job[]>("jobs?limit=200"),
      api<Version[]>("game/assets"),
    ]);
    if (request !== latestRefresh.current) return;
    setJobs(j.filter((i) => !i.privacy_mode));
    setVersions(v);
  }, []);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await refresh();
      } catch (e) {
        if (active) setError((e as Error).message);
      } finally {
        if (active) timer = setTimeout(poll, 2400);
      }
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [refresh]);
  const version = versions.find((v) => v.id === selected);
  useEffect(() => {
    if (version && loadedRecipe.current !== version.id) {
      loadedRecipe.current = version.id;
      setRecipe(version.recipe);
    }
  }, [version]);
  const jobId =
    source ||
    version?.job_id ||
    jobs.find((j) => j.status === "completed")?.job_id ||
    "";
  async function process() {
    setBusy(true);
    setError("");
    try {
      const v = await api<{ id: string }>(
        "game/jobs/" + jobId + "/process",
        post(recipe),
      );
      select(v.id);
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="game">
      <header className="g-head">
        <b>FoxMotion</b>
        <nav>
          <a href="/">视频工作台</a>
          <a aria-current="page" href="?studio=game">
            游戏动画工作台
          </a>
        </nav>
      </header>
      <main>
        <h1>游戏动画工作台</h1>
        {error && <p role="alert">{error}</p>}
        <div className="g-layout">
          <aside>
            <Generator
              assetId={selected}
              assetCharacter={version?.character_id}
              recipe={recipe}
              setRecipe={setRecipe}
              report={setError}
              onQueued={(id, job) => {
                select(id);
                setSource(job);
                void refresh();
              }}
            />
            <h2>
              <Layers3 />
              资产版本
            </h2>
            {!versions.length && <p>完成后处理的动画会出现在这里。</p>}
            {versions.map((v) => (
              <button
                className={v.id === selected ? "active" : ""}
                key={v.id}
                onClick={() => {
                  select(v.id);
                  setSource(v.job_id);
                  setRecipe(v.recipe);
                }}
              >
                {v.recipe.animation_name}
                <small>
                  {v.stage} · {new Date(v.created).toLocaleTimeString()}
                </small>
              </button>
            ))}
          </aside>
          <section>
            <h2>
              <Film />
              动画预览
            </h2>
            {version?.status === "completed" ? (
              <Editor
                key={version.id}
                version={version}
                onSaving={setSavingTimeline}
                ready={(id) => {
                  select(id);
                  void refresh();
                }}
                report={setError}
              />
            ) : (
              <div className="g-canvas">
                {jobId &&
                jobs.find((j) => j.job_id === jobId)?.status === "completed" ? (
                  <video src={"/api/jobs/" + jobId + "/result"} controls />
                ) : (
                  <span>
                    {jobs.find((j) => j.job_id === jobId)?.stage ||
                      version?.stage ||
                      "选择源视频或生成动画"}
                  </span>
                )}
              </div>
            )}
            {version && (
              <p>
                {version.stage}
                {version.seconds != null
                  ? " · 后处理 " + version.seconds.toFixed(2) + " 秒"
                  : ""}
              </p>
            )}
            {version?.status === "failed" && (
              <button
                onClick={async () => {
                  try {
                    const j = await api<Job>(
                      "jobs/" + version.job_id + "/regenerate",
                      { method: "POST" },
                    );
                    setSource(j.job_id);
                    const rows = await api<Version[]>("game/assets");
                    select(rows.find((v) => v.job_id === j.job_id)?.id || "");
                    await refresh();
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                以原参数重新生成视频
              </button>
            )}
            {version?.status === "completed" && (
              <div className="g-tools">
                <a href={pathFor(version.id, "asset.zip")}>
                  <Download size={15} /> 下载完整资产包
                </a>
                <a href={pathFor(version.id, "sprite_sheet.png")} download>
                  精灵图 PNG
                </a>
                <a href={pathFor(version.id, "animation.json")} download>
                  动画元数据
                </a>
                <a href={pathFor(version.id, "preview.gif")} download>
                  GIF
                </a>
                <a href={pathFor(version.id, "preview.webp")} download>
                  WebP
                </a>
                <a
                  href={"/api/jobs/" + version.job_id + "/result?download=true"}
                >
                  原始视频
                </a>
              </div>
            )}
            {version?.status === "completed" && (
              <details>
                <summary>对比历史版本</summary>
                <label>
                  对照动画
                  <select
                    value={comparison}
                    onChange={(e) => compare(e.target.value)}
                  >
                    <option value="">选择版本</option>
                    {versions
                      .filter(
                        (v) => v.status === "completed" && v.id !== version.id,
                      )
                      .map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.recipe.animation_name} ·{" "}
                          {new Date(v.created).toLocaleString()}
                        </option>
                      ))}
                  </select>
                </label>
                {comparison && comparison !== version.id && (
                  <div className="g-pair">
                    {[version.id, comparison].map((id, i) => (
                      <figure key={id} style={{ flex: "1 1 120px", margin: 0 }}>
                        <img
                          style={{ width: "100%" }}
                          src={pathFor(id, "preview.webp")}
                          alt={i ? "对照版本" : "当前版本"}
                        />
                        <figcaption>{i ? "对照版本" : "当前版本"}</figcaption>
                      </figure>
                    ))}
                  </div>
                )}
              </details>
            )}
            {version?.status === "completed" && (
              <div className="g-tools">
                <button
                  disabled={savingTimeline}
                  onClick={async () => {
                    try {
                      await api("game/assets/" + version.id + "/review", {
                        ...post({ accepted: !version.accepted }),
                        method: "PUT",
                      });
                      await refresh();
                    } catch (e) {
                      setError((e as Error).message);
                    }
                  }}
                >
                  {savingTimeline
                    ? "正在保存时间轴…"
                    : version.accepted
                      ? "撤销验收"
                      : "人工验收通过"}
                </button>
                {version.character_id && version.accepted === 1 && (
                  <a
                    href={
                      "/api/game/characters/" + version.character_id + "/export"
                    }
                  >
                    导出已验收角色包
                  </a>
                )}
              </div>
            )}
          </section>
          <section>
            <h2>抽帧与导出</h2>
            <label>
              源视频
              <select
                value={jobId}
                onChange={(e) => {
                  setSource(e.target.value);
                  select("");
                }}
              >
                <option value="">选择任务</option>
                {jobs
                  .filter((j) =>
                    ["completed", "running", "queued"].includes(j.status),
                  )
                  .map((j) => (
                    <option value={j.job_id} key={j.job_id}>
                      {statusName[j.status]} · {j.prompt.slice(0, 22)} ·{" "}
                      {j.job_id.slice(0, 6)}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              动画名称
              <input
                value={recipe.animation_name}
                onChange={(e) =>
                  setRecipe({ ...recipe, animation_name: e.target.value })
                }
              />
            </label>
            <label>
              抽帧预设
              <select
                value={
                  [4, 8, 12, 16, 24, 32, 48, 64].includes(recipe.count)
                    ? recipe.count
                    : ""
                }
                onChange={(e) => {
                  if (e.target.value)
                    setRecipe({ ...recipe, count: +e.target.value });
                }}
              >
                <option value="">自定义</option>
                {[4, 8, 12, 16, 24, 32, 48, 64].map((n) => (
                  <option key={n} value={n}>
                    {n} 帧
                  </option>
                ))}
              </select>
            </label>
            <div className="g-pair">
              {(["count", "fps", "width"] as const).map((k, i) => (
                <label key={k}>
                  {["抽取帧数", "播放 FPS", "输出宽度"][i]}
                  <input
                    type="number"
                    value={recipe[k]}
                    min={1}
                    onChange={(e) =>
                      setRecipe({ ...recipe, [k]: Number(e.target.value) })
                    }
                  />
                </label>
              ))}
            </div>
            <label className="g-check">
              <input
                type="checkbox"
                checked={recipe.loop}
                onChange={(e) =>
                  setRecipe({ ...recipe, loop: e.target.checked })
                }
              />
              循环播放
            </label>
            <label className="g-check">
              <input
                type="checkbox"
                checked={!!recipe.key}
                onChange={(e) =>
                  setRecipe({
                    ...recipe,
                    key: e.target.checked ? "#00ff00" : null,
                  })
                }
              />
              移除背景色
            </label>
            {recipe.key && (
              <label>
                背景色
                <input
                  type="color"
                  value={recipe.key}
                  onChange={(e) =>
                    setRecipe({ ...recipe, key: e.target.value })
                  }
                />
              </label>
            )}
            <ProcessingOptions
              key={selected}
              recipe={recipe}
              setRecipe={setRecipe}
            />
            <button
              className="g-primary"
              disabled={!jobId || busy}
              onClick={process}
            >
              生成资产版本
            </button>
            <Production report={setError} />
          </section>
        </div>
      </main>
    </div>
  );
}
