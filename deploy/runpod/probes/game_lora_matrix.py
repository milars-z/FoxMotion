"""Observe a real FL2VA adapter switch sequence on the existing loopback Comfy instance."""

import argparse
import asyncio
import hashlib
import itertools
import json
import struct
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect

from backend.config import Settings
from backend.game.production import sample
from backend.services.gpu import active_jobs, claim_lock
from backend.services.store import Store

A = "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"
B = "HMNSFW-Extreme-Realism.safetensors"


def header(path):
    with path.open("rb") as stream:
        size = struct.unpack("<Q", stream.read(8))[0]
        if not 1 <= size <= 80_000_000:
            raise ValueError("Invalid safetensors header")
        return json.loads(stream.read(size))


def shapes(base, adapter):
    pairs = {}
    aliases = {
        ".lora_down.weight": "down",
        ".lora_A.weight": "down",
        ".lora_up.weight": "up",
        ".lora_B.weight": "up",
    }
    for name, item in adapter.items():
        for suffix, side in aliases.items():
            if name.endswith(suffix):
                target = (
                    name.removesuffix(suffix).removeprefix("diffusion_model.")
                    + ".weight"
                )
                pairs.setdefault(target, {})[side] = item["shape"]
    mismatched = []
    for target, pair in pairs.items():
        dims = base.get(target, {}).get("shape")
        down, up = pair.get("down", []), pair.get("up", [])
        if (
            len(down) != 2
            or len(up) != 2
            or down[0] != up[1]
            or dims != [up[0], down[1]]
        ):
            mismatched.append(target)
    return {"targets": len(pairs), "shape_mismatches": mismatched}


async def run_case(cfg, client, directory, label, lora, seed):
    graph = json.loads((cfg.workflow_dir / "text.api.json").read_text())
    model = graph["140:127"]
    assert (
        model["class_type"] == "UNETLoader"
        and model["inputs"]["unet_name"] == "minimax_h3_fl2va_int8_convrot.safetensors"
    )
    if lora:
        graph["game_lora"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["140:127", 0],
                "lora_name": lora,
                "strength_model": 1.0,
            },
        }
        graph["140:126"]["inputs"]["model"] = ["game_lora", 0]
    graph["140:129"]["inputs"]["noise_seed"] = seed
    graph["140:131"]["inputs"]["prompt"] = (
        "A small blue crystal turns gently on a plain green field. Static camera. Flat pixel art."
    )
    graph["140:124"]["inputs"]["steps"] = 6
    graph["140:133"]["inputs"]["value"] = 0.9
    graph["140:152"]["inputs"]["value"] = 320
    graph["140:153"]["inputs"]["value"] = 192
    tag = str(uuid4())
    graph["92"]["inputs"]["filename_prefix"] = "foxmotion-game-bench/" + tag
    (directory / (label + ".graph.json")).write_text(json.dumps(graph))
    peak_ram = peak_vram = 0

    async def samples():
        nonlocal peak_ram, peak_vram
        while True:
            _, vram, ram = await asyncio.to_thread(sample)
            peak_ram = max(peak_ram, ram or 0)
            peak_vram = max(peak_vram, vram)
            await asyncio.sleep(2)

    started = time.monotonic()
    events = []
    async with connect(
        cfg.comfyui_url.replace("http://", "ws://") + "/ws?clientId=" + tag, proxy=None
    ) as ws:
        response = await client.post(
            "/prompt", json={"prompt": graph, "client_id": tag}
        )
        response.raise_for_status()
        pid = response.json()["prompt_id"]
        observer = asyncio.create_task(samples())
        try:
            async with asyncio.timeout(3600):
                while True:
                    msg = await ws.recv()
                    if not isinstance(msg, str):
                        continue
                    event = json.loads(msg)
                    data = event.get("data", {})
                    if data.get("prompt_id") != pid:
                        continue
                    events.append(
                        {
                            "seconds": round(time.monotonic() - started, 3),
                            "kind": event["type"],
                            **{
                                k: data[k]
                                for k in (
                                    "node",
                                    "nodes",
                                    "value",
                                    "max",
                                    "exception_type",
                                )
                                if k in data
                            },
                        }
                    )
                    if event["type"] in ("execution_error", "execution_interrupted"):
                        raise RuntimeError(str(events[-1]))
                    if event["type"] == "execution_success":
                        break
        finally:
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)
            (directory / (label + ".events.json")).write_text(
                json.dumps(events, indent=2)
            )
    seconds = time.monotonic() - started
    history = (await client.get("/history/" + pid)).json()[pid]
    refs = [
        r
        for group in history["outputs"]["92"].values()
        if isinstance(group, list)
        for r in group
        if isinstance(r, dict) and r.get("type") == "output"
    ]
    ref = refs[0]
    folder = (cfg.comfy_dir("output") / "foxmotion-game-bench").resolve()
    path = (cfg.comfy_dir("output") / ref["subfolder"] / ref["filename"]).resolve()
    if path.parent != folder or not path.name.startswith(tag):
        raise ValueError("Unexpected benchmark output")
    raw = await asyncio.to_thread(
        subprocess.check_output,
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-vf",
            "scale=64:40",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
    )
    (directory / (label + ".rgb")).write_bytes(raw)
    cached = [
        node
        for e in events
        if e["kind"] == "execution_cached"
        for node in e.get("nodes", [])
    ]
    execute = [e for e in events if e["kind"] == "executing"]
    durations = {
        a["node"]: round(b["seconds"] - a["seconds"], 3)
        for a, b in itertools.pairwise(execute)
        if a.get("node")
    }
    return {
        "case": label,
        "lora": lora,
        "seed": seed,
        "prompt_id": pid,
        "seconds": round(seconds, 3),
        "peak_vram_mib": peak_vram,
        "peak_ram_mib": peak_ram,
        "cached_nodes": cached,
        "loader_node_seconds": durations.get("game_lora"),
        "unet_node_seconds": durations.get("140:127"),
        "rgb_sha256": hashlib.sha256(raw).hexdigest(),
    }


async def main(directory):
    cfg = Settings()
    store = Store(cfg.data_dir)
    directory.mkdir(parents=True, exist_ok=False)
    base = header(
        cfg.comfy_dir("model")
        / "diffusion_models"
        / "minimax_h3_fl2va_int8_convrot.safetensors"
    )
    compatibility = {
        name: shapes(base, header(cfg.comfy_dir("model") / "loras" / name))
        for name in (A, B)
    }
    receipt = {"shape_check": compatibility, "runs": []}

    def save():
        (directory / "matrix.json").write_text(json.dumps(receipt, indent=2))

    save()
    if any(
        not check["targets"] or check["shape_mismatches"]
        for check in compatibility.values()
    ):
        raise ValueError("Local adapter tensor shapes do not match this base")
    async with httpx.AsyncClient(
        base_url=cfg.comfyui_url, trust_env=False, timeout=45
    ) as client:
        with claim_lock(store):
            for case, lora, seed in [
                ("first_A", A, 12340),
                ("A_to_A", A, 12341),
                ("A_to_B", B, 12341),
                ("B_to_A", A, 12341),
                ("A_to_None", None, 12341),
            ]:
                queue = (await client.get("/queue")).json()
                if (
                    active_jobs(store)
                    or queue["queue_running"]
                    or queue["queue_pending"]
                ):
                    raise RuntimeError("Generation queue is busy")
                receipt["runs"].append(
                    await run_case(cfg, client, directory, case, lora, seed)
                )
                save()
                print(case, receipt["runs"][-1]["seconds"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    asyncio.run(main(cli.parse_args().directory))
