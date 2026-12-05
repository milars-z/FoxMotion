import hashlib

import pytest
from PIL import Image

from scripts.unit_clock import durations
from scripts.unit_edition import load_cards, location
from scripts.unit_fringe import remove_spill
from scripts.unit_production import read, write


def fixture(root):
    doc = root / "设计.md"
    doc.write_text("### F01 · 工匠\n\n**制作 2 条**　建成 ／ 出画\n", encoding="utf8")
    folder = root / "工匠"
    folder.mkdir()
    Image.new("RGB", (8, 8), "teal").save(folder / "art.png")
    clips = [
        {
            "title": name,
            "kind": "skill",
            "operation": "render",
            "reason": "固定工坊",
            "prompt": "print",
        }
        for name in ["建成", "出画"]
    ]
    manifest = root / "_生产/V2/编排.json"
    write(
        manifest,
        {
            "design": doc.name,
            "design_sha256": hashlib.sha256(doc.read_bytes()).hexdigest(),
            "project": "smoke",
            "units": [
                {
                    "id": "F01",
                    "name": folder.name,
                    "props": "pen",
                    "reference": "art.png",
                    "original": "art.png",
                    "clips": clips,
                }
            ],
        },
    )
    return doc, manifest


def test_named_clips_preserve_order_and_hash(tmp_path):
    doc, manifest = fixture(tmp_path)
    _, units = load_cards(tmp_path)
    u = units[0]
    assert location(tmp_path, u, u.clips[1]) == tmp_path / "工匠/V2/出画"
    cfg = read(manifest)
    cfg["units"][0]["clips"].reverse()
    write(manifest, cfg)
    with pytest.raises(ValueError, match="顺序"):
        load_cards(tmp_path)
    doc.write_text("### F01 · 工匠\n", encoding="utf8")
    with pytest.raises(ValueError, match="设计稿已改变"):
        load_cards(tmp_path)
    cfg["design_sha256"] = hashlib.sha256(doc.read_bytes()).hexdigest()
    write(manifest, cfg)
    with pytest.raises(ValueError, match="动作名"):
        load_cards(tmp_path)


def test_clock_exact_condition_and_source_replay():
    meta = {
        "source_frames": [0, 2, 4, 6, 8],
        "frame_durations_ms": [41, 42, 42, 42, 41],
    }
    timeline = durations(meta, [[2, 450], [6, 1450]])
    assert timeline[0] == 450
    assert sum(timeline[1:3]) == 1000
    assert (
        durations(
            {
                **meta,
                "source_frame_durations_ms": meta["frame_durations_ms"],
                "frame_durations_ms": timeline,
            },
            [[2, 450], [6, 1450]],
        )
        == timeline
    )
    with pytest.raises(ValueError):
        durations(meta, [[2, 4]])
    with pytest.raises(ValueError):
        durations(meta, [[4, 500], [2, 700]])


def test_spill_cleanup_preserves_white_gold_and_opaque_interior():
    im = Image.new("RGBA", (24, 24))
    for xy, color in [
        ((3, 3), (185, 0, 170, 255)),
        ((4, 3), (249, 240, 230, 255)),
        ((5, 3), (242, 180, 60, 255)),
    ]:
        im.putpixel(xy, color)
    for x in range(8, 22):
        for y in range(8, 22):
            im.putpixel((x, y), (190, 0, 165, 255))
    clean = remove_spill(im)
    assert clean.getpixel((3, 3))[3] == 0
    for p in [(4, 3), (5, 3), (15, 15)]:
        assert clean.getpixel(p) == im.getpixel(p)


def test_inner_matte_stops_at_occlusion_and_preserves_armor_glint():
    import numpy as np

    from scripts.unit_white_matte import hole_coverage, sprite_patch, tracked_window

    size = (48, 32)
    track = {
        "keys": {
            "0": [(1, 3), (36, 3), (36, 26), (1, 26)],
            "2": [(5, 3), (40, 3), (40, 26), (5, 26)],
        }
    }
    assert tracked_window(size, track, 3, (0, 0, *size), size) is None
    window = tracked_window(size, track, 1, (0, 0, *size), size)
    rgb = np.full((32, 48, 3), 70, dtype=np.uint8)
    rgb[9:22, 8:17] = 250
    rgb[14:16, 30:32] = 250
    rgb[14:18, 41:45] = 250
    box, coverage = hole_coverage(rgb, window, np.array([203, 6, 134]))
    mask = np.zeros(rgb.shape[:2])
    x, y, r, b = box
    mask[y:b, x:r] = coverage
    fixed = sprite_patch(Image.fromarray(rgb).convert("RGBA"), mask)
    assert fixed.getpixel((12, 15))[3] == 0
    for p in ((30, 15), (42, 16)):
        assert fixed.getpixel(p) == (250, 250, 250, 255)


def test_publish_named_edition_preserves_old_gallery_and_checks_feedback(tmp_path):
    from backend.game.assets import command
    from scripts.sideview_export import export
    from scripts.unit_composite import save_layer
    from scripts.unit_gallery import publish
    from scripts.unit_video import checksum

    fixture(tmp_path)
    raw = tmp_path / "raw.mp4"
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
            str(raw),
        ]
    )
    _, units = load_cards(tmp_path)
    u = units[0]
    for c in u.clips:
        dest = location(tmp_path, u, c)
        export(raw, dest, c.kind, 0, 3, size=32)
        write(dest / "生成记录.json", {"source_sha256": checksum(raw)})
        write(
            dest / "V2复核.json",
            {
                "source_sha256": checksum(raw),
                "package": dest.relative_to(tmp_path).as_posix(),
                "verdict": "已核对候选",
            },
        )
    extras = dest / "分支与叠加"
    layer = save_layer(
        extras, "测试层", [Image.new("RGBA", (32, 32), "teal")], [400], False
    )
    write(extras / "索引.json", {"previews": [layer]})
    (tmp_path / "index.html").write_text("previous", "utf8")
    result = publish(tmp_path, verify=True, promote=True)
    assert result["render"] == 2 and result["extra_clips"] == 1
    assert (tmp_path / "index-v1.html").read_text("utf8") == "previous"
    handoff = read(tmp_path / "_生产/V2/审片交接.json")
    assert handoff["verified"] and len(handoff["clips"]) == 2
    write(
        dest / "V2复核.json",
        {
            "source_sha256": "0" * 64,
            "package": dest.relative_to(tmp_path).as_posix(),
            "verdict": "outdated",
        },
    )
    with pytest.raises(ValueError, match="旧候选"):
        publish(tmp_path, verify=True, promote=True)
