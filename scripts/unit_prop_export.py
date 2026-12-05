"""Write a timed, post-registration edit to an isolated FoxMotion library candidate."""

import json
import shutil
import subprocess
from itertools import accumulate
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from backend.game.matting import save_gif
from scripts.unit_library import SIDES, file_hash
from scripts.unit_production import read, write


def silent_master(path, images, durations, scratch):
    """Encode every sprite pose on its exact millisecond boundary, including the final hold."""
    with TemporaryDirectory(dir=scratch) as tmp:
        folder = Path(tmp)
        lines = ["ffconcat version 1.0"]
        for i, (im, duration) in enumerate(zip(images, durations, strict=True)):
            plate = Image.new("RGB", im.size, (205, 0, 133))
            plate.paste(im, mask=im.getchannel("A"))
            name = f"f{i:04}.png"
            plate.save(folder / name, compress_level=1)
            # PNG demuxer's default 25 fps would quantize concat timestamps.
            hold = duration - (1 if i == len(images) - 1 else 0)
            lines += [
                f"file '{name}'",
                "option framerate 1000",
                f"duration {hold / 1000:.3f}",
            ]
        lines += [f"file '{name}'", "option framerate 1000"]
        (folder / "timeline.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                "timeline.txt",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "13",
                "-fps_mode",
                "vfr",
                "-enc_time_base",
                "1:1000",
                "-video_track_timescale",
                "1000",
                "-movflags",
                "+faststart",
                "-bf",
                "0",
                "master.mp4",
            ],
            cwd=folder,
            check=True,
            timeout=180,
        )
        probe = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,duration:frame=best_effort_timestamp_time",
                "-of",
                "json",
                "master.mp4",
            ],
            cwd=folder,
        )
        info = json.loads(probe)
        pts = [
            round(float(x["best_effort_timestamp_time"]) * 1000) for x in info["frames"]
        ]
        expected = [0, *accumulate(durations[:-1]), sum(durations) - 1]
        if (
            pts != expected
            or [s["codec_type"] for s in info["streams"]] != ["video"]
            or round(float(info["streams"][0]["duration"]) * 1000) != sum(durations)
        ):
            raise ValueError(f"制作母片时间或音轨不符 {path}")
        shutil.copyfile(folder / "master.mp4", path)


def write_edit(
    target, clip, poses, durations, original_positions, master_poses, scratch
):
    """Target is a private candidate copy. Never overwrite the selected library in place."""
    n = len(poses)
    if not (n and n == len(original_positions) == len(durations) == len(master_poses)):
        raise ValueError("姿势与帧时钟数量不符")
    if min(durations) < 10 or sum(durations) != clip["duration_ms"]:
        raise ValueError("动作总时长或最短帧时长不符")
    if any(im.mode != "RGBA" or list(im.size) != clip["frame_size"] for im in poses):
        raise ValueError("编辑帧坐标与发布清单不符")
    starts = [0, *accumulate(durations[:-1])]
    events = []
    for original in clip.get("events", []):
        i = original_positions.index(original["export_index"])
        if starts[i] != original["game_time_ms"]:
            raise ValueError(f"动作事件错位 {original}")
        events.append(dict(original, export_index=i, source_frame=i))
    for side in SIDES:
        dest = target / side
        meta = read(dest / "animation.json")
        seq = poses if side == SIDES[0] else [ImageOps.mirror(im) for im in poses]
        for i, im in enumerate(seq):
            im.save(dest / "frames" / f"frame_{i:03}.png", compress_level=4)
        if len(list((dest / "frames").glob("frame_*.png"))) != n:
            raise ValueError("候选目录有旧帧残留")
        save_gif(dest / "preview.gif", seq, durations, clip["loop"])
        meta.update(
            frame_count=n,
            frame_durations_ms=durations,
            events=events,
            source_frames=list(range(n)),
            source_times=[t / 1000 for t in starts],
            source_frame_durations_ms=durations,
            source_frame_space="本次制作母片",
            upstream_export_positions=original_positions,
        )
        write(dest / "animation.json", meta)
    master = target / "制作母片.mp4"
    silent_master(master, master_poses, durations, scratch)
    clip.update(
        frames=n, events=events, master=master.name, master_sha256=file_hash(master)
    )
