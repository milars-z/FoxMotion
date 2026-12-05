"""CPU-only animation processing. All times are seconds except frame_durations (ms)."""

import itertools
import json
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageColor, ImageOps

from foxmotion_sdk.models import Recipe

from .matting import exterior_mask, light_matte, save_gif


def command(args, timeout=180):
    try:
        return subprocess.run(
            args, check=True, capture_output=True, timeout=timeout
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("FFmpeg 无法读取或处理视频，请检查解码器与源视频") from exc


def decode(video, recipe, temp):
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,duration:frame=best_effort_timestamp_time:format=duration",
                "-of",
                "json",
                str(video),
            ]
        )
    )
    stream = info["streams"][0]
    pts = np.array(
        [float(frame["best_effort_timestamp_time"]) for frame in info["frames"]]
    )
    if not len(pts) or (np.diff(pts) < 0).any():
        raise ValueError("源视频没有可用的显示时间戳")
    pts -= pts[0]
    duration = float(stream.get("duration") or info["format"]["duration"])
    end = duration if recipe.end is None else recipe.end
    if end > duration + 0.0001 or recipe.start >= end:
        raise ValueError("抽帧区间超出视频时长")
    count = len(recipe.times) or (
        math.ceil((end - recipe.start) * recipe.sample_fps)
        if recipe.sample_fps
        else recipe.count
    )
    if count > 128:
        raise ValueError("单次最多处理 128 帧，请缩短区间或降低抽样 FPS")
    if recipe.times:
        times = recipe.times
    elif recipe.sample_fps:
        times = [recipe.start + i / recipe.sample_fps for i in range(count)]
    else:
        times = np.linspace(recipe.start, end, count, endpoint=False)
    if any(t < recipe.start or t >= end for t in times):
        raise ValueError("指定时间点超出所选区间")
    indices = np.maximum(0, pts.searchsorted(times, side="right") - 1).tolist()
    w = recipe.width or int(stream["width"])
    h = max(1, round(w * int(stream["height"]) / int(stream["width"])))
    if (
        max(w * h, (recipe.square_size or 0) ** 2) * max(count, len(recipe.order))
        > 32_000_000
    ):
        raise ValueError("帧像素总量过大，请减少输出宽度或帧数")
    unique = sorted(set(indices))
    select = "+".join(f"eq(n\\,{i})" for i in unique)
    command(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-noautorotate",
            "-i",
            str(video),
            "-map",
            "0:v:0",
            "-vf",
            f"select={select},scale={w}:{h}:flags=lanczos",
            "-fps_mode",
            "vfr",
            "-threads",
            "2",
            str(temp / "sample-%03d.png"),
        ]
    )
    images = {}
    for output_index, source in enumerate(unique, 1):
        with Image.open(temp / f"sample-{output_index:03d}.png") as im:
            images[source] = im.convert("RGBA")
    return [images[i] for i in indices], [float(pts[i]) for i in indices], duration


def matte(image, recipe):
    if not recipe.key:
        return image
    rgba = np.array(image)
    distance = np.max(
        np.abs(rgba[:, :, :3].astype(np.int16) - ImageColor.getrgb(recipe.key)), axis=2
    )
    alpha = np.clip((distance - recipe.tolerance) / max(recipe.softness, 1), 0, 1)
    if recipe.border_only:
        alpha = np.where(exterior_mask(alpha < 1), alpha, 1)
    if recipe.despill:
        coverage = alpha[..., None]
        rgb = rgba[:, :, :3].astype(np.float32)
        background = np.array(ImageColor.getrgb(recipe.key), dtype=np.float32)
        foreground = np.clip(
            (rgb - (1 - coverage) * background) / np.maximum(coverage, 1 / 255), 0, 255
        )
        rgba[:, :, :3] = np.rint(rgb + (foreground - rgb) * recipe.despill).astype(
            "uint8"
        )
    rgba[:, :, 3] = np.rint(rgba[:, :, 3] * alpha).astype("uint8")
    rgba[rgba[:, :, 3] == 0, :3] = 0
    return Image.fromarray(rgba)


