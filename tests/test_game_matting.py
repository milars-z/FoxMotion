import numpy as np
from PIL import Image, ImageDraw

from backend.game.matting import light_matte, save_gif


def test_light_matte_protects_white_armour_and_thin_coloured_props():
    source = Image.new("RGB", (96, 96), (239, 239, 239))
    draw = ImageDraw.Draw(source)
    draw.rectangle((29, 17, 56, 72), fill=(42, 64, 70))
    draw.rectangle((33, 23, 51, 48), fill=(246, 246, 245))
    draw.line((53, 46, 61, 14), fill=(12, 202, 175), width=1)
    draw.rectangle((17, 77, 71, 81), fill=(145, 144, 141))
    draw.line((11, 79, 27, 79), fill=(110, 146, 166), width=2)
    pred = source.convert("RGBA")
    mask = Image.new("L", source.size, 0)
    p = ImageDraw.Draw(mask)
    p.rectangle((28, 16, 57, 73), fill=255)
    p.rectangle((17, 77, 71, 81), fill=225)
    pred.putalpha(mask)
    clean = light_matte(source, pred, 1)
    weak = light_matte(source, pred, 0)
    assert clean.getpixel((40, 31)) == (246, 246, 245, 255)
    assert clean.getpixel((60, 18))[3] > 200
    assert clean.getpixel((20, 79))[3] == 0  # cool blue cast shadow
    assert clean.getpixel((65, 79))[3] == 0
    assert weak.getpixel((20, 79))[3] > 180


def test_gif_transparency_and_timing_match_source_frames(tmp_path):
    frames = []
    for i in range(16):
        im = Image.new("RGBA", (26, 12), (250, 248, 246, 22))
        pen = ImageDraw.Draw(im)
        pen.rectangle((i, 2, i + 2, 8), fill=(0, 0, 0, 255))
        pen.point((i + 3, 7), fill=(255, 255, 255, 128))
        frames.append(im)
    dst = tmp_path / "test.gif"
    save_gif(dst, frames, [125] * len(frames), True)
    with Image.open(dst) as gif:
        assert gif.n_frames == 16 and gif.info["loop"] == 0
        elapsed = 0
        for i, frame in enumerate(frames):
            gif.seek(i)
            decoded = np.array(gif.convert("RGBA"))
            np.testing.assert_array_equal(
                decoded[:, :, 3] > 0, np.array(frame)[:, :, 3] >= 128
            )
            assert tuple(decoded[4, i, :3]) == (0, 0, 0)
            elapsed += gif.info["duration"]
            assert abs(elapsed - (i + 1) * 125) <= 5
        assert elapsed == 2000
