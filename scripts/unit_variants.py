"""Build conditional variations from a single sprite timeline and separate effect layers."""

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from scripts.unit_composite import rgba_frames, save_layer
from scripts.unit_production import write


def stack_pose_variants(out, folder, kind, spec):
    seq, meta = rgba_frames(folder, kind)
    dur = meta["frame_durations_ms"]
    times = np.cumsum([0, *dur])
    peak = spec["peak_export"]
    previews = []
    for level in range(1, 5):
        # Reduce the return distance by using poses from the same forward stroke.
        guard = spec["guards"][level - 1]
        peak_at = times[peak] / times[-1]
        indices = [
            round(
                guard
                + (peak - guard)
                * max(
                    0,
                    1
                    - abs(t / times[-1] - peak_at)
                    / (peak_at if t / times[-1] < peak_at else 0.38),
                )
            )
            for t in times[:-1]
        ]
        frames = []
        for i in indices:
            img = seq[i]
            x, y = np.indices((img.height, img.width))[::-1]
            a = np.array(img)
            # Tint only the cyan blade forwards of the guard; preserve silhouette and edge alpha.
            extent = int(np.nonzero(a[:, :, 3] > 100)[1].max())
            mask = (
                (x > extent - 80)
                & (y > 120)
                & (y < 204)
                & (a[:, :, 1].astype(int) > a[:, :, 0].astype(int) + 18)
                & (a[:, :, 3] > 80)
            )
            rgb = a[:, :, :3].astype(float)
            rgb[mask] = (
                rgb[mask] * (1 - level * 0.095)
                + np.array([210, 255, 241]) * level * 0.095
            )
            a[:, :, :3] = rgb.astype("uint8")
            frames.append(Image.fromarray(a))
        previews.append(save_layer(out, f"同敌{level}层", frames, dur, False))
    write(
        out / "索引.json",
        {
            **spec,
            "previews": previews,
            "duration_ms": sum(dur),
            "clear": "换目标或4秒未命中，清纹并返回零层基础收剑。",
            "max_stacks": 4,
            "bonus_per_stack": 0.05,
        },
    )


def third_shot(out, folder, kind, spec):
    seq, meta = rgba_frames(folder, kind)
    i = meta["source_frames"].index(spec["supported_source"])
    frames = list(seq)
    dur = meta["frame_durations_ms"]
    events = []
    for j, (side, box) in enumerate(zip(("左叶", "右叶"), spec["limb_boxes"])):
        x1, y1, x2, y2 = box
        for step, off in enumerate((-2, -1)):
            index = i + j * 3 + step
            base = seq[index]
            native = base.crop((x1, y1, x2, y2))
            im = base.copy()
            # These narrow boxes cover the isolated outer leaf tips, away from the central bolt.
            im.paste((0, 0, 0, 0), box)
            im.alpha_composite(native, (x1, y1 + off))
            frames[index] = im
        events.append(side + "追加弹")
    p = save_layer(out, "第三射双叶回弹", frames, dur, False)
    write(
        out / "索引.json",
        {
            **spec,
            "previews": [p],
            "events": [
                {
                    "name": "主弹",
                    "ms": sum(dur[: meta["source_frames"].index(spec["main_source"])]),
                },
                {"name": events[0], "ms": sum(dur[:i]), "damage_ratio": 0.5},
                {"name": events[1], "ms": sum(dur[: i + 3]), "damage_ratio": 0.5},
            ],
            "side_shots_increment_counter": False,
        },
    )


def source_branch(out, name, folder, kind, indices, durations, notes, loop=False):
    seq, meta = rgba_frames(folder, kind)
    use = [meta["source_frames"].index(n) for n in indices]
    entry = save_layer(out, name, [seq[i] for i in use], durations, loop)
    write(
        out / "索引.json",
        {"previews": [entry], "source_frames": indices, "rules": notes},
    )


