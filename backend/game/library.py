"""Persistent character library and atomic generation submissions."""

import hashlib
import json
import secrets
import shutil
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from fastapi import Request as HTTPRequest
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from backend.agent.receipts import Key, fingerprint, lookup, remember
from backend.models.jobs import Parameters, Request, validate_request
from backend.services import privacy
from backend.services.files import job_dir, save_upload
from foxmotion_sdk.models import Character, Project, Reference, Task

from .queue import code_digest, enqueue

USES = {
    "main": "角色主参考",
    "front": "角色正面",
    "side": "角色侧面",
    "back": "角色背面",
    "weapon": "武器",
    "clothing": "服装",
    "effect": "特效",
    "pose": "动作姿势",
    "start": "起始帧",
    "end": "结束帧",
}
TEMPLATES = {
    "Idle": "缓慢呼吸、眨眼，轻微摆动后回到起始姿势。",
    "Walk": "小步幅行走，左右脚交替触地。",
    "Run": "快速奔跑，双脚交替腾空，重心随落脚转移。",
    "Attack": "预备、出手、命中后收招。",
    "Heavy Attack": "短暂蓄力后重击，身体随力道前倾并恢复。",
    "Skill": "准备技能、释放特效、恢复姿态。",
    "Cast": "举起法杖，吟唱并释放法术。",
    "Hit": "受到冲击，短暂退缩后恢复。",
    "Death": "逐渐失去支撑，倒地并停留。",
    "Jump": "屈膝起跳、腾空、落地缓冲。",
    "Fly": "轻微振翅悬停。",
    "Heal": "抬手释放治疗光效。",
    "Summon": "做出召唤动作后退开。",
    "Deploy": "展开设施并固定在地面。",
    "Custom": "",
}


def read_character(db, key):
    row = db.execute("SELECT * FROM game_characters WHERE id=?", (str(key),)).fetchone()
    if not row:
        raise HTTPException(404, "角色不存在")
    return row


async def prepare(task, db, engine):
    row = read_character(db, task.character_id)
    char = Character.model_validate_json(row["profile"])
    rows = [
        dict(r)
        for r in db.execute(
            "SELECT id,label,purpose,position,name,mime,size,digest FROM game_refs WHERE character_id=? ORDER BY position,rowid",
            (str(task.character_id),),
        )
    ]
    selected = {r["id"]: r for r in rows}
    if task.references is not None:
        try:
            rows = [selected[str(key)] for key in task.references]
        except KeyError as exc:
            raise ValueError("参考图不属于选定角色或已被删除") from exc
    if not rows or len(rows) > 9 or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("请选择 1–9 张不同的参考图")
    poses = [r["purpose"] for r in rows]
    pair = (
        len(rows) == 2 and "end" in poses and any(p in poses for p in ("start", "main"))
    )
    mode = task.route
    if mode == "auto":
        mode = (
            "image"
            if pair or (len(rows) == 1 and poses[0] in ("main", "start"))
            else "reference"
        )
        if poses == ["main"] and not task.reuse_start:
            profile = task.profile or char.profile
            if profile == "ref2va_turbo":
                mode = "reference"
            elif profile == "workflow_default":
                image_cap = await engine.selection_cap("image", profile)
                tail = (
                    image_cap.options.slots.get("last_frame")
                    if image_cap.options
                    else None
                )
                if not image_cap.ready or (tail and tail.min):
                    mode = "reference"
    if mode == "image":
        if len(rows) > 1 and not pair or poses == ["end"]:
            raise ValueError(
                "FL2VA 只接受一张起始图，或一组起始与结束图；其他组合请选择 Ref2VA"
            )
        rows.sort(key=lambda r: r["purpose"] == "end")
        roles = ["first_frame", "last_frame"][: len(rows)]
        if len(rows) == 1 and task.reuse_start:
            rows = rows * 2
            roles.append("last_frame")
    else:
        if any(p in ("start", "end") for p in poses):
            raise ValueError(
                "Ref2VA 参考图无法保证精确首尾帧，请改用 FL2VA 或调整参考用途"
            )
        roles = ["ref_image"] * len(rows)
    profile = task.profile or char.profile
    lora = task.lora if task.profile is not None else char.lora
    cap = await engine.selection_cap(mode, profile, lora)
    if not cap.ready or not cap.options:
        raise ValueError(cap.reason or "工作流未就绪")
    opts = cap.options
    text = [task.description.strip()]
    if task.constraints:
        refs = [
            (
                f"<Picture {i + 1}>"
                if mode == "reference"
                else ("首帧" if i == 0 else "尾帧")
            )
            + " "
            + USES[r["purpose"]]
            + " "
            + r["label"]
            for i, r in enumerate(rows)
        ]
        text = [
            char.name,
            *refs,
            char.style,
            char.proportions,
            char.weapon,
            char.prompt,
            *text,
            "动作顺序及建议时间 " + task.stages if task.stages else "",
            f"{char.view}，面朝{task.direction}，"
            + ("带位移动作。" if task.displacement else "原地动作。"),
            "保持根节点位置。" if task.fixed_root else "",
            "固定镜头与视角，全身可见。保持比例、美术风格、肢体和装备结构，避免缩放与穿出画面。",
            "背景保持均匀纯色 " + char.background,
            "动作连续，回到起始姿势形成循环。" if task.recipe.loop else "",
            task.effects,
        ]
    elif task.stages or task.effects:
        text.extend([task.stages, task.effects])
    prompt = task.prompt_override or "\n".join(p for p in text if p)
    params = Parameters(
        duration=task.duration
        if task.duration is not None
        else min(opts.durations, key=lambda d: abs(d - 4)),
        resolution=task.resolution or opts.resolutions[0],
        steps=task.steps if task.steps is not None else opts.steps[0],
        preset=opts.presets[0],
        seed=task.seed,
        model_profile_id=profile,
        lora_id=lora,
        lora_strength=task.strength if lora else 0,
    )
    req = Request(mode=mode, prompt=prompt, roles=roles, parameters=params)
    if (
        mode == "image"
        and len(roles) == 1
        and opts.slots.get("last_frame")
        and opts.slots["last_frame"].min
    ):
        raise ValueError(
            "当前 FL2VA 需要尾帧。请上传结束帧、明确选择首图兼作尾帧，或改用 Ref2VA。"
        )
    validate_request(req, cap)
    recipe = task.recipe.model_copy(
        update={
            k: v
            for k, v in {
                "width": char.width,
                "pivot": char.pivot,
                "key": char.background,
            }.items()
            if k not in task.recipe.model_fields_set
        }
    )
    ctx = {
        "project_id": row["project_id"],
        "character_id": row["id"],
        "character": char.model_dump(),
        "references": rows,
        "task": task.model_dump(mode="json"),
        "priority": task.priority,
        "retries": task.retries,
        "attempt": 0,
        "generation_code_sha256": code_digest(),
    }
    return req, recipe, ctx, opts


