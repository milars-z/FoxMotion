"""Submit one named-clip revision, retaining both the original and its art direction."""

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from foxmotion_sdk.models import Batch, Reference, Task
from scripts.unit_edition import load_cards, location
from scripts.unit_production import digest, inside, read, write
from scripts.unit_results import archive_clip
from scripts.unit_review import make_sheet
from scripts.unit_video import checksum, source_identity


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str
    title: str
    version: str = Field(pattern=r"^v[1-9][0-9]*$")
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    reference: str
    instruction: str = Field(min_length=1, max_length=2200)
    seed: int = Field(ge=0, le=2147483647)


def revision(root, client, spec, hours, poll):
    cfg, cards = load_cards(root)
    u = next(u for u in cards if u.id == spec.unit)
    c = next(c for c in u.clips if c.title == spec.title)
    folder = root / u.name
    base = folder / "V2" / c.title
    out = base / "复拍" / spec.version
    out.mkdir(parents=True, exist_ok=True)
    ref = inside(folder, spec.reference)
    sig = digest([spec.model_dump(), checksum(ref)])
    with FileLock(str(out / "制作.lock"), timeout=3):
        frozen = out / "请求.json"
        receipt = out / "回执.json"
        if frozen.is_file():
            req = read(frozen)
            if req["signature"] != sig:
                raise ValueError("该版本已冻结不同要求")
            batch = Batch.model_validate(req["batch"])
        else:
            if source_identity(location(root, u, c)) != spec.source_sha256:
                raise ValueError("原片不符")
            initial = read(folder / "V2/任务请求.json")["batch"]["tasks"]
            titles = [x.title for x in u.clips if x.operation == "render"]
            task = Task.model_validate(initial[titles.index(c.title)])
            rid = client.upload(
                task.character_id,
                ref,
                Reference(purpose="pose", label=u.id + " " + spec.version),
                sig + "/pose",
            )
            prompt = cfg["camera"] + " " + u.props + " " + spec.instruction
            task = Task.model_validate(
                {
                    **task.model_dump(),
                    "references": [rid],
                    "priority": 1,
                    "seed": spec.seed,
                    "description": spec.instruction,
                    "prompt_override": prompt,
                }
            )
            batch = Batch(
                tier="custom", tasks=[task], max_tasks=1, max_retries=0, gpu_hours=hours
            )
            write(
                frozen,
                {
                    "signature": sig,
                    "batch": batch.model_dump(mode="json"),
                    "spec": spec.model_dump(),
                },
            )
        if not receipt.is_file():
            write(receipt, client.submit(batch, sig + "/batch").model_dump(mode="json"))
        rec = read(receipt)
        state = client.wait(rec["batch_id"], timeout=7200)
        write(out / "队列状态.json", state)
        if state["status"] != "completed":
            raise RuntimeError(state["status"])
        dest = out / "成品"
        archive_clip(folder / "V2", dest, c.kind, c.loop, client, rec["tasks"][0])
        make_sheet(dest, c.kind, inside(folder, u.original))
        return dest
