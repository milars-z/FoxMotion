"""Produce a design edition with independently named clips, preserving every earlier edition."""

import argparse
import hashlib
import re
import time
from pathlib import Path
from typing import Literal

import httpx
from filelock import FileLock
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from foxmotion_sdk.client import Client
from foxmotion_sdk.models import Batch, Character, Project, Recipe, Reference, Task
from scripts.unit_production import digest, inside, read, write
from scripts.unit_results import archive_clip
from scripts.unit_review import make_sheet


class Clip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    kind: Literal["idle", "walk", "attack", "skill", "death"]
    operation: Literal["reuse", "render", "retime", "matte"]
    previous: str | None = None
    reason: str
    prompt: str = Field(default="", max_length=2200)
    resolution: str = "608x352"
    duration: int = 2
    loop: bool = False


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    reference: str
    original: str
    props: str
    clips: list[Clip]


def load_cards(root):
    cfg = read(root / "_生产/V2/编排.json")
    doc = inside(root, cfg["design"])
    if hashlib.sha256(doc.read_bytes()).hexdigest() != cfg["design_sha256"]:
        raise ValueError("设计稿已改变，请核对并更新编排")
    parts = re.split(
        r"^### (F\d+) · ([^\r\n]+)\s*$", doc.read_text("utf-8-sig"), flags=re.MULTILINE
    )
    sections = {
        parts[n]: (parts[n + 1].strip(), parts[n + 2].split("\n## ")[0])
        for n in range(1, len(parts), 3)
    }
    cards = [Card.model_validate(x) for x in cfg["units"]]
    if len(cards) != len(sections) or {u.id for u in cards} != set(sections):
        raise ValueError("设计与编排的单位不一致")
    for u in cards:
        title, body = sections[u.id]
        head = re.search(r"^\*\*制作 (\d+) 条\*\*[^\S\n]*(.+)$", body, re.MULTILINE)
        labels = [s.strip() for s in head[2].split("／")] if head else []
        if (
            not head
            or title != u.name
            or labels != [a.title for a in u.clips]
            or len(labels) != int(head[1])
            or len(set(labels)) != len(labels)
        ):
            raise ValueError(f"动作名、顺序或数目与设计不符 {u.id}")
        folder = inside(root, u.name)
        for path in (u.original, u.reference):
            if not inside(folder, path).is_file():
                raise ValueError(f"参考图缺失 {path}")
        for c in u.clips:
            if re.search(r'[<>:"/\\|?*]', c.title) or c.title in (".", ".."):
                raise ValueError("动作名不能作文件名")
            if c.previous and not inside(folder, c.previous).is_dir():
                raise ValueError(f"旧候选缺失 {u.id}/{c.title}")
            if c.operation == "render" and not c.prompt:
                raise ValueError("缺少生成要求")
            if c.operation != "render" and not c.previous:
                raise ValueError("缺少原素材")
    return cfg, cards


def location(root, u, c):
    if c.operation == "reuse":
        return inside(root / u.name, c.previous)
    base = root / u.name / "V2" / c.title
    selection = base / "当前导出.json"
    directory = read(selection)["directory"] if selection.is_file() else "."
    return base if directory == "." else inside(base, directory)


def audit_previous(root):
    from scripts.unit_production import LABELS, active_folder, book
    from scripts.unit_video import source_identity

    _, cards = load_cards(root)
    old = book(root)[1]
    rows = []
    for u in cards:
        folder = root / u.name
        old_unit = next(v for v in old if v.id == u.id)
        for kind in old_unit.actions:
            src = active_folder(folder / LABELS[kind])
            matches = [
                c
                for c in u.clips
                if c.previous and inside(folder, c.previous) == src.resolve()
            ]
            rows.append(
                {
                    "unit": u.id,
                    "old_action": kind,
                    "path": src.relative_to(root).as_posix(),
                    "source_sha256": source_identity(src),
                    "outcome": [
                        {"title": c.title, "operation": c.operation, "reason": c.reason}
                        for c in matches
                    ],
                    "disposition": "已对照"
                    if matches
                    else "保留历史文件，本版无独立槽位",
                }
            )
    write(root / "_生产/V2/旧资源核查.json", {"clips": rows, "total": len(rows)})
    return len(rows)


