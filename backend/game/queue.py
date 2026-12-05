"""Durable CPU queue, separate from the serial video generation queue."""

import asyncio
import hashlib
import json
import logging
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from backend.services.files import inside, job_dir
from backend.services.store import now

from .assets import Recipe, process

log = logging.getLogger("foxmotion.game")


@lru_cache(maxsize=1)
def code_digest():
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(
            path.relative_to(root).as_posix().encode()
            + b"\x00"
            + path.read_bytes().replace(b"\r\n", b"\n")
        )
    return digest.hexdigest()


def enqueue(db, job_id, recipe, context=None):
    job = db.execute(
        "SELECT privacy_mode,status FROM jobs WHERE job_id=?", (job_id,)
    ).fetchone()
    if not job or job["privacy_mode"]:
        raise ValueError("需要可持久保存的普通视频任务")
    if job["status"] not in {"queued", "running", "completed"}:
        raise ValueError("源视频未成功，请重新生成")
    key = str(uuid4())
    db.execute(
        """INSERT INTO game_assets(id,job_id,recipe,context,status,stage,created)
                  VALUES(?,?,?,?,'queued','等待源视频',?)""",
        (
            key,
            job_id,
            recipe.model_dump_json(),
            json.dumps(context or {}, ensure_ascii=False),
            now(),
        ),
    )
    return key


def recover(store):
    with store.connection(True) as db:
        db.execute(
            "UPDATE game_assets SET status='queued',stage='重启后重新处理' WHERE status='running'"
        )


def claim(store):
    with store.connection(True) as db:
        db.execute("""UPDATE game_assets SET status='failed', stage='源视频生成失败或已移除'
            WHERE status='queued' AND NOT EXISTS
            (SELECT 1 FROM jobs WHERE job_id=game_assets.job_id AND status IN ('queued','running','completed'))""")
        row = db.execute("""SELECT a.* FROM game_assets a JOIN jobs j ON j.job_id=a.job_id
            WHERE a.status='queued' AND j.status='completed' AND j.privacy_mode=0 ORDER BY a.created LIMIT 1""").fetchone()
        if row:
            db.execute(
                "UPDATE game_assets SET status='running',stage='开始处理' WHERE id=?",
                (row["id"],),
            )
            db.execute("INSERT OR REPLACE INTO game_render_times VALUES(?,?,NULL)",(row["id"],now()))
            return dict(row)


def source(cfg, store, job):
    base = job_dir(store.root / "outputs", job["job_id"])
    name = job["output_path"]
    if cfg.result_dir:
        durable = inside(job_dir(cfg.result_dir, job["job_id"]), name)
        if durable.is_file():
            return durable
    local = inside(base, name)
    if not local.is_file():
        raise ValueError("原始视频已丢失")
    return local


def output(store, key):
    return job_dir(store.root / "game", key) / "asset.zip"


def previous_workflow(cfg, job):
    """Read the original graph of a non-private legacy video while Comfy still retains it."""
    import httpx

    if job["backend"] != "comfyui" or job["privacy_mode"] or not job["comfy_prompt_id"]:
        return None
    key = job["comfy_prompt_id"]
    try:
        with httpx.Client(
            base_url=cfg.comfyui_url, trust_env=False, timeout=4
        ) as client:
            response = client.get("/history/" + key)
            response.raise_for_status()
        state = response.json()[key]["prompt"]
        if state[1] == key and isinstance(state[2], dict):
            return state[2]
    except (httpx.HTTPError, ValueError, IndexError, TypeError, KeyError):
        return None
    return None


def render(cfg, store, row):
    key = row["id"]

    def progress(stage):
        with store.connection(True) as db:
            db.execute("UPDATE game_assets SET stage=? WHERE id=?", (stage, key))

    try:
        started = time.monotonic()
        job = store.get(row["job_id"])
        video = source(cfg, store, job)
        params = json.loads(job["parameters_json"])
        with store.connection() as db:
            dispatch = db.execute(
                "SELECT gpu,vram_mib,ram_mib FROM game_dispatch WHERE job_id=?",
                (job["job_id"],),
            ).fetchone()
            attempts = [
                dict(a)
                for a in db.execute(
                    "SELECT * FROM game_attempts WHERE job_id=? ORDER BY attempt",
                    (job["job_id"],),
                )
            ]
        context = json.loads(row["context"])
        graph = context.get("workflow_snapshot") or previous_workflow(cfg, job)
        if graph:
            context["workflow_snapshot"] = graph
        graph_version = (
            hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
            if graph
            else None
        )
        nodes = [n.get("inputs", {}) for n in (graph or {}).values()]
        weights = [n["unet_name"] for n in nodes if "unet_name" in n]
        loras = [
            {"name": n["lora_name"], "strength": n.get("strength_model")}
            for n in nodes
            if "lora_name" in n
        ]
        info = {
            "asset_id": key,
            "job_id": job["job_id"],
            "source_model": weights[0] if weights else params["model_profile_id"],
            "loras": loras,
            "postprocess_code_sha256": code_digest(),
            "resource_usage": dict(dispatch) if dispatch else {},
            "attempts": attempts,
            "backend": job["backend"],
            "seed": params["seed"],
            "workflow_version": graph_version,
            "generation_parameters": params,
            "prompt": job["prompt"],
            "context": context,
            "references": json.loads(job["input_files_json"]),
            "generation_started": job["started_at"],
            "generation_finished": job["finished_at"],
        }
        path = output(store, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=store.root / "temp") as tmp:
            temp = Path(tmp)
            meta = process(
                video, Recipe.model_validate_json(row["recipe"]), temp, info, progress
            )
            from .export import package

            package(temp, meta, video, job_dir(store.root / "inputs", job["job_id"]))
            archive = temp / "asset.zip"
            size = archive.stat().st_size
            archive.replace(path)
        summary = {
            k: meta[k]
            for k in (
                "frame_count",
                "duration",
                "quality",
                "frame_width",
                "frame_height",
            )
        }
        with store.connection(True) as db:
            db.execute(
                """UPDATE game_assets SET status='completed',stage='可下载',summary=?,bytes=?,seconds=?
                          WHERE id=?""",
                (json.dumps(summary), size, time.monotonic() - started, key),
            )
    except Exception as exc:
        log.exception("Asset processing failed for %s", key)
        progress_msg = (
            str(exc)
            if isinstance(exc, ValueError)
            else "后处理失败，请检查源视频、磁盘与 Worker 日志"
        )
        with store.connection(True) as db:
            db.execute(
                "UPDATE game_assets SET status='failed',stage=? WHERE id=?",
                (progress_msg, key),
            )


    finally:
        with store.connection(True) as db:
            db.execute("UPDATE game_render_times SET ended=? WHERE asset_id=?",(now(),key))


async def serve(cfg, store):
    recover(store)
    while True:
        row = claim(store)
        if row:
            await asyncio.to_thread(render, cfg, store, row)
        else:
            await asyncio.sleep(cfg.worker_poll_seconds)
