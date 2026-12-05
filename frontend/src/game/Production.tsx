import { useEffect, useState } from "react";
import { api, System } from "../types";
import { GpuStatus } from "../GpuStatus";
import { post } from "./GameStudio";
type Data = {
  paused: number;
  hourly: number;
  total_cost: number;
  retry_cost: number;
  per_success: number | null;
  busy_seconds: number;
  idle_seconds: number;
  attempts: {
    job_id: string;
    attempt: number;
    status: string;
    seconds: number;
    cost: number;
    vram_mib: number | null;
  }[];
};
export function Production({ report }: { report: (s: string) => void }) {
  const [data, setData] = useState<Data | null>(null),
    [rate, setRate] = useState(""),
    [system, setSystem] = useState<System | null>(null);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const [d, s] = await Promise.all([
          api<Data>("game/production"),
          api<System>("system"),
        ]);
        if (alive) {
          setData(d);
          setSystem(s);
        }
      } catch (e) {
        if (alive) report((e as Error).message);
      } finally {
        if (alive) timer = setTimeout(poll, 6000);
      }
    }
    void poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [report]);
  async function save(paused: boolean) {
    if (!data) return;
    try {
      const hourly = rate === "" ? data.hourly : Number(rate);
      await api("game/production", {
        ...post({ paused, hourly }),
        method: "PUT",
      });
      setData({ ...data, paused: +paused, hourly });
      setRate("");
    } catch (e) {
      report((e as Error).message);
    }
  }
  return (
    <details>
      <summary>生产队列与 GPU</summary>
      <p>
        {system?.backend === "mock" ? "Mock 测试" : "ComfyUI 推理"} · Worker{" "}
        {system?.worker.online ? "在线" : "离线"}
      </p>
      {system?.backend === "comfyui" && <GpuStatus />}
      {data && (
        <>
          <button onClick={() => save(!data.paused)}>
            {data.paused ? "恢复游戏生成队列" : "暂停游戏生成队列"}
          </button>
          <label>
            GPU 单价（USD / 小时）
            <input
              type="number"
              min={0}
              step="0.01"
              placeholder={String(data.hourly)}
              value={rate}
              onChange={(e) => setRate(e.target.value)}
            />
          </label>
          <button onClick={() => save(Boolean(data.paused))}>保存单价</button>
          <p>
            {data.hourly
              ? "任务总成本 $" +
                data.total_cost.toFixed(4) +
                " · 重试 $" +
                data.retry_cost.toFixed(4)
              : "单价尚未设置"}{" "}
            · Worker 观测忙碌 {Math.round(data.busy_seconds)} 秒，空闲{" "}
            {Math.round(data.idle_seconds)} 秒
          </p>
          {data.attempts.slice(0, 8).map((a) => (
            <small key={a.job_id + a.attempt}>
              {a.job_id.slice(0, 8)} · 第 {a.attempt + 1} 次 ·{" "}
              {Math.round(a.seconds)} 秒 · {a.vram_mib ?? "—"} MiB
            </small>
          ))}
        </>
      )}
    </details>
  );
}
