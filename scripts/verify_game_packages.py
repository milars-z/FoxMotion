"""Check exported atlas pixels, timing, alpha and optional Godot 4 playback."""

import argparse
import io
import json
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

ENGINE_FILES = (
    "sprite_sheet.png",
    "sprite_frames.tres",
    "animation.tscn",
    "events.gd",
    "animation.json",
)


def verify(path, folder):
    with ZipFile(path) as archive:
        m = json.loads(archive.read("animation.json"))
        atlas = Image.open(io.BytesIO(archive.read("sprite_sheet.png")))
        n = m["frame_count"]
        assert (
            n
            == len(m["frame_rects"])
            == len(m["frame_durations"])
            == len(m["source_times"])
        )
        assert (
            len(m["frame_order"]) == n
            and abs(sum(m["frame_durations"]) / 1000 - m["duration"]) < 1e-6
        )
        assert atlas.mode == "RGBA" and all(0 <= int(i) < n for i in m["events"])
        extrema = []
        for i, (x, y, w, h) in enumerate(m["frame_rects"]):
            frame = Image.open(io.BytesIO(archive.read(f"frames/frame_{i:03d}.png")))
            assert 0 <= x and 0 <= y and x + w <= atlas.width and y + h <= atlas.height
            assert (w, h) == frame.size == (m["frame_width"], m["frame_height"])
            assert (
                frame.mode == "RGBA"
                and frame.tobytes() == atlas.crop((x, y, x + w, y + h)).tobytes()
            )
            extrema.append(frame.getchannel("A").getextrema())
        for name in ENGINE_FILES:
            (folder / name).write_bytes(archive.read(name))
        print(
            path.name,
            n,
            "frames",
            atlas.size,
            "alpha",
            min(a for a, b in extrema),
            max(b for a, b in extrema),
            flush=True,
        )


VERIFY = """extends SceneTree
func _initialize():
    call_deferred("verify")
func verify():
    for folder in DirAccess.get_directories_at("res://"):
        if not folder.begins_with("clip_"):
            continue
        var base = "res://" + folder + "/"
        var m = JSON.parse_string(FileAccess.get_file_as_string(base + "animation.json"))
        var actor = load(base + "animation.tscn").instantiate()
        root.add_child(actor)
        var name = StringName(m.animation_name)
        var frames: SpriteFrames = actor.sprite_frames
        if frames.get_frame_count(name) != int(m.frame_count) or frames.get_animation_loop(name) != m.loop:
            quit(2)
            return
        for i in range(int(m.frame_count)):
            var r = m.frame_rects[i]
            if frames.get_frame_texture(name,i).region != Rect2(r[0],r[1],r[2],r[3]):
                quit(3)
                return
            if not is_equal_approx(frames.get_frame_duration(name,i),m.frame_durations[i]*m.fps/1000):
                quit(4)
                return
        var wanted = -Vector2(m.pivot[0]*m.frame_width,m.pivot[1]*m.frame_height)
        if not actor.offset.is_equal_approx(wanted):
            quit(5)
            return
        var observed = [false]
        actor.frame_changed.connect(func(): observed[0] = true)
        actor.play(name)
        var wait_seconds = max(0.2, m.frame_durations[0]/1000.0 + 0.1)
        await create_timer(wait_seconds).timeout
        if m.frame_count > 1 and not observed[0]:
            quit(6)
            return
        actor.queue_free()
        print("GODOT_PLAYBACK_OK ", folder, " ", name)
    quit(0)
"""


def verify_batch(path, godot):
    with tempfile.TemporaryDirectory() as tmp, ZipFile(path) as bundle:
        root = Path(tmp).resolve()
        assert bundle.testzip() is None
        manifest = json.loads(bundle.read("batch.json"))
        assert manifest["classification"] == "candidate" and manifest["versions"]
        for name in bundle.namelist():
            target = (root / name).resolve()
            if not target.is_relative_to(root):
                raise ValueError("非法包路径")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(name))
        assert (root / "project.godot").is_file()
        for version in manifest["versions"]:
            folder = root / version["directory"]
            assert folder.is_relative_to(root) and (folder / "animation.tscn").is_file()
            meta = json.loads((folder / "animation.json").read_text(encoding="utf8"))
            assert (
                version["asset_id"] == meta["asset_id"]
                and len(list((folder / "frames").glob("*.png"))) == meta["frame_count"]
            )
        if godot:
            for flags in (["--editor", "--import"], ["--quit-after", "5"]):
                run = subprocess.run(
                    [str(godot), "--headless", "--path", tmp, *flags],
                    capture_output=True,
                    timeout=300,
                    check=True,
                )
                if b"ERROR:" in run.stderr:
                    raise RuntimeError(run.stderr.decode("utf8", errors="replace"))
        print("GODOT_BATCH_OK", len(manifest["versions"]), "animations")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("packages", nargs="+", type=Path)
    cli.add_argument("--godot", type=Path)
    args = cli.parse_args()
    clips = []
    for path in args.packages:
        with ZipFile(path) as archive:
            is_batch = "batch.json" in archive.namelist()
        if is_batch:
            verify_batch(path, args.godot)
        else:
            clips.append(path)
    if not clips:
        return
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for i, path in enumerate(clips):
            folder = root / f"clip_{i}"
            folder.mkdir()
            verify(path, folder)
        if args.godot:
            (root / "project.godot").write_text(
                'config_version=5\n[application]\nconfig/name="FoxMotion import"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
            )
            (root / "verify.gd").write_text(VERIFY, encoding="utf8")
            for flags in (["--editor", "--import"], ["--script", "verify.gd"]):
                result = subprocess.run(
                    [str(args.godot), "--headless", "--path", temp, *flags],
                    check=True,
                    capture_output=True,
                    timeout=300,
                )
            assert result.stdout.count(b"GODOT_PLAYBACK_OK") == len(clips)
            print(result.stdout.decode("utf8", errors="replace"))


if __name__ == "__main__":
    main()
