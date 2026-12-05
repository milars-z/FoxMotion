import hashlib
from uuid import UUID

import pytest
from PIL import Image

from backend.game.assets import command
from backend.game.video import disconnect_audio, tracks
from foxmotion_sdk.models import Receipt
from scripts.unit_production import active_folder, prepare, read, reuse, submit, write
from scripts.unit_results import collect, report, verify_book
from scripts.unit_retake import MatteRevision, Revision, rekey, retake, select
from scripts.unit_review import Decision, handoff, review
from scripts.unit_video import checksum, silence, source_identity, video_packets


class Service:
    def __init__(self, raw):
        self.raw = raw
        self.calls = []
        self.interrupt = True

    def create_project(self, *args):
        return UUID(int=1)

    def create_character(self, *args):
        return UUID(int=2)

    def upload(self, *args):
        return UUID(int=3)

    def submit(self, batch, key):
        self.calls.append((batch.model_dump(mode="json"), key))
        if self.interrupt:
            self.interrupt = False
            raise ConnectionError("response lost")
        return Receipt(
            batch_id=UUID(int=4),
            tasks=[{"job_id": UUID(int=5), "asset_id": UUID(int=6)}],
        )

    def batch(self, bid):
        return {
            "status": "completed",
            "tasks": [{"job_id": str(UUID(int=5)), "status": "completed"}],
        }

    def original(self, jid, target):
        target.write_bytes(self.raw)

    def wait(self, bid, timeout):
        return self.batch(bid)


def spec(root):
    (root / "册.md").write_text("## F01 · 试验员\n\n- **退场**　先跪后倒。\n", "utf8")
    ref = root / "试验员/参考/原画.png"
    ref.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64), "teal").save(ref)
    u = {
        "id": "F01",
        "name": "试验员",
        "props": "short coat",
        "reference": "参考/原画.png",
        "actions": {
            "death": {
                "brief": "Falls, rests on ground.",
                "sections": [0],
                "duration": 2,
                "resolution": "608x352",
                "loop": False,
            }
        },
        "excluded": dict.fromkeys(["walk", "attack", "skill", "idle"], "fixture"),
    }
    write(
        root / "_生产/编排.json",
        {"schema": 1, "project": "test", "design": "册.md", "units": [u]},
    )
    return u


