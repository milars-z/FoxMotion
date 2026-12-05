"""Publish art-directed RGBA poses as a versioned candidate with its own silent edit master."""

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.game.matting import save_gif
from scripts.unit_composite import rgba_frames
from scripts.unit_production import digest, inside, read, write
from scripts.unit_review import make_sheet
from scripts.unit_video import source_identity


def publish_poses(root, u, c, source, frames, durations, spec, events=()):
    base = root / u.name / "V2" / c.title
    original = source_identity(source)
    if (
        not frames
        or len(frames) != len(durations)
        or min(durations) < 10
        or any(im.mode != "RGBA" or im.size != frames[0].size for im in frames)
    ):
        raise ValueError("姿势画布或时间无效")
    spec = {
        **spec,
        "source_sha256": original,
        "source": source.relative_to(root).as_posix(),
        "durations": durations,
    }
    target = base / "姿势剪辑" / digest(spec)[:12]
    if not target.exists():
        target.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as scratch:
            stage = Path(scratch) / "package"
            stage.mkdir()
            ends = np.cumsum(durations)
            timeline = np.r_[0, ends[:-1]]
            key = read(source / f"{c.kind}-right/animation.json")["key"]
            w, h = frames[0].size
            # MP4 uses a uniform 25 Hz sampling of the same millisecond timeline as the sprites.
            count = max(1, round(ends[-1] / 40))
            flat = []
            for i in range(count):
                frame = frames[
                    min(
                        int(np.searchsorted(ends, i * 40, side="right")),
                        len(frames) - 1,
                    )
                ]
                bg = Image.new("RGB", (w, h), key)
                bg.paste(frame, mask=frame.getchannel("A"))
                flat.append(bg.tobytes())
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
                    "25",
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
                    str(stage / "动作母片.mp4"),
                ],
                input=b"".join(flat),
                check=True,
                timeout=120,
            )
            for d in ("right", "left"):
                meta = read(source / f"{c.kind}-{d}/animation.json")
                f = stage / f"{c.kind}-{d}"
                ff = f / "frames"
                ff.mkdir(parents=True)
                seq = frames if d == "right" else [ImageOps.mirror(im) for im in frames]
                for i, im in enumerate(seq):
                    im.save(ff / f"frame_{i:03}.png")
                save_gif(f / "preview.gif", seq, durations, True)
                cues = [
                    {
                        "name": name,
                        "export_index": i,
                        "source_frame": i,
                        "game_time_ms": int(timeline[i]),
                    }
                    for i, name in events
                ]
                pivot = spec.get(
                    "pivot",
                    meta["pivot"]
                    if d == "right"
                    else [1 - meta["pivot"][0], meta["pivot"][1]],
                )
                write(
                    f / "animation.json",
                    {
                        **meta,
                        "frame_count": len(frames),
                        "frame_size": [w, h],
                        "pivot": pivot if d == "right" else [1 - pivot[0], pivot[1]],
                        "source_frames": list(range(len(frames))),
                        "source_times": (timeline / 1000).tolist(),
                        "source_frame_space": "剪辑姿势序号",
                        "source_frame_durations_ms": durations,
                        "frame_durations_ms": durations,
                        "events": cues,
                    },
                )
            for n in ("model-original-right.mp4", "音轨记录.json", "source.sha256"):
                if (source / n).exists():
                    shutil.copy2(source / n, stage / n)
            rec = read(source / "生成记录.json")
            write(
                stage / "生成记录.json",
                {**rec, "pose_edit": spec, "master": "动作母片.mp4"},
            )
            make_sheet(stage, c.kind, inside(root / u.name, u.original))
            stage.rename(target)
    write(
        base / "当前导出.json",
        {
            "directory": target.relative_to(base).as_posix(),
            "source_sha256": original,
            "reason": spec["reason"],
        },
    )
    return target


def side_fall(root, u, c):
    source = root / u.name / "V2" / c.title
    seq, meta = rgba_frames(source, c.kind)
    frames = []
    # The two lift rings stop in the native take. Add the missing bank and descent as one rigid body.
    for i, im in enumerate(seq):
        t = np.clip((i / (len(seq) - 1) - 0.34) / 0.48, 0, 1)
        t = float(t * t * (3 - 2 * t))
        tile = im.resize((202, 202), Image.Resampling.LANCZOS)
        tile = tile.rotate(-24 * t, Image.Resampling.BICUBIC, expand=True)
        out = Image.new("RGBA", im.size)
        out.alpha_composite(
            tile,
            (round(122 + 8 * t - tile.width / 2), round(206 + 43 * t - tile.height)),
        )
        frames.append(out)
    return publish_poses(
        root,
        u,
        c,
        source,
        frames,
        meta["frame_durations_ms"],
        {
            "reason": "保留原片镜片熄灭与双环停转，加上单侧失速倾转、下降和最终坠点。",
            "bank_deg": 24,
            "pivot": [0.51, 0.973],
        },
        [(8, "前镜熄灭"), (25, "坠地停稳")],
    )


