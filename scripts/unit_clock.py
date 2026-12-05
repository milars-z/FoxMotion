"""Retime exported poses to explicit gameplay cues without changing the source MP4."""

import itertools
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from backend.game.matting import save_gif
from scripts.sideview_export import export
from scripts.unit_production import digest, inside, read, write
from scripts.unit_review import make_sheet
from scripts.unit_video import source_identity


def durations(meta, marks):
    frames = meta["source_frames"]
    old = meta.get("source_frame_durations_ms", meta["frame_durations_ms"])
    times = [0]
    for ms in old:
        times.append(times[-1] + ms)
    anchors = [(0, 0)]
    for frame, ms in marks:
        idx = len(frames) if frame == "end" else frames.index(frame)
        if idx == 0 and ms == 0:
            continue
        if idx <= anchors[-1][0] or ms <= anchors[-1][1]:
            raise ValueError("时间锚点必须递增")
        anchors.append((idx, ms))
    if anchors[-1][0] != len(frames):
        i, ms = anchors[-1]
        anchors.append((len(frames), ms + times[-1] - times[i]))
    out = []
    for (a, start), (b, end) in itertools.pairwise(anchors):
        edges = [
            round(start + (times[i] - times[a]) * (end - start) / (times[b] - times[a]))
            for i in range(a, b + 1)
        ]
        out.extend(hi - lo for lo, hi in itertools.pairwise(edges))
    if min(out) < 10:
        raise ValueError("动作时间不足以稳定输出 GIF")
    return out


def set_clock(folder, kind, spec):
    if source_identity(folder) != spec["source_sha256"]:
        raise ValueError("时间单对应不同原片")
    for direction in ("right", "left"):
        path = folder / f"{kind}-{direction}"
        meta = read(path / "animation.json")
        clock = durations(meta, spec.get("anchors", []))
        cues = []
        for frame, name in spec.get("events", []):
            idx = meta["source_frames"].index(frame)
            cues.append(
                {
                    "name": name,
                    "source_frame": frame,
                    "export_index": idx,
                    "game_time_ms": sum(clock[:idx]),
                }
            )
        original = meta.get("source_frame_durations_ms", meta["frame_durations_ms"])
        if meta["frame_durations_ms"] != clock:
            images = []
            for i in range(len(clock)):
                with Image.open(path / f"frames/frame_{i:03}.png") as im:
                    images.append(im.copy())
            with TemporaryDirectory(dir=path) as tmp:
                staged = Path(tmp) / "preview.gif"
                save_gif(staged, images, clock, True)
                staged.replace(path / "preview.gif")
        meta.update(
            source_frame_durations_ms=original, frame_durations_ms=clock, events=cues
        )
        write(path / "animation.json", meta)
    write(folder / "事件与时序.json", spec)


def derive_clock(root, u, clip, spec):
    previous = inside(root / u.name, clip.previous)
    target = root / u.name / "V2" / clip.title
    if target.exists():
        if read(target / "生成记录.json")["source_sha256"] != source_identity(previous):
            raise ValueError("已有导出的原片与当前修订不一致")
        set_clock(target, clip.kind, spec)
        return
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "package"
        stage.mkdir()
        for d in ("right", "left"):
            n = f"{clip.kind}-{d}"
            shutil.copytree(previous / n, stage / n)
        for n in ("model-original-right.mp4", "source.sha256", "音轨记录.json"):
            if (previous / n).exists():
                shutil.copy2(previous / n, stage / n)
        raw = next(
            read(previous / n)
            for n in ("生成记录.json", "复用核对.json")
            if (previous / n).exists()
        )
        write(
            stage / "生成记录.json",
            {**raw, "edit": "源姿势重新定时", "previous": clip.previous},
        )
        set_clock(stage, clip.kind, spec)
        make_sheet(stage, clip.kind, inside(root / u.name, u.original))
        stage.rename(target)


def refine_edges(root, u, clip, settings):
    base = root / u.name / "V2" / clip.title
    rec = read(base / "生成记录.json")
    if source_identity(base) != rec["source_sha256"]:
        raise ValueError("原片校验失败")
    target = base / "修边" / digest(settings)[:12]
    if not target.exists():
        meta = read(base / f"{clip.kind}-right/animation.json")
        frames = meta["source_frames"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "package"
            export(
                base / "model-original-right.mp4",
                stage,
                clip.kind,
                frames[0],
                frames[-1],
                keyframes=frames,
                loop=clip.loop,
                job_id=rec.get("job_id"),
                **settings,
            )
            if (base / "音轨记录.json").exists():
                shutil.copy2(base / "音轨记录.json", stage)
            write(stage / "生成记录.json", {**rec, "matte_revision": settings})
            make_sheet(stage, clip.kind, inside(root / u.name, u.original))
            stage.rename(target)
    write(
        base / "当前导出.json",
        {
            "directory": target.relative_to(base).as_posix(),
            "source_sha256": rec["source_sha256"],
        },
    )
