"""Mute game footage without changing its pictures or presentation clock."""

import json
import shutil

from backend.game.assets import command


def disconnect_audio(graph):
    # ComfyUI only executes ancestors of output nodes. Keep joint AV conditioning
    # and the reference encoder intact while skipping final waveform decoding.
    for node in graph.values():
        if node["class_type"] == "CreateVideo":
            node["inputs"].pop("audio", None)


def tracks(path):
    data = json.loads(
        command(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    return [s["codec_type"] for s in data["streams"]]


def copy_silent(source, dest):
    if "audio" not in tracks(source):
        shutil.copyfile(source, dest)
        return
    options = ["-movflags", "+faststart"] if dest.suffix.lower() == ".mp4" else []
    command(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-c:v",
            "copy",
            "-an",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            *options,
            str(dest),
        ]
    )
