"""Godot 4 resources using relative references so packages can move inside res://."""

import json


def generate(meta):
    name = json.dumps(meta["animation_name"], ensure_ascii=False)
    lines = [
        f'[gd_resource type="SpriteFrames" load_steps={meta["frame_count"] + 2} format=3]',
        "",
        '[ext_resource type="Texture2D" path="sprite_sheet.png" id="1_sheet"]',
    ]
    frames = []
    for i, (rect, ms) in enumerate(
        zip(meta["frame_rects"], meta["frame_durations"], strict=True)
    ):
        lines.extend(
            [
                "",
                f'[sub_resource type="AtlasTexture" id="Atlas_{i}"]',
                'atlas = ExtResource("1_sheet")',
                "region = Rect2(" + ", ".join(map(str, rect)) + ")",
            ]
        )
        frames.append(
            '{"duration": '
            + str(ms * meta["fps"] / 1000)
            + f', "texture": SubResource("Atlas_{i}")'
            + "}"
        )
    lines.extend(
        [
            "",
            "[resource]",
            'animations = [{"frames": ['
            + ", ".join(frames)
            + '], "loop": '
            + str(meta["loop"]).lower()
            + ', "name": &'
            + name
            + ', "speed": '
            + str(float(meta["fps"]))
            + "}]",
        ]
    )
    offset = [
        -size * pivot
        for size, pivot in zip(
            (meta["frame_width"], meta["frame_height"]), meta["pivot"]
        )
    ]
    scene = "\n".join(
        [
            "[gd_scene load_steps=3 format=3]",
            "",
            '[ext_resource type="SpriteFrames" path="sprite_frames.tres" id="1_frames"]',
            '[ext_resource type="Script" path="events.gd" id="2_events"]',
            "",
            '[node name="Animation" type="AnimatedSprite2D"]',
            "centered = false",
            f"offset = Vector2({offset[0]}, {offset[1]})",
            'sprite_frames = ExtResource("1_frames")',
            "animation = &" + name,
            "autoplay = " + name,
            'script = ExtResource("2_events")',
            "metadata/foxmotion_events = "
            + json.dumps(
                {str(k): v for k, v in meta["events"].items()}, ensure_ascii=False
            ),
        ]
    )
    script = """extends AnimatedSprite2D
signal animation_event(event_name: String)

func _ready() -> void:
    frame_changed.connect(_emit_event)
    _emit_event()

func _emit_event() -> void:
    var events: Dictionary = get_meta("foxmotion_events", {})
    if events.has(str(frame)):
        animation_event.emit(str(events[str(frame)]))
"""
    return {
        "sprite_frames.tres": "\n".join(lines) + "\n",
        "animation.tscn": scene + "\n",
        "events.gd": script,
    }