def select_candidate(root, u, c, spec):
    from scripts.unit_video import source_identity

    if c.operation == "reuse":
        raise ValueError("原样复用项没有本版候选")
    base = root / u.name / "V2" / c.title
    candidate = base if spec["directory"] == "." else inside(base, spec["directory"])
    if source_identity(candidate) != spec["source_sha256"]:
        raise ValueError("候选原片不匹配")
    for side in ("left", "right"):
        if not (candidate / f"{c.kind}-{side}/animation.json").is_file():
            raise ValueError("缺少双向导出")
    write(
        base / "当前导出.json",
        {
            "directory": candidate.relative_to(base).as_posix(),
            "source_sha256": spec["source_sha256"],
            "reason": spec["reason"],
        },
    )


def submit(root, client, only, hours):
    cfg, cards = load_cards(root)
    if only and not set(only) <= {u.id for u in cards}:
        raise ValueError("未知单位")
    label = cfg["project"]
    key = "edition/" + digest([label, cfg["design_sha256"]])
    project = client.create_project(Project(name=label), key + "/project")
    for u in cards:
        if only and u.id not in only:
            continue
        folder = root / u.name
        pending = [c for c in u.clips if c.operation == "render"]
        if not pending:
            continue
        out = folder / "V2"
        out.mkdir(exist_ok=True)
        ref = inside(folder, u.reference)
        signature = digest(
            [
                u.id,
                u.name,
                u.props,
                hashlib.sha256(ref.read_bytes()).hexdigest(),
                [c.model_dump() for c in pending],
                cfg["camera"],
            ]
        )
        stem = key + "/" + u.id + "/" + signature
        frozen, receipt = out / "任务请求.json", out / "任务回执.json"
        with FileLock(str(out / "提交.lock"), timeout=5):
            if receipt.exists():
                if read(receipt)["signature"] != signature:
                    raise ValueError("任务已提交但设计已改变")
                continue
            if frozen.exists():
                saved = read(frozen)
                if saved["signature"] != signature:
                    raise ValueError("已有不同任务请求")
                batch = Batch.model_validate(saved["batch"])
            else:
                cid = client.create_character(
                    project,
                    Character(name=u.name, weapon=u.props, background="#cb0789"),
                    stem + "/character",
                )
                rid = client.upload(
                    cid,
                    ref,
                    Reference(purpose="main", label=u.id + " V2 向右参考"),
                    stem + "/reference",
                )
                tasks = []
                with Image.open(ref) as board:
                    plate = "#{:02x}{:02x}{:02x}".format(
                        *board.convert("RGB").getpixel((0, 0))
                    )
                for c in pending:
                    prompt = cfg["camera"] + " " + u.props + " " + c.prompt
                    tasks.append(
                        Task(
                            character_id=cid,
                            references=[rid],
                            route="reference",
                            direction="右",
                            fixed_root=c.kind != "walk",
                            displacement=c.kind == "walk",
                            description=c.prompt,
                            prompt_override=prompt,
                            duration=c.duration,
                            resolution=c.resolution,
                            steps=4,
                            seed=int(digest([stem, c.title])[:8], 16) % 2147483647,
                            profile="ref2va_turbo",
                            recipe=Recipe(
                                animation_name=c.kind + "_right",
                                key=plate,
                                border_only=False,
                                loop=c.loop,
                            ),
                        )
                    )
                batch = Batch(
                    tasks=tasks,
                    tier="custom",
                    max_tasks=len(tasks),
                    gpu_hours=round(hours * len(tasks), 4),
                    max_retries=0,
                )
                write(
                    frozen,
                    {"signature": signature, "batch": batch.model_dump(mode="json")},
                )
            got = client.submit(batch, stem + "/batch")
            write(
                receipt,
                {
                    "signature": signature,
                    "batch_id": str(got.batch_id),
                    "jobs": dict(
                        zip(
                            [c.title for c in pending],
                            [i.model_dump(mode="json") for i in got.tasks],
                            strict=True,
                        )
                    ),
                },
            )
            print(u.id, u.name, len(pending), got.batch_id, flush=True)


