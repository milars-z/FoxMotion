import asyncio
import io
import json
from zipfile import ZipFile

import numpy as np
from conftest import request_data, submit
from PIL import Image, ImageDraw, ImageOps

from backend.game.assets import Recipe, exterior_mask, matte, square_canvas
from backend.game.queue import claim, render
from backend.worker import Worker


def test_matte_preserves_enclosed_green():
    image = Image.new("RGBA", (20, 20), "lime")
    ImageDraw.Draw(image).rectangle((4, 4, 15, 15), outline="red", width=2)
    result = matte(image, Recipe())
    assert result.getpixel((0, 0))[3] == 0
    assert result.getpixel((9, 9))[3] == 255


def test_shared_square_crop_and_despill():
    images = [Image.new("RGBA", (16, 8)) for _ in range(2)]
    for image, x in zip(images, (10, 14)):
        image.putpixel((x, 5), (255, 0, 0, 255))
    result = square_canvas(images, 8)
    assert [im.getbbox() for im in result] == [(3, 5, 4, 6), (7, 5, 8, 6)]
    assert all(im.size == (8, 8) for im in result)
    image = Image.new("RGBA", (1, 1), (80, 225, 30, 255))
    base = matte(image, Recipe())
    clean = matte(image, Recipe(despill=1))
    assert 0 < clean.getpixel((0, 0))[3] == base.getpixel((0, 0))[3] < 255
    assert clean.getpixel((0, 0))[1] < base.getpixel((0, 0))[1]


def test_exterior_mask_matches_pixel_flood():
    rng = np.random.default_rng(8)
    for size in ((1, 8), (8, 1), (20, 50), (180, 220)):
        for density in (0, 0.3, 0.7, 1):
            candidate = rng.random(size) < density
            padded = ImageOps.expand(
                Image.fromarray(candidate.astype("uint8")), 1, fill=1
            )
            ImageDraw.floodfill(padded, (0, 0), 2)
            expected = np.asarray(padded)[1:-1, 1:-1] == 2
            np.testing.assert_array_equal(exterior_mask(candidate), expected)


def test_game_end_to_end(client, cfg, png):
    job = submit(
        client,
        request_data("image", roles=["first_frame"]),
        [("mage.png", png, "image/png")],
    ).json()
    url = "/api/game/jobs/" + job["job_id"] + "/process"
    asset = client.post(
        url, json={"width": 64, "count": 16, "fps": 8, "key": None}
    ).json()["id"]
    worker = Worker(cfg)
    assert claim(worker.store) is None
    asyncio.run(worker.execute(worker.store.claim()))
    render(cfg, worker.store, claim(worker.store))
    res = client.get("/api/game/assets/" + asset + "/asset.zip")
    assert res.status_code == 200
    with ZipFile(io.BytesIO(res.content)) as z:
        meta = json.loads(z.read("animation.json"))
        assert meta["frame_count"] == 16 and meta["duration"] == 2
        sheet = Image.open(io.BytesIO(z.read("sprite_sheet.png")))
        assert sheet.size == (256, 144) and sheet.mode == "RGBA"
        assert "original.mp4" in z.namelist()
        ref = meta["references"][0]["name"]
        assert client.get(
            f"/api/game/assets/{asset}/references/{ref}"
        ).content == z.read("references/" + ref)
    assert client.post(url, json={"fps": 16}).json()["id"] != asset
    assert client.delete("/api/jobs/" + job["job_id"]).status_code == 409


def test_private_video_excluded(client):
    job = submit(client, {**request_data(), "privacy_mode": True}).json()
    assert (
        client.post("/api/game/jobs/" + job["job_id"] + "/process", json={}).status_code
        == 422
    )