def shield_echo(out, body, kind, ally, spec, crouch=None):
    frames, meta = rgba_frames(body, kind)
    friends, _wm = rgba_frames(ally, "walk")
    guard = rgba_frames(crouch, "death")[0] if crouch else None
    start = meta["source_frames"].index(spec["trigger_frame"])
    # Extract the actual pointed shield silhouette, with an independent transparent fill.
    crop = frames[0].crop(tuple(spec["shield_box"]))
    cut = Image.new("L", crop.size)
    ImageDraw.Draw(cut).polygon([tuple(x) for x in spec["shield_polygon"]], fill=255)
    alpha = np.minimum(np.asarray(cut), np.asarray(crop.getchannel("A")))
    outline = np.asarray(
        Image.fromarray(alpha).filter(ImageFilter.MaxFilter(5))
    ).astype(int) - np.asarray(
        Image.fromarray(alpha).filter(ImageFilter.MinFilter(5))
    ).astype(int)
    ghost = Image.new("RGBA", crop.size, (72, 249, 231, 0))
    ghost.putalpha(
        Image.fromarray(np.clip(alpha * 0.44 + outline * 0.5, 0, 228).astype("uint8"))
    )
    previews = []
    durs = meta["frame_durations_ms"]
    clock = np.cumsum([0, *durs])
    for self_save, title in ((False, "援护队友"), (True, "自救分支")):
        scenes = []
        for i, f in enumerate(frames):
            scene = Image.new("RGBA", (400, 270))
            if self_save and guard:
                t = float(
                    np.interp(
                        i,
                        [0, 5, 10, len(frames) - 7, len(frames) - 1],
                        [7, 11, 13, 13, 7],
                    )
                )
                f = guard[round(t)]
            scene.alpha_composite(f, (142, 8))
            if not self_save:
                friend = friends[0].copy()
                friend.thumbnail((119, 119), Image.Resampling.LANCZOS)
                scene.alpha_composite(friend, (18, 143))
            if i >= start:
                t = (clock[i] - clock[start]) / 1000
                shell = ghost.copy()
                shell.thumbnail((96, 121), Image.Resampling.LANCZOS)
                scene.alpha_composite(
                    shell, (306 if self_save else 57, 104 if self_save else 136)
                )
                if not self_save and t < 0.65:
                    frac = t / 0.65
                    film = ghost.copy()
                    film.thumbnail((57, 73), Image.Resampling.LANCZOS)
                    film.putalpha(
                        film.getchannel("A").point(lambda a, scale=1 - frac: a * scale)
                    )
                    scene.alpha_composite(
                        film, (round(295 - 225 * frac), round(102 + 42 * frac))
                    )
            scenes.append(scene)
        previews.append(save_layer(out, title, scenes, durs, False))
    write(
        out / "索引.json",
        {
            **spec,
            "previews": previews,
            "self_demo": "自救使用持锤低头缩盾的连续姿势；援友使用回看动作。护盾在触发帧出现。",
            "on_trigger": "致死结算同帧保1点生命并给12%最大生命护盾4秒；飞膜为随后视觉回响。",
            "limits": "盾卫限一次、同一获救目标本场限一次。",
        },
    )


def aim_above(out, folder, kind, spec):
    """Rotate the upper pose around its waist while keeping both feet on their source pixels."""
    seq, meta = rgba_frames(folder, kind)
    frames = []
    pivot = tuple(spec["pivot"])
    _w, h = seq[0].size
    ramp = np.clip((pivot[1] + 6 - np.arange(h)) / 12, 0, 1)
    for i, im in enumerate(seq):
        source = meta["source_frames"][i]
        angle = spec["degrees"] * min(
            1, max(0, source - 2) / 12, max(0, 41 - source) / 9
        )
        a = np.asarray(im.getchannel("A"))
        top = im.copy()
        top.putalpha(Image.fromarray(np.rint(a * ramp[:, None]).astype("uint8")))
        lower = im.copy()
        lower.putalpha(
            Image.fromarray(np.rint(a * (1 - ramp[:, None])).astype("uint8"))
        )
        lower.alpha_composite(top.rotate(angle, Image.Resampling.BICUBIC, center=pivot))
        frames.append(lower if angle else im)
    return save_layer(out, "对空抬弩", frames, meta["frame_durations_ms"], False)


