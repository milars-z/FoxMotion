"""Exercise the deployed Game Studio API with original artwork. Saves a resumable receipt."""

import argparse
import json
import os
import time
from pathlib import Path

import httpx
from game_fixture import draw
from PIL import Image, ImageDraw

CASES = [
    (
        "walk_single",
        "人物面朝右侧原地行走，小步幅，左右腿交替，走完一整步循环。",
        ["side"],
        16,
        True,
    ),
    (
        "walk_views",
        "按照正面和侧面参考保持角色的一致性，小步行走。",
        ["front", "side"],
        16,
        True,
    ),
    (
        "staff_attack",
        "保持水晶法杖完整，横向挥击一次，随后收招。",
        ["side", "weapon"],
        24,
        False,
    ),
    (
        "cast",
        "举起法杖吟唱，杖尖亮起蓝光，恢复起始姿势。",
        ["side", "weapon"],
        24,
        False,
    ),
    (
        "combo",
        "连续三次短戳，随后一次向下重击，回到原地。",
        ["side", "weapon"],
        32,
        False,
    ),
]


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    temp.replace(path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["prepare", "submit", "collect"])
    cli.add_argument("--url", default="http://127.0.0.1:17860")
    cli.add_argument("--directory", type=Path, required=True)
    args = cli.parse_args()
    directory = args.directory
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "acceptance.json"
    state = (
        json.loads(path.read_text(encoding="utf8"))
        if path.exists()
        else {"url": args.url, "refs": {}}
    )
    if state["url"] != args.url:
        raise ValueError("验收目录已绑定另一个服务")
    c = httpx.Client(base_url=args.url + "/api/", trust_env=False, timeout=180)

    def send(method, route, **kwargs):
        if route=="game/generate" and os.getenv("FOXMOTION_STUDIO_TOKEN_FILE"):
            kwargs["auth"]=("studio",Path(os.environ["FOXMOTION_STUDIO_TOKEN_FILE"]).read_text(encoding="utf-8-sig").strip())
        res = c.request(method, route, **kwargs)
        if not res.is_success:
            raise ValueError(f"{res.status_code} {res.text[:500]}")
        return res.json()

    if args.action == "prepare":
        draw(directory)
        with Image.open(directory / "mage.png") as im:
            front = im.resize((160, 96), Image.Resampling.NEAREST)
            d = ImageDraw.Draw(front)
            d.rectangle((79, 38, 83, 42), fill="#eead76")
            for x in (70, 79):
                d.rectangle((x, 39, x + 1, 41), fill="#322c3c")
            front.resize(im.size, Image.Resampling.NEAREST).save(
                directory / "front.png"
            )
        if "project" not in state:
            state["project"] = send(
                "POST", "game/projects", json={"name": "Game Studio 验收样例"}
            )["id"]
            save(path, state)
        if "char" not in state:
            state["char"] = send(
                "POST",
                f"game/projects/{state['project']}/characters",
                json={
                    "name": "水晶杖法师",
                    "style": "二维像素画",
                    "weapon": "紫色法袍，青蓝水晶短杖",
                    "width": 192,
                },
            )["id"]
            save(path, state)
        for i, (use, filename) in enumerate(
            [("side", "mage.png"), ("front", "front.png"), ("weapon", "staff.png")]
        ):
            if use in state["refs"]:
                continue
            desc = json.dumps({"purpose": use, "position": i, "label": filename})
            state["refs"][use] = send(
                "POST",
                f"game/characters/{state['char']}/references",
                files={
                    "payload": (None, desc),
                    "file": (
                        filename,
                        (directory / filename).read_bytes(),
                        "image/png",
                    ),
                },
            )["id"]
            save(path, state)
        print("character ready", state["char"])
    elif args.action == "submit":
        if "jobs" in state:
            print("已有批次", state["jobs"])
            return
        tasks = []
        mock = send("GET", "system")["backend"] == "mock"
        for name, prompt, uses, count, loop in CASES:
            tasks.append(
                {
                    "character_id": state["char"],
                    "references": [state["refs"][u] for u in uses],
                    "description": prompt,
                    "seed": 4231,
                    "route": "reference",
                    "profile": "workflow_default" if mock else "ref2va_turbo",
                    "duration": 3 if mock else 2,
                    "resolution": "640x360" if mock else "608x352",
                    "recipe": {
                        "animation_name": name,
                        "count": count,
                        "fps": 12,
                        "width": 192,
                        "loop": loop,
                    },
                    "stages": "0–0.4 秒预备，0.4–1.4 秒连续出手，最后恢复。"
                    if name == "combo"
                    else "",
                }
            )
        state["jobs"] = send("POST", "game/generate", json=tasks)
        save(path, state)
        print("submitted", len(tasks))
    else:
        remaining = {v["id"] for v in state["jobs"]}
        deadline = time.monotonic() + 7200
        while remaining and time.monotonic() < deadline:
            try:
                assets = send("GET", "game/assets")
            except httpx.TransportError:
                time.sleep(5)
                continue
            for asset in assets:
                if asset["id"] not in remaining or asset["status"] not in {
                    "completed",
                    "failed",
                }:
                    continue
                record = {
                    "id": asset["id"],
                    "job_id": asset["job_id"],
                    "status": asset["status"],
                    "stage": asset["stage"],
                    "post_seconds": asset["seconds"],
                }
                if asset["status"] == "completed":
                    name = asset["recipe"]["animation_name"]
                    try:
                        res = c.get(f"game/assets/{asset['id']}/asset.zip")
                    except httpx.TransportError:
                        continue
                    res.raise_for_status()
                    (directory / (name + ".zip")).write_bytes(res.content)
                remaining.remove(asset["id"])
                state.setdefault("results", {})[asset["id"]] = record
                save(path, state)
                print(record, flush=True)
            if remaining:
                time.sleep(5)
        if remaining or any(
            v["status"] != "completed" for v in state.get("results", {}).values()
        ):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