def receipt_motion(root, u, c, writing):
    """Pose the two ends of the same pen at a ticket held in the other hand."""
    source = root / u.name / "V2" / c.title
    art = root / u.name / "V2" / "记账"
    seq, _meta = rgba_frames(art, "skill")
    pose = seq[12]

    def cut(poly):
        mask = Image.new("L", pose.size)
        ImageDraw.Draw(mask).polygon(poly, fill=255)
        layer = pose.copy()
        layer.putalpha(
            Image.fromarray(
                np.minimum(np.asarray(pose.getchannel("A")), np.asarray(mask))
            )
        )
        return layer, mask

    tool, mask = cut(
        [
            (149, 107),
            (158, 75),
            (164, 88),
            (164, 114),
            (159, 137),
            (158, 195),
            (159, 209),
            (151, 215),
            (144, 207),
            (147, 153),
            (148, 126),
        ]
    )
    body = pose.copy()
    body.paste((0, 0, 0, 0), mask=mask.filter(ImageFilter.MaxFilter(11)))
    hand, _ = cut(
        [
            (145, 132),
            (151, 128),
            (156, 131),
            (155, 134),
            (162, 132),
            (166, 135),
            (162, 149),
            (157, 151),
            (155, 139),
            (151, 140),
            (146, 146),
            (141, 144),
        ]
    )
    # Reconstruct the narrow shaft under the grasp from its unobstructed lower segment.
    shaft = tool.crop((147, 156, 158, 175)).resize((11, 31))
    tool.paste((0, 0, 0, 0), (141, 127, 168, 155))
    tool.alpha_composite(shaft, (149, 126))
    paper = Image.new("RGBA", pose.size)
    draw = ImageDraw.Draw(paper)
    polygon = [(94, 143), (123, 132), (139, 154), (102, 168)]
    draw.polygon(polygon, fill=(237, 228, 211, 255), outline=(149, 124, 79, 255))
    for xy in [
        [(101, 146), (120, 139)],
        [(103, 150), (122, 143)],
        [(105, 154), (124, 147)],
    ]:
        draw.line(xy, fill=(159, 163, 145, 255))
    frames = []
    length = 36
    for i in range(length):
        progress = float(
            np.interp(i, [0, 7, 13, 18, 24, 30, 35], [0, 0.32, 1, 1, 0.75, 0.25, 0])
        )
        angle = (78 if writing else -64) * progress
        slide = float(np.interp(i, [0, 12, 17, 21, 27, 35], [0, 0, -5, 2, 0, 0]))
        wrist = (
            round(150 + (slide if writing else 0)),
            round(139 + (3 if writing else 7) * progress),
        )
        grip = (156, 113 if writing else 177)
        stamp = Image.new("RGBA", (512, 512))
        stamp.alpha_composite(tool, (256 - grip[0], 256 - grip[1]))
        stamp = stamp.rotate(angle, Image.Resampling.BICUBIC, center=(256, 256))
        im = body.copy()
        card = paper.copy()
        if i >= 17:
            ink = ImageDraw.Draw(card)
            if writing:
                ink.line(
                    [(111, 153), (116, 154), (121, 149)],
                    fill=(46, 96, 87, 255),
                    width=1,
                )
            else:
                ink.ellipse((117, 148, 124, 152), outline=(135, 66, 36, 255), width=2)
        im.alpha_composite(card, (0, 0 if writing else round(max(0, i - 24) / 4)))
        im.alpha_composite(stamp, (wrist[0] - 256, wrist[1] - 256))
        im.alpha_composite(hand, (wrist[0] - 150, wrist[1] - 139))
        frames.append(im)
    title = "笔尖短划" if writing else "宽端贴票"
    spec = {
        "reason": "以原片低头与持票姿为底，用原有同一支双端笔在胸前" + title + "。",
        "revision": 2,
        "body_sha256": source_identity(art),
        "pose": 12,
        "action": title,
        "pivot": read(art / "skill-right/animation.json")["pivot"],
    }
    return publish_poses(
        root,
        u,
        c,
        source,
        frames,
        [40] * length,
        spec,
        [(17, "记实付一笔" if writing else "章面贴纸返还")],
    )


def sticks_fall(root, u, c):
    source = root / u.name / "V2" / c.title
    seq, meta = rgba_frames(source, c.kind)
    frames = []
    for i, im in enumerate(seq):
        if i < 17:
            frames.append(im)
            continue
        # The native take lays both sticks to the right. Lift just the near shaft off the floor.
        box = (100, 237, 170, 252)
        stick = im.crop(box)
        arr = np.array(stick)
        y, _x = np.indices((stick.height, stick.width))
        keep = (y >= 2) & (arr[:, :, 3] > 0)
        arr[:, :, 3] = np.where(keep, arr[:, :, 3], 0)
        rod = Image.fromarray(arr)
        scene = im.copy()
        scene.paste((0, 0, 0, 0), box, Image.fromarray(keep.astype("uint8") * 255))
        # Rotate the falling stick about the grip; the other stick settles in its native position.
        tool = Image.new("RGBA", (180, 180))
        tool.alpha_composite(rod, (88, 85))
        phase = min(1, (i - 16) / 4)
        tool = tool.rotate(176 * phase, Image.Resampling.BICUBIC, center=(90, 90))
        scene.alpha_composite(tool, (10, 153))
        frames.append(scene)
    return publish_poses(
        root,
        u,
        c,
        source,
        frames,
        meta["frame_durations_ms"],
        {
            "reason": "两棒先后松手，近侧棒向鼓左侧落下，远侧棒沿原片落在鼓右侧。",
            "start_pose": 17,
        },
        [(15, "松远侧棒"), (17, "松近侧棒"), (21, "两棒落定")],
    )