def library_routes(cfg, store, engine):
    api = APIRouter()

    @api.get("/library")
    def library():
        with store.connection() as db:
            return {
                "projects": [
                    dict(r)
                    for r in db.execute("SELECT * FROM game_projects ORDER BY rowid")
                ],
                "characters": [
                    {**dict(r), "profile": json.loads(r["profile"])}
                    for r in db.execute("SELECT * FROM game_characters ORDER BY rowid")
                ],
                "references": [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,character_id,purpose,label,position FROM game_refs ORDER BY position,rowid"
                    )
                ],
                "purposes": USES,
                "templates": TEMPLATES,
            }

    @api.post("/projects", status_code=201)
    def project(data: Project, key_header: Key = None):
        key = str(uuid4())
        with store.connection(True) as db:
            digest = fingerprint(data.model_dump(mode="json"))
            previous = lookup(db, "projects", key_header, digest)
            if previous:
                return previous
            db.execute("INSERT INTO game_projects VALUES(?,?)", (key, data.name))
            return remember(db, "projects", key_header, digest, {"id": key})

    @api.post("/projects/{project_id}/characters", status_code=201)
    def character(project_id: UUID, data: Character, key_header: Key = None):
        key = str(uuid4())
        with store.connection(True) as db:
            digest = fingerprint([str(project_id), data.model_dump(mode="json")])
            previous = lookup(db, "characters", key_header, digest)
            if previous:
                return previous
            if not db.execute(
                "SELECT 1 FROM game_projects WHERE id=?", (str(project_id),)
            ).fetchone():
                raise HTTPException(404, "项目不存在")
            db.execute(
                "INSERT INTO game_characters VALUES(?,?,?)",
                (key, str(project_id), data.model_dump_json()),
            )
            return remember(db, "characters", key_header, digest, {"id": key})

    @api.put("/characters/{char_id}")
    def update(char_id: UUID, data: Character):
        with store.connection(True) as db:
            read_character(db, char_id)
            db.execute(
                "UPDATE game_characters SET profile=? WHERE id=?",
                (data.model_dump_json(), str(char_id)),
            )
        return {"id": str(char_id)}

    @api.post("/characters/{char_id}/references", status_code=201)
    async def upload(char_id: UUID, request: HTTPRequest, key_header: Key = None):
        async with privacy.upload_form(request, cfg) as (form, spool):
            data = form.get("file")
            if not isinstance(data, UploadFile):
                raise HTTPException(422, "缺少参考图片")
            try:
                ref = Reference.model_validate_json(form.get("payload", "{}"))
                media = await run_in_threadpool(
                    save_upload,
                    data,
                    spool,
                    "image",
                    "ref_image",
                    cfg.max_file_mb * 1024**2,
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            blob = (spool / media["name"]).read_bytes()
            key = str(uuid4())
            with store.connection(True) as db:
                digest = fingerprint(
                    [
                        str(char_id),
                        ref.model_dump(mode="json"),
                        hashlib.sha256(blob).hexdigest(),
                    ]
                )
                previous = lookup(db, "references", key_header, digest)
                if previous:
                    return previous
                read_character(db, char_id)
                db.execute(
                    "INSERT INTO game_refs VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        str(char_id),
                        ref.purpose,
                        ref.label,
                        ref.position,
                        media["name"],
                        media["mime"],
                        len(blob),
                        hashlib.sha256(blob).hexdigest(),
                        blob,
                    ),
                )
                return remember(db, "references", key_header, digest, {"id": key})

    @api.get("/references/{ref_id}")
    def content(ref_id: UUID):
        with store.connection() as db:
            row = db.execute(
                "SELECT mime,content FROM game_refs WHERE id=?", (str(ref_id),)
            ).fetchone()
        if not row:
            raise HTTPException(404, "参考图不存在")
        return Response(row["content"], media_type=row["mime"])

    @api.put("/references/{ref_id}")
    def edit_reference(ref_id: UUID, data: Reference):
        with store.connection(True) as db:
            if not db.execute(
                "UPDATE game_refs SET purpose=?,label=?,position=? WHERE id=?",
                (data.purpose, data.label, data.position, str(ref_id)),
            ).rowcount:
                raise HTTPException(404, "参考图不存在")
        return {"id": str(ref_id)}

    @api.put("/characters/{char_id}/reference-order")
    def reorder(char_id: UUID, order: Annotated[list[UUID], Field(max_length=2000)]):
        keys = [str(key) for key in order]
        with store.connection(True) as db:
            read_character(db, char_id)
            original = {
                r[0]
                for r in db.execute(
                    "SELECT id FROM game_refs WHERE character_id=?", (str(char_id),)
                )
            }
            if len(keys) != len(original) or set(keys) != original:
                raise HTTPException(409, "图库已变化，请刷新后重新排序")
            db.executemany(
                "UPDATE game_refs SET position=? WHERE id=?", enumerate(keys)
            )
        return {"count": len(keys)}

    @api.delete("/references/{ref_id}", status_code=204)
    def delete_ref(ref_id: UUID):
        with store.connection(True) as db:
            db.execute("DELETE FROM game_refs WHERE id=?", (str(ref_id),))
        return Response(status_code=204)

    @api.post("/preview")
    async def preview(task: Task):
        try:
            with store.connection() as db:
                req, recipe, ctx, opts = await prepare(task, db, engine)
            return {
                "request": req,
                "recipe": recipe,
                "references": ctx["references"],
                "options": opts,
            }
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.post("/generate", status_code=201)
    async def generate(
        tasks: Annotated[list[Task], Field(min_length=1, max_length=32)],
    ):
        try:
            with store.connection() as db:
                batch = [await prepare(t, db, engine) for t in tasks]
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc

        return await run_in_threadpool(save_batch, cfg, store, batch)

    return api


