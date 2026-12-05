"""Source-based sprite edits used when independent body parts or timed branches are required."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.game.assets import command
from backend.game.matting import save_gif
from scripts.sideview_export import export
from scripts.unit_production import digest, inside, read, write
from scripts.unit_review import make_sheet
from scripts.unit_video import source_identity


def one_region(root, u, c, spec):
    base = root / u.name / "V2" / c.title
    source = inside(root / u.name, spec["source"]) if "source" in spec else base
    if source_identity(source) != spec["source_sha256"]:
        raise ValueError("剪辑单对应不同原片")
    target = base / "剪辑" / digest(spec)[:12]
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        video = source / "model-original-right.mp4"
        probe = json.loads(
            command(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height,avg_frame_rate",
                    "-of",
                    "json",
                    str(video),
                ]
            )
        )["streams"][0]
        w, h = probe["width"], probe["height"]
        count = spec["frames"]
        if not 2 <= count <= 128:
            raise ValueError("剪辑段超出范围")
        raw = command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(video),
                "-map",
                "0:v:0",
                "-frames:v",
                str(count),
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
        )
        seq = np.frombuffer(raw, dtype=np.uint8).reshape(-1, h, w, 3)
        if len(seq) != count:
            raise ValueError("原片过短")
        x0, y0, x1, y1 = spec["box"]
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError("取景区越界")
        area = Image.new("L", (w, h))
        ImageDraw.Draw(area).rectangle(
            (round(w * x0), round(h * y0), round(w * x1), round(h * y1)), fill=255
        )
        area = area.filter(ImageFilter.GaussianBlur(2))
        order = spec.get("sequence", list(range(count)))
        if not 2 <= len(order) <= 128 or any(not 0 <= i < count for i in order):
            raise ValueError("剪辑顺序超出原片")
        masks = [area] * len(order)
        for phase in spec.get("phases", []):
            a, b = phase["interval"]
            points = phase["polygon"]
            if (
                not 0 <= a < b <= len(order)
                or len(points) < 3
                or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in points)
            ):
                raise ValueError("局部图层时段或遮罩超出范围")
            mask = Image.new("L", (w, h))
            ImageDraw.Draw(mask).polygon(
                [(round(x * w), round(y * h)) for x, y in points], fill=255
            )
            masks[a:b] = [mask.filter(ImageFilter.GaussianBlur(2))] * (b - a)
        rest = Image.fromarray(seq[0])
        frames = [
            Image.composite(Image.fromarray(seq[i]), rest, mask)
            for i, mask in zip(order, masks, strict=True)
        ]
        with TemporaryDirectory(dir=target.parent) as temp:
            tmp = Path(temp)
            master = tmp / "master.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "rawvideo",
                    "-pixel_format",
                    "rgb24",
                    "-video_size",
                    f"{w}x{h}",
                    "-framerate",
                    probe["avg_frame_rate"],
                    "-i",
                    "pipe:0",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-crf",
                    "15",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(master),
                ],
                input=b"".join(f.tobytes() for f in frames),
                check=True,
                timeout=120,
            )
            stage = tmp / "package"
            rec = next(
                read(source / n)
                for n in ("生成记录.json", "复用核对.json")
                if (source / n).exists()
            )
            export(
                master,
                stage,
                c.kind,
                0,
                len(order) - 1,
                keyframes=list(range(len(order))),
                job_id=rec.get("job_id"),
                loop=False,
                tolerance=24,
                softness=23,
            )
            (stage / "model-original-right.mp4").replace(stage / "动作母片.mp4")
            for n in ("model-original-right.mp4", "音轨记录.json", "source.sha256"):
                if (source / n).exists():
                    shutil.copy2(source / n, stage / n)
            write(
                stage / "生成记录.json",
                {**rec, "composite": spec, "master": "动作母片.mp4"},
            )
            make_sheet(stage, c.kind, inside(root / u.name, u.original))
            stage.rename(target)
    write(
        base / "当前导出.json",
        {
            "directory": target.relative_to(base).as_posix(),
            "source_sha256": source_identity(source),
        },
    )
    return target


def save_layer(out, name, frames, durations, loop):
    if len(frames) != len(durations) or not frames:
        raise ValueError("图层帧数与时间不匹配")
    for side in ("right", "left"):
        d = out / name / side
        ff = d / "frames"
        ff.mkdir(parents=True, exist_ok=True)
        seq = frames if side == "right" else [ImageOps.mirror(i) for i in frames]
        for i, img in enumerate(seq):
            img.save(ff / f"frame_{i:03}.png")
        save_gif(d / "preview.gif", seq, durations, True)
        write(
            d / "animation.json",
            {
                "direction": side,
                "frame_count": len(seq),
                "frame_size": list(seq[0].size),
                "frame_durations_ms": durations,
                "loop": loop,
                "mirror": side == "left",
            },
        )
    return {
        "name": name,
        "path": f"{name}/right/preview.gif",
        "left": f"{name}/left/preview.gif",
    }


def rgba_frames(folder, k):
    d = folder / f"{k}-right"
    meta = read(d / "animation.json")
    frames = []
    for i in range(meta["frame_count"]):
        with Image.open(d / f"frames/frame_{i:03}.png") as im:
            frames.append(im.convert("RGBA"))
    return frames, meta


def spectral(img):
    arr = np.asarray(img, dtype=np.float32)
    lum = arr[:, :, :3] @ np.array([0.2126, 0.7152, 0.0722])
    out = arr.copy()
    for i, (lo, hi) in enumerate(((28, 165), (124, 255), (148, 248))):
        out[:, :, i] = lo + (hi - lo) * lum / 255
    out[:, :, 3] *= 0.87
    return Image.fromarray(out.astype("uint8"))


def emergence(out, body, kind, walker, attack, spec):
    seq, meta = rgba_frames(body, kind)
    moving, wm = rgba_frames(walker, "walk")
    swing, am = rgba_frames(attack, "attack")
    moving = [spectral(im) for im in moving]
    swing = [spectral(im) for im in swing]
    previews = [
        save_layer(out, "幻象行走", moving, wm["frame_durations_ms"], True),
        save_layer(out, "幻象普攻", swing, am["frame_durations_ms"], False),
    ]
    fades = []
    for i in range(9):
        im = moving[-1].copy()
        im.putalpha(im.getchannel("A").point(lambda a, scale=(8 - i) / 8: a * scale))
        fades.append(im)
    previews.append(save_layer(out, "幻象淡出", fades, [60] * 9, False))
    start = meta["source_frames"].index(spec["event_frame"])
    door = np.array(spec["opening_xy"])
    tray = np.array(spec["tray_xy"])
    base = int(spec.get("body_x", 12))
    durs = meta["frame_durations_ms"]
    clock = np.cumsum([0, *durs])
    composite = []
    for i, frame in enumerate(seq):
        scene = Image.new("RGBA", (352, 272))
        scene.alpha_composite(frame, (base, 8))
        if i >= start:
            t = (clock[i] - clock[start]) / 1000
            phase = min(1, t / 0.48)
            xy = (
                (1 - phase) * door + phase * tray + np.array([max(0, t - 0.48) * 62, 0])
            )
            j = int(
                np.searchsorted(
                    np.cumsum(wm["frame_durations_ms"]),
                    int(t * 1000) % sum(wm["frame_durations_ms"]),
                )
            ) % len(moving)
            miniature = moving[j].copy()
            size = round(27 + phase * 43)
            miniature.thumbnail((size, size), Image.Resampling.LANCZOS)
            if phase < 1:
                miniature.putalpha(
                    miniature.getchannel("A").point(
                        lambda a, scale=0.2 + 0.8 * phase: a * scale
                    )
                )
            scene.alpha_composite(
                miniature,
                (
                    round(xy[0] + base - miniature.width / 2),
                    round(xy[1] + 8 - miniature.height),
                ),
            )
        composite.append(scene)
    previews.insert(0, save_layer(out, "一次成功出画", composite, durs, False))
    write(
        out / "索引.json",
        {
            **spec,
            "body": str(body.name),
            "previews": previews,
            "independent": True,
            "directions": "左向整帧镜像",
            "clock_ms": int(clock[start]),
        },
    )


def masked_layer(out, tag, folder, kind, polygon, registration=None):
    seq, meta = rgba_frames(folder, kind)
    mask = Image.new("L", seq[0].size)
    ImageDraw.Draw(mask).polygon([tuple(v) for v in polygon], fill=255)
    a = np.asarray(mask.filter(ImageFilter.GaussianBlur(0.65)), dtype=np.uint16)
    for im in seq:
        im.putalpha(
            Image.fromarray(
                (np.asarray(im.getchannel("A"), dtype=np.uint16) * a // 255).astype(
                    "uint8"
                )
            )
        )
    if registration:
        scale, dx, dy = registration["scale_offset"]
        seq = [
            im.transform(
                im.size,
                Image.Transform.AFFINE,
                (1 / scale, 0, -dx / scale, 0, 1 / scale, -dy / scale),
                Image.Resampling.BICUBIC,
            )
            for im in seq
        ]
    result = save_layer(out, tag, seq, meta["frame_durations_ms"], meta["loop"])
    pivot = registration["pivot"] if registration else meta["pivot"]
    for side in ("right", "left"):
        cfg = out / tag / side / "animation.json"
        write(
            cfg,
            {
                **read(cfg),
                "registration": registration,
                "pivot": pivot if side == "right" else [1 - pivot[0], pivot[1]],
            },
        )
    return result
