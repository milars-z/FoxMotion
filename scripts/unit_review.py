"""Visual review materials and the file contract for an external reviewer."""

from typing import Literal

from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from scripts.unit_production import LABELS, active_folder, book, read, write
from scripts.unit_video import source_identity


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    source_frame: int = Field(ge=0)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    action: Literal["walk", "idle", "attack", "skill", "death"]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    version: str = Field(default="base", pattern=r"^(base|v[1-9][0-9]{0,3})$")
    reviewer: str = Field(min_length=1, max_length=80)
    verdict: Literal["可用候选", "需后处理", "需重新生成", "待人工判断"]
    observations: str = Field(min_length=1, max_length=2000)
    events: list[Event] = Field(default_factory=list, max_length=32)


def make_sheet(folder, action, art):
    sub = folder / f"{action}-right"
    meta = read(sub / "animation.json")
    files = sorted((sub / "frames").glob("frame_*.png"))
    if len(files) != meta["frame_count"]:
        raise ValueError("PNG 帧数不匹配")
    panel = Image.new("RGB", (9 * 116, 140), "#293640")
    draw = ImageDraw.Draw(panel)
    with Image.open(art) as pic:
        tile = ImageOps.contain(pic.convert("RGB"), (111, 112))
        panel.paste(tile, ((116 - tile.width) // 2, 0))
    draw.text((9, 116), "ART", fill="white")
    for j in range(8):
        i = round(j * (len(files) - 1) / 7)
        with Image.open(files[i]) as source:
            pic = source.convert("RGBA")
            pic.thumbnail((112, 112), Image.Resampling.LANCZOS)
            x = 116 * (j + 1) + (116 - pic.width) // 2
            panel.paste(pic, (x, 112 - pic.height), pic)
            draw.text(
                (116 * (j + 1) + 5, 116), str(meta["source_frames"][i]), fill="white"
            )
    panel.save(folder / "审片联系图.jpg", quality=92)


def handoff(root):
    root = root.resolve()
    cfg, units, _ = book(root)
    entries = []
    for u in units:
        sheets = []
        for k in u.actions:
            base = root / u.name / LABELS[k]
            dest = active_folder(base)
            origin = next(
                (
                    p
                    for p in (dest / "生成记录.json", dest / "复用核对.json")
                    if p.exists()
                ),
                None,
            )
            if origin is None:
                continue
            stem = dest.relative_to(root).as_posix()
            if not (dest / "审片联系图.jpg").exists():
                make_sheet(dest, k, root / u.name / "参考/原画.png")
            sheets.append((k, dest / "审片联系图.jpg"))
            entries.append(
                {
                    "unit": u.id,
                    "name": u.name,
                    "action": k,
                    "source_sha256": read(origin)["source_sha256"],
                    "version": "base" if dest == base else dest.parent.name,
                    "contract": f"{u.name}/单位清单.json",
                    "reference": f"{u.name}/{u.reference}",
                    "original_art": f"{u.name}/参考/原画.png",
                    "original": stem + "/model-original-right.mp4",
                    "contact_sheet": stem + "/审片联系图.jpg",
                    "right_gif": stem + f"/{k}-right/preview.gif",
                    "right_frames": stem + f"/{k}-right/frames/",
                    "timing": stem + f"/{k}-right/animation.json",
                    "left_derived": "mirror",
                    "decision": read(dest / "设计复核.json")
                    if (dest / "设计复核.json").exists()
                    else None,
                }
            )
        if sheets:
            panel = Image.new("RGB", (1044, len(sheets) * 160), "#18252f")
            draw = ImageDraw.Draw(panel)
            for row, (action, sheet) in enumerate(sheets):
                draw.text((6, row * 160 + 2), f"{u.id} / {action}", fill="white")
                with Image.open(sheet) as im:
                    panel.paste(im, (0, row * 160 + 20))
            panel.save(root / u.name / "动作总览.jpg", quality=92)
    write(
        root / "_生产/审片交接.json",
        {
            "design": cfg["design"],
            "review_schema": Decision.model_json_schema(),
            "entries": entries,
        },
    )
    return len(entries)


def review(root, decision):
    _, units, _ = book(root)
    u = next((u for u in units if u.id == decision.unit), None)
    if not u or decision.action not in u.actions:
        raise ValueError("不适用的单位或动作")
    k = decision.action
    base = root / u.name / LABELS[k]
    folder = active_folder(base)
    expected = "base" if folder.resolve() == base.resolve() else folder.parent.name
    if decision.version != expected:
        raise ValueError("审片结论对应不同版本的导出")
    if source_identity(folder) != decision.source_sha256:
        raise ValueError("审片结论对应不同版本的原片")
    m = read(folder / f"{k}-right/animation.json")
    source = m["source_frames"]
    times = m.get("source_times")
    markers = []
    for event in decision.events:
        if event.source_frame not in source:
            raise ValueError("事件必须对应已导出的源帧")
        i = source.index(event.source_frame)
        markers.append(
            {
                **event.model_dump(),
                "export_index": i,
                "source_time": times[i] if times else None,
                "game_time_ms": sum(
                    m.get("frame_durations_ms", m.get("durations_ms"))[:i]
                ),
            }
        )
    write(
        folder / "设计复核.json",
        {**decision.model_dump(), "events": markers, "formal_approval": False},
    )
