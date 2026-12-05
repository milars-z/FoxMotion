import { useEffect, useRef, useState } from "react";
import { api, Caps } from "../types";
import { post, Recipe } from "./GameStudio";

type Ref = {
  id: string;
  character_id: string;
  purpose: string;
  label: string;
  position: number;
};
type Profile = {
  name: string;
  style: string;
  proportions: string;
  weapon: string;
  view: string;
  prompt: string;
  background: string;
  width: number;
  pivot: number[];
  profile: string;
  lora: string | null;
};
type Library = {
  projects: { id: string; name: string }[];
  characters: { id: string; project_id: string; profile: Profile }[];
  references: Ref[];
  purposes: Record<string, string>;
  templates: Record<string, string>;
};
const blank: Profile = {
  name: "",
  style: "",
  proportions: "",
  weapon: "",
  view: "2D 侧视",
  prompt: "",
  background: "#00ff00",
  width: 256,
  pivot: [0.5, 1],
  profile: "workflow_default",
  lora: null,
};
type Props = {
  assetId?: string;
  assetCharacter?: string | null;
  recipe: Recipe;
  setRecipe: React.Dispatch<React.SetStateAction<Recipe>>;
  onQueued: (id: string, job: string) => void;
  report: (s: string) => void;
};
export function Generator({
  recipe,
  setRecipe,
  onQueued,
  report,
  assetId,
  assetCharacter,
}: Props) {
  const [template, setTemplate] = useState("Custom");
  const labels: Record<string, string> = {
    Idle: "待机",
    Walk: "行走",
    Run: "奔跑",
    Attack: "攻击",
    "Heavy Attack": "重击",
    Skill: "技能",
    Cast: "施法",
    Hit: "受击",
    Death: "死亡",
    Jump: "跳跃",
    Fly: "飞行",
    Heal: "治疗",
    Summon: "召唤",
    Deploy: "部署",
    Custom: "自定义",
  };
  const [lib, setLib] = useState<Library | null>(null),
    [caps, setCaps] = useState<Caps | null>(null);
  const [project, setProject] = useState(""),
    [char, setChar] = useState(""),
    [projectName, setProjectName] = useState("");
  const [editingId, setEditingId] = useState("");
  const [draft, setDraft] = useState<Profile>(blank),
    [editing, edit] = useState(false);
  const [action, setAction] = useState(""),
    [stages, setStages] = useState(""),
    [direction, face] = useState("右"),
    [effects, setEffects] = useState("");
  const [route, setRoute] = useState("auto"),
    [model, setModel] = useState(""),
    [reuse, setReuse] = useState(false),
    [constraints, setConstraints] = useState(true);
  const [move, setMove] = useState(false),
    [root, setRoot] = useState(true),
    [override, setOverride] = useState(""),
    [busy, setBusy] = useState(false);
  const [res, setRes] = useState(""),
    [seconds, setSeconds] = useState(""),
    [steps, setSteps] = useState(""),
    [seed, setSeed] = useState(-1);
  const [pending, setPending] = useState<
    { label: string; task: ReturnType<typeof task> }[]
  >([]);
  const activeProject = project || lib?.projects[0]?.id || "";
  const chars =
    lib?.characters.filter((c) => c.project_id === activeProject) || [];
  const current = chars.find((c) => c.id === char) || chars[0];
  const inherited = useRef("");
  const focusedAsset = useRef("");
  useEffect(() => {
    const owner = lib?.characters.find((c) => c.id === assetCharacter);
    if (!owner || !assetId || focusedAsset.current === assetId) return;
    focusedAsset.current = assetId;
    setProject(owner.project_id);
    setChar(owner.id);
    setExcluded([]);
    edit(false);
    setOverride("");
  }, [assetId, assetCharacter, lib]);
  useEffect(() => {
    if (!assetId && current && inherited.current !== current.id) {
      inherited.current = current.id;
      setRecipe((r) => ({
        ...r,
        width: current.profile.width,
        key: current.profile.background,
        pivot: current.profile.pivot,
      }));
    }
  }, [current, setRecipe, assetId]);
  const [excluded, setExcluded] = useState<string[]>([]);
  const libraryRefs =
    lib?.references.filter((r) => r.character_id === current?.id) || [];
  const refs = libraryRefs.filter((r) => !excluded.includes(r.id));
  const profile = model || current?.profile.profile || "workflow_default";
  const needsTail = caps?.modes.find((c) => c.mode === "image")?.options?.slots
    .last_frame?.min;
  const mode =
    route !== "auto"
      ? route
      : refs.length === 1 &&
          refs[0].purpose === "main" &&
          !reuse &&
          (profile === "ref2va_turbo" ||
            (profile === "workflow_default" && needsTail))
        ? "reference"
        : (refs.length === 1 && ["main", "start"].includes(refs[0].purpose)) ||
            (refs.length === 2 && refs.some((r) => r.purpose === "end"))
          ? "image"
          : "reference";
  const opt =
    profile === "workflow_default"
      ? caps?.modes.find((i) => i.mode === mode)?.options
      : caps?.catalog?.routes.find(
          (r) =>
            r.mode === mode &&
            r.model_profile_id === profile &&
            r.lora_id === null,
        )?.capability.options;
  const [priority, setPriority] = useState(0),
    [retries, setRetries] = useState(0);
  async function refresh() {
    setLib(await api<Library>("game/library"));
  }
  useEffect(() => {
    refresh().catch((e) => report(e.message));
    api<Caps>("capabilities")
      .then(setCaps)
      .catch((e) => report(e.message));
  }, [report]);
  function choose(c: { id: string; profile: Profile } | undefined) {
    setChar(c?.id || "");
    edit(false);
    setOverride("");
    setModel("");
    setRes("");
    setSeconds("");
    setSteps("");
    if (c)
      setRecipe({
        ...recipe,
        width: c.profile.width,
        pivot: c.profile.pivot,
        key: c.profile.background,
      });
  }
  async function run(f: () => Promise<void>) {
    setBusy(true);
    report("");
    try {
      await f();
    } catch (e) {
      report((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function task() {
    return {
      character_id: current?.id,
      references: refs.map((r) => r.id),
      description: action,
      stages,
      effects,
      direction,
      displacement: move,
      fixed_root: root,
      route,
      reuse_start: reuse,
      constraints,
      profile: model || null,
      seed,
      resolution: res || null,
      duration: seconds ? Number(seconds) : null,
      steps: steps ? Number(steps) : null,
      priority,
      retries,
      prompt_override: override || null,
      recipe,
    };
  }
  async function submit(batch: ReturnType<typeof task>[]) {
    const made = await api<{ id: string; job_id: string }[]>(
      "game/generate",
      post(batch),
    );
    setPending([]);
    onQueued(made[0].id, made[0].job_id);
  }
  async function upload(files: FileList | null) {
    if (!files || !current) return;
    const items = Array.from(files);
    await run(async () => {
      for (const [i, file] of items.entries()) {
        const f = new FormData();
        f.append("file", file);
        f.append(
          "payload",
          JSON.stringify({
            purpose: libraryRefs.length + i === 0 ? "main" : "side",
            label: file.name.slice(0, 80),
            position:
              Math.max(0, ...libraryRefs.map((r) => r.position)) + i + 1,
          }),
        );
        await api("game/characters/" + current.id + "/references", {
          method: "POST",
          body: f,
        });
      }
      await refresh();
      setOverride("");
    });
  }
  async function updateRef(r: Ref, changes: Partial<Ref>) {
    await api("game/references/" + r.id, {
      ...post({
        purpose: r.purpose,
        label: r.label,
        position: r.position,
        ...changes,
      }),
      method: "PUT",
    });
  }
  return (
    <section className="generator">
      <h2>动画生成</h2>
      <div className="g-pair">
        <label>
          项目
          <select
            value={activeProject}
            onChange={(e) => {
              setProject(e.target.value);
              choose(
                lib?.characters.find((c) => c.project_id === e.target.value),
              );
            }}
          >
            {lib?.projects.map((p) => (
              <option value={p.id} key={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          角色
          <select
            value={current?.id || ""}
            onChange={(e) => choose(chars.find((c) => c.id === e.target.value))}
          >
            {chars.map((c) => (
              <option key={c.id} value={c.id}>
                {c.profile.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <details open={!current || undefined}>
        <summary>项目与角色档案</summary>
        <label>
          新项目名称
          <input
            value={projectName}
            onChange={(e) => setProjectName(e.target.value)}
          />
        </label>
        <button
          disabled={!projectName.trim() || busy}
          onClick={() =>
            run(async () => {
              const p = await api<{ id: string }>(
                "game/projects",
                post({ name: projectName }),
              );
              setProject(p.id);
              setProjectName("");
              choose(undefined);
              setEditingId("");
              setDraft(blank);
              edit(true);
              await refresh();
            })
          }
        >
          新建项目
        </button>
        {activeProject && (
          <div className="g-tools">
            <button
              onClick={() => {
                setEditingId("");
                setDraft(blank);
                edit(true);
              }}
            >
              新建角色
            </button>
            {current && (
              <button
                onClick={() => {
                  setEditingId(current.id);
                  setDraft(current.profile);
                  edit(true);
                }}
              >
                编辑角色
              </button>
            )}
          </div>
        )}
        {editing && (
          <>
            <div className="g-pair">
              {(
                [
                  "name",
                  "style",
                  "proportions",
                  "weapon",
                  "view",
                  "prompt",
                ] as const
              ).map((k, i) => (
                <label key={k}>
                  {
                    [
                      "名称",
                      "美术风格",
                      "身体比例",
                      "武器与装备",
                      "默认视角",
                      "默认提示词",
                    ][i]
                  }
                  <input
                    value={draft[k]}
                    onChange={(e) =>
                      setDraft({ ...draft, [k]: e.target.value })
                    }
                  />
                </label>
              ))}
            </div>
            <label>
              默认背景
              <input
                type="color"
                value={draft.background}
                onChange={(e) =>
                  setDraft({ ...draft, background: e.target.value })
                }
              />
            </label>
            <div className="g-pair">
              <label>
                默认宽度
                <input
                  type="number"
                  min="8"
                  max="2048"
                  value={draft.width}
                  onChange={(e) =>
                    setDraft({ ...draft, width: +e.target.value })
                  }
                />
              </label>
              {["X", "Y"].map((axis, i) => (
                <label key={axis}>
                  锚点 {axis}
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step=".01"
                    value={draft.pivot[i]}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        pivot: draft.pivot.map((v, j) =>
                          j === i ? +e.target.value : v,
                        ),
                      })
                    }
                  />
                </label>
              ))}
            </div>
            <label>
              默认模型
              <select
                value={draft.profile}
                onChange={(e) =>
                  setDraft({ ...draft, profile: e.target.value, lora: null })
                }
              >
                {caps?.catalog?.profiles.map((p) => (
                  <option value={p.id} key={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              默认 LoRA
              <select
                value={draft.lora || ""}
                onChange={(e) =>
                  setDraft({ ...draft, lora: e.target.value || null })
                }
              >
                <option value="">无附加 LoRA</option>
                {caps?.catalog?.loras
                  .filter((l) => l.preferred_model_profile === draft.profile)
                  .map((l) => (
                    <option value={l.id} key={l.id}>
                      {l.title}
                    </option>
                  ))}
              </select>
            </label>
            <button
              disabled={busy || !draft.name.trim()}
              onClick={() =>
                run(async () => {
                  const updating =
                    draft.name !== "" &&
                    Boolean(current) &&
                    editingId === current?.id;
                  const d = await api<{ id: string }>(
                    updating
                      ? "game/characters/" + current?.id
                      : "game/projects/" + activeProject + "/characters",
                    { ...post(draft), method: updating ? "PUT" : "POST" },
                  );
                  choose({ id: d.id, profile: draft });
                  await refresh();
                })
              }
            >
              保存档案
            </button>
          </>
        )}
      </details>
      {current && (
        <>
          <div
            className="g-drop"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              void upload(e.dataTransfer.files);
            }}
          >
            <label>
              添加参考图 · 可拖入多张
              <input
                type="file"
                multiple
                accept="image/png,image/jpeg,image/webp"
                disabled={busy}
                onChange={(e) => {
                  void upload(e.target.files);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
          {libraryRefs.map((r, i) => (
            <div className="g-ref" key={r.id}>
              <input
                type="checkbox"
                aria-label={"本次使用 " + r.label}
                checked={!excluded.includes(r.id)}
                onChange={(e) => {
                  setExcluded(
                    e.target.checked
                      ? excluded.filter((k) => k !== r.id)
                      : [...excluded, r.id],
                  );
                  setOverride("");
                }}
              />
              <img src={"/api/game/references/" + r.id} alt={r.label} />
              <select
                aria-label={"第 " + (i + 1) + " 张用途"}
                value={r.purpose}
                onChange={(e) =>
                  run(async () => {
                    await updateRef(r, { purpose: e.target.value });
                    await refresh();
                    setOverride("");
                  })
                }
              >
                {Object.entries(lib?.purposes || {}).map(([id, n]) => (
                  <option key={id} value={id}>
                    {n}
                  </option>
                ))}
              </select>
              <button
                title="上移"
                disabled={!i || busy}
                onClick={() =>
                  run(async () => {
                    const order = libraryRefs.map((v) => v.id);
                    [order[i - 1], order[i]] = [order[i], order[i - 1]];
                    await api(
                      "game/characters/" + current.id + "/reference-order",
                      { ...post(order), method: "PUT" },
                    );
                    await refresh();
                    setOverride("");
                  })
                }
              >
                ↑
              </button>
              <button
                title="移除参考图"
                onClick={() =>
                  run(async () => {
                    await api("game/references/" + r.id, { method: "DELETE" });
                    await refresh();
                    setOverride("");
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </>
      )}
      <label>
        动作模板
        <select
          value={template}
          onChange={(e) => {
            setTemplate(e.target.value);
            setAction(lib?.templates[e.target.value] || "");
            setRecipe({
              ...recipe,
              animation_name: e.target.value.toLowerCase().replaceAll(" ", "_"),
            });
            setOverride("");
          }}
        >
          {Object.keys(lib?.templates || {}).map((t) => (
            <option key={t} value={t}>
              {labels[t] || t}
            </option>
          ))}
        </select>
      </label>
      <label>
        动作描述
        <textarea
          placeholder="描述角色的动作、节奏与装备变化"
          value={action}
          onChange={(e) => {
            setAction(e.target.value);
            setOverride("");
          }}
        />
      </label>
      <div className="g-pair">
        <label>
          工作流
          <select
            value={route}
            onChange={(e) => {
              setRoute(e.target.value);
              setOverride("");
              setRes("");
              setSeconds("");
              setSteps("");
            }}
          >
            <option value="auto">按参考用途选择</option>
            <option value="image">FL2VA 首尾帧</option>
            <option value="reference">Ref2VA 多图</option>
          </select>
        </label>
        <label>
          模型
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setRes("");
              setSteps("");
              setSeconds("");
            }}
          >
            <option value="">继承角色配置</option>
            {caps?.catalog?.profiles.map((p) => (
              <option value={p.id} key={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
      </div>
      {mode === "image" && (
        <label className="g-check">
          <input
            type="checkbox"
            checked={reuse}
            onChange={(e) => setReuse(e.target.checked)}
          />
          单图时首图兼作尾帧
        </label>
      )}
      <details>
        <summary>动作阶段、生成参数与提示词</summary>
        <label>
          动作阶段与建议时间
          <textarea
            value={stages}
            onChange={(e) => setStages(e.target.value)}
            placeholder="0–1 秒蓄力，随后出手，最后恢复"
          />
        </label>
        <label>
          特效描述
          <input value={effects} onChange={(e) => setEffects(e.target.value)} />
        </label>
        <div className="g-pair">
          <label>
            朝向
            <select value={direction} onChange={(e) => face(e.target.value)}>
              <option>左</option>
              <option>右</option>
            </select>
          </label>
          <label>
            种子
            <input
              type="number"
              value={seed}
              onChange={(e) => setSeed(+e.target.value)}
            />
          </label>
        </div>
        {[
          [move, setMove, "带位移"],
          [root, setRoot, "固定根节点"],
          [constraints, setConstraints, "自动编译约束"],
        ].map(([v, f, l]) => (
          <label className="g-check" key={String(l)}>
            <input
              type="checkbox"
              checked={Boolean(v)}
              onChange={(e) => (f as (b: boolean) => void)(e.target.checked)}
            />
            {String(l)}
          </label>
        ))}
        <div className="g-pair">
          {[
            { name: "分辨率", value: res, set: setRes, opts: opt?.resolutions },
            {
              name: "秒数",
              value: seconds,
              set: setSeconds,
              opts: opt?.durations,
            },
            { name: "步数", value: steps, set: setSteps, opts: opt?.steps },
          ].map((field) => (
            <label key={field.name}>
              {field.name}
              <select
                value={field.value}
                onChange={(e) => field.set(e.target.value)}
              >
                <option value="">工作流默认</option>
                {field.opts?.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <button
          disabled={!current || !action || busy}
          onClick={() =>
            run(async () => {
              const p = await api<{ request: { prompt: string } }>(
                "game/preview",
                post({ ...task(), prompt_override: null }),
              );
              setOverride(p.request.prompt);
            })
          }
        >
          编译提示词预览
        </button>
        <label>
          最终提示词覆盖
          <textarea
            value={override}
            onChange={(e) => setOverride(e.target.value)}
            placeholder="留空时按当前设置编译"
          />
        </label>
        <div className="g-pair">
          <label>
            队列优先级
            <input
              type="number"
              min="0"
              max="9"
              value={priority}
              onChange={(e) => setPriority(+e.target.value)}
            />
          </label>
          <label>
            失败重试次数
            <input
              type="number"
              min="0"
              max="3"
              value={retries}
              onChange={(e) => setRetries(+e.target.value)}
            />
          </label>
        </div>
      </details>
      <button
        className="g-primary"
        disabled={busy || !current || !action.trim() || !refs.length}
        onClick={() => run(() => submit([task()]))}
      >
        生成动画与游戏资产
      </button>
      <details>
        <summary>
          批量生成{pending.length ? " · " + pending.length : ""}
        </summary>
        <button
          disabled={!current || !action.trim() || pending.length >= 32}
          onClick={() =>
            setPending([
              ...pending,
              {
                label: current?.profile.name + " · " + recipe.animation_name,
                task: task(),
              },
            ])
          }
        >
          加入批次
        </button>
        {pending.map((p, i) => (
          <div key={i}>
            {p.label}{" "}
            <button
              onClick={() => setPending(pending.filter((_, j) => i !== j))}
            >
              移除
            </button>
          </div>
        ))}
        <button
          disabled={busy || !pending.length}
          onClick={() => run(() => submit(pending.map((p) => p.task)))}
        >
          提交整个批次
        </button>
      </details>
    </section>
  );
}
