"""Export a visually reviewed, contiguous section of a right-facing sprite video."""

import argparse
import hashlib
import itertools
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.game.assets import align, command, decode, matte
from backend.game.matting import exterior_mask, save_gif
from foxmotion_sdk.models import Recipe


def source_interval(video, first, last):
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "frame=best_effort_timestamp_time:stream=duration:format=duration",
                "-of",
                "json",
                str(video),
            ]
        )
    )
    pts = [float(f["best_effort_timestamp_time"]) for f in info["frames"]]
    if not 0 <= first <= last < len(pts):
        raise ValueError("所选区间超出原片，帧号从零开始")
    end = float(info["streams"][0].get("duration") or info["format"]["duration"])
    edges = [t - pts[0] for t in pts] + [end]
    edges = edges[first : last + 2]
    durations = [
        round(b * 1000) - round(a * 1000) for a, b in itertools.pairwise(edges)
    ]
    if min(durations) < 10:
        raise ValueError("源视频显示时间戳不支持逐帧 GIF 播放")
    # Sampling at the centre of each presentation interval avoids rounding at a boundary.
    return [(a + b) / 2 for a, b in itertools.pairwise(edges)], durations


def keyed_frame(
    image, recipe, clean_magenta_glow, white_patches=(), subject_only=False
):
    frame = matte(image, recipe)
    if white_patches:
        rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
        alpha = np.asarray(frame.getchannel("A")).copy()
        h, w = alpha.shape
        mask = np.zeros((h, w), dtype=bool)
        for x1, y1, x2, y2 in white_patches:
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError("白底修补范围须为归一化矩形")
            mask[round(y1 * h) : round(y2 * h), round(x1 * w) : round(x2 * w)] = True
        # Remove bright neutral backing adjoining the plate only inside the art-directed region.
        white = mask & (rgb.min(axis=2) > 218) & (np.ptp(rgb, axis=2) < 24)
        connected = exterior_mask((alpha < 24) | white)
        amount = np.minimum(
            np.clip((rgb.min(axis=2) - 218) / 20, 0, 1),
            np.clip((24 - np.ptp(rgb, axis=2)) / 11, 0, 1),
        )
        frame.putalpha(
            Image.fromarray(
                np.rint(alpha * (1 - amount * white * connected)).astype("uint8")
            )
        )
    if subject_only:
        alpha = frame.getchannel("A")
        w, h = alpha.size
        coarse = alpha.resize(
            (max(1, w // 4), max(1, h // 4)), Image.Resampling.BOX
        ).point(lambda a: 255 if a > 45 else 0)
        density = np.asarray(coarse.filter(ImageFilter.BoxBlur(7)))
        y, x = np.unravel_index(density.argmax(), density.shape)
        island = coarse.filter(ImageFilter.MaxFilter(3))
        ImageDraw.floodfill(island, (int(x), int(y)), 128)
        keep = (
            island.point(lambda a: 255 if a == 128 else 0)
            .filter(ImageFilter.MaxFilter(3))
            .resize((w, h), Image.Resampling.NEAREST)
        )
        frame.putalpha(
            Image.fromarray(
                np.where(np.asarray(keep) > 0, np.asarray(alpha), 0).astype("uint8")
            )
        )
    if not clean_magenta_glow:
        return frame
    # A light bloom over a magenta plate can be almost white, well outside
    # the RGB-key radius. Follow the remaining magenta tint in from the plate.
    rgb = np.asarray(image, dtype=np.int16)
    tint = np.minimum(rgb[:, :, 0], rgb[:, :, 2]) - rgb[:, :, 1]
    alpha = np.asarray(frame.getchannel("A"))
    connected = exterior_mask((alpha < 8) | (tint > 2))
    keep = 1 - connected * np.clip((tint - 2) / 10, 0, 1)
    frame.putalpha(Image.fromarray(np.rint(alpha * keep).astype("uint8")))
    return frame


def export(
    video,
    output,
    action,
    first,
    last,
    key=None,
    size=256,
    job_id=None,
    clean_magenta_glow=False,
    keyframes=None,
    loop=None,
    tolerance=70,
    softness=45,
    border_only=False,
    white_patches=(),
    subject_only=False,
):
    if (
        action not in ("walk", "attack", "idle", "skill", "death")
        or not 8 <= size <= 2048
    ):
        raise ValueError("动作或画布大小无效")
    if output.exists():
        raise FileExistsError(f"输出目录已存在，请为新版本选择新目录：{output}")
    times, durations = source_interval(video, first, last)
    numbers = list(range(first, last + 1))
    if keyframes is not None:
        numbers = list(keyframes)
        if (
            not numbers
            or numbers != sorted(set(numbers))
            or numbers[0] != first
            or numbers[-1] != last
        ):
            raise ValueError("关键帧须递增且包含所选区间的首尾帧")
        indices = [n - first for n in numbers]
        times = [times[i] for i in indices]
        # Hold each selected pose until the following source timestamp.
        durations = [
            sum(durations[a:b])
            for a, b in itertools.pairwise([*indices, len(durations)])
        ]
    if len(numbers) > 128:
        raise ValueError("单次最多导出 128 个姿势；长片请显式选取关键帧")
    if loop is None:
        loop = action in ("walk", "idle")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)
        originals, pts, _ = decode(video, Recipe(times=times, square_size=size), stage)
        if key is None:
            pixels = np.asarray(originals[0])[:, :, :3]
            border = np.concatenate(
                [pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]]
            )
            red, green, blue = np.median(border, axis=0).astype(int)
            key = f"#{red:02x}{green:02x}{blue:02x}"
        recipe = Recipe(
            key=key,
            tolerance=tolerance,
            softness=softness,
            border_only=border_only,
            despill=1,
        )
        if clean_magenta_glow:
            red, green, blue = ImageColor.getrgb(key)
            if min(red, blue) - green < 50:
                raise ValueError("洋红辉光清理需要洋红色背景")
        frames = align(
            [
                keyed_frame(f, recipe, clean_magenta_glow, white_patches, subject_only)
                for f in originals
            ],
            "root_x" if action == "walk" else "none",
        )
        boxes = [f.getbbox() for f in frames]
        if not all(boxes):
            raise ValueError("有帧抠图后为空，请检查底色和原片")
        l, t = min(b[0] for b in boxes), min(b[1] for b in boxes)
        r, b = max(b[2] for b in boxes), max(b[3] for b in boxes)
        span = max(r - l, b - t)
        side = span + 2 * max(2, round(span * 0.02))
        x = (l + r - side) // 2
        y = (t + b - side) // 2
        box = (x, y, x + side, y + side)
        # The first reviewed guard/contact frame supplies the root. Every frame uses
        # the same crop and scale; rotated or extended props keep their true reach.
        _, top, _, sole = boxes[0]
        ankle_band = np.asarray(frames[0].getchannel("A"))[
            max(top, sole - round((sole - top) * 0.06)) : sole
        ]
        _, feet_x = np.where(ankle_band >= 128)
        root_x = (
            float(np.median(feet_x)) if feet_x.size else (boxes[0][0] + boxes[0][2]) / 2
        )
        pivot = [(root_x - x) / side, (sole - y) / side]
        right = [
            f.crop(box).resize((size, size), Image.Resampling.LANCZOS) for f in frames
        ]
        dst = stage / "export"
        for name, mirror in (("right", False), ("left", True)):
            folder = dst / f"{action}-{name}"
            images = [ImageOps.mirror(f) for f in right] if mirror else right
            target = folder / "frames"
            target.mkdir(parents=True)
            for i, f in enumerate(images):
                f.save(target / f"frame_{i:03d}.png")
            save_gif(folder / "preview.gif", images, durations, True)
            metadata = {
                "action": action,
                "direction": name,
                "mirror": mirror,
                "loop": loop,
                "frame_count": len(images),
                "frame_size": [size, size],
                "frame_durations_ms": durations,
                "source_frames": numbers,
                "source_times": pts,
                "key": key,
                "tolerance": tolerance,
                "softness": softness,
                "border_only": border_only,
                "white_patches": list(white_patches),
                "subject_only": subject_only,
                "pivot": [1 - pivot[0] if mirror else pivot[0], pivot[1]],
                "crop": box,
                "job_id": job_id,
                "clean_magenta_glow": clean_magenta_glow,
                "preview_repeats": True,
            }
            (folder / "animation.json").write_text(
                json.dumps(metadata, indent=2), "utf8"
            )
        shutil.copyfile(video, dst / ("model-original-right" + video.suffix.lower()))
        with video.open("rb") as stream:
            (dst / "source.sha256").write_text(
                hashlib.file_digest(stream, "sha256").hexdigest() + "\n"
            )
        dst.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--action", choices=("walk", "attack", "idle", "skill", "death"), required=True
    )
    parser.add_argument("--loop", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--last", type=int, required=True)
    parser.add_argument("--key", help="色键，例如 #d0048e，默认从首帧边缘估计")
    parser.add_argument("--size", type=int, default=256)
    parser.add_argument("--job-id")
    parser.add_argument("--tolerance", type=int, default=70)
    parser.add_argument("--softness", type=int, default=45)
    parser.add_argument("--border-only", action="store_true")
    parser.add_argument(
        "--keyframes", nargs="+", type=int, help="按源帧号选姿势，间隙沿用上一姿势"
    )
    parser.add_argument(
        "--clean-magenta-glow",
        action="store_true",
        help="去掉与洋红底连通的粉色辉光，仅用于无粉色轮廓的角色",
    )
    a = parser.parse_args()
    export(
        a.video,
        a.output,
        a.action,
        a.first,
        a.last,
        a.key,
        a.size,
        a.job_id,
        a.clean_magenta_glow,
        a.keyframes,
        a.loop,
        a.tolerance,
        a.softness,
        a.border_only,
    )


if __name__ == "__main__":
    main()
