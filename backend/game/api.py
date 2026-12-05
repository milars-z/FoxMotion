import json
import re
from uuid import UUID
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse

from backend.agent.receipts import Key, fingerprint, lookup, remember
from .assets import Recipe
from .queue import enqueue, output


def router(cfg, store, engine):
    api = APIRouter(prefix="/api/game")
    from .library import library_routes

    api.include_router(library_routes(cfg, store, engine))
    from .production import production_routes

    api.include_router(production_routes(store))
    from .character_export import routes as export_routes

    api.include_router(export_routes(store))

    @api.get("/assets")
    def assets():
        with store.connection() as db:
            rows = db.execute("""SELECT id,job_id,recipe,status,stage,created,summary,seconds,
                coalesce((SELECT accepted FROM game_reviews WHERE asset_id=game_assets.id),0) accepted,
                json_extract(context,'$.character_id') character_id FROM game_assets ORDER BY created DESC""")
            return [
                {
                    **dict(r),
                    "recipe": json.loads(r["recipe"]),
                    "summary": json.loads(r["summary"]),
                }
                for r in rows
            ]

    @api.post("/jobs/{job_id}/process", status_code=201)
    def submit(job_id: UUID, recipe: Recipe, key_header: Key = None):
        with store.connection(True) as db:
            digest = fingerprint([str(job_id), recipe.model_dump(mode="json")])
            previous = lookup(db, "process", key_header, digest)
            if previous:
                return previous
            ctx = db.execute(
                "SELECT context FROM game_assets WHERE job_id=? ORDER BY created LIMIT 1",
                (str(job_id),),
            ).fetchone()
            try:
                return remember(
                    db,
                    "process",
                    key_header,
                    digest,
                    {
                        "id": enqueue(
                            db, str(job_id), recipe, json.loads(ctx[0]) if ctx else {}
                        )
                    },
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

    @api.get("/assets/{asset_id}/{member:path}")
    def download(asset_id: UUID, member: str):
        with store.connection() as db:
            row = db.execute(
                "SELECT status FROM game_assets WHERE id=?", (str(asset_id),)
            ).fetchone()
        if not row or row["status"] != "completed":
            raise HTTPException(404, "素材尚未完成")
        archive = output(store, str(asset_id))
        if not archive.is_file():
            raise HTTPException(410, "资产文件已丢失")
        if member == "asset.zip":
            return FileResponse(
                archive, media_type="application/zip", filename=f"{asset_id}.zip"
            )
        types = {
            "sprite_sheet.png": "image/png",
            "seam.png": "image/png",
            "preview.webp": "image/webp",
            "preview.gif": "image/gif",
            "animation.json": "application/json",
            "sprite_frames.tres": "text/plain",
            "animation.tscn": "text/plain",
            "events.gd": "text/plain",
        }
        image_ref = re.fullmatch(
            r"references/[a-zA-Z0-9_-]+\.(png|jpg|jpeg|webp)", member
        )
        if image_ref:
            types[member] = "image/" + {"jpg": "jpeg"}.get(image_ref[1], image_ref[1])
        mime = (
            "image/png"
            if re.fullmatch(r"frames/frame_\d{3}\.png", member)
            else types.get(member)
        )
        if not mime:
            raise HTTPException(404, "未知文件")
        with ZipFile(archive) as bundle:
            try:
                return Response(bundle.read(member), media_type=mime)
            except KeyError as exc:
                raise HTTPException(404, "版本中没有此文件") from exc

    return api
