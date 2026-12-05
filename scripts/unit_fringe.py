"""Remove remaining chroma spill on a reviewed sprite boundary without changing its pivot or clock."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from backend.game.matting import save_gif
from scripts.unit_edition import location
from scripts.unit_production import digest, inside, read, write
from scripts.unit_review import make_sheet
from scripts.unit_video import source_identity


def remove_spill(image):
    pixels = np.array(image.convert("RGBA"))
    rgb = pixels[:, :, :3].astype(float)
    alpha = pixels[:, :, 3].astype(float)
    # Restrict cleanup to three pixels from transparent space, including internal cutouts.
    inner = np.asarray(image.getchannel("A").filter(ImageFilter.MinFilter(7))) / 255
    tint = np.minimum(rgb[:, :, 0], rgb[:, :, 2]) - rgb[:, :, 1]
    strength = np.clip((tint - 8) / 60, 0, 1) * (1 - inner)
    pixels[:, :, 3] = np.rint(alpha * (1 - strength))
    # Neutralize mixed coverage at the boundary. Warm gold and cyan are outside the hue mask.
    for k in (0, 2):
        pixels[:, :, k] = np.rint(
            rgb[:, :, k] - np.maximum(tint, 0) * (strength > 0) * (1 - inner)
        )
    return Image.fromarray(pixels)


def fringe(root, unit, clip):
    if clip.operation == "reuse":
        raise ValueError("请在独立版本上修边")
    parent = root / unit.name / "V2" / clip.title
    source = location(root, unit, clip)
    if (source / "轮廓修订.json").is_file():
        return source
    record = read(source / "生成记录.json")
    identity = source_identity(source)
    info = read(source / f"{clip.kind}-right/animation.json")
    key = info["key"].lstrip("#")
    r, g, b = (int(key[i : i + 2], 16) for i in (0, 2, 4))
    if min(r, b) - g < 48:
        raise ValueError("原片背景不是洋红色")
    spec = {
        "source_sha256": identity,
        "package": source.relative_to(parent).as_posix(),
        "method": "edge-magenta-v1",
    }
    target = parent / "轮廓" / digest(spec)[:12]
    if not target.exists():
        target.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as scratch:
            dest = Path(scratch) / "package"
            dest.mkdir()
            for file in source.iterdir():
                if file.is_file() and file.name not in {
                    "审片联系图.jpg",
                    "当前导出.json",
                    "V2复核.json",
                }:
                    shutil.copy2(file, dest / file.name)
            for direction in ("right", "left"):
                ref = source / f"{clip.kind}-{direction}"
                folder = dest / ref.name
                frames_dir = folder / "frames"
                frames_dir.mkdir(parents=True)
                meta = read(ref / "animation.json")
                frames = []
                for i in range(meta["frame_count"]):
                    filename = f"frame_{i:03}.png"
                    with Image.open(
                        source / f"{clip.kind}-right/frames" / filename
                    ) as im:
                        frame = remove_spill(im)
                    if direction == "left":
                        frame = ImageOps.mirror(frame)
                    frame.save(frames_dir / filename)
                    frames.append(frame)
                save_gif(
                    folder / "preview.gif", frames, meta["frame_durations_ms"], True
                )
                write(folder / "animation.json", {**meta, "fringe": spec["method"]})
            write(dest / "生成记录.json", {**record, "fringe": spec})
            write(dest / "轮廓修订.json", spec)
            make_sheet(dest, clip.kind, inside(root / unit.name, unit.original))
            dest.rename(target)
    write(
        parent / "当前导出.json",
        {
            "directory": target.relative_to(parent).as_posix(),
            "source_sha256": identity,
            "reason": "清理透明边缘的洋红色渗色，保留原片、裁框、锚点与时序。",
        },
    )
    return target
