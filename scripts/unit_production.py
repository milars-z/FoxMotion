"""Plan, submit and collect a named-unit art book using the FoxMotion Agent API."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foxmotion_sdk.client import Client
from foxmotion_sdk.models import Batch, Character, Project, Recipe, Reference, Task

LABELS = {
    "walk": "行走",
    "idle": "待机",
    "attack": "普通攻击",
    "skill": "技能",
    "death": "死亡",
}
BASE = (
    "One full-body game miniature facing screen RIGHT in orthographic side view. Fixed camera, "
    "constant scale and ground line, preserve the exact head, limbs and props of the supplied reference. "
    "Flat solid magenta background including beneath feet, no horizon, shadow, text, camera motion or trails. "
)
MOTION = {
    "walk": "Repeatable side-scrolling locomotion cycle. ",
    "idle": "Subtle repeatable idle, remain in place. ",
    "attack": "One ordinary action for this character. ",
    "skill": "Show this specific ability clearly. ",
    "death": "Non-graphic game defeat animation; stay in the final resting pose, no recovery or dissolve. ",
}


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brief: str = Field(min_length=1, max_length=1600)
    sections: list[int] = Field(min_length=1)
    loop: bool
    duration: float = Field(gt=0, le=5)
    resolution: str = Field(pattern=r"^[1-9]\d+x[1-9]\d+$")


class Unit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,31}$")
    name: str = Field(min_length=1, max_length=60)
    props: str = Field(min_length=1, max_length=800)
    reference: str
    actions: dict[str, Brief]
    excluded: dict[str, str]


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False) as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        tmp = Path(f.name)
    os.replace(tmp, path)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def inside(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or path == root.resolve():
        raise ValueError(f"路径越界 {relative}")
    return path


def book(root):
    cfg = read(root / "_生产/编排.json")
    if cfg["schema"] != 1:
        raise ValueError("不支持的编排版本")
    design_path = inside(root, cfg["design"])
    if (
        "design_sha256" in cfg
        and hashlib.sha256(design_path.read_bytes()).hexdigest() != cfg["design_sha256"]
    ):
        raise ValueError(
            "设计已更新；请对照新版核对编排及复用结论，并更新 design_sha256"
        )
    doc = design_path.read_text("utf-8-sig")
    sections = re.split(r"^##\s+([\w-]+)\s*·\s*([^\r\n]+)\s*$", doc, flags=re.MULTILINE)
    chapters = {
        sections[i]: (
            sections[i + 1].strip(),
            re.findall(r"^- \*\*(.+?)\*\*\s*(.+)$", sections[i + 2], re.MULTILINE),
        )
        for i in range(1, len(sections), 3)
    }
    units = [Unit.model_validate(x) for x in cfg["units"]]
    if (
        len({u.id for u in units}) != len(units)
        or len({u.name.casefold() for u in units}) != len(units)
        or set(chapters) != {u.id for u in units}
    ):
        raise ValueError("单位清单与设计章节不一致")
    for u in units:
        title, notes = chapters[u.id]
        if (
            title != u.name
            or re.search(r'[<>:"/\\|?*]', u.name)
            or u.name in (".", "..")
            or u.name.endswith((".", " "))
        ):
            raise ValueError(f"单位名称无效 {u.id}")
        if (set(u.actions) | set(u.excluded)) != set(LABELS) or set(u.actions) & set(
            u.excluded
        ):
            raise ValueError(f"动作适用性未完整定义 {u.id}")
        for act in u.actions.values():
            if any(i < 0 or i >= len(notes) for i in act.sections):
                raise ValueError(f"设计条目缺失 {u.id}")
        if not inside(inside(root, u.name), u.reference).is_file():
            raise ValueError(f"缺少参考图 {u.id}")
    return cfg, units, chapters


def prepare(root):
    cfg, units, chapters = book(root)
    for u in units:
        notes = chapters[u.id][1]
        write(
            root / u.name / "单位清单.json",
            {
                "id": u.id,
                "name": u.name,
                "design": cfg["design"],
                "reference": u.reference,
                "props": u.props,
                "excluded": u.excluded,
                "actions": {
                    k: {
                        **a.model_dump(),
                        "label": LABELS[k],
                        "design_sections": [
                            {"title": notes[i][0], "text": notes[i][1]}
                            for i in a.sections
                        ],
                    }
                    for k, a in u.actions.items()
                },
            },
        )
    return cfg, units


def retained(root, u, k):
    from scripts.unit_video import source_identity

    d = root / u.name / LABELS[k]
    if not (d / "复用核对.json").is_file():
        return False
    meta = read(d / "复用核对.json")
    raw = d / "model-original-right.mp4"
    if not raw.is_file() or source_identity(d) != meta["source_sha256"]:
        raise ValueError(f"复用原片缺失或改变 {u.id}/{k}")
    for side in ("left", "right"):
        sub = d / f"{k}-{side}"
        if (
            not (sub / "preview.gif").is_file()
            or len(list((sub / "frames").glob("frame_*.png")))
            != read(sub / "animation.json")["frame_count"]
        ):
            raise ValueError(f"复用导出不完整 {u.id}/{k}/{side}")
    return True


def active_folder(base):
    pointer = base / "采用版本.json"
    if not pointer.exists():
        return base
    selection = read(pointer)
    version = selection["version"]
    if not re.fullmatch(r"v[1-9][0-9]{0,3}", version):
        raise ValueError("无效的采用版本")
    dest = inside(base, f"版本/{version}/成品")
    if not (dest / "生成记录.json").is_file():
        raise ValueError("采用版本未完成归档")
    if read(dest / "生成记录.json")["source_sha256"] != selection["source_sha256"]:
        raise ValueError("采用版本与原片记录不一致")
    return dest


def build_task(unit, action, brief, cid, ref):
    prompt = BASE + unit.props + " " + MOTION[action] + brief.brief
    if brief.loop:
        prompt += " Return to a matching phase for the loop."
    seed = int(digest([unit.id, action, prompt])[:8], 16) % 2147483647
    return Task(
        character_id=cid,
        references=[ref],
        description=brief.brief,
        direction="右",
        route="reference",
        fixed_root=action != "walk",
        displacement=action == "walk",
        profile="ref2va_turbo",
        resolution=brief.resolution,
        duration=brief.duration,
        steps=4,
        seed=seed,
        prompt_override=prompt,
        recipe=Recipe(
            animation_name=action + "_right",
            count=20,
            fps=12,
            width=608,
            square_size=256,
            key="#d0048e",
            tolerance=70,
            softness=45,
            border_only=False,
            despill=1,
            align="root_x" if action == "walk" else "none",
            loop=brief.loop,
            remove_loop_duplicate=False,
        ),
    )


def reuse(root, unit_id, action, source, note):
    from scripts.unit_video import silence, source_identity

    _, units = prepare(root)
    u = next((u for u in units if u.id == unit_id), None)
    if not u or action not in u.actions or not note.strip():
        raise ValueError("请指定适用动作与设计核对结论")
    folder = root / u.name
    target = folder / LABELS[action]
    sha = source_identity(source)
    if target.exists():
        if (
            retained(root, u, action)
            and read(target / "复用核对.json")["source_sha256"] == sha
        ):
            return
        raise FileExistsError(target)
    if (folder / "任务请求.json").exists():
        raise ValueError("该单位已经冻结提交清单")
    with TemporaryDirectory(dir=folder) as tmp:
        dst = Path(tmp) / "package"
        dst.mkdir()
        shutil.copy2(source / "model-original-right.mp4", dst)
        for side in ("right", "left"):
            sub = source / f"{action}-{side}"
            meta = read(sub / "animation.json")
            if (
                not (sub / "preview.gif").is_file()
                or not meta["frame_count"]
                or len(list((sub / "frames").glob("frame_*.png")))
                != meta["frame_count"]
            ):
                raise ValueError("旧版缺少 GIF 或逐帧文件")
            shutil.copytree(sub, dst / sub.name)
        write(
            dst / "复用核对.json",
            {
                "unit": u.id,
                "action": action,
                "source_sha256": sha,
                "source": str(source.resolve()),
                "reason": note,
            },
        )
        if (source / "音轨记录.json").exists():
            shutil.copy2(source / "音轨记录.json", dst)
        silence(dst)
        dst.rename(target)


def submit(root, client, only, hours_per_task):
    cfg, units = prepare(root)
    if only and not set(only) <= {u.id for u in units}:
        raise ValueError("未知单位编号")
    project_key = "unit-book/" + digest(cfg["project"])
    project = client.create_project(Project(name=cfg["project"]), project_key)
    for u in units:
        if only and u.id not in only:
            continue
        folder = root / u.name
        planned = [k for k in u.actions if not retained(root, u, k)]
        ref_path = inside(folder, u.reference)
        signature = digest(
            [
                BASE,
                MOTION,
                u.model_dump(),
                planned,
                hashlib.sha256(ref_path.read_bytes()).hexdigest(),
            ]
        )
        receipt = folder / "任务回执.json"
        if receipt.exists():
            if read(receipt)["signature"] != signature:
                raise ValueError(
                    f"{u.id} 已提交，当前编排已改变；请选择新的生产目录或显式制作新版本"
                )
            continue
        if not planned:
            continue
        stem = project_key + "/" + u.id
        cid = client.create_character(
            project,
            Character(name=u.name, weapon=u.props, background="#d0048e"),
            stem + "/char/" + digest(u.props),
        )
        ref = client.upload(
            cid,
            ref_path,
            Reference(purpose="main", label="向右单位参考"),
            stem + "/ref/" + signature,
        )
        tasks = [build_task(u, k, u.actions[k], cid, ref) for k in planned]
        batch = Batch(
            tier="custom",
            gpu_hours=round(hours_per_task * len(tasks), 4),
            max_tasks=len(tasks),
            max_retries=0,
            tasks=tasks,
        )
        # Record the exact replayable request before the HTTP write. After a lost response
        # even a different invocation must submit the same budget, task order and key.
        request = folder / "任务请求.json"
        if request.exists():
            saved = read(request)
            if saved["signature"] != signature:
                raise ValueError(f"{u.id} 已有不同的待提交请求")
            batch = Batch.model_validate(saved["batch"])
        else:
            write(
                request,
                {"signature": signature, "batch": batch.model_dump(mode="json")},
            )
        result = client.submit(batch, stem + "/batch/" + signature)
        write(
            receipt,
            {
                "signature": signature,
                "batch_id": str(result.batch_id),
                "actions": dict(
                    zip(
                        planned,
                        [i.model_dump(mode="json") for i in result.tasks],
                        strict=True,
                    )
                ),
            },
        )
        print(u.id, u.name, len(tasks), result.batch_id, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "plan",
            "reuse",
            "submit",
            "collect",
            "run",
            "report",
            "handoff",
            "review",
            "retake",
            "select",
            "rekey",
            "silent",
            "verify",
        ],
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--units", nargs="+")
    parser.add_argument("--action", choices=LABELS)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--note")
    parser.add_argument("--decision", type=Path)
    parser.add_argument("--take", type=Path)
    parser.add_argument("--hours-per-task", type=float, default=0.07)
    parser.add_argument("--poll", type=float, default=15)
    args = parser.parse_args()
    root = args.root.resolve()
    if not 0 < args.hours_per_task <= 1 or args.poll < 1:
        parser.error("预算或轮询间隔无效")
    if args.command == "verify":
        from scripts.unit_results import verify_book

        print(verify_book(root))
        return
    if args.command == "silent":
        from scripts.unit_video import silence_book

        print(silence_book(root))
        return
    if args.command == "plan":
        prepare(root)
        return
    if args.command in ("retake", "select", "rekey"):
        from unit_retake import MatteRevision, Revision, rekey, retake, select

        if not args.take:
            parser.error("需要 --take 指向返修单")
        raw = read(args.take)
        request = (MatteRevision if "tolerance" in raw else Revision).model_validate(
            raw
        )
        if args.command == "rekey":
            if not isinstance(request, MatteRevision):
                parser.error("需要 CPU 抠图参数")
            rekey(root, request)
            return
        if args.command == "select":
            if not args.note:
                parser.error("select 需要视觉比较结论 --note")
            select(root, request, args.note)
        else:
            if not isinstance(request, Revision):
                parser.error("需要 GPU 返修单")
            with Client(
                token_file=args.token_file, timeout=100, poll_interval=args.poll
            ) as c:
                retake(root, c, request, args.hours_per_task)
        return
    if args.command == "reuse":
        if len(args.units or []) != 1 or not (
            args.action and args.source and args.note
        ):
            parser.error("reuse 需要单个 --units、--action、--source 和 --note")
        with FileLock(str(root / "_生产/submit.lock"), timeout=2):
            reuse(root, args.units[0], args.action, args.source, args.note)
        return
    if args.command == "report":
        from unit_results import report

        report(root)
        return
    if args.command in ("handoff", "review"):
        from unit_review import Decision, handoff, review

        if args.command == "review":
            if not args.decision:
                parser.error("review 需要 --decision JSON 文件")
            review(root, Decision.model_validate(read(args.decision)))
        else:
            print(handoff(root))
        return
    with Client(token_file=args.token_file, timeout=100) as c:
        if args.command in ("submit", "run"):
            with FileLock(str(root / "_生产/submit.lock"), timeout=2):
                submit(root, c, args.units, args.hours_per_task)
        if args.command in ("collect", "run"):
            from unit_results import collect

            with FileLock(str(root / "_生产/collect.lock"), timeout=2):
                collect(root, c, args.units, args.poll)


if __name__ == "__main__":
    main()
