"""Build a local review index and verify the active media for a named clip edition."""

import html
import shutil
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageOps

from backend.game.video import tracks
from scripts.unit_edition import load_cards, location
from scripts.unit_production import inside, read, write
from scripts.unit_results import verify_export
from scripts.unit_review import make_sheet
from scripts.unit_video import checksum, source_identity


def link(root, path, label):
    uri = quote(path.resolve().relative_to(root).as_posix()) + (
        "/" if path.is_dir() else ""
    )
    return f'<a href="{uri}">{html.escape(label)}</a>'


def verify_layer(path, left):
    r = read(path.parent / "animation.json")
    l = read(left.parent / "animation.json")
    if l["frame_durations_ms"] != r["frame_durations_ms"]:
        raise ValueError("分支双向时间不符")
    for gif in (path, left):
        files = sorted((gif.parent / "frames").glob("frame_*.png"))
        if len(files) != r["frame_count"]:
            raise ValueError(f"分支逐帧数量不符 {gif}")
        with Image.open(gif) as im:
            duration = 0
            for i in range(im.n_frames):
                im.seek(i)
                duration += im.info.get("duration", 0)
            if abs(duration - sum(r["frame_durations_ms"])) > 10:
                raise ValueError(f"分支 GIF 时长不符 {gif}")
    for i in range(r["frame_count"]):
        name = f"frames/frame_{i:03}.png"
        with Image.open(path.parent / name) as a, Image.open(left.parent / name) as b:
            if (
                a.mode != "RGBA"
                or b.mode != "RGBA"
                or ImageOps.mirror(a).tobytes() != b.tobytes()
            ):
                raise ValueError(f"分支镜像或透明格式不符 {path}")
    return r["frame_count"] * 2


