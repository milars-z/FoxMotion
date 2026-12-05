"""Publish silent gameplay MP4s while retaining the production video's identity."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.game.assets import command
from backend.game.video import copy_silent, tracks
from scripts.unit_production import LABELS, book, read, write


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_identity(folder):
    value = checksum(folder / "model-original-right.mp4")
    path = folder / "音轨记录.json"
    if not path.exists():
        return value
    rec = read(path)
    if value not in (rec["video_sha256"], rec["upstream_sha256"]):
        raise ValueError("静音原片的校验值不符")
    return rec["upstream_sha256"]


def video_packets(path):
    # Check the compressed pictures and their display/decode times, without re-encoding.
    return command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_packets",
            "-show_entries",
            "packet=pts_time,dts_time,duration_time,size,data_hash",
            "-show_data_hash",
            "sha256",
            "-of",
            "csv=p=0",
            str(path),
        ]
    )


def silence(folder):
    original = folder / "model-original-right.mp4"
    sidecar = folder / "音轨记录.json"
    present = checksum(original)
    identity = source_identity(folder) if sidecar.exists() else present
    proof = folder / "source.sha256"
    if "audio" not in tracks(original):
        if sidecar.exists() and present != read(sidecar)["video_sha256"]:
            raise ValueError("静音文件与已记录版本不符")
        if not proof.exists() or proof.read_text().strip() != present:
            proof.write_text(present + "\n", encoding="ascii")
        return False
    with TemporaryDirectory(dir=folder) as tmp:
        result = Path(tmp) / "silent.mp4"
        copy_silent(original, result)
        if tracks(result) != ["video"] or video_packets(result) != video_packets(
            original
        ):
            raise ValueError("静音封装后的视频数据或时间轴不一致")
        silent_hash = checksum(result)
        write(
            sidecar,
            {
                "upstream_sha256": identity,
                "video_sha256": silent_hash,
                "bytes_saved": original.stat().st_size - result.stat().st_size,
                "method": "video stream copy",
                "packet_hashes_and_timing_verified": True,
            },
        )
        os.replace(result, original)
        proof.write_text(silent_hash + "\n", encoding="ascii")
    return True


def silence_book(root):
    _, units, _ = book(root)
    total = changed = 0
    for unit in units:
        for action in unit.actions:
            base = root / unit.name / LABELS[action]
            for folder in [base, *sorted((base / "版本").glob("v*/成品"))]:
                if (folder / "model-original-right.mp4").is_file():
                    changed += silence(folder)
                    total += 1
    return {"videos": total, "newly_silenced": changed}
