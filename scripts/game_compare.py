"""Compare a reference animation and exported FoxMotion clips on a common playback clock."""

import argparse
import bisect
import hashlib
import io
import json
from itertools import accumulate, pairwise
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def read_clip(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            meta = json.loads(archive.read("animation.json"))
            frames = [
                Image.open(
                    io.BytesIO(archive.read(f"frames/frame_{i:03d}.png"))
                ).convert("RGBA")
                for i in range(meta["frame_count"])
            ]
            return frames, meta["frame_durations"]
    with Image.open(path) as animation:
        frames, durations = [], []
        for i in range(animation.n_frames):
            animation.seek(i)
            frames.append(animation.convert("RGBA"))
            durations.append(animation.info["duration"])
        return frames, durations


def measure(frames, durations):
    """Measure visible changes over the union of the two foreground masks."""
    size = frames[0].size
    masks = [np.asarray(f.getchannel("A")) >= 128 for f in frames]
    boxes = [Image.fromarray(m).getbbox() for m in masks]
    rgb = [
        np.asarray(
            Image.alpha_composite(Image.new("RGBA", size, "#808080"), f).convert("RGB")
        )
        for f in frames
    ]
    differences = []
    for i, img in enumerate(rgb):
        j = (i + 1) % len(rgb)
        union = masks[i] | masks[j]
        differences.append(
            float(np.abs(img[union].astype("int16") - rgb[j][union]).mean() / 255)
            if union.any()
            else 0
        )
    visible = [box for box in boxes if box]
    bottoms = [b[3] for b in visible]
    centers = [(b[0] + b[2]) / 2 for b in visible]
    heights = [b[3] - b[1] for b in visible]
    hashes = [hashlib.sha256(a.tobytes()).digest() for a in rgb]
    return {
        "size": size,
        "frames": len(frames),
        "duration_ms": sum(durations),
        "adjacent_exact_duplicates": sum(a == b for a, b in pairwise(hashes)),
        "visible_loop_exact_duplicate": hashes[-1] == hashes[0],
        "bottom_range_px": max(bottoms) - min(bottoms) if bottoms else None,
        "center_x_range_px": max(centers) - min(centers) if centers else None,
        "height_range_px": [min(heights), max(heights)] if heights else None,
        "median_adjacent_foreground_mae": round(float(np.median(differences[:-1])), 5)
        if len(differences) > 1
        else None,
        "loop_foreground_mae": round(differences[-1], 5),
        "empty_frames": sum(b is None for b in boxes),
    }


def tile(frames):
    tiles = []
    for frame in frames:
        scaled = frame.copy()
        scaled.thumbnail((256, 256), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (256, 256), "#454b54")
        canvas.alpha_composite(
            scaled, ((256 - scaled.width) // 2, (256 - scaled.height) // 2)
        )
        tiles.append(canvas.convert("RGB"))
    return tiles


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, help="New or existing output directory")
    cli.add_argument(
        "--font", type=Path, help="Optional font file for Unicode clip labels"
    )
    cli.add_argument(
        "--clip",
        nargs=2,
        action="append",
        required=True,
        metavar=("LABEL", "FILE"),
        help="Local animation GIF/WebP or FoxMotion ZIP; first clip defines the playback clock",
    )
    args = cli.parse_args()
    font = (
        ImageFont.truetype(str(args.font), 14)
        if args.font
        else ImageFont.load_default()
    )
    args.output.mkdir(parents=True, exist_ok=True)
    clips = []
    stats = {}
    for name, filename in args.clip:
        if name in stats:
            cli.error("Duplicate clip label")
        frames, durations = read_clip(Path(filename))
        if not durations or min(durations) <= 0:
            cli.error("Each frame needs a positive duration")
        stats[name] = measure(frames, durations)
        clips.append((name, tile(frames), durations))
    timings = clips[0][2]
    previews = []
    for elapsed in [0, *accumulate(timings[:-1])]:
        view = Image.new("RGB", (len(clips) * 256, 282), "#222831")
        pen = ImageDraw.Draw(view)
        for i, (label, tiles, ms) in enumerate(clips):
            index = bisect.bisect_right(
                list(accumulate(ms)), elapsed * sum(ms) / sum(timings)
            )
            view.paste(tiles[min(index, len(tiles) - 1)], (i * 256, 26))
            pen.text((i * 256 + 9, 4), label, fill="white", font=font)
        previews.append(view)
    previews[0].save(
        args.output / "comparison.webp",
        save_all=True,
        append_images=previews[1:],
        duration=timings,
        loop=0,
        method=4,
        quality=90,
    )
    rows = min(6, len(previews))
    sheet = Image.new("RGB", (previews[0].width, rows * 282))
    for i in range(rows):
        sheet.paste(previews[i * len(previews) // rows], (0, i * 282))
    sheet.save(args.output / "comparison.jpg", quality=90)
    (args.output / "comparison.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf8"
    )
    print(json.dumps(stats, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
