"""Process a local MP4/WebM offline into an animation ZIP without a generation task."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.game.assets import Recipe, process
from backend.game.export import package
from backend.game.queue import code_digest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("video", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--recipe", type=Path, help="UTF-8 JSON of post-processing settings"
    )
    cli.add_argument(
        "--generation", type=Path, help="Optional /api/jobs/{id} JSON for provenance"
    )
    args = cli.parse_args()
    if not args.video.is_file() or args.video.suffix.lower() not in {".mp4", ".webm"}:
        cli.error("请选择本机 MP4 或 WebM 文件")
    if args.output.exists():
        cli.error("输出文件已存在，请为新版本指定新文件名")
    recipe = (
        Recipe.model_validate_json(args.recipe.read_bytes())
        if args.recipe
        else Recipe()
    )
    job = json.loads(args.generation.read_bytes()) if args.generation else {}
    if job.get("privacy_mode"):
        cli.error("保密任务不能用于持久化游戏资产")
    params = job.get("parameters", {})
    info = {
        "backend": job.get("backend", "imported"),
        "job_id": job.get("job_id"),
        "seed": params.get("seed"),
        "generation_parameters": params,
        "prompt": job.get("prompt"),
        "source_model": params.get("model_profile_id"),
        "workflow_version": None,
        "postprocess_code_sha256": code_digest(),
        "references": job.get("input_files", []),
    }
    with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
        directory = Path(stage)
        meta = process(args.video, recipe, directory, info, print)
        package(directory, meta, args.video)
        # Publish locally only after all encoders succeed.
        import os

        os.link(directory / "asset.zip", args.output)
    print(args.output, meta["frame_count"], "frames")


if __name__ == "__main__":
    main()
