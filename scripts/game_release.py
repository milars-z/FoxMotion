"""Build a source delta and a static UI for an existing FoxMotion checkout."""

import argparse
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


ROOT = Path(__file__).resolve().parents[1]
PATHS = [
    "README.md",
    "backend",
    "foxmotion_sdk",
    "pyproject.toml",
    "examples/phase6",
    "frontend/src",
    "frontend/index.html",
    "frontend/e2e",
    "frontend/playwright.config.ts",
    "tests",
    "scripts/game_fixture.py",
    "scripts/game_acceptance.py",
    "scripts/agent_acceptance.py",
    "scripts/agent_mock.py",
    "scripts/agent_contract.py",
    "scripts/game_compare.py",
    "scripts/game_process.py",
    "scripts/sideview_export.py",
    "scripts/unit_production.py",
    "scripts/unit_results.py",
    "scripts/unit_review.py",
    "scripts/unit_retake.py",
    "scripts/unit_video.py",
    "scripts/unit_edition.py",
    "scripts/edition_revision.py",
    "scripts/unit_clock.py",
    "scripts/unit_composite.py",
    "scripts/unit_fringe.py",
    "scripts/unit_white_matte.py",
    "scripts/unit_gallery.py",
    "scripts/unit_variants.py",
    "scripts/unit_pose.py",
    "AGENTS.md",
    "scripts/verify_game_packages.py",
    "scripts/game_release.py",
    "scripts/connect_runpod.ps1",
    "docs/game_studio",
    "scripts/browser_test_server.py",
    "deploy/runpod/snapshot.py",
    "deploy/runpod/probes/game_lora_matrix.py",
    "deploy/runpod/phase2/runtime_archive.py",
    "deploy/runpod/phase2/warmup.py",
]


def pack(base, output):
    revision = git("rev-parse", "HEAD").decode().strip()
    base = git("rev-parse", "--verify", base + "^{commit}").decode().strip()
    if git("status", "--porcelain", "--", *PATHS):
        raise ValueError("请先提交本次发布的源码")
    dist = ROOT / "frontend/dist"
    files = {
        "changes.patch": git("diff", "--binary", base, revision, "--", *PATHS),
        "dist/index.html": (dist / "index.html").read_bytes(),
    }
    for path in sorted((dist / "assets").iterdir()):
        if path.is_file() and path.suffix in {".js", ".css"}:
            files["dist/assets/" + path.name] = path.read_bytes()
    meta = {
        "base": base,
        "revision": revision,
        "sha256": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()},
    }
    files["release.json"] = json.dumps(meta, indent=2).encode()
    with tarfile.open(output, "x:gz") as archive:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    print(revision, len(files), output.stat().st_size)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", help="Target Pod checkout commit")
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    pack(args.base, args.output)
