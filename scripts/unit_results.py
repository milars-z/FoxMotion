"""Collect FoxMotion batches into a named-unit library and publish a local review page."""

import hashlib
import html
import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import quote

import httpx
import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from backend.game.assets import command
from backend.game.video import tracks
from foxmotion_sdk.client import FoxMotionError
from scripts.sideview_export import export
from scripts.unit_production import LABELS, active_folder, book, read, write
from scripts.unit_video import silence, source_identity


class MatteSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tolerance: int = Field(default=70, ge=0, le=255)
    softness: int = Field(default=45, ge=1, le=255)
    border_only: bool = False
    clean_magenta_glow: bool = False


def select_frames(raw, action, loop):
    """Select original frame indices. Keep source time, with a stride of about 12 fps."""
    info = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "frame=best_effort_timestamp_time",
                "-of",
                "json",
                str(raw),
            ]
        )
    )
    pts = np.asarray([float(f["best_effort_timestamp_time"]) for f in info["frames"]])
    if not len(pts):
        raise ValueError("原片没有帧")
    fps = 1 / np.median(np.diff(pts)) if len(pts) > 1 else 12
    buf = command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(raw),
            "-vf",
            "scale=96:56",
            "-vsync",
            "0",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )
    rgb = np.frombuffer(buf, dtype=np.uint8).reshape(-1, 56, 96, 3)
    if len(rgb) != len(pts):
        raise ValueError("FFmpeg 解码帧数与时间戳不一致")
    plate = np.median(rgb[0, 0], axis=0)
    features = []
    for row in rgb:
        mask = np.max(np.abs(row.astype(float) - plate), axis=2) > 65
        y, x = np.where(mask)
        cut = np.zeros_like(row)
        if len(x):
            centre = int(np.median(x)) if action == "walk" else 48
            dst_x = x + 48 - centre
            keep = (dst_x >= 0) & (dst_x < 96)
            cut[y[keep], dst_x[keep]] = row[y[keep], x[keep]]
        features.append(
            np.asarray(
                Image.fromarray(cut).resize((32, 24), Image.Resampling.BOX),
                dtype=np.float32,
            )
            / 255
        )
    features = np.asarray(features)
    first, last = 0, len(pts) - 1
    if loop and len(pts) > round(fps) + 3:
        minimum = max(4, round(fps * (0.76 if action == "walk" else 1.0)))
        maximum = (
            len(pts) - 1 if action != "walk" else min(len(pts) - 1, round(fps * 1.75))
        )
        costs = []
        for i in range(len(pts) - minimum - 1):
            diff = np.abs(features - features[i])
            if action == "walk":
                diff = diff[:, 10:]
            dist = diff.mean(axis=(1, 2, 3))
            for j in range(i + minimum, min(i + maximum + 1, len(pts) - 1)):
                amplitude = float(dist[i:j].max())
                neighbor = np.abs(features[j + 1] - features[i + 1]).mean()
                if amplitude > 0.008:
                    costs.append(
                        (
                            (float(dist[j]) + 0.35 * float(neighbor))
                            / (amplitude + 0.015),
                            i,
                            j - 1,
                        )
                    )
        if costs:
            _, first, last = min(costs)
    step = max(1, round(fps / 12), int(np.ceil((last - first + 1) / 126)))
    frames = sorted({*range(first, last + 1, step), last})
    motion = (
        float(np.abs(features[1:] - features[:-1]).mean()) if len(features) > 1 else 0
    )
    return frames, {
        "raw_frames": len(pts),
        "fps": round(float(fps), 3),
        "selected": [first, last],
        "mean_motion": round(motion, 5),
        "border_rgb": plate.astype(int).tolist(),
    }


def verify_export(folder, action, frames):
    warnings = []
    for side in ("right", "left"):
        d = folder / f"{action}-{side}"
        meta = read(d / "animation.json")
        pngs = sorted((d / "frames").glob("frame_*.png"))
        if (
            meta["source_frames"] != frames
            or meta["frame_count"] != len(frames)
            or len(pngs) != len(frames)
        ):
            raise ValueError("PNG 帧数或源帧不匹配")
        duration = 0
        with Image.open(d / "preview.gif") as gif:
            for j in range(gif.n_frames):
                gif.seek(j)
                duration += gif.info.get("duration", 0)
        if abs(duration - sum(meta["frame_durations_ms"])) > 10:
            raise ValueError("GIF 与源时间轴不符")
    right = folder / f"{action}-right"
    left = folder / f"{action}-left"
    for i in range(len(frames)):
        name = f"frames/frame_{i:03d}.png"
        with Image.open(right / name) as a, Image.open(left / name) as b:
            if a.mode != "RGBA" or b.mode != "RGBA":
                raise ValueError("需要 RGBA 图像")
            if a.size != b.size or ImageOps.mirror(a).tobytes() != b.tobytes():
                raise ValueError("左右方向像素不匹配")
            if a.getchannel("A").getextrema() != (0, 255):
                warnings.append("透明通道异常")
    return sorted(set(warnings))


