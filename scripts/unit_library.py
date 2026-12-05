"""Publish selected FoxMotion character clips in a shared coordinate system."""

import argparse
import hashlib
import shutil
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

from backend.game.matting import save_gif
from scripts.unit_production import read, write

SIZE = (448, 352)
PIVOT = (224, 282)
SIDES = ("右向", "左向")
INDEX = "资源清单.json"


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inside(base, name):
    p = (base / name).resolve()
    if not p.is_relative_to(base.resolve()):
        raise ValueError(f"越界路径 {name}")
    return p


def layout(label, title, extra, cfg):
    special = cfg.get("layers", {}).get(extra, {})
    key = special.get("unit", label)
    target = cfg[key]
    coords = target["actions"][special.get("action", title)]
    x, y, span = coords["measure"]
    dx, dy = special.get("source_shift", [0, 0])
    size, pivot = SIZE, PIVOT
    scale = target["target"] / span
    mode = special.get("mode", "角色")
    if mode == "演示":
        size, pivot = (832, 400), (416, 298)
    if mode == "独立特效":
        size = tuple(special["size"])
        pivot = (size[0] // 2, size[1] // 2)
        x, y = pivot
        scale = 1
    return mode, size, pivot, (x + dx, y + dy), scale


def render(frame, size, pivot, anchor, scale):
    box = frame.getchannel("A").getbbox()
    if box:
        projected = [(box[i] - anchor[i % 2]) * scale + pivot[i % 2] for i in range(4)]
        if any(
            projected[i] < -0.01 or projected[i + 2] > size[i] + 0.01 for i in (0, 1)
        ):
            raise ValueError(f"画布截断 {projected} / {size}")
    if size == frame.size and pivot == anchor and scale == 1:
        return frame.copy()
    k = 1 / scale
    transform = (k, 0, anchor[0] - pivot[0] * k, 0, k, anchor[1] - pivot[1] * k)
    return frame.transform(
        size, Image.Transform.AFFINE, transform, Image.Resampling.BICUBIC
    )


def export_sequence(src, dst, placement):
    mode, size, pivot, anchor, scale = placement
    old = read(src / "animation.json")
    paths = sorted((src / "frames").glob("*.png"))
    times = old["frame_durations_ms"]
    if len(paths) != len(times) or len(paths) != old["frame_count"] or min(times) < 1:
        raise ValueError(f"时间表与序列不符 {src}")
    right = []
    for f in paths:
        with Image.open(f) as im:
            if tuple(old["frame_size"]) != im.size:
                raise ValueError(f"源帧画布不一致 {f}")
            right.append(render(im.convert("RGBA"), size, pivot, anchor, scale))
    for side in SIDES:
        dest = dst / side
        folder = dest / "frames"
        folder.mkdir(parents=True)
        flip = side == "左向"
        images = (
            [im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) for im in right]
            if flip
            else right
        )
        for i, im in enumerate(images):
            im.save(folder / f"frame_{i:03}.png", compress_level=3)
        meta = {
            k: old[k]
            for k in (
                "action",
                "loop",
                "frame_count",
                "frame_durations_ms",
                "events",
                "source_frames",
                "source_times",
                "source_frame_durations_ms",
            )
            if k in old
        }
        meta.update(
            direction="left" if flip else "right",
            mirror=flip,
            frame_size=size,
            pivot_px=pivot,
            pivot=[pivot[i] / size[i] for i in range(2)],
        )
        write(dest / "animation.json", meta)
        save_gif(dest / "preview.gif", images, times, meta["loop"])
    return {
        "mode": mode,
        "frames": len(times),
        "frame_size": size,
        "pivot_px": pivot,
        "loop": old["loop"],
        "duration_ms": sum(times),
        "scale": scale,
        "source_anchor": anchor,
    }


