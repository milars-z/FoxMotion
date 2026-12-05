"""Agent batches share Game Studio's atomic writer and single-GPU dispatcher."""

import json
from uuid import UUID

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from backend.game.library import prepare, read_character, save_batch
from backend.services.store import now
from foxmotion_sdk.models import Batch, Character

from .receipts import fingerprint, lookup, remember


class Submission:
    def __init__(self, request, key):
        self.request = request
        self.key = key
        self.digest = fingerprint(request.model_dump(mode="json", exclude_unset=True))

    def replay(self, db):
        return lookup(db, "batch", self.key, self.digest)

    def begin(self, db, batch_id):
        previous = self.replay(db)
        if not previous:
            db.execute(
                "INSERT INTO agent_batches VALUES(?,?,?,0,?,?)",
                (
                    batch_id,
                    now(),
                    self.request.tier,
                    self.request.gpu_hours * 3600,
                    self.request.max_retries,
                ),
            )
        return previous

    def finish(self, db, batch_id, results):
        items = [{"job_id": r["job_id"], "asset_id": r["id"]} for r in results]
        db.executemany(
            "INSERT INTO agent_items VALUES(?,?,?,?)",
            [(r["job_id"], batch_id, r["asset_id"], i) for i, r in enumerate(items)],
        )
        return remember(
            db, "batch", self.key, self.digest, {"batch_id": batch_id, "tasks": items}
        )


async def select(cfg, db, engine, task, tier):
    profile = Character.model_validate_json(
        read_character(db, task.character_id)["profile"]
    )
    if task.profile is None and (
        task.lora or "lora" in task.model_fields_set and profile.lora
    ):
        task = task.model_copy(update={"profile": profile.profile})
    chosen = task
    if tier != "custom":
        refs = db.execute(
            "SELECT id,purpose FROM game_refs WHERE character_id=?",
            (str(task.character_id),),
        )
        ids = None if task.references is None else set(map(str, task.references))
        poses = [r["purpose"] for r in refs if ids is None or r["id"] in ids]
        needs_image = (
            task.route == "image"
            or task.reuse_start
            or any(p in ("start", "end") for p in poses)
        )
        changes = {}
        if (
            not task.profile
            and profile.profile == "workflow_default"
            and not needs_image
            and cfg.inference_backend == "comfyui"
        ):
            if (
                tier == "production"
                and task.recipe.loop
                and poses == ["main"]
                and task.route == "auto"
            ):
                changes.update(route="image", reuse_start=True)
            else:
                turbo = await engine.selection_cap("reference", "ref2va_turbo")
                changes.update(
                    route="reference",
                    profile="ref2va_turbo" if turbo.ready else "workflow_default",
                )
        chosen = task.model_copy(update=changes)
        req, _, _, options = await prepare(chosen, db, engine)
        target_seconds = 5 if task.stages or tier == "production" else 2
        width = 960 if tier == "production" or task.stages else 608
        defaults = {
            "duration": min(options.durations, key=lambda v: abs(v - target_seconds)),
            "resolution": min(
                options.resolutions, key=lambda v: abs(int(v.split("x")[0]) - width)
            ),
            "steps": min(options.steps)
            if tier == "draft" or req.parameters.model_profile_id == "ref2va_turbo"
            else max(options.steps),
        }
        chosen = chosen.model_copy(
            update={k: v for k, v in defaults.items() if getattr(chosen, k) is None}
        )
    req, recipe, ctx, opts = await prepare(chosen, db, engine)
    ctx["tier"] = tier
    return req, recipe, ctx, opts


async def submit(cfg, store, engine, data: Batch, key):
    # Share validated capability lookups within this submission only.
    class Capabilities:
        def __init__(self):
            self.cache = {}

        async def selection_cap(self, mode, profile, lora=None):
            key = (mode, profile, lora)
            if key not in self.cache:
                self.cache[key] = await engine.selection_cap(mode, profile, lora)
            return self.cache[key]

    capabilities = Capabilities()
    submission = Submission(data, key)
    with store.connection() as db:
        replay = submission.replay(db)
        if replay:
            return replay
        try:
            prepared = []
            for t in data.tasks:
                task = (
                    t
                    if "retries" in t.model_fields_set
                    else t.model_copy(update={"retries": data.max_retries})
                )
                prepared.append(await select(cfg, db, capabilities, task, data.tier))
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
    return await run_in_threadpool(save_batch, cfg, store, prepared, submission)


def batch_state(db, batch_id: UUID):
    key = str(batch_id)
    row = db.execute("SELECT * FROM agent_batches WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "批次不存在")
    items = [
        dict(r)
        for r in db.execute(
            """SELECT i.job_id,i.asset_id,j.status,j.stage,j.error_message,
        j.started_at,j.finished_at,j.backend,j.parameters_json,a.status asset_status,a.stage asset_stage,
        a.seconds cpu_seconds,rt.started cpu_started,rt.ended cpu_ended,g.attempt,g.gpu,g.vram_mib,g.ram_mib
        FROM agent_items i JOIN jobs j USING(job_id) JOIN game_assets a ON a.id=i.asset_id
        JOIN game_dispatch g ON g.job_id=i.job_id LEFT JOIN game_render_times rt ON rt.asset_id=a.id WHERE i.batch_id=? ORDER BY i.position""",
            (key,),
        )
    ]
    for item in items:
        item["parameters"] = json.loads(item.pop("parameters_json"))
    attempts = [
        dict(r)
        for r in db.execute(
            """SELECT a.*,j.backend,(e.ended_ms-e.started_ms)/1000.0 AS engine_seconds FROM game_attempts a LEFT JOIN game_engine_runs e USING(job_id,attempt) JOIN agent_items i USING(job_id)
        JOIN jobs j USING(job_id) WHERE i.batch_id=? ORDER BY a.started""",
            (key,),
        )
    ]
    seconds = sum(r["seconds"] for r in attempts if r["backend"] == "comfyui")
    active = db.execute(
        """SELECT coalesce(sum(max(0,(julianday('now')-julianday(j.started_at))*86400)),0)
        FROM jobs j JOIN agent_items i USING(job_id) WHERE i.batch_id=? AND j.backend='comfyui' AND j.status='running'""",
        (key,),
    ).fetchone()[0]
    statuses = {i["status"] for i in items}
    if not statuses.intersection({"running", "queued"}) and all(
        i["status"] != "completed" or i["asset_status"] in ("completed", "failed")
        for i in items
    ):
        status = (
            "completed"
            if all(
                i["status"] == "completed" and i["asset_status"] == "completed"
                for i in items
            )
            else "failed"
        )
    elif statuses.intersection({"queued"}) and row["paused"]:
        status = "paused"
    elif "queued" in statuses and seconds + active >= row["budget"]:
        status = "budget_exhausted"
    else:
        status = "active"
    return {
        **dict(row),
        "status": status,
        "tasks": items,
        "attempts": attempts,
        "gpu_seconds": seconds + active,
        "cost": sum(r["cost"] for r in attempts),
        "failed_cost": sum(r["cost"] for r in attempts if r["status"] != "completed"),
    }
