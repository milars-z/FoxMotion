"""Repair enclosed white backing in the native video and its existing sprite timeline."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.game.assets import command
from backend.game.matting import save_gif
from scripts.unit_production import digest, inside, read, write
from scripts.unit_results import verify_export
from scripts.unit_review import make_sheet
from scripts.unit_video import source_identity


def tracked_window(size, track, frame, crop, sprite_size):
    keys = sorted(
        (int(k), np.asarray(v, dtype=float)) for k, v in track["keys"].items()
    )
    if not keys[0][0] <= frame <= keys[-1][0]:
        return None
    lo = max(k for k, _ in keys if k <= frame)
    hi = min(k for k, _ in keys if k >= frame)
    coords = dict(keys)
    points = coords[lo] + (coords[hi] - coords[lo]) * (frame - lo) / max(1, hi - lo)
    points *= np.array([crop[2] - crop[0], crop[3] - crop[1]]) / sprite_size
    points += crop[:2]
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).polygon([tuple(p) for p in points], fill=255)
    return mask


def hole_coverage(rgb, window, plate, open_on_key=False):
    """Estimate white backing and mixed edge coverage only inside a tracked negative space."""
    box = window.getbbox()
    if box is None:
        return None
    # The foreground estimate needs a few untouched pixels on all sides.
    h, w = rgb.shape[:2]
    x, y, r, b = box
    box = (max(0, x - 6), max(0, y - 6), min(w, r + 6), min(h, b + 6))
    x, y, r, b = box
    roi = rgb[y:b, x:r].astype(float)
    allowed = np.asarray(window.crop(box)) > 0
    white = np.array([250.0, 250.0, 250.0])
    low = roi.min(axis=2)
    core = allowed & (low >= 223) & (np.ptp(roi, axis=2) < 38)
    # The lower, open gaps also contain a gradient between white and the original key.
    axis = white - plate
    mix = np.clip(
        np.sum((roi - plate) * axis, axis=2) / max(1, np.dot(axis, axis)), 0, 1
    )
    plate_error = np.max(np.abs(roi - (plate + mix[:, :, None] * axis)), axis=2)
    key_ramp = allowed & (plate_error < 25) & (roi[:, :, 0] > 185)
    core |= key_ramp
    if open_on_key:
        tint = np.minimum(roi[:, :, 0], roi[:, :, 2]) - roi[:, :, 1]
        core |= allowed & (
            ((tint > 13) & (np.minimum(roi[:, :, 0], roi[:, :, 2]) > 115))
            | ((low > 203) & (np.ptp(roi, axis=2) < 35))
        )
    if not core.any():
        return None
    # A white glint on a cuff can lie inside the tracking window but be disconnected
    # from the backing. Follow the largest connected background patch in this window.
    if not open_on_key:
        labels = Image.fromarray(core.astype("uint8") * 255).copy()
        largest = None
        area = 0
        while True:
            ys, xs = np.where(np.asarray(labels) == 255)
            if not len(xs):
                break
            ImageDraw.floodfill(labels, (int(xs[0]), int(ys[0])), 128)
            component = np.asarray(labels) == 128
            total = int(component.sum())
            if total > area:
                largest = component
                area = total
            pixels = Image.fromarray(component.astype("uint8") * 255)
            labels.paste(0, mask=pixels)
        core = largest
    known = Image.fromarray(core.astype("uint8") * 255)
    near = np.asarray(known.filter(ImageFilter.MaxFilter(7))) > 0
    sample = (np.asarray(known.filter(ImageFilter.MaxFilter(3))) == 0).astype(float)

    def blur(a):
        return np.asarray(
            Image.fromarray(np.rint(a).astype("uint8")).filter(ImageFilter.BoxBlur(3)),
            dtype=float,
        )

    norm = blur(sample * 255) / 255
    fg = np.stack(
        [blur(sample * roi[:, :, k]) / np.maximum(norm, 0.012) for k in range(3)],
        axis=2,
    )
    fg = np.clip(fg, 0, 255)
    v = white - fg
    t = np.clip(
        np.sum((roi - fg) * v, axis=2) / np.maximum(1, np.sum(v * v, axis=2)), 0, 1
    )
    distance = np.max(np.abs(roi - (fg + t[:, :, None] * v)), axis=2)
    t *= np.clip((54 - distance) / 32, 0, 1) * np.clip((low - 68) / 85, 0, 1)
    t = np.where(core, 1, np.where(near & allowed & (norm > 0.02), t, 0))
    return box, np.clip(t, 0, 1)


def sprite_patch(im, coverage):
    pixels = np.array(im)
    t = coverage[:, :, None]
    restored = (pixels[:, :, :3].astype(float) - 250 * t) / np.maximum(0.015, 1 - t)
    painted = np.rint(np.clip(restored, 0, 255)).astype("uint8")
    pixels[:, :, :3] = np.where(t > 0, painted, pixels[:, :, :3])
    pixels[:, :, 3] = np.rint(pixels[:, :, 3] * (1 - coverage)).astype("uint8")
    return Image.fromarray(pixels)


def repair(root, unit, clip, spec):
    base = root / unit.name / "V2" / clip.title
    src = (
        base if spec["source_package"] == "." else inside(base, spec["source_package"])
    )
    if source_identity(src) != spec["source_sha256"]:
        raise ValueError("原片不匹配")
    if clip.kind == "walk" or (src / "动作母片.mp4").exists():
        raise ValueError("内孔跟踪需要固定裁框、逐帧对应原片的精灵序列")
    video = src / "model-original-right.mp4"
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,nb_frames",
                "-of",
                "json",
                str(video),
            ]
        )
    )["streams"][0]
    w, h = info["width"], info["height"]
    frames = np.frombuffer(
        command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(video),
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
        ),
        dtype=np.uint8,
    ).reshape(-1, h, w, 3)
    if len(frames) != int(info["nb_frames"]):
        raise ValueError("源视频帧数不符")
    meta = read(src / f"{clip.kind}-right/animation.json")
    size = meta["frame_size"]
    crop = meta["crop"]
    index = {n: i for i, n in enumerate(meta["source_frames"])}
    target = base / "内孔修订" / digest(spec)[:12]
    if target.exists():
        return target
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "成品"
        stage.mkdir()
        native = []
        sprites = []
        counts = []
        for n, frame in enumerate(frames):
            plate = np.median(frame[:8].reshape(-1, 3), axis=0)
            coverage = np.zeros((h, w))
            for track in spec["tracks"]:
                window = tracked_window((w, h), track, n, crop, size)
                result = (
                    hole_coverage(frame, window, plate, track.get("open_on_key", False))
                    if window
                    else None
                )
                if result:
                    (x, y, r, b), alpha = result
                    coverage[y:b, x:r] = np.maximum(coverage[y:b, x:r], alpha)
            # Replace only the contribution of the baked white with the native chroma plate.
            fixed = np.clip(
                frame.astype(float) + coverage[:, :, None] * (plate - 250), 0, 255
            )
            fixed[coverage >= 0.995] = plate
            native.append(fixed.round().astype("uint8").tobytes())
            counts.append(int((coverage > 0.5).sum()))
            if n in index:
                layer = (
                    Image.fromarray(coverage.astype("float32"))
                    .crop(tuple(crop))
                    .resize(tuple(size), Image.Resampling.LANCZOS)
                )
                with Image.open(
                    src / f"{clip.kind}-right/frames/frame_{index[n]:03}.png"
                ) as im:
                    sprites.append(sprite_patch(im, np.clip(np.asarray(layer), 0, 1)))
        master = stage / "动作母片.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{w}x{h}",
                "-framerate",
                info["avg_frame_rate"],
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264",
                "-crf",
                "10",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(master),
            ],
            input=b"".join(native),
            check=True,
        )
        for side in ("right", "left"):
            folder = stage / f"{clip.kind}-{side}"
            ff = folder / "frames"
            ff.mkdir(parents=True)
            seq = (
                sprites if side == "right" else [ImageOps.mirror(im) for im in sprites]
            )
            for i, im in enumerate(seq):
                im.save(ff / f"frame_{i:03}.png")
            save_gif(folder / "preview.gif", seq, meta["frame_durations_ms"], True)
            write(
                folder / "animation.json",
                {
                    **read(src / f"{clip.kind}-{side}/animation.json"),
                    "inner_matte": "内孔修订单.json",
                },
            )
        for f in (
            "model-original-right.mp4",
            "音轨记录.json",
            "source.sha256",
            "事件与时序.json",
        ):
            if (src / f).exists():
                shutil.copy2(src / f, stage / f)
        write(stage / "内孔修订单.json", spec)
        write(
            stage / "生成记录.json",
            {
                **read(src / "生成记录.json"),
                "master": "动作母片.mp4",
                "preferred_video": "动作母片.mp4",
                "matte_corrected_pixels": counts,
            },
        )
        if verify_export(stage, clip.kind, meta["source_frames"]):
            raise ValueError("透明帧校验失败")
        make_sheet(stage, clip.kind, inside(root / unit.name, unit.original))
        stage.rename(target)
    return target
