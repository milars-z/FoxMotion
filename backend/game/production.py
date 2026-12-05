"""Serial GPU dispatch and accounting for character generation tasks."""

import asyncio
import subprocess
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from pydantic import Field

from backend.models.jobs import Strict


class Policy(Strict):
    paused: bool
    hourly: float = Field(ge=0, le=10000, allow_inf_nan=False)


def register(db, key, ctx):
    db.execute(
        "INSERT INTO game_dispatch(job_id,priority,retries) VALUES(?,?,?)",
        (key, ctx.get("priority", 0), ctx.get("retries", 0)),
    )


def candidate(db):
    return db.execute("""SELECT j.job_id FROM jobs j LEFT JOIN game_dispatch g ON g.job_id=j.job_id
        JOIN game_policy p ON p.id=1 WHERE j.status='queued' AND (g.job_id IS NULL OR p.paused=0)
        AND NOT EXISTS (SELECT 1 FROM agent_items i JOIN agent_usage u ON u.id=i.batch_id
        WHERE i.job_id=j.job_id AND (u.paused OR u.spent>=u.budget))
        ORDER BY coalesce(g.priority,0) DESC,
        CASE WHEN g.job_id IS NOT NULL AND j.mode=p.last_mode
        AND j.parameters_json->>'$.model_profile_id'=p.last_profile
        AND coalesce(j.parameters_json->>'$.lora_id','')=p.last_lora THEN 0 ELSE 1 END,
        j.created_at,j.rowid LIMIT 1""").fetchone()


def claimed(db, key):
    db.execute(
        """UPDATE game_policy SET (last_mode,last_profile,last_lora)=
        (SELECT mode,parameters_json->>'$.model_profile_id',coalesce(parameters_json->>'$.lora_id','')
         FROM jobs WHERE job_id=?) WHERE id=1""",
        (key,),
    )


def record(db, key, status, stage, error, ended):
    task = db.execute(
        """SELECT g.retries,g.attempt,j.started_at,j.backend,p.hourly FROM game_dispatch g
        JOIN jobs j ON j.job_id=g.job_id JOIN game_policy p ON p.id=1 WHERE g.job_id=? AND j.status='running'""",
        (key,),
    ).fetchone()
    if not task:
        return False
    elapsed = max(
        0,
        (
            datetime.fromisoformat(ended) - datetime.fromisoformat(task["started_at"])
        ).total_seconds(),
    )
    db.execute(
        """INSERT INTO game_attempts(job_id,attempt,status,started,ended,seconds,rate,cost,error)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            key,
            task["attempt"],
            status,
            task["started_at"],
            ended,
            elapsed,
            task["hourly"],
            elapsed * task["hourly"] / 3600 if task["backend"] == "comfyui" else 0,
            error,
        ),
    )
    retry = status == "failed" and task["attempt"] < task["retries"]
    if retry:
        db.execute(
            """UPDATE jobs SET status='queued',stage='等待自动重试',started_at=NULL,
            comfy_prompt_id=NULL,error_message=NULL WHERE job_id=?""",
            (key,),
        )
        db.execute("UPDATE game_dispatch SET attempt=attempt+1 WHERE job_id=?", (key,))
    return retry


def record_engine(db,job_id,messages):
    """ComfyUI records millisecond timestamps for execution start and terminal events."""
    stamps = {}
    for entry in messages:
        if isinstance(entry,(list,tuple)) and len(entry)==2 and isinstance(entry[1],dict):
            t=entry[1].get("timestamp")
            if isinstance(t,int):stamps[entry[0]]=t
    start=stamps.get("execution_start")
    end=max((stamps.get(e,0) for e in ("execution_success","execution_error","execution_interrupted")),default=0)
    if start and end>=start:
        db.execute("""INSERT OR REPLACE INTO game_engine_runs
            SELECT job_id,attempt,?,? FROM game_dispatch WHERE job_id=?""",(start,end,job_id))


def sample():
    card = subprocess.run(
        [
            "nvidia-smi",
            "-i",
            "0",
            "--query-gpu=name,memory.used",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=5,
    ).stdout.strip()
    gpu, vram = card.rsplit(",", 1)
    ram = None
    for filename in (
        "/sys/fs/cgroup/memory.current",
        "/sys/fs/cgroup/memory/memory.usage_in_bytes",
    ):
        path = Path(filename)
        if path.is_file():
            ram = int(path.read_text()) // 2**20
            break
    return gpu, int(vram), ram


async def monitor(store, key):
    while True:
        try:
            name, vram, ram = await asyncio.to_thread(sample)
            with store.connection(True) as db:
                db.execute(
                    """UPDATE game_dispatch SET gpu=?,vram_mib=max(coalesce(vram_mib,0),?),
                    ram_mib=CASE WHEN ? IS NULL THEN ram_mib ELSE max(coalesce(ram_mib,0),?) END WHERE job_id=?""",
                    (name, vram, ram, ram, key),
                )
        except (OSError, ValueError, subprocess.SubprocessError):
            return
        await asyncio.sleep(3)


def clock_tick(db, interval):
    db.execute("""UPDATE jobs SET cancel_requested=1,stage='GPU 预算已到，等待停止'
        WHERE status='running' AND backend='comfyui' AND EXISTS (
        SELECT 1 FROM agent_items i JOIN agent_usage u ON u.id=i.batch_id WHERE i.job_id=jobs.job_id
        AND u.spent+max(0,(julianday('now')-julianday(started_at))*86400)>=u.budget)""")
    busy = db.execute(
        "SELECT 1 FROM jobs WHERE status='running' AND backend='comfyui'"
    ).fetchone()
    field = "busy_seconds" if busy else "idle_seconds"
    db.execute(f"UPDATE game_policy SET {field}={field}+? WHERE id=1", (interval,))


def production_routes(store):
    router = APIRouter()

    @router.get("/production")
    def get():
        with store.connection() as db:
            policy = dict(db.execute("SELECT * FROM game_policy WHERE id=1").fetchone())
            attempts = [
                dict(r)
                for r in db.execute("""SELECT a.*,g.gpu,g.ram_mib,g.vram_mib,
                (SELECT json_extract(context,'$.character_id') FROM game_assets WHERE job_id=a.job_id ORDER BY created LIMIT 1) character_id,
                (SELECT json_extract(context,'$.batch_id') FROM game_assets WHERE job_id=a.job_id ORDER BY created LIMIT 1) batch_id
                FROM game_attempts a JOIN game_dispatch g ON g.job_id=a.job_id ORDER BY a.ended DESC""")
            ]
            total = sum(a["cost"] for a in attempts)
            successful = sum(a["status"] == "completed" for a in attempts)
            costs = {}
            batches = {}
            for a in attempts:
                key = a["character_id"] or "unassigned"
                costs[key] = costs.get(key, 0) + a["cost"]
                if a["batch_id"]:
                    batches[a["batch_id"]] = batches.get(a["batch_id"], 0) + a["cost"]
            return {
                **policy,
                "total_cost": total,
                "retry_cost": sum(a["cost"] for a in attempts if a["attempt"] > 0),
                "per_success": total / successful if successful else None,
                "by_character": costs,
                "by_batch": batches,
                "attempts": attempts,
            }

    @router.put("/production")
    def policy(data: Policy):
        with store.connection(True) as db:
            db.execute(
                "UPDATE game_policy SET paused=?,hourly=? WHERE id=1",
                (data.paused, data.hourly),
            )
        return data

    return router