def verify_book(root):
    _, units, _ = book(root)
    rows = []
    for u in units:
        for k in u.actions:
            folder = active_folder(root / u.name / LABELS[k])
            meta = read(folder / f"{k}-right/animation.json")
            record = next(
                read(folder / n)
                for n in ("生成记录.json", "复用核对.json")
                if (folder / n).exists()
            )
            if source_identity(folder) != record["source_sha256"]:
                raise ValueError(f"原片校验失败 {u.name}/{k}")
            if tracks(folder / "model-original-right.mp4") != ["video"]:
                raise ValueError(f"音轨检查失败 {u.name}/{k}")
            warnings = verify_export(folder, k, meta["source_frames"])
            rows.append(
                {
                    "unit": u.id,
                    "action": k,
                    "frames_per_direction": meta["frame_count"],
                    "duration_ms": sum(meta["frame_durations_ms"]),
                    "warnings": warnings,
                }
            )
    write(
        root / "_生产/导出校验.json",
        {
            "actions": len(rows),
            "png_count": 2 * sum(x["frames_per_direction"] for x in rows),
            "gif_count": 2 * len(rows),
            "checks": [
                "原片溯源",
                "仅视频轨",
                "双向RGBA逐帧像素镜像",
                "帧数",
                "GIF时间轴",
            ],
            "items": rows,
        },
    )
    return len(rows)


def archive(root, u, k, client, item, target=None):
    directory = root / u.name
    target = target or directory / LABELS[k]
    archive_clip(directory, target, k, u.actions[k].loop, client, item)


def archive_clip(directory, target, k, loop, client, item):
    if target.exists():
        proof = target / "生成记录.json"
        if proof.is_file() and read(proof).get("job_id") == item["job_id"]:
            return
        raise FileExistsError(f"动作目录已存在，无法替换 {target}")
    with TemporaryDirectory(dir=directory) as temp:
        stage = Path(temp)
        raw = stage / "source.mp4"
        client.original(item["job_id"], raw)
        frames, analysis = select_frames(raw, k, loop)
        red, green, blue = analysis["border_rgb"]
        package = stage / "package"
        settings = directory / "导出设置.json"
        matte = MatteSettings.model_validate(
            read(settings) if settings.exists() else {}
        )
        export(
            raw,
            package,
            k,
            frames[0],
            frames[-1],
            job_id=item["job_id"],
            keyframes=frames,
            clean_magenta_glow=min(red, blue) - green > 52 and matte.clean_magenta_glow,
            tolerance=matte.tolerance,
            softness=matte.softness,
            border_only=matte.border_only,
            loop=loop,
        )
        warnings = verify_export(package, k, frames)
        if analysis["mean_motion"] < 0.001:
            warnings.append("运动幅度小，请核对动作")
        write(
            package / "生成记录.json",
            {
                **item,
                "technical_warnings": sorted(set(warnings)),
                "analysis": analysis,
                "status": "候选待审",
                "left": "mirror",
                "source_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
            },
        )
        silence(package)
        package.rename(target)


def collect(root, client, only, poll):
    _, all_units, _ = book(root)
    units = [u for u in all_units if not only or u.id in only]
    if not units or any(
        not (root / u.name / "任务回执.json").exists()
        and not all(
            (root / u.name / LABELS[k] / "复用核对.json").is_file() for k in u.actions
        )
        for u in units
    ):
        raise ValueError("请先提交所选单位，或用 --units 指定已提交单位")
    failures = {}
    while units:
        pending = []
        for u in units:
            folder = root / u.name
            receipt = folder / "任务回执.json"
            if not receipt.exists():
                continue
            rec = read(receipt)
            try:
                state = client.batch(rec["batch_id"])
            except (httpx.TransportError, httpx.TimeoutException):
                pending.append(u)
                continue
            write(folder / "队列状态.json", state)
            tasks = {t["job_id"]: t for t in state["tasks"]}
            waiting = False
            for k, item in rec["actions"].items():
                row = tasks[item["job_id"]]
                if row["status"] == "completed":
                    try:
                        archive(root, u, k, client, item)
                    except httpx.TransportError:
                        waiting = True
                        continue
                    except (OSError, ValueError, RuntimeError, FoxMotionError) as exc:
                        failures[(u.id, k)] = str(exc)
                    else:
                        failures.pop((u.id, k), None)
                elif row["status"] in ("queued", "running"):
                    waiting = True
                else:
                    failures[(u.id, k)] = f"{row['status']} {row.get('error_message')}"
            waiting |= any(
                row.get("asset_status") in ("queued", "running")
                for row in state["tasks"]
            )
            if waiting and (
                state.get("paused")
                or state.get("status") in ("paused", "budget_exhausted")
            ):
                failures[(u.id, "batch")] = "批次暂停或预算耗尽"
                waiting = False
            if waiting:
                pending.append(u)
        report(root)
        units = pending
        if units:
            time.sleep(poll)
    from scripts.unit_review import handoff

    handoff(root)
    report(root)
    if failures:
        raise RuntimeError("\n".join(f"{u}/{k}: {v}" for (u, k), v in failures.items()))