def heat_levels(out, folder, kind, vents):
    seq, meta = rgba_frames(folder, kind)
    y, x = np.indices((seq[0].height, seq[0].width))
    glow = np.maximum.reduce(
        [
            np.clip(1 - ((x - cx) / radius) ** 2 - ((y - cy) / radius) ** 2, 0, 1)
            for cx, cy, radius in vents
        ]
    )
    previews = []
    for shot in range(1, 5):
        frames = []
        for im in seq:
            arr = np.array(im)
            rgb = arr[:, :, :3].astype(float)
            strength = (glow * (arr[:, :, 3] > 100) * shot * 0.16)[:, :, None]
            arr[:, :, :3] = np.rint(
                rgb * (1 - strength) + np.array([255, 165, 53]) * strength
            ).astype("uint8")
            frames.append(Image.fromarray(arr))
        previews.append(
            save_layer(
                out, f"第{shot}炮风扇", frames, meta["frame_durations_ms"], False
            )
        )
    write(
        out / "索引.json",
        {
            "previews": previews,
            "vent_centres": vents,
            "rule": "前四炮相同后坐，风扇逐级增亮，第五炮切到独立过热炮。",
        },
    )


def recipient_pulse(out):
    frames = []
    for i in range(12):
        t = i / 11
        im = Image.new("RGBA", (160, 160))
        draw = ImageDraw.Draw(im)
        a = round(255 * (1 - t))
        r = round(35 + 32 * t)
        draw.ellipse(
            (80 - r, 114 - r // 4, 80 + r, 114 + r // 4),
            outline=(94, 254, 211, a),
            width=2,
        )
        for sign in (-1, 1):
            x = round(80 + sign * (32 + 20 * t))
            draw.line(
                [(x - sign * 4, 81), (x, 76), (x + sign * 5, 60)],
                fill=(252, 170, 87, a),
                width=3,
            )
        frames.append(im)
    preview = save_layer(out, "队友同拍双提示", frames, [50] * 12, False)
    write(
        out / "索引.json",
        {
            "previews": [preview],
            "damage_dealt": 0.2,
            "damage_received": 0.1,
            "rule": "亮环与敞开护边同帧出现，队友进出光环时同时开关两项状态。",
        },
    )


def repeat_heal(out, folder, kind, spec):
    """Keep the two pens up and progressively illuminate only the chest crystal."""
    seq, meta = rgba_frames(folder, kind)
    selected = [meta["source_frames"].index(i) for i in spec["sequence"]]
    durs = (
        np.diff(np.rint(np.linspace(0, 2000, len(selected) + 1))).astype(int).tolist()
    )
    cx, cy, rx, ry = spec["crystal"]
    y, x = np.indices((seq[0].height, seq[0].width))
    oval = np.clip(1 - ((x - cx) / rx) ** 2 - ((y - cy) / ry) ** 2, 0, 1)
    previews = []
    for level in range(1, 5):
        frames = []
        for i in selected:
            arr = np.array(seq[i])
            rgb = arr[:, :, :3].astype(float)
            aura = (
                oval
                * (rgb[:, :, 1] > rgb[:, :, 0] + 12)
                * (arr[:, :, 3] > 50)
                * level
                * 0.16
            )[:, :, None]
            arr[:, :, :3] = np.rint(
                rgb * (1 - aura) + np.array([195, 255, 241]) * aura
            ).astype("uint8")
            frames.append(Image.fromarray(arr))
        previews.append(save_layer(out, f"同目标续疗{level}层", frames, durs, False))
    write(
        out / "索引.json",
        {
            **spec,
            "previews": previews,
            "period_ms": 2000,
            "max_bonus": 0.4,
            "reset": "切换目标或4秒未治疗时复位双笔与胸晶。",
        },
    )