def collect(root, client, only, poll):
    _, cards = load_cards(root)
    active = [
        u
        for u in cards
        if (not only or u.id in only) and any(c.operation == "render" for c in u.clips)
    ]
    while active:
        waiting = []
        for u in active:
            folder = root / u.name
            out = folder / "V2"
            rec = read(out / "任务回执.json")
            try:
                state = client.batch(rec["batch_id"])
            except httpx.TransportError:
                waiting.append(u)
                continue
            write(out / "队列状态.json", state)
            statuses = {t["job_id"]: t["status"] for t in state["tasks"]}
            for c in u.clips:
                if c.operation != "render":
                    continue
                item = rec["jobs"][c.title]
                if statuses[item["job_id"]] == "completed":
                    dest = out / c.title
                    try:
                        archive_clip(out, dest, c.kind, c.loop, client, item)
                    except httpx.TransportError:
                        if u not in waiting:
                            waiting.append(u)
                        break
                    if not (dest / "审片联系图.jpg").exists():
                        make_sheet(dest, c.kind, inside(folder, u.original))
            if state["status"] in (
                "failed",
                "canceled",
                "paused",
                "budget_exhausted",
                "interrupted",
            ):
                raise RuntimeError(f"{u.id} {state['status']}")
            if any(
                s in ("failed", "canceled", "interrupted") for s in statuses.values()
            ):
                raise RuntimeError(f"{u.id} {statuses}")
            if state["status"] != "completed" and u not in waiting:
                waiting.append(u)
        active = waiting
        if active:
            time.sleep(poll)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "action",
        choices=[
            "check",
            "submit",
            "collect",
            "gallery",
            "publish",
            "clock",
            "edges",
            "retake",
            "fringe",
            "inner",
            "audit",
            "select",
            "edit",
        ],
    )
    ap.add_argument("root", type=Path)
    ap.add_argument("--units", nargs="+")
    ap.add_argument("--token-file", type=Path)
    ap.add_argument("--hours-per-task", type=float, default=0.09)
    ap.add_argument("--poll", type=int, default=9)
    ap.add_argument("--spec", type=Path)
    a = ap.parse_args()
    if not 0 < a.hours_per_task <= 1 or a.poll < 1:
        ap.error("预算或轮询无效")
    root = a.root.resolve()
    if (root / "资源清单.json").is_file():
        from scripts.unit_library_check import gallery, verify

        if a.action in ("check", "publish"):
            print(verify(root))
        if a.action in ("gallery", "publish"):
            print(gallery(root))
        if a.action not in ("check", "gallery", "publish"):
            ap.error("当前路径是游戏发布目录。请在制作工作目录中修改或提交候选。")
        return
    if a.action in ("gallery", "publish"):
        from scripts.unit_gallery import publish

        print(
            publish(root, verify=a.action == "publish", promote=a.action == "publish")
        )
        return
    if a.action == "audit":
        print(audit_previous(root))
        return
    if a.action in ("clock", "edges", "fringe", "inner", "select", "edit"):
        from scripts.unit_clock import derive_clock, refine_edges, set_clock

        if not a.spec:
            ap.error("需要 --spec")
        spec = read(a.spec)
        choices = [
            (u, c)
            for u in load_cards(root)[1]
            for c in u.clips
            if (u.id, c.title) == (spec["unit"], spec["title"])
        ]
        if not choices:
            ap.error("单位或动作不在本版设计内")
        u, c = choices[0]
        if c.operation == "reuse":
            ap.error("请为复用项建立独立修订")
        if a.action == "select":
            select_candidate(root, u, c, spec)
        elif a.action == "edit":
            from scripts.unit_composite import one_region

            one_region(root, u, c, spec["edit"])
        elif a.action == "inner":
            from scripts.unit_white_matte import repair

            print(repair(root, u, c, spec["matte"]))
        elif a.action == "fringe":
            from scripts.unit_fringe import fringe

            fringe(root, u, c)
        elif a.action == "edges":
            refine_edges(root, u, c, spec["settings"])
        elif c.operation == "retime":
            derive_clock(root, u, c, spec["clock"])
        else:
            set_clock(location(root, u, c), c.kind, spec["clock"])
        return
    if a.action == "check":
        _, cards = load_cards(root)
        print(sum(len(u.clips) for u in cards))
        return
    with Client(token_file=a.token_file, timeout=120, poll_interval=a.poll) as client:
        if a.action == "retake":
            from scripts.edition_revision import Revision, revision

            if not a.spec:
                ap.error("需要 --spec")
            revision(
                root,
                client,
                Revision.model_validate(read(a.spec)),
                a.hours_per_task,
                a.poll,
            )
            return
        if a.action == "submit":
            submit(root, client, a.units, a.hours_per_task)
        else:
            collect(root, client, a.units, a.poll)


if __name__ == "__main__":
    main()