def test_unit_batch_replay_archive_and_review(tmp_path):
    spec(tmp_path)
    clip = tmp_path / "test.mp4"
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=magenta:s=80x64:r=24:d=0.5,drawbox=x=20:y=15:w=23:h=40:color=green:t=fill",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ]
    )
    api = Service(clip.read_bytes())
    with pytest.raises(ConnectionError):
        submit(tmp_path, api, None, 0.1)
    submit(tmp_path, api, None, 0.6)
    assert api.calls[0] == api.calls[1]
    submit(tmp_path, api, None, 0.1)
    assert len(api.calls) == 2
    collect(tmp_path, api, None, 1)
    collect(tmp_path, api, None, 1)
    folder = tmp_path / "试验员/死亡"
    assert (folder / "model-original-right.mp4").read_bytes() == api.raw
    assert not read(folder / "death-right/animation.json")["loop"]
    assert report(tmp_path)["generated"] == 1
    assert handoff(tmp_path) == 1
    decision = Decision(
        unit="F01",
        action="death",
        reviewer="mock",
        source_sha256=hashlib.sha256(api.raw).hexdigest(),
        verdict="待人工判断",
        observations="道具形状需人工确认",
        events=[{"name": "末姿", "source_frame": 0}],
    )
    review(tmp_path, decision)
    assert read(folder / "设计复核.json")["formal_approval"] is False
    assert read(folder / "设计复核.json")["events"][0]["game_time_ms"] == 0
    with pytest.raises(ValueError, match="不同版本"):
        review(tmp_path, decision.model_copy(update={"source_sha256": "1" * 64}))
    with pytest.raises(ValueError, match="适用动作"):
        reuse(tmp_path, "F01", "attack", folder, "错配")

    mat = MatteRevision(
        unit="F01",
        action="death",
        version="v2",
        source_sha256=decision.source_sha256,
        tolerance=15,
        softness=22,
    )
    rekey(tmp_path, mat)
    assert active_folder(folder) == folder
    select(tmp_path, mat, "双底色对照")
    revised = active_folder(folder)
    assert (
        read(revised / "death-right/animation.json")["source_frames"]
        == read(folder / "death-right/animation.json")["source_frames"]
    )
    assert read(revised / "death-right/animation.json")["tolerance"] == 15
    assert (revised / "model-original-right.mp4").read_bytes() == api.raw
    assert handoff(tmp_path) == 1
    assert read(tmp_path / "_生产/审片交接.json")["entries"][0]["decision"] is None
    with pytest.raises(ValueError, match="不同版本的导出"):
        review(tmp_path, decision)
    assert report(tmp_path)["generated"] == 1
    assert "初版 GIF" in (tmp_path / "index.html").read_text("utf8")
    with pytest.raises(ValueError, match="版本号已占用"):
        rekey(tmp_path, mat.model_copy(update={"tolerance": 20}))

    variant = Revision(
        unit="F01",
        action="death",
        version="v3",
        source_sha256=decision.source_sha256,
        instruction="Keep the weapon rigid until landing.",
        references=["参考/原画.png"],
        seed=75,
    )
    api.interrupt = True
    with pytest.raises(ConnectionError):
        retake(tmp_path, api, variant, 0.08)
    retake(tmp_path, api, variant, 0.08)
    assert api.calls[-1] == api.calls[-2]
    assert len(api.calls[-1][0]["tasks"]) == 1
    select(tmp_path, variant, "叠图核对")
    retake(tmp_path, api, variant, 0.08)
    assert len(api.calls) == 4
    assert active_folder(folder) == folder / "版本/v3/成品"
    assert verify_book(tmp_path) == 1
    assert read(tmp_path / "_生产/导出校验.json")["gif_count"] == 2


def test_design_link_and_source_path_validation(tmp_path):
    spec(tmp_path)
    config = tmp_path / "_生产/编排.json"
    data = read(config)
    data["units"][0]["actions"]["death"]["sections"] = [4]
    write(config, data)
    with pytest.raises(ValueError, match="条目"):
        prepare(tmp_path)
    data["units"][0]["actions"]["death"]["sections"] = [0]
    data["units"][0]["reference"] = "../other.png"
    write(config, data)
    with pytest.raises(ValueError, match="越界"):
        prepare(tmp_path)


def test_silent_archive_preserves_packets_and_timestamps(tmp_path):
    path = tmp_path / "model-original-right.mp4"
    command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x48:r=24:d=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.5",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    before, packets = checksum(path), video_packets(path)
    assert "audio" in tracks(path)
    assert silence(tmp_path)
    assert tracks(path) == ["video"] and video_packets(path) == packets
    assert source_identity(tmp_path) == before
    assert (tmp_path / "source.sha256").read_text().strip() == checksum(path)
    assert not silence(tmp_path)
    path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="校验"):
        source_identity(tmp_path)


def test_game_audio_decode_is_unreachable_from_ref2va_output():
    from pathlib import Path

    graph = read(Path("deploy/runpod/workflows/ref2va_turbo.reference.base.api.json"))

    def ancestors(key):
        kinds = {graph[key]["class_type"]}
        for source in graph[key]["inputs"].values():
            if isinstance(source, list):
                kinds.update(ancestors(source[0]))
        return kinds

    output = next(k for k, node in graph.items() if node["class_type"] == "SaveVideo")
    assert "VAEDecodeAudio" in ancestors(output)
    disconnect_audio(graph)
    assert "VAEDecodeAudio" not in ancestors(output)
    assert {
        "VAEDecode",
        "MiniMaxH3ReferenceToVideo",
        "SamplerCustomAdvanced",
    } <= ancestors(output)
