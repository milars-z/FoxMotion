"""Run one art-directed revision while preserving the original candidate."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from foxmotion_sdk.models import Batch, Reference, Task
from scripts.sideview_export import export
from scripts.unit_production import (
    BASE,
    LABELS,
    active_folder,
    book,
    digest,
    inside,
    read,
    write,
)
from scripts.unit_results import archive
from scripts.unit_review import make_sheet
from scripts.unit_video import silence, source_identity


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    action: str
    version: str = Field(pattern=r"^v[1-9][0-9]{0,3}$")
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    instruction: str = Field(min_length=1, max_length=2100)
    references: list[str] = Field(min_length=1, max_length=3)
    seed: int = Field(ge=0, le=2147483647)
    priority: int = Field(default=0, ge=0, le=9)


def retake(root, client, spec, budget):
    _, units, _ = book(root)
    u = next((u for u in units if u.id == spec.unit), None)
    if not u or spec.action not in u.actions:
        raise ValueError("不适用的动作")
    k = spec.action
    folder = root / u.name
    parent = folder / LABELS[k]
    version = parent / "版本" / spec.version
    version.mkdir(parents=True, exist_ok=True)
    refs = [inside(folder, path) for path in spec.references]
    signature = digest(
        [spec.model_dump(), [hashlib.sha256(p.read_bytes()).hexdigest() for p in refs]]
    )
    key = "unit-revision/" + digest([u.id, k, spec.source_sha256, spec.version])
    with FileLock(str(version / "制作.lock"), timeout=2):
        frozen = version / "返修请求.json"
        receipt_path = version / "任务回执.json"
        if frozen.exists():
            saved = read(frozen)
            if saved.get("signature") != signature:
                raise ValueError("版本号已绑定不同的返修要求")
            batch = Batch.model_validate(saved["batch"])
        else:
            if source_identity(active_folder(parent)) != spec.source_sha256:
                raise ValueError("返修针对不同原片")
            tasks = read(folder / "任务请求.json")["batch"]["tasks"]
            actions = list(read(folder / "任务回执.json")["actions"])
            if k not in actions:
                raise ValueError("此候选缺少原始任务；请编排为新的制作批次")
            task = Task.model_validate(tasks[actions.index(k)])
            uploaded = [
                client.upload(
                    task.character_id,
                    p,
                    Reference(
                        purpose="main" if i == 0 else "pose",
                        label=f"{u.id} {spec.version} {i + 1}",
                    ),
                    key + f"/ref/{i}/" + signature,
                )
                for i, p in enumerate(refs)
            ]
            task = Task.model_validate(
                {
                    **task.model_dump(),
                    "references": uploaded,
                    "seed": spec.seed,
                    "priority": spec.priority,
                    "description": spec.instruction,
                    "prompt_override": BASE + u.props + " " + spec.instruction,
                }
            )
            batch = Batch(
                tier="custom",
                gpu_hours=budget,
                max_tasks=1,
                max_retries=0,
                tasks=[task],
            )
            write(
                frozen,
                {
                    "signature": signature,
                    "spec": spec.model_dump(),
                    "batch": batch.model_dump(mode="json"),
                },
            )
        if not receipt_path.exists():
            receipt = client.submit(batch, key + "/batch")
            write(receipt_path, receipt.model_dump(mode="json"))
        r = read(receipt_path)
        state = client.wait(r["batch_id"], timeout=7200)
        write(version / "队列状态.json", state)
        if state["status"] != "completed":
            raise RuntimeError(f"返修批次 {state['status']}")
        dest = version / "成品"
        archive(root, u, k, client, r["tasks"][0], target=dest)
        make_sheet(dest, k, folder / "参考/原画.png")
        print(dest, flush=True)


def select(root, spec, note):
    _, units, _ = book(root)
    unit = next((u for u in units if u.id == spec.unit), None)
    if not unit or spec.action not in unit.actions:
        raise ValueError("不适用的动作")
    base = root / unit.name / LABELS[spec.action]
    version = base / "版本" / spec.version
    if read(version / "返修请求.json")["spec"] != spec.model_dump():
        raise ValueError("返修单与候选不符")
    dest = inside(base, f"版本/{spec.version}/成品")
    record = read(dest / "生成记录.json")
    if source_identity(dest) != record["source_sha256"]:
        raise ValueError("候选原片校验失败")
    write(
        base / "采用版本.json",
        {
            "version": spec.version,
            "source_sha256": record["source_sha256"],
            "reason": note,
            "formal_approval": False,
        },
    )


class MatteRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    action: str
    version: str = Field(pattern=r"^v[1-9][0-9]{0,3}$")
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    tolerance: int = Field(ge=0, le=255)
    softness: int = Field(ge=1, le=255)
    border_only: bool = False
    clean_magenta_glow: bool = False


def rekey(root, spec):
    _, units, _ = book(root)
    u = next((u for u in units if u.id == spec.unit), None)
    if not u or spec.action not in u.actions:
        raise ValueError("不适用的动作")
    k = spec.action
    base = root / u.name / LABELS[k]
    current = active_folder(base)
    source = current / "model-original-right.mp4"
    if source_identity(current) != spec.source_sha256:
        raise ValueError("原片哈希已改变")
    version = base / "版本" / spec.version
    version.mkdir(parents=True, exist_ok=True)
    with FileLock(str(version / "制作.lock"), timeout=2):
        frozen = version / "返修请求.json"
        if frozen.exists() and read(frozen).get("spec") != spec.model_dump():
            raise ValueError("版本号已占用")
        write(frozen, {"type": "cpu", "spec": spec.model_dump()})
        dest = version / "成品"
        if dest.exists():
            return
        m = read(current / f"{k}-right/animation.json")
        frames = m["source_frames"]
        with TemporaryDirectory(dir=version) as tmp:
            stage = Path(tmp) / "package"
            export(
                source,
                stage,
                k,
                frames[0],
                frames[-1],
                keyframes=frames,
                loop=m["loop"],
                job_id=m.get("job_id") or m.get("source_job"),
                tolerance=spec.tolerance,
                softness=spec.softness,
                border_only=spec.border_only,
                clean_magenta_glow=spec.clean_magenta_glow,
            )
            old = next(
                p
                for p in (current / "生成记录.json", current / "复用核对.json")
                if p.exists()
            )
            write(
                stage / "生成记录.json", {**read(old), "processing": spec.model_dump()}
            )
            if (current / "音轨记录.json").exists():
                write(stage / "音轨记录.json", read(current / "音轨记录.json"))
            silence(stage)
            make_sheet(stage, k, root / u.name / "参考/原画.png")
            stage.rename(dest)
