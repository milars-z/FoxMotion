import argparse
import json
import sys
from pathlib import Path

import httpx

from .client import Client, FoxMotionError
from .manifest import read, submit_manifest
from .models import BatchControl, Character, Feedback, Project, Recipe, Reference


def main():
    p = argparse.ArgumentParser(prog="foxmotion")
    p.add_argument("--url")
    p.add_argument("--token-file", type=Path)
    p.add_argument("--poll", type=float, default=2)
    p.add_argument("--timeout", type=float, default=90)
    p.add_argument("--connect-timeout", type=float, default=8)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("library", "catalog", "gpu", "queue", "costs"):
        sub.add_parser(name)
    for name in ("submit", "run"):
        op = sub.add_parser(name)
        op.add_argument("manifest", type=Path)
        op.add_argument("--key", required=True)
        if name == "run":
            op.add_argument("--output", type=Path, required=True)
            op.add_argument("--wait", type=float, default=3600)
    for name in (
        "batch",
        "task",
        "cancel",
        "retry",
        "versions",
        "quality",
        "screen",
        "pause",
        "resume",
        "feedback",
        "process",
        "download",
        "export",
        "original",
    ):
        op = sub.add_parser(name)
        op.add_argument("id")
        if name in ("feedback", "process"):
            op.add_argument("file", type=Path)
        if name in ("retry", "feedback", "process"):
            op.add_argument("--key", required=True)
        if name in ("resume", "pause"):
            op.add_argument("--gpu-hours", type=float)
        if name == "download":
            op.add_argument("member")
        if name in ("download", "export", "original"):
            op.add_argument("output", type=Path)
    op = sub.add_parser("create-project")
    op.add_argument("name")
    op.add_argument("--key", required=True)
    op = sub.add_parser("create-character")
    op.add_argument("project_id")
    op.add_argument("file", type=Path)
    op.add_argument("--key", required=True)
    op = sub.add_parser("upload")
    op.add_argument("character_id")
    op.add_argument("file", type=Path)
    op.add_argument("--purpose", default="main")
    op.add_argument("--label", default="")
    op.add_argument("--key", required=True)
    a = p.parse_args()
    try:
        with Client(
            a.url,
            token_file=a.token_file,
            poll_interval=a.poll,
            timeout=a.timeout,
            connect_timeout=a.connect_timeout,
        ) as c:
            if a.cmd in ("submit", "run"):
                receipt = submit_manifest(c, a.manifest, a.key)
                result = receipt.model_dump(mode="json")
                if a.cmd == "run":
                    print(receipt.model_dump_json(), file=sys.stderr, flush=True)
                    result = c.wait(receipt.batch_id, a.wait)
                    if result["status"] != "completed":
                        raise RuntimeError("批次 " + result["status"])
                    c.export(receipt.batch_id, a.output)
            elif a.cmd == "create-project":
                result = c.create_project(Project(name=a.name), a.key)
            elif a.cmd == "create-character":
                result = c.create_character(
                    a.project_id, Character.model_validate(read(a.file)), a.key
                )
            elif a.cmd == "upload":
                result = c.upload(
                    a.character_id,
                    a.file,
                    Reference(purpose=a.purpose, label=a.label),
                    a.key,
                )
            elif a.cmd in ("library", "catalog", "gpu", "queue", "costs"):
                result = getattr(c, a.cmd)()
            elif a.cmd == "screen":
                from .quality import screen

                result = screen(c.quality_report(a.id)).model_dump(mode="json")
            elif a.cmd in ("task", "batch", "versions", "quality", "cancel"):
                result = getattr(c, a.cmd)(a.id)
            elif a.cmd in ("pause", "resume"):
                result = c.control(
                    a.id, BatchControl(paused=a.cmd == "pause", gpu_hours=a.gpu_hours)
                )
            elif a.cmd == "feedback":
                result = c.feedback(a.id, Feedback.model_validate(read(a.file)), a.key)
            elif a.cmd == "process":
                result = c.process(a.id, Recipe.model_validate(read(a.file)), a.key)
            elif a.cmd == "retry":
                result = c.retry(a.id, a.key)
            elif a.cmd == "download":
                result = c.download(a.id, a.member, a.output)
            else:
                result = getattr(c, a.cmd)(a.id, a.output)
            print(json.dumps(result, default=str, ensure_ascii=False, indent=2))
    except (ValueError, OSError, httpx.HTTPError, FoxMotionError, RuntimeError) as exc:
        p.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
