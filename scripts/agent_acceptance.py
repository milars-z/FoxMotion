"""Exercise SDK, CLI, MCP stdio and Godot ZIP over HTTP, without browser automation.

Run with the separately installed SDK interpreter. Start the target API/worker separately.
"""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID
from zipfile import BadZipFile, ZipFile

from foxmotion_sdk.client import Client
from foxmotion_sdk.manifest import Manifest, read, submit_manifest
from foxmotion_sdk.models import Recipe


def write(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf8"
    )


async def mcp_probe(asset):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {
        k: v
        for k, v in os.environ.items()
        if k.startswith("FOXMOTION_") and k != "FOXMOTION_TOKEN"
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "foxmotion_sdk.mcp_server"], env=env
    )
    async with (
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        await session.initialize()
        tools = (await session.list_tools()).tools
        preview = await session.call_tool(
            "preview", {"asset_id": str(asset), "frame": 0}
        )
        if preview.isError or preview.content[0].type != "image":
            raise RuntimeError("MCP 未返回 PNG")
        return {
            "tools": [t.name for t in tools],
            "frame_type": preview.content[0].mimeType,
        }


def inspect_version(client, asset, target):
    report = client.quality(asset)
    if report["status"] != "completed":
        raise RuntimeError(report["stage"])
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "asset.zip"
    cached = False
    if archive.is_file():
        try:
            with ZipFile(archive) as z:
                cached = (
                    json.loads(z.read("animation.json"))["asset_id"] == str(asset)
                    and z.testzip() is None
                )
        except (BadZipFile, KeyError, ValueError):
            pass
    if not cached:
        client.download(asset, "preview.gif", target / "preview.gif")
        client.download(asset, "contact.jpg", target / "contact.jpg")
        client.download(asset, "asset.zip", archive)
    elif not (target / "contact.jpg").is_file():
        client.download(asset, "contact.jpg", target / "contact.jpg")
    with ZipFile(archive) as z:
        if z.testzip():
            raise ValueError("ZIP CRC 校验失败")
        frames = sorted(
            n
            for n in z.namelist()
            if n.startswith("frames/frame_") and n.endswith(".png")
        )
        for n in [
            *frames,
            "preview.gif",
            "events.gd",
            "sprite_frames.tres",
            "animation.tscn",
            "animation.json",
            "sprite_sheet.png",
        ]:
            dest = target / n
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(n))
        if len(frames) != report["summary"]["frame_count"]:
            raise ValueError("帧数不符")
        first = client.download(asset, frames[0], target / "api-first.png")
        if first.read_bytes() != z.read(frames[0]):
            raise ValueError("HTTP 帧与 ZIP 不一致")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--key", required=True)
    p.add_argument("--wait", type=float, default=3600)
    p.add_argument("--existing", type=UUID, help="另外验收已有的资产并复用源视频")
    args = p.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.environ["FOXMOTION_ASSET_ROOT"] = str(out)
    spec = Manifest.model_validate(read(args.manifest))
    start = time.monotonic()
    with Client(poll_interval=1.5, timeout=180) as c:
        receipt = submit_manifest(c, args.manifest, args.key)
        submit_s = time.monotonic() - start
        write(out / "receipt.json", receipt.model_dump(mode="json"))
        print("submitted", receipt.batch_id, round(submit_s, 2), flush=True)
        replay = submit_manifest(c, args.manifest, args.key)
        if receipt != replay:
            raise RuntimeError("批次重放 ID 不一致")
        cli = subprocess.check_output(
            [sys.executable, "-m", "foxmotion_sdk.cli", "batch", str(receipt.batch_id)]
        )
        if json.loads(cli)["id"] != str(receipt.batch_id):
            raise RuntimeError("CLI 批次读取失败")
        state = c.wait(receipt.batch_id, args.wait)
        write(out / "batch.json", state)
        if state["status"] != "completed":
            raise RuntimeError("批次未完成：" + state["status"])
        versions = []
        for i, (item, (char, action)) in enumerate(
            zip(
                receipt.tasks,
                [(j, a) for j, e in enumerate(spec.characters) for a in e.actions],
                strict=True,
            )
        ):
            folder = out / f"{char + 1:02d}-{action.recipe.animation_name}"
            report = inspect_version(c, item.asset_id, folder)
            versions.append(
                {"asset_id": item.asset_id, "directory": folder.name, "report": report}
            )
        asset = args.existing or receipt.tasks[0].asset_id
        original = c.quality(asset)
        c.original(original["job_id"], out / "review-original.mp4")
        if original["references"]:
            c.reference(original["references"][0], out / "review-reference.png")
        from foxmotion_sdk.quality import screen

        findings = screen(c.quality_report(asset))
        signature = hashlib.sha256(findings.model_dump_json().encode()).hexdigest()[:16]
        feedback = c.feedback(asset, findings, args.key + "/screen/" + signature)
        recipe = Recipe.model_validate(original["recipe"])
        edits = {"align": "feet"}
        if not (recipe.durations or recipe.order or recipe.events or recipe.offsets):
            edits["count"] = 12
        recipe = recipe.model_copy(update=edits)
        signature = hashlib.sha256(recipe.model_dump_json().encode()).hexdigest()[:16]
        version = c.process(
            original["job_id"], recipe, args.key + "/repair/" + signature
        )
        deadline = time.monotonic() + 240
        while c.quality(version)["status"] in ("queued", "running"):
            if time.monotonic() > deadline:
                raise TimeoutError("后处理超时")
            time.sleep(1)
        refined = inspect_version(c, version, out / "reprocessed")
        if refined["human_accepted"]:
            raise RuntimeError("候选资产被自动批准")
        if not any(v["id"] == str(version) for v in c.versions(original["job_id"])):
            raise RuntimeError("版本未登记")
        mcp = asyncio.run(mcp_probe(asset))
        package = c.export(receipt.batch_id, out / "godot-candidates.zip")
        with ZipFile(package) as z:
            if "project.godot" not in z.namelist() or any(
                n.endswith("/preview.webp") for n in z.namelist()
            ):
                raise RuntimeError("批次包含不兼容的 Godot 导入文件，或缺少项目入口")
            manifest = json.loads(z.read("batch.json"))
            if z.testzip() or len(manifest["versions"]) != len(receipt.tasks):
                raise RuntimeError("批次包不完整")
        with package.open("rb") as f:
            package_hash = hashlib.file_digest(f, "sha256").hexdigest()
        write(
            out / "report.json",
            {
                "submit_including_upload_s": submit_s,
                "elapsed_s": time.monotonic() - start,
                "batch": state,
                "versions": versions,
                "qa_asset": asset,
                "feedback": feedback,
                "reprocessed": version,
                "mcp": mcp,
                "godot_sha256": package_hash,
            },
        )
        print("verified", out, flush=True)


if __name__ == "__main__":
    main()