def align(images, mode):
    boxes = [im.getbbox() for im in images]
    visible = [b for b in boxes if b]
    if not visible or mode == "none":
        return images
    baseline = max(b[3] for b in visible)
    center = int(np.median([(b[0] + b[2]) // 2 for b in visible]))
    offsets = [
        (center - (b[0] + b[2]) // 2, baseline - b[3] if mode == "feet" else 0)
        if b
        else (0, 0)
        for b in boxes
    ]
    # Expand the common canvas only when a translated foreground would be clipped.
    w, h = images[0].size
    left = min([0] + [b[0] + dx for b, (dx, dy) in zip(boxes, offsets) if b])
    right = max([w] + [b[2] + dx for b, (dx, dy) in zip(boxes, offsets) if b])
    output = []
    for im, (dx, dy) in zip(images, offsets):
        frame = Image.new("RGBA", (right - left, h))
        frame.paste(im, (dx - left, dy))
        output.append(frame)
    return output


def square_canvas(images, side):
    """Apply one crop and one scale to the entire sequence, retaining every visible pixel."""
    w, h = images[0].size
    boxes = [box for im in images if (box := im.getbbox())]
    if boxes:
        left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
        right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    else:
        left, top, right, bottom = w // 2, h // 2, w // 2, h // 2
    size = max(min(w, h), right - left, bottom - top)
    x = max(right - size, min((w - size) // 2, left))
    y = max(bottom - size, min((h - size) // 2, top))
    region = (x, y, x + size, y + size)
    return [
        im.crop(region).resize((side, side), Image.Resampling.LANCZOS) for im in images
    ]


def process(
    video: Path, recipe: Recipe, temp: Path, provenance: dict, progress=lambda _: None
):
    progress("视频解码")
    frames, times, source_duration = decode(video, recipe, temp)
    progress("生成透明帧")
    from .segmentation import segment, temporal_alpha

    originals = frames
    if recipe.segmentation in ("u2netp", "u2netp_color", "light_matte"):
        frames = [segment(im) for im in originals]
    if recipe.segmentation == "light_matte":
        frames = [
            light_matte(im, pred, recipe.floor_cleanup)
            for im, pred in zip(originals, frames, strict=True)
        ]
    if recipe.segmentation in ("color", "u2netp_color"):
        frames = [matte(im, recipe) for im in frames]
    if recipe.temporal:
        temporal_alpha(frames, originals, recipe.temporal)
    if recipe.mirror:
        frames = [ImageOps.mirror(im) for im in frames]
    frames = align(frames, recipe.align)
    if recipe.square_size:
        frames = square_canvas(frames, recipe.square_size)
    order = recipe.order.copy() or list(range(len(frames)))
    if max(order) >= len(frames):
        raise ValueError("帧顺序超出抽取范围")
    if recipe.durations and len(recipe.durations) != len(order):
        raise ValueError("逐帧时长数量必须与选帧数量一致")
    durations = recipe.durations.copy() or [round(1000 / recipe.fps)] * len(order)
    if any(i >= len(order) for i in recipe.events):
        raise ValueError("事件帧超出播放范围")
    if any(i >= len(order) for i in recipe.offsets):
        raise ValueError("位置修正帧超出播放范围")
    frames = [frames[i] for i in order]
    for i, (dx, dy) in recipe.offsets.items():
        original = frames[i]
        box = original.getbbox()
        if box and (
            box[0] + dx < 0
            or box[1] + dy < 0
            or box[2] + dx > original.width
            or box[3] + dy > original.height
        ):
            raise ValueError(f"第 {i + 1} 帧偏移会裁掉前景，请减小偏移")
        shifted = Image.new("RGBA", original.size)
        shifted.paste(original, (dx, dy))
        frames[i] = shifted
    if (
        recipe.loop
        and recipe.remove_loop_duplicate
        and len(order) > 1
        and frames[0].tobytes() == frames[-1].tobytes()
    ):
        if len(order) - 1 in recipe.events:
            raise ValueError("重复尾帧含事件，请先移动事件或保留尾帧")
        order.pop()
        durations.pop()
        frames.pop()
    n = len(frames)
    w, h = frames[0].size
    cols = recipe.columns or (
        math.ceil(n / recipe.rows) if recipe.rows else math.ceil(math.sqrt(n))
    )
    rows = recipe.rows or math.ceil(n / cols)
    pad = recipe.padding
    size = (cols * (w + 2 * pad), rows * (h + 2 * pad))
    wanted = (recipe.sheet_width or size[0], recipe.sheet_height or size[1])
    if wanted[0] < size[0] or wanted[1] < size[1]:
        raise ValueError("自定义图集画布不足以放下所选布局")
    size = wanted
    if rows * cols < n or size[0] * size[1] > 36_000_000 or max(size) > 16384:
        raise ValueError("图集容量不足或尺寸过大，请调整布局或输出宽度")
    sheet = Image.new("RGBA", size)
    rects = []
    folder = temp / "frames"
    folder.mkdir()
    progress("写入图集与动画预览")
    for i, im in enumerate(frames):
        xy = ((i % cols) * (w + 2 * pad) + pad, (i // cols) * (h + 2 * pad) + pad)
        sheet.paste(im, xy)
        rects.append([*xy, w, h])
        im.save(folder / f"frame_{i:03d}.png")
    sheet.save(temp / "sprite_sheet.png")
    options = {"save_all": True, "append_images": frames[1:], "duration": durations}
    if recipe.loop:
        options["loop"] = 0
    frames[0].save(
        temp / "preview.webp",
        lossless=True,
        method=0,
        **{**options, "loop": 0 if recipe.loop else 1},
    )
    save_gif(temp / "preview.gif", frames, durations, recipe.loop)
    diffs = []
    for a, b in zip(frames, [*frames[1:], frames[0]]):
        diffs.append(
            round(
                float(
                    np.abs(
                        np.asarray(a.resize((64, 64))).astype(float)
                        - np.asarray(b.resize((64, 64)))
                    ).mean()
                    / 255
                ),
                5,
            )
        )
    delta = ImageChops.difference(frames[0], frames[-1])
    # Visualize RGB and alpha differences on an opaque background.
    delta = Image.fromarray(np.asarray(delta).max(axis=2)).convert("RGB")
    delta.save(temp / "seam.png")
    boxes = [im.getbbox() for im in frames]
    key_fractions = []
    if recipe.key:
        key_rgb = np.array(ImageColor.getrgb(recipe.key), dtype="int16")
        stride = max(1, max(w, h) // 256)
        for frame in frames:
            rgba = np.asarray(frame)[::stride, ::stride]
            opaque = rgba[:, :, 3] >= 224
            pixels = rgba[:, :, :3][opaque].astype("int16")
            key_fractions.append(
                round(
                    float(
                        (
                            np.abs(pixels - key_rgb).max(axis=1)
                            <= min(recipe.tolerance, 32)
                        ).mean()
                    ),
                    4,
                )
                if pixels.size
                else 0.0
            )
    changes, jitter = [], []
    for i, (a, b) in enumerate(itertools.pairwise(boxes), 1):
        if a and b:
            areas = [(r - l) * (bottom - top) for l, top, r, bottom in (a, b)]
            if max(areas) > min(areas) * 1.25:
                changes.append(i)
            if (
                abs((a[0] + a[2] - b[0] - b[2]) / 2) > w * 0.06
                or abs(a[3] - b[3]) > h * 0.08
            ):
                jitter.append(i)
    metadata = {
        **provenance,
        "schema_version": 1,
        "source_duration": source_duration,
        "animation_name": recipe.animation_name,
        "frame_count": n,
        "frame_width": w,
        "frame_height": h,
        "fps": recipe.fps,
        "duration": sum(durations) / 1000,
        "frame_durations": durations,
        "loop": recipe.loop,
        "pivot": recipe.pivot,
        "frame_order": order,
        "source_times": [times[i] for i in order],
        "frame_rects": rects,
        "bounds": boxes,
        "events": recipe.events,
        "postprocess": recipe.model_dump(),
        "quality": {
            "seam_difference": diffs[-1],
            "adjacent_differences": diffs[:-1],
            "size_changes": changes,
            "jitter_frames": jitter,
            "opaque_key_fractions": key_fractions,
            "abrupt_frames": [i + 1 for i, d in enumerate(diffs[:-1]) if d > 0.15],
            "opaque_frames": [
                i
                for i, im in enumerate(frames)
                if im.getchannel("A").getextrema()[0] == 255
            ],
            "empty_frames": [i for i, b in enumerate(boxes) if not b],
            "duplicates": [i + 1 for i, d in enumerate(diffs[:-1]) if d == 0],
        },
    }
    (temp / "animation.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return metadata
