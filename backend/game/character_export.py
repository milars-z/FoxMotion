import json
import tempfile
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend.models.jobs import Strict

from .queue import output


class Review(Strict):
    accepted: bool


def routes(store):
    api = APIRouter()

    @api.put("/assets/{asset_id}/review")
    def review(asset_id: UUID, data: Review):
        with store.connection(True) as db:
            if not db.execute(
                "SELECT 1 FROM game_assets WHERE id=? AND status='completed'",
                (str(asset_id),),
            ).fetchone():
                raise HTTPException(409, "只有完成的资产可审核")
            db.execute(
                "INSERT OR REPLACE INTO game_reviews VALUES(?,?)",
                (str(asset_id), int(data.accepted)),
            )
        return data

    @api.get("/characters/{char_id}/export")
    def export(char_id: UUID):
        import shutil

        with store.connection() as db:
            char = db.execute(
                "SELECT * FROM game_characters WHERE id=?", (str(char_id),)
            ).fetchone()
            if not char:
                raise HTTPException(404, "角色不存在")
            assets = db.execute(
                """SELECT a.id,a.recipe FROM game_assets a JOIN game_reviews r ON r.asset_id=a.id
                WHERE json_extract(a.context,'$.character_id')=? AND a.status='completed' AND r.accepted=1
                ORDER BY a.created""",
                (str(char_id),),
            ).fetchall()
            if not assets:
                raise HTTPException(409, "请先在时间轴审核并接受至少一个版本")
            with tempfile.NamedTemporaryFile(
                dir=store.root / "temp", suffix=".zip", delete=False
            ) as handle:
                file = Path(handle.name)
            try:
                with ZipFile(file, "w") as archive:
                    refs = []
                    for row in db.execute(
                        "SELECT id,name,purpose,label,content FROM game_refs WHERE character_id=? ORDER BY position,rowid",
                        (str(char_id),),
                    ):
                        archive.writestr("references/" + row["name"], row["content"])
                        refs.append(
                            {k: row[k] for k in ("id", "name", "purpose", "label")}
                        )
                    archive.writestr(
                        "character.json",
                        json.dumps(
                            {
                                **json.loads(char["profile"]),
                                "id": str(char_id),
                                "references": refs,
                            },
                            ensure_ascii=False,
                            indent=2,
                        ),
                    )
                    for asset in assets:
                        name = json.loads(asset["recipe"])["animation_name"]
                        prefix = f"animations/{name}/{asset['id']}/"
                        with ZipFile(output(store, asset["id"])) as source:
                            for item in source.infolist():
                                with (
                                    source.open(item) as src,
                                    archive.open(
                                        prefix + item.filename, "w", force_zip64=True
                                    ) as dest,
                                ):
                                    shutil.copyfileobj(src, dest)
            except BaseException:
                file.unlink(missing_ok=True)
                raise
        return FileResponse(
            file,
            media_type="application/zip",
            filename=f"character-{char_id}.zip",
            background=BackgroundTask(file.unlink, missing_ok=True),
        )

    return api