def make_unit(job):
    source, stage, label, group, cfg = job
    name = group[0]["name"]
    folder = inside(stage, name)
    folder.mkdir()
    ref = inside(source, group[0]["reference"])
    shutil.copyfile(ref, folder / "原画.png")
    for file in ("单位设计.json", "运行规则.json"):
        shutil.copyfile(source / name / "V2" / file, folder / file)
    entries = []
    for c in group:
        title = c["title"]
        path = inside(folder, title)
        path.mkdir()
        item = cfg[label]["actions"][title]
        if (
            item["sha256"] != c["source_sha256"]
            or c["reference"] != group[0]["reference"]
        ):
            raise ValueError(f"定标来源已变更 {name}/{title}")
        media = inside(
            source, c.get("preferred_video") or c.get("edited_video") or c["original"]
        )
        shutil.copyfile(media, path / "制作母片.mp4")
        src = inside(source, c["right_timing"]).parent
        if file_hash(src / "frames/frame_000.png") != item["first_frame_sha256"]:
            raise ValueError(f"源帧或裁切已更换，需要重新定标 {name}/{title}")
        basic = export_sequence(src, path, layout(label, title, "", cfg))
        entries.append(
            dict(
                title=title,
                path=title,
                kind=c["kind"],
                master="制作母片.mp4",
                master_sha256=file_hash(media),
                events=c["events"],
                **basic,
            )
        )
        if c.get("extras"):
            index = inside(source, c["extras"])
            desc = read(index)
            rules = {
                k: v for k, v in desc.items() if k not in ("previews", "registration")
            }
            write(path / "分支规则.json", rules)
            for part in desc["previews"]:
                extra = part["name"]
                rel = f"{title}/分支/{extra}"
                registration = layout(label, title, extra, cfg)
                info = export_sequence(
                    inside(index.parent, part["path"]).parent,
                    folder / rel,
                    registration,
                )
                entries.append(
                    dict(title=extra, path=rel, parent=title, kind="branch", **info)
                )
    if "hover" in cfg[label]:
        hover = cfg[label]["hover"]
        src = inside(source, hover["path"])
        title = cfg[label]["idle"]["action"]
        anchor_x, anchor_y, span = hover["measure"]
        media = src / "model-original-right.mp4"
        if file_hash(media) != hover["sha256"]:
            raise ValueError("悬停母片指纹不符")
        path = folder / title
        info = export_sequence(
            src / "idle-right",
            path,
            ("角色", SIZE, PIVOT, (anchor_x, anchor_y), cfg[label]["target"] / span),
        )
        shutil.copyfile(media, path / "制作母片.mp4")
        entries.append(
            dict(
                title=title,
                path=title,
                kind="idle",
                master="制作母片.mp4",
                master_sha256=hover["sha256"],
                events=[],
                **info,
            )
        )
    unit = {
        "id": label,
        "name": name,
        "reference_sha256": file_hash(ref),
        "clips": entries,
        "idle": cfg[label]["idle"],
        "frame_size": SIZE,
        "pivot_px": PIVOT,
    }
    make_game_files(folder, unit)
    write(folder / "单位清单.json", unit)
    print(f"{label} {name} {len(entries)}", flush=True)
    return unit