def report(root):
    root = root.resolve()
    cfg, units, _ = book(root)
    stats = {"slots": 0, "reused": 0, "generated": 0, "pending": 0, "excluded": 0}
    sections = []
    for u in units:
        items = []
        for k, label in LABELS.items():
            if k in u.excluded:
                stats["excluded"] += 1
                items.append(
                    f"<li>{label} · 不适用 · {html.escape(u.excluded[k])}</li>"
                )
                continue
            stats["slots"] += 1
            base = root / u.name / label
            folder = active_folder(base)
            reused = (folder / "复用核对.json").exists()
            generated = (folder / "生成记录.json").exists()
            status = "已核对复用" if reused else "新候选" if generated else "待归档"
            if (folder / "设计复核.json").is_file():
                status = read(folder / "设计复核.json")["verdict"]
            stats["reused" if reused else "generated" if generated else "pending"] += 1
            if not (reused or generated):
                items.append(f"<li>{label} · {status}</li>")
                continue
            ref = quote(folder.relative_to(root).as_posix() + "/")
            links = [f'<a href="{ref}model-original-right.mp4">原片</a>']
            if (folder / "设计复核.json").exists():
                links.append(f'<a href="{ref}设计复核.json">核对意见</a>')
            if (folder / "审片联系图.jpg").exists():
                links.append(f'<a href="{ref}审片联系图.jpg">联系图</a>')
            for side, zh in (("right", "右"), ("left", "左")):
                d = ref + f"{k}-{side}/"
                links.extend(
                    [
                        f'<a href="{d}preview.gif">{zh} GIF</a>',
                        f'<a href="{d}frames/">{zh} PNG</a>',
                    ]
                )
            others = [base, *sorted((base / "版本").glob("v*/成品"))]
            for other in others:
                if other != folder and (other / "model-original-right.mp4").is_file():
                    name = "初版" if other == base else other.parent.name
                    alt = quote(other.relative_to(root).as_posix() + "/")
                    links.append(
                        f'<a href="{alt}{k}-right/preview.gif">{html.escape(name)} GIF 对照</a>'
                    )
            items.append(f"<li>{label} · {status} · " + " · ".join(links) + "</li>")
        gallery = root / u.name / "动作总览.jpg"
        title = (
            f'<a href="{quote(u.name)}/动作总览.jpg">{html.escape(u.name)}</a>'
            if gallery.exists()
            else html.escape(u.name)
        )
        sections.append(
            f"<section><h2>{u.id} {title}</h2><ul>" + "".join(items) + "</ul></section>"
        )
    write(root / "_生产/覆盖统计.json", stats)
    page = (
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>单位动画审片</title><style>body{max-width:1100px;margin:32px auto;padding:0 20px;background:#202932;color:#eaf0f3;font:16px/1.65 system-ui}a{color:#83ddd3}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(350px,1fr));gap:10px 28px}h2{font-size:18px}section{border-top:1px solid #5c6973}ul{padding-left:18px}</style>"
        f"<h1>{html.escape(cfg['project'])}</h1><p>适用 {stats['slots']} · 复用 {stats['reused']} · 新候选 {stats['generated']} · 待归档 {stats['pending']}。左向由右向整帧镜像。正式美术验收由人工完成。</p><main>"
        + "".join(sections)
        + "</main>"
    )
    with NamedTemporaryFile(
        "w", dir=root / "_生产", encoding="utf8", delete=False
    ) as temp:
        temp.write(page)
    os.replace(temp.name, root / "index.html")
    return stats