def save_batch(cfg, store, batch, submission=None):
    dirs = []
    results = []
    batch_id = str(uuid4())
    try:
        with store.connection(True) as db:
            if submission:
                previous = submission.begin(db, batch_id)
                if previous:
                    return previous
            for req, recipe, ctx, _ in batch:
                ctx["batch_id"] = batch_id
                key = str(uuid4())
                directory = job_dir(store.root / "inputs", key)
                directory.mkdir()
                dirs.append(directory)
                inputs = []
                for role, ref in zip(req.roles, ctx["references"], strict=True):
                    row = db.execute(
                        "SELECT content FROM game_refs WHERE id=? AND digest=? AND character_id=?", (ref["id"],ref["digest"],ctx["character_id"]),
                    ).fetchone()
                    if not row:
                        raise HTTPException(409, "提交期间参考图库已变化，请刷新")
                    name = str(uuid4()) + Path(ref["name"]).suffix
                    (directory / name).write_bytes(row[0])
                    inputs.append(
                        {
                            "name": name,
                            "size": ref["size"],
                            "mime": ref["mime"],
                            "role": role,
                        }
                    )
                if req.parameters.seed < 0:
                    req.parameters.seed = secrets.randbelow(2**31)
                store.insert(db, key, req, inputs, cfg.inference_backend)
                from .production import register

                register(db, key, ctx)
                results.append({"job_id": key, "id": enqueue(db, key, recipe, ctx)})
            if submission:
                return submission.finish(db, batch_id, results)
    except BaseException:
        for directory in dirs:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    return results
