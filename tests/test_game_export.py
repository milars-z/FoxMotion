import os
import shutil
import subprocess
from zipfile import ZipFile

import pytest
from conftest import request_data, submit

from backend.game.assets import Recipe, process
from backend.game.export import package
from backend.game.queue import claim, enqueue, render
from backend.worker import Worker
from deploy.runpod import snapshot


def test_godot_playback(tmp_path, video):
    godot = (
        os.environ.get("GODOT_BIN") or shutil.which("godot4") or shutil.which("godot")
    )
    if not godot:
        pytest.skip("Set GODOT_BIN to a Godot 4 executable for headless import")
    source = tmp_path / "test.mp4"
    source.write_bytes(video)
    tmp = tmp_path / "render"
    tmp.mkdir()
    meta = process(
        source,
        Recipe(
            count=3,
            width=48,
            key=None,
            loop=False,
            fps=10,
            durations=[100, 200, 100],
            events={1: "命中"},
        ),
        tmp,
        {},
    )
    package(tmp, meta, source)
    project = tmp_path / "project"
    folder = project / "actors" / "mage"
    folder.mkdir(parents=True)
    with ZipFile(tmp / "asset.zip") as z:
        for name in (
            "sprite_sheet.png",
            "sprite_frames.tres",
            "events.gd",
            "animation.tscn",
        ):
            z.extract(name, folder)
    (project / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="FoxMotion test"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
    )
    (project / "verify.gd").write_text(
        """extends SceneTree
var hit := false
func _initialize():
    call_deferred("verify")
func verify():
    var actor = load("res://actors/mage/animation.tscn").instantiate()
    root.add_child(actor)
    var frames: SpriteFrames = actor.sprite_frames
    if frames.get_frame_count("idle") != 3 or frames.get_frame_duration("idle",1) != 2.0:
        quit(2)
        return
    if frames.get_frame_texture("idle", 2).region != Rect2(0,48,48,48) or actor.offset != Vector2(-24,-48):
        quit(3)
        return
    actor.animation_event.connect(func(event): hit = event == "命中")
    actor.play("idle")
    await create_timer(0.8).timeout
    if hit and actor.frame == 2 and not actor.is_playing():
        print("FOXMOTION_PLAYBACK_OK")
        quit(0)
    else:
        quit(4)
""",
        encoding="utf8",
    )
    for args in (["--editor", "--import"], ["--script", "verify.gd"]):
        result = subprocess.run(
            [godot, "--headless", "--path", str(project), *args],
            capture_output=True,
            check=False,
            timeout=45,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    assert b"FOXMOTION_PLAYBACK_OK" in result.stdout


def test_snapshot_restores_asset(cfg, client, tmp_path):
    import asyncio

    cfg.result_dir = tmp_path / "volume" / "outputs"
    cfg.result_dir.mkdir(parents=True)
    key = submit(client, request_data()).json()["job_id"]
    worker = Worker(cfg)
    asyncio.run(worker.execute(worker.store.claim()))
    with worker.store.connection(True) as db:
        asset = enqueue(db, key, Recipe(width=32, count=3))
    render(cfg, worker.store, claim(worker.store))
    backups = tmp_path / "backups"
    backups.mkdir()
    stamp = snapshot.backup(cfg.data_dir, backups)
    restored = tmp_path / "restored"
    assert snapshot.restore(restored, backups, cfg.result_dir, stamp) == 0
    assert (restored / "game" / asset / "asset.zip").read_bytes() == (
        cfg.data_dir / "game" / asset / "asset.zip"
    ).read_bytes()