def make_game_files(folder, unit):
    resources = {}
    animations = []
    cache = {}
    for c in unit["clips"]:
        if c["mode"] not in ("角色", "叠加", "幻象"):
            continue
        for side, suffix in zip(SIDES, ("right", "left")):
            base = Path(c["path"]) / side
            meta = read(folder / base / "animation.json")
            frames = []
            for i, ms in enumerate(meta["frame_durations_ms"]):
                rel = (base / "frames" / f"frame_{i:03}.png").as_posix()
                key = f"t{len(resources) + 1}"
                resources[rel] = key
                frames.append(
                    '{"duration": '
                    + str(ms / 100)
                    + f', "texture": ExtResource("{key}")'
                    + "}"
                )
            cache[(c["title"], suffix)] = frames
            animations.append((c["title"] + "_" + suffix, frames, meta["loop"]))
    alias = unit["idle"]
    for side in ("right", "left"):
        frames = cache[(alias["action"], side)]
        if "frame" in alias:
            frames = [frames[alias["frame"]]]
        animations.append(("待机_" + side, frames, True))
    lines = [
        f'[gd_resource type="SpriteFrames" load_steps={len(resources) + 1} format=3]',
        "",
    ]
    lines.extend(
        f'[ext_resource type="Texture2D" path="{rel}" id="{key}"]'
        for rel, key in resources.items()
    )
    entries = [
        '{"frames": ['
        + ", ".join(frames)
        + '], "loop": '
        + str(loop).lower()
        + ', "name": &"'
        + name
        + '", "speed": 10.0}'
        for name, frames, loop in animations
    ]
    lines.extend(("", "[resource]", "animations = [" + ",\n".join(entries) + "]"))
    (folder / "单位动画.tres").write_text("\n".join(lines) + "\n", encoding="utf-8")
    scene = f"""[gd_scene load_steps=2 format=3]

[ext_resource type="SpriteFrames" path="单位动画.tres" id="1"]

[node name="Unit" type="AnimatedSprite2D"]
sprite_frames = ExtResource("1")
centered = false
offset = Vector2({-PIVOT[0]}, {-PIVOT[1]})
animation = &"待机_right"
autoplay = "待机_right"
"""
    (folder / "单位.tscn").write_text(scene, encoding="utf-8")
    previews = []
    preview_times = []
    for side in SIDES:
        for clip in [
            alias["action"],
            *[
                c["title"]
                for c in unit["clips"]
                if c["kind"] != "branch" and c["title"] != alias["action"]
            ],
        ]:
            main = next(c for c in unit["clips"] if c["title"] == clip)
            seq = sorted((folder / main["path"] / side / "frames").glob("*.png"))
            if clip == alias["action"] and "frame" in alias:
                seq = [seq[alias["frame"]]]
            indices = sorted({round(i * (len(seq) - 1) / 3) for i in range(4)})
            for i in indices:
                with Image.open(seq[i]) as im:
                    bg = Image.new("RGB", SIZE, (44, 49, 59))
                    draw = ImageDraw.Draw(bg)
                    draw.line((0, PIVOT[1], SIZE[0], PIVOT[1]), fill=(100, 105, 115))
                    draw.line(
                        (PIVOT[0], PIVOT[1] - 5, PIVOT[0], PIVOT[1] + 7),
                        fill=(220, 200, 150),
                    )
                    bg.paste(im, mask=im.getchannel("A"))
                    previews.append(bg)
                    preview_times.append(320 if len(indices) == 1 else 150)
    previews[0].save(
        folder / "同点切换.gif",
        save_all=True,
        append_images=previews[1:],
        duration=preview_times,
        loop=0,
    )


def build(source, stage, calibration, workers):
    h = read(source / "_生产/V2/审片交接.json")
    cfg = read(calibration)
    if not h["verified"] or h["design_sha256"] != cfg["design_sha256"]:
        raise ValueError("设计指纹或审片状态不符")
    stage.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(source / h["design"], stage / h["design"])
    shutil.copyfile(calibration, stage / "定标.json")
    jobs = []
    for label in sorted({c["unit"] for c in h["clips"]}):
        group = [c for c in h["clips"] if c["unit"] == label]
        if set(cfg[label]["actions"]) != {c["title"] for c in group}:
            raise ValueError(f"定标动作不匹配 {label}")
        jobs.append((source, stage, label, group, cfg))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        units = list(pool.map(make_unit, jobs))
    write(
        stage / INDEX,
        {
            "schema": 1,
            "design": h["design"],
            "frame_size": SIZE,
            "pivot_px": PIVOT,
            "units": [
                {
                    "id": u["id"],
                    "name": u["name"],
                    "manifest": u["name"] + "/单位清单.json",
                }
                for u in units
            ],
        },
    )
    from scripts.unit_library_check import gallery, verify

    verify(stage)
    gallery(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build_parser = sub.add_parser("build")
    build_parser.add_argument("source", type=Path)
    build_parser.add_argument("stage", type=Path)
    build_parser.add_argument("calibration", type=Path)
    build_parser.add_argument("--workers", type=int, default=3)
    check_parser = sub.add_parser("check")
    check_parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(
            args.source.resolve(),
            args.stage.resolve(),
            args.calibration.resolve(),
            args.workers,
        )
    else:
        from scripts.unit_library_check import verify

        print(verify(args.root.resolve()))


if __name__ == "__main__":
    main()