def publish(root, verify=False, promote=False):
    root = root.resolve()
    cfg, cards = load_cards(root)
    results = []
    sections = []
    stats = Counter()
    for u in cards:
        folder = root / u.name
        items = []
        sheets = []
        for c in u.clips:
            dest = location(root, u, c)
            video = dest / "model-original-right.mp4"
            if not video.is_file():
                items.append(f"<li>{html.escape(c.title)} · 待归档</li>")
                stats["pending"] += 1
                continue
            sub = dest / f"{c.kind}-right"
            meta = read(sub / "animation.json")
            raw_sha = source_identity(dest)
            source = next(
                read(dest / n)
                for n in ("生成记录.json", "复用核对.json")
                if (dest / n).is_file()
            )
            if raw_sha != source["source_sha256"]:
                raise ValueError(f"原片来源不匹配 {u.id}/{c.title}")
            if verify:
                warnings = verify_export(dest, c.kind, meta["source_frames"])
                if warnings or tracks(video) != ["video"]:
                    raise ValueError(f"{u.id}/{c.title} 媒体校验失败 {warnings}")
            deck = folder / "V2" / c.title
            deck.mkdir(exist_ok=True)
            if c.operation == "reuse":
                write(
                    deck / "复用映射.json",
                    {
                        "source": c.previous,
                        "source_sha256": raw_sha,
                        "reason": c.reason,
                    },
                )
            sheet = dest / "审片联系图.jpg"
            if not sheet.exists():
                make_sheet(dest, c.kind, inside(folder, u.original))
            sheets.append((c.title, sheet))
            proof = deck / "V2复核.json"
            feedback = read(proof) if proof.is_file() else {}
            if feedback and (
                feedback["source_sha256"] != raw_sha
                or feedback["package"] != dest.relative_to(root).as_posix()
            ):
                raise ValueError(f"复核反馈指向旧候选 {u.id}/{c.title}")
            present = lambda p: p.relative_to(root).as_posix()
            entry = {
                "unit": u.id,
                "name": u.name,
                "title": c.title,
                "kind": c.kind,
                "operation": c.operation,
                "reason": c.reason,
                "source_sha256": raw_sha,
                "video_sha256": checksum(video),
                "original": present(video),
                "reference": present(inside(folder, u.original)),
                "right_gif": present(sub / "preview.gif"),
                "right_frames": present(sub / "frames"),
                "right_timing": present(sub / "animation.json"),
                "left_gif": present(dest / f"{c.kind}-left/preview.gif"),
                "left_frames": present(dest / f"{c.kind}-left/frames"),
                "frames_per_direction": meta["frame_count"],
                "events": meta.get("events", []),
                "review": feedback or None,
            }
            results.append(entry)
            stats[c.operation] += 1
            stats["png"] += meta["frame_count"] * 2
            status = feedback.get("verdict", "候选待核对")
            options = [link(root, video, "原片"), link(root, sheet, "原画与姿势")]
            master = dest / "动作母片.mp4"
            if master.is_file():
                if verify and tracks(master) != ["video"]:
                    raise ValueError("剪辑母片含非视频轨")
                if source.get("preferred_video") == master.name:
                    options[:1] = [
                        link(root, master, "修订正片"),
                        link(root, video, "修前原片"),
                    ]
                    entry["preferred_video"] = present(master)
                    comparison = dest / "内孔修前后.png"
                    if comparison.is_file():
                        options.append(link(root, comparison, "深底修前后对照"))
                else:
                    options.append(link(root, master, "剪辑母片"))
                entry["edited_video"] = present(master)
            if verify and (not feedback or not feedback.get("verdict")):
                raise ValueError(f"缺少本版审片意见 {u.id}/{c.title}")
            for side, label in [("right", "右"), ("left", "左")]:
                p = dest / f"{c.kind}-{side}"
                options.extend(
                    [
                        link(root, p / "preview.gif", label + " GIF"),
                        link(root, p / "frames", label + " PNG"),
                    ]
                )
            if c.previous and c.operation != "reuse":
                prev = inside(folder, c.previous)
                if (prev / "model-original-right.mp4").exists():
                    options.append(
                        link(root, prev / "model-original-right.mp4", "旧原片")
                    )
            if proof.exists():
                options.append(link(root, proof, "复核"))
            extras = deck / "分支与叠加/索引.json"
            if extras.is_file():
                options.append(link(root, extras, "分支与叠加"))
                for effect in read(extras).get("previews", []):
                    path = inside(extras.parent, effect["path"])
                    if verify and not path.is_file():
                        raise ValueError(f"缺少分支预览 {path}")
                    if verify:
                        stats["extra_png"] += verify_layer(
                            path, inside(extras.parent, effect["left"])
                        )
                    stats["extra_clips"] += 1
                    options.append(link(root, path, effect["name"]))
                entry["extras"] = present(extras)
            items.append(
                f"<li><strong>{html.escape(c.title)}</strong> · {html.escape(status)}<br>"
                + " · ".join(options)
                + "</li>"
            )
        if sheets:
            pic = Image.new("RGB", (1044, 160 * len(sheets)), "#26343f")
            labels = ImageDraw.Draw(pic)
            for i, (name, img) in enumerate(sheets):
                labels.text((5, 160 * i + 2), f"{u.id} / {i + 1:02}", fill="white")
                with Image.open(img) as tile:
                    pic.paste(tile, (0, 160 * i + 18))
            pic.save(folder / "V2/动作总览.jpg", quality=93)
        title = (
            link(root, folder / "V2/动作总览.jpg", u.id + " " + u.name)
            if sheets
            else html.escape(u.name)
        )
        ref_link = link(root, inside(folder, u.original), "原画")
        rules = folder / "V2/运行规则.json"
        if rules.is_file():
            ref_link += " · " + link(root, rules, "播放与触发")
        sections.append(
            "<section><h2>"
            + title
            + "</h2>"
            + ref_link
            + "<ul>"
            + "".join(items)
            + "</ul></section>"
        )
    index = root / "V2审片.html"
    prev = root / "index-v1.html"
    if promote and (stats["pending"] or not verify):
        raise ValueError("需完成归档和校验后才能发布")
    if promote and not prev.exists() and (root / "index.html").exists():
        shutil.copy2(root / "index.html", prev)
    old = link(root, prev, "上一版素材库") if prev.exists() else ""
    page = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>初火研究院 V2 动画</title><style>body{background:#1c252d;color:#e2e8eb;max-width:1200px;margin:28px auto;padding:0 18px;font:16px/1.6 system-ui}a{color:#84dcd0}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px 32px}h2{font-size:19px}section{border-top:1px solid #56616a}li{margin:.55em 0}ul{padding-left:18px}</style>'
    page += (
        f"<h1>{html.escape(cfg['project'])}</h1><p>已归档 {len(results)} / {sum(len(c.clips) for c in cards)} 条本体动作 · 左向整帧镜像 · 原片静音 · 正式验收由人工完成。{old}</p><main>"
        + "".join(sections)
        + "</main>"
    )
    with NamedTemporaryFile(
        "w", encoding="utf8", dir=root / "_生产/V2", delete=False
    ) as f:
        f.write(page)
        tmp = Path(f.name)
    tmp.replace(index)
    if promote:
        with NamedTemporaryFile("wb", dir=root / "_生产/V2", delete=False) as f:
            f.write(index.read_bytes())
            tmp = Path(f.name)
        tmp.replace(root / "index.html")
    write(
        root / "_生产/V2/审片交接.json",
        {
            "design": cfg["design"],
            "design_sha256": cfg["design_sha256"],
            "verified": verify,
            "stats": dict(stats),
            "clips": results,
        },
    )
    return dict(stats)
