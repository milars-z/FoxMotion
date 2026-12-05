"""Versioned, authenticated façade over the existing Game Studio services."""

import io
import json
import shutil
import tempfile
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import ZipFile, ZipInfo

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from PIL import Image, ImageDraw
from starlette.background import BackgroundTask

from backend.game import api as game
from backend.game.character_export import routes as export_routes
from backend.game.library import library_routes
from backend.game.production import production_routes
from backend.game.queue import output
from backend.services.store import now
from foxmotion_sdk.models import Batch, BatchControl, Feedback, Project, Receipt
from foxmotion_sdk.responses import BatchInfo, BatchState, ObjectID, Quality, Version

from .batches import batch_state, submit
from .receipts import Key, fingerprint, lookup, remember
from .tokens import grants


def contract(app):
    spec = app.openapi()
    return {
        "openapi": spec["openapi"],
        "info": {"title": "FoxMotion Game Studio Agent API", "version": "1.0.0"},
        "paths": {p: v for p, v in spec["paths"].items() if p.startswith("/api/v1/")},
        "components": spec["components"],
    }


def media_response(*types):
    return {
        200: {
            "description": "File content",
            "content": {
                t: {"schema": {"type": "string", "format": "binary"}} for t in types
            },
        }
    }


def attach(app, cfg, store, engine):
    api = APIRouter(prefix="/api/v1", tags=["Game Studio Agent v1"])
    bearer = HTTPBearer(auto_error=False, scheme_name="AgentToken")

    def auth(scope):
        def check(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
            rights = grants(cfg, credentials.credentials) if credentials else set()
            if not rights:
                raise HTTPException(
                    401,
                    "需要有效的 Agent Token",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if scope not in rights:
                raise HTTPException(403, "Token 缺少权限 " + scope)

        check.foxmotion_scope = scope
        return Depends(check)

    def required(key_header: Key):
        return key_header

    def guard(job_id: UUID):
        with store.connection() as db:
            if not db.execute(
                """SELECT 1 FROM game_assets a JOIN jobs j USING(job_id)
                WHERE j.job_id=? AND j.privacy_mode=0""",
                (str(job_id),),
            ).fetchone():
                raise HTTPException(404, "游戏任务不存在")

    def alias(route, path, scope, *dependencies):
        extra = {"x-foxmotion-scope": scope}
        if path.endswith("/references") and "POST" in route.methods:
            extra["requestBody"] = {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "required": ["file"],
                            "properties": {
                                "file": {"type": "string", "format": "binary"},
                                "payload": {
                                    "type": "string",
                                    "description": "Reference JSON (purpose, label, position)",
                                },
                            },
                        }
                    }
                },
            }
        content_types = ()
        if path.endswith("/result"):
            content_types = ("video/mp4", "video/webm")
        elif path.endswith("/export"):
            content_types = ("application/zip",)
        elif path == "/references/{ref_id}" and route.methods == {"GET"}:
            content_types = ("image/png", "image/jpeg", "image/webp")
        elif "{member:path}" in path:
            content_types = (
                "application/zip",
                "image/png",
                "image/gif",
                "image/webp",
                "image/jpeg",
                "application/json",
                "text/plain",
            )
        media = (
            {"responses": media_response(*content_types), "response_class": Response}
            if content_types
            else {}
        )
        api.add_api_route(
            path,
            route.endpoint,
            openapi_extra=extra,
            **media,
            methods=list(route.methods),
            status_code=route.status_code,
            dependencies=[auth(scope), *dependencies],
            response_model=ObjectID
            if route.status_code == 201
            else route.response_model,
            name="agent_" + route.name,
        )

    @api.get("/openapi.json", dependencies=[auth("read")])
    def openapi_v1():
        return contract(app)

    for route in library_routes(cfg, store, engine).routes:
        if route.path == "/generate":
            continue
        scope = (
            "read"
            if route.methods == {"GET"} or route.path == "/preview"
            else "library"
        )
        deps = [Depends(required)] if route.status_code == 201 else []
        alias(route, route.path, scope, *deps)

    @api.get("/projects/{project_id}", dependencies=[auth("read")])
    def get_project(project_id: UUID):
        with store.connection() as db:
            row = db.execute(
                "SELECT * FROM game_projects WHERE id=?", (str(project_id),)
            ).fetchone()
            if not row:
                raise HTTPException(404, "项目不存在")
            return {
                **dict(row),
                "characters": [
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM game_characters WHERE project_id=? ORDER BY rowid",
                        (str(project_id),),
                    )
                ],
            }

    @api.put(
        "/projects/{project_id}",
        response_model=ObjectID,
        dependencies=[auth("library")],
    )
    def rename_project(project_id: UUID, data: Project):
        with store.connection(True) as db:
            if not db.execute(
                "UPDATE game_projects SET name=? WHERE id=?",
                (data.name, str(project_id)),
            ).rowcount:
                raise HTTPException(404, "项目不存在")
        return {"id": project_id}

    @api.get("/characters/{char_id}", dependencies=[auth("read")])
    def get_character(char_id: UUID):
        from backend.game.library import read_character

        with store.connection() as db:
            row = read_character(db, char_id)
            return {
                **dict(row),
                "profile": json.loads(row["profile"]),
                "references": [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,label,purpose,position,mime,size,digest FROM game_refs WHERE character_id=? ORDER BY position,rowid",
                        (str(char_id),),
                    )
                ],
            }

    for route in app.routes:
        path = getattr(route, "path", "")
        if path in (
            "/api/models",
            "/api/loras",
            "/api/capabilities",
            "/api/system",
            "/api/gpu",
        ):
            alias(route, path.removeprefix("/api"), "read")
        if (
            path
            in (
                "/api/jobs/{job_id}",
                "/api/jobs/{job_id}/result",
                "/api/jobs/{job_id}/cancel",
            )
            and "DELETE" not in route.methods
        ):
            alias(
                route,
                path.replace("/api/jobs", "/tasks"),
                "generate" if path.endswith("/cancel") else "read",
                Depends(guard),
            )
    for route in production_routes(store).routes:
        if "GET" in route.methods:
            alias(route, "/costs", "read")
    for route in export_routes(store).routes:
        if "GET" in route.methods:
            alias(route, route.path, "read")

    @api.get("/queue", dependencies=[auth("read")])
    def queue():
        with store.connection() as db:
            return {
                "jobs": dict(
                    db.execute(
                        "SELECT status,count(*) FROM jobs WHERE privacy_mode=0 GROUP BY status"
                    )
                ),
                "paused": bool(
                    db.execute("SELECT paused FROM game_policy").fetchone()[0]
                ),
                "worker": store.worker(),
            }

    @api.post(
        "/batches",
        status_code=202,
        response_model=Receipt,
        dependencies=[auth("generate")],
    )
    async def batch(data: Batch, key_header: Key):
        return await submit(cfg, store, engine, data, key_header)

    @api.post(
        "/animations",
        status_code=202,
        response_model=Receipt,
        dependencies=[auth("generate")],
    )
    async def single(data: Batch, key_header: Key):
        if len(data.tasks) != 1:
            raise HTTPException(422, "单任务入口需要一个动作")
        return await submit(cfg, store, engine, data, key_header)

    @api.get("/workflows", dependencies=[auth("read")])
    async def workflows():
        return {"modes": await engine.capabilities()}

    @api.get("/batches", response_model=list[BatchInfo], dependencies=[auth("read")])
    def listing():
        with store.connection() as db:
            return [
                dict(r)
                for r in db.execute("SELECT * FROM agent_batches ORDER BY created DESC")
            ]

    @api.get(
        "/batches/{batch_id}", response_model=BatchState, dependencies=[auth("read")]
    )
    def status(batch_id: UUID):
        with store.connection() as db:
            return batch_state(db, batch_id)

    @api.patch(
        "/batches/{batch_id}",
        response_model=BatchState,
        dependencies=[auth("generate")],
    )
    def control(batch_id: UUID, data: BatchControl):
        with store.connection(True) as db:
            db.execute(
                "UPDATE agent_batches SET paused=?,budget=coalesce(?,budget) WHERE id=?",
                (
                    data.paused,
                    None if data.gpu_hours is None else data.gpu_hours * 3600,
                    str(batch_id),
                ),
            )
            return batch_state(db, batch_id)

    @api.post("/tasks/{job_id}/retry", status_code=202, dependencies=[auth("generate")])
    async def retry(job_id: UUID, key_header: Key):
        key = str(job_id)
        existing = store.get(key)
        if (
            existing
            and existing["status"] == "interrupted"
            and existing["backend"] == "comfyui"
            and existing["comfy_prompt_id"]
        ):
            if not await engine.safe_to_clean(existing["comfy_prompt_id"]):
                raise HTTPException(409, "原推理尚未确认退出队列")
        with store.connection(True) as db:
            digest = fingerprint(key)
            seen = lookup(db, "retry", key_header, digest)
            if seen:
                return seen
            row = db.execute(
                """SELECT j.status,g.attempt,b.max_retries FROM jobs j JOIN agent_items i USING(job_id)
                JOIN game_dispatch g USING(job_id) JOIN agent_batches b ON b.id=i.batch_id WHERE j.job_id=?""",
                (key,),
            ).fetchone()
            if not row:
                raise HTTPException(404, "未找到 Agent 任务")
            if (
                row["status"] not in ("failed", "interrupted", "canceled")
                or row["attempt"] >= row["max_retries"]
            ):
                raise HTTPException(409, "状态或重试预算不允许重试")
            db.execute(
                """UPDATE jobs SET status='queued',cancel_requested=0,started_at=NULL,finished_at=NULL,
                        comfy_prompt_id=NULL,error_message=NULL,stage='等待重试' WHERE job_id=?""",
                (key,),
            )
            db.execute(
                "UPDATE game_dispatch SET attempt=attempt+1 WHERE job_id=?", (key,)
            )
            db.execute(
                "UPDATE game_assets SET status='queued',stage='等待源视频' WHERE job_id=? AND status='failed'",
                (key,),
            )
            return remember(
                db,
                "retry",
                key_header,
                digest,
                {"job_id": key, "attempt": row["attempt"] + 1},
            )

    @api.get(
        "/tasks/{job_id}/versions",
        response_model=list[Version],
        dependencies=[auth("read"), Depends(guard)],
    )
    def versions(job_id: UUID):
        with store.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT a.id,a.created,a.status,a.stage,coalesce(r.accepted,0) accepted
            FROM game_assets a LEFT JOIN game_reviews r ON r.asset_id=a.id WHERE a.job_id=? ORDER BY a.created""",
                    (str(job_id),),
                )
            ]

    def asset(db, asset_id):
        row = db.execute(
            """SELECT a.*,coalesce(r.accepted,0) accepted FROM game_assets a LEFT JOIN game_reviews r ON r.asset_id=a.id
                       WHERE a.id=?""",
            (str(asset_id),),
        ).fetchone()
        if not row:
            raise HTTPException(404, "资产版本不存在")
        return row

    @api.get(
        "/assets/{asset_id}/quality",
        response_model=Quality,
        dependencies=[auth("read")],
    )
    def quality(asset_id: UUID):
        with store.connection() as db:
            row = asset(db, asset_id)
        ctx = json.loads(row["context"])
        return {
            "asset_id": str(asset_id),
            "job_id": row["job_id"],
            "status": row["status"],
            "stage": row["stage"],
            "recipe": json.loads(row["recipe"]),
            "human_accepted": bool(row["accepted"]),
            "references": [r["id"] for r in ctx.get("references", [])],
            "summary": json.loads(row["summary"]),
        }

    @api.get(
        "/assets/{asset_id}/contact.jpg",
        response_class=Response,
        responses=media_response("image/jpeg"),
        dependencies=[auth("read")],
    )
    def contact(asset_id: UUID):
        with store.connection() as db:
            row = asset(db, asset_id)
        if row["status"] != "completed":
            raise HTTPException(409, "后处理尚未完成")
        canvas = Image.new("RGB", (4 * 144, 3 * 160), "#414651")
        draw = ImageDraw.Draw(canvas)
        with ZipFile(output(store, str(asset_id))) as z:
            names = sorted(
                n
                for n in z.namelist()
                if n.startswith("frames/") and n.endswith(".png")
            )
            count = min(12, len(names))
            for i in range(count):
                idx = round(i * (len(names) - 1) / max(1, count - 1))
                im = Image.open(io.BytesIO(z.read(names[idx]))).convert("RGBA")
                im.thumbnail((142, 140))
                x, y = (i % 4) * 144, (i // 4) * 160
                canvas.paste(im, (x + (144 - im.width) // 2, y + 140 - im.height), im)
                draw.text((x + 4, y + 141), str(idx), fill="white")
        data = io.BytesIO()
        canvas.save(data, format="JPEG", quality=85)
        return Response(data.getvalue(), media_type="image/jpeg")

    @api.post(
        "/assets/{asset_id}/feedback", status_code=201, dependencies=[auth("feedback")]
    )
    def feedback(asset_id: UUID, data: Feedback, key_header: Key) -> ObjectID:
        with store.connection(True) as db:
            digest = fingerprint([str(asset_id), data.model_dump()])
            seen = lookup(db, "feedback", key_header, digest)
            if seen:
                return seen
            row = asset(db, asset_id)
            if row["status"] != "completed":
                raise HTTPException(409, "需等待版本完成")
            n = json.loads(row["summary"])["frame_count"]
            if any(i >= n for f in data.findings for i in f.frames):
                raise HTTPException(422, "帧号超出版本范围")
            key = str(uuid4())
            db.execute(
                "INSERT INTO agent_feedback VALUES(?,?,?,?)",
                (key, str(asset_id), now(), data.model_dump_json()),
            )
            return remember(db, "feedback", key_header, digest, {"id": key})

    @api.get("/assets/{asset_id}/feedback", dependencies=[auth("read")])
    def findings(asset_id: UUID):
        with store.connection() as db:
            asset(db, asset_id)
            return [
                {**dict(r), "payload": json.loads(r["payload"])}
                for r in db.execute(
                    "SELECT * FROM agent_feedback WHERE asset_id=? ORDER BY created",
                    (str(asset_id),),
                )
            ]

    @api.get(
        "/batches/{batch_id}/export",
        response_class=Response,
        responses=media_response("application/zip"),
        dependencies=[auth("read")],
    )
    def export(batch_id: UUID):
        with store.connection() as db:
            state = batch_state(db, batch_id)
            rows = db.execute(
                """SELECT i.job_id,a.id,a.recipe,json_extract(a.context,'$.character_id') character_id
             FROM agent_items i JOIN game_assets a ON a.id=(SELECT id FROM game_assets
             WHERE job_id=i.job_id AND status='completed' ORDER BY created DESC LIMIT 1)
             WHERE i.batch_id=? ORDER BY i.position""",
                (str(batch_id),),
            ).fetchall()
        if len(rows) != len(state["tasks"]):
            raise HTTPException(409, "每项任务至少需要一个完成的版本")
        with tempfile.NamedTemporaryFile(
            dir=store.root / "temp", suffix=".zip", delete=False
        ) as handle:
            path = Path(handle.name)
        try:
            with ZipFile(path, "w") as target:
                manifest = []
                for r in rows:
                    name = json.loads(r["recipe"])["animation_name"]
                    prefix = f"{r['character_id']}/{name}/{r['id']}/"
                    manifest.append(
                        {
                            "job_id": r["job_id"],
                            "asset_id": r["id"],
                            "directory": prefix,
                        }
                    )
                    with ZipFile(output(store, r["id"])) as src:
                        for f in src.namelist():
                            if (
                                f == "preview.webp"
                                or f.startswith("references/")
                                or f.startswith("original.")
                            ):
                                continue
                            with (
                                src.open(f) as inp,
                                target.open(prefix + f, "w", force_zip64=True) as out,
                            ):
                                shutil.copyfileobj(inp, out)
                first_scene = manifest[0]["directory"] + "animation.tscn"
                target.writestr(
                    ZipInfo("project.godot"),
                    'config_version=5\n[application]\nconfig/name="FoxMotion Candidates"\n'
                    + "run/main_scene="
                    + json.dumps("res://" + first_scene, ensure_ascii=False)
                    + "\n"
                    + '[rendering]\nrenderer/rendering_method="gl_compatibility"\n',
                )
                target.writestr(
                    ZipInfo("batch.json"),
                    json.dumps(
                        {
                            "batch_id": str(batch_id),
                            "classification": "candidate",
                            "versions": manifest,
                        }
                    ),
                )
            return FileResponse(
                path,
                filename=f"godot-{batch_id}.zip",
                background=BackgroundTask(path.unlink, missing_ok=True),
            )
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    for route in game.router(cfg, store, engine).routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path.removeprefix("/api/game")
        if path.startswith("/jobs/"):
            alias(
                route,
                path.replace("/jobs/", "/tasks/"),
                "process",
                Depends(guard),
                Depends(required),
            )
        elif path.startswith("/assets"):
            alias(route, path, "read")
    for operation in api.routes:
        rights = [
            d.dependency.foxmotion_scope
            for d in operation.dependencies
            if hasattr(d.dependency, "foxmotion_scope")
        ]
        operation.openapi_extra = {
            **(operation.openapi_extra or {}),
            "x-foxmotion-scope": rights[0],
        }
    app.include_router(api)
