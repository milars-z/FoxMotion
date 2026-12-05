import json
from uuid import UUID

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageOps

from backend.game.assets import command
from foxmotion_sdk.manifest import submit_manifest
from foxmotion_sdk.models import Recipe
from scripts.sideview_export import export, keyed_frame


class Library:
    def __init__(self):
        self.uploaded = []
        self.projects = []

    def create_project(self, project, key):
        self.projects.append(project)
        return UUID(int=1)

    def create_character(self, project, char, key):
        return UUID(int=2)

    def upload(self, cid, path, ref, key):
        uid = UUID(int=len(self.uploaded) + 4)
        self.uploaded.append(uid)
        return uid

    def submit(self, batch, key):
        return batch


def manifest(tmp_path, actions):
    for i in range(3):
        (tmp_path / f"{i}.png").touch()
    data = {
        "project": {"name": "sprites"},
        "gpu_hours": 0.2,
        "characters": [
            {
                "character": {"name": "test", "background": "#d0048e"},
                "images": [{"path": f"{i}.png"} for i in range(3)],
                "actions": actions,
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), "utf8")
    return path


def test_batch_uses_only_selected_side_and_contact_reference(tmp_path):
    c = Library()
    path = manifest(
        tmp_path,
        [
            {
                "description": "bash",
                "sideview": {
                    "action": "attack",
                    "equipment": "hammer_shield",
                    "reference_index": 2,
                    "contact_pose_index": 0,
                },
                "recipe": {"square_size": 128},
            },
            {
                "description": "tap",
                "sideview": {
                    "action": "attack",
                    "equipment": "drumsticks",
                    "reference_index": 1,
                },
            },
            {
                "description": "walk",
                "sideview": {"action": "walk", "equipment": "custom"},
            },
            {"description": "other", "prompt_override": "exact previous prompt"},
        ],
    )
    hammer, drum, walk, ordinary = submit_manifest(c, path, "example").tasks
    assert hammer.references == [c.uploaded[2], c.uploaded[0]]
    assert "round central bolt" in hammer.prompt_override
    assert "overhead hammer SMASH" in hammer.prompt_override
    assert "one straight axis" in hammer.prompt_override
    assert "head-to-body ratio" in walk.prompt_override
    assert hammer.recipe.key == "#d0048e" and hammer.recipe.square_size == 128
    assert not hammer.recipe.loop and hammer.fixed_root
    assert drum.references == [c.uploaded[1]] and "Exactly TWO" in drum.prompt_override
    assert walk.recipe.loop and walk.direction == "右" and walk.displacement
    assert (
        ordinary.references is None
        and ordinary.prompt_override == "exact previous prompt"
    )


@pytest.mark.parametrize(
    "indices", [{"reference_index": 3}, {"reference_index": 1, "contact_pose_index": 1}]
)
def test_invalid_reference_fails_before_library_writes(tmp_path, indices):
    c = Library()
    path = manifest(
        tmp_path,
        [
            {
                "description": "attack",
                "sideview": {"action": "attack", "equipment": "custom", **indices},
            }
        ],
    )
    with pytest.raises(ValueError, match="序号"):
        submit_manifest(c, path, "bad")
    assert not c.projects


def test_magenta_glow_cleanup_keeps_enclosed_colour_and_neutral_armour():
    image = Image.new("RGBA", (11, 11), "#d0008e")
    draw = ImageDraw.Draw(image)
    draw.rectangle((3, 3, 7, 7), fill="gray")
    pink = (225, 165, 213, 255)
    image.putpixel((2, 4), pink)
    image.putpixel((5, 5), pink)
    recipe = Recipe(key="#d0008e", tolerance=70, softness=45, despill=1)
    plain = keyed_frame(image, recipe, False)
    clean = keyed_frame(image, recipe, True)
    assert plain.getpixel((2, 4))[3] == 255
    assert clean.getpixel((2, 4))[3] == 0
    assert clean.getpixel((5, 5)) == pink
    assert clean.getpixel((3, 4)) == plain.getpixel((3, 4))


def test_reviewed_video_export_mirrors_pixels_and_uses_source_clock(tmp_path):
    for i in range(6):
        im = Image.new("RGB", (64, 48), (212, 0, 141))
        d = ImageDraw.Draw(im)
        d.rectangle((10, 8, 25, 43), fill="teal")
        d.rectangle((23, 19, 28 + i * 3, 25), fill="gold")
        im.save(tmp_path / f"{i:03}.png")
    clip = tmp_path / "source.mp4"
    command(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-framerate",
            "24",
            "-i",
            str(tmp_path / "%03d.png"),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ]
    )
    output = tmp_path / "new"
    export(clip, output, "attack", 1, 4, size=64)
    assert (output / "model-original-right.mp4").read_bytes() == clip.read_bytes()
    for i in range(4):
        right = Image.open(output / f"attack-right/frames/frame_{i:03}.png")
        left = Image.open(output / f"attack-left/frames/frame_{i:03}.png")
        np.testing.assert_array_equal(np.array(left), np.array(ImageOps.mirror(right)))
        assert left.getchannel("A").getextrema() == (0, 255)
    meta = json.loads((output / "attack-right/animation.json").read_bytes())
    assert meta["source_frames"] == [1, 2, 3, 4] and not meta["loop"]
    assert abs(sum(meta["frame_durations_ms"]) - 4 * 1000 / 24) < 1
    selected = tmp_path / "selected"
    export(clip, selected, "attack", 1, 4, size=64, keyframes=[1, 3, 4])
    keys = json.loads((selected / "attack-left/animation.json").read_bytes())
    assert keys["source_frames"] == [1, 3, 4]
    assert keys["frame_durations_ms"] == [
        sum(meta["frame_durations_ms"][:2]),
        *meta["frame_durations_ms"][2:],
    ]
    with pytest.raises(FileExistsError):
        export(clip, output, "attack", 1, 4)
