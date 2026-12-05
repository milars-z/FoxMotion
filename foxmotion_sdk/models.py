from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Moment = Annotated[float, Field(ge=0, le=600, allow_inf_nan=False)]
Index = Annotated[int, Field(ge=0, lt=128)]
Millis = Annotated[int, Field(ge=10, le=60000)]
Offset = Annotated[int, Field(ge=-2048, le=2048)]


class Recipe(Strict):
    animation_name: str = Field(
        "idle", min_length=1, max_length=80, pattern=r"^[\w -]+$"
    )
    count: int = Field(16, ge=1, le=128)
    sample_fps: float | None = Field(None, gt=0, le=120)
    start: Moment = 0
    end: Moment | None = None
    times: list[Moment] = Field(default_factory=list, max_length=128)
    fps: float = Field(12, ge=1, le=60)
    loop: bool = True
    remove_loop_duplicate: bool = True
    key: str | None = Field("#00ff00", pattern=r"^#[0-9A-Fa-f]{6}$")
    tolerance: int = Field(64, ge=0, le=255)
    softness: int = Field(32, ge=0, le=255)
    despill: Unit = 0
    border_only: bool = True
    segmentation: Literal["color", "u2netp", "u2netp_color", "light_matte"] = "color"
    floor_cleanup: Unit = 1
    temporal: Unit = 0
    align: Literal["none", "root_x", "feet"] = "none"
    pivot: tuple[Unit, Unit] = (0.5, 1)
    mirror: bool = False
    width: int | None = Field(None, ge=8, le=2048)
    square_size: int | None = Field(None, ge=8, le=2048)
    order: list[Index] = Field(default_factory=list, max_length=128)
    durations: list[Millis] = Field(default_factory=list, max_length=128)
    offsets: dict[Index, tuple[Offset, Offset]] = Field(
        default_factory=dict, max_length=128
    )
    events: dict[Index, Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        default_factory=dict, max_length=128
    )
    columns: int | None = Field(None, ge=1, le=128)
    rows: int | None = Field(None, ge=1, le=128)
    padding: int = Field(0, ge=0, le=64)
    sheet_width: int | None = Field(None, ge=8, le=16384)
    sheet_height: int | None = Field(None, ge=8, le=16384)

    @model_validator(mode="after")
    def ranges(self):
        if self.end is not None and self.end <= self.start:
            raise ValueError("结束时间必须晚于开始时间")
        if self.times and self.sample_fps:
            raise ValueError("指定时间点与抽样 FPS 只能选择一种")
        expected_samples = len(self.times) or (None if self.sample_fps else self.count)
        expected_output = len(self.order) or expected_samples
        if (
            self.order
            and expected_samples is not None
            and max(self.order) >= expected_samples
        ):
            raise ValueError("选帧超出计划抽取范围")
        if (
            self.durations
            and expected_output is not None
            and len(self.durations) != expected_output
        ):
            raise ValueError("逐帧时长数量必须与选帧数量一致")
        if expected_output is not None and any(
            i >= expected_output for i in (*self.offsets, *self.events)
        ):
            raise ValueError("偏移或事件帧号超出范围")
        return self


Text = Annotated[str, Field(max_length=800)]
Name = Annotated[str, Field(min_length=1, max_length=80, pattern=r".*\S.*")]
Use = Literal[
    "main",
    "front",
    "side",
    "back",
    "weapon",
    "clothing",
    "effect",
    "pose",
    "start",
    "end",
]


class Project(Strict):
    name: Name


class Character(Project):
    style: Text = ""
    proportions: Text = ""
    weapon: Text = ""
    view: Text = "2D 侧视"
    prompt: Text = ""
    background: str = Field("#00ff00", pattern=r"^#[a-fA-F0-9]{6}$")
    width: int = Field(256, ge=8, le=2048)
    pivot: tuple[Unit, Unit] = (0.5, 1)
    profile: str = "workflow_default"
    lora: str | None = None


class Reference(Strict):
    purpose: Use = "main"
    label: str = Field("", max_length=100)
    position: int = Field(0, ge=0, le=100000)


class Task(Strict):
    character_id: UUID
    description: str = Field(min_length=1, max_length=2000)
    stages: Text = ""
    direction: Literal["左", "右"] = "右"
    displacement: bool = False
    fixed_root: bool = True
    effects: Text = ""
    constraints: bool = True
    reuse_start: bool = False
    route: Literal["auto", "image", "reference"] = "auto"
    references: list[UUID] | None = Field(None, max_length=9)
    profile: str | None = None
    lora: str | None = None
    strength: float = Field(0.8, ge=0, le=1.5)
    prompt_override: str | None = Field(None, min_length=1, max_length=4000)
    duration: float | None = Field(None, gt=0, le=600)
    resolution: str | None = Field(None, pattern=r"^[1-9][0-9]{0,4}x[1-9][0-9]{0,4}$")
    steps: int | None = Field(None, ge=1, le=1000)
    seed: int = Field(-1, ge=-1, le=2147483647)
    recipe: Recipe = Field(default_factory=Recipe)
    priority: int = Field(0, ge=0, le=9)
    retries: int = Field(0, ge=0, le=3)


Tier = Literal["draft", "production", "custom"]


class Batch(Strict):
    tasks: list[Task] = Field(min_length=1, max_length=32)
    tier: Tier = "draft"
    max_tasks: int = Field(32, ge=1, le=32)
    gpu_hours: float = Field(gt=0, le=24)
    max_retries: int = Field(0, ge=0, le=3)

    @model_validator(mode="after")
    def limits(self):
        if len(self.tasks) > self.max_tasks or any(
            t.retries > self.max_retries for t in self.tasks
        ):
            raise ValueError("任务数量或自动重试超过清单限制")
        return self


class Item(Strict):
    job_id: UUID
    asset_id: UUID


class Receipt(Strict):
    batch_id: UUID
    tasks: list[Item]


class Finding(Strict):
    check: Literal[
        "appearance",
        "weapon",
        "action",
        "gait",
        "loop",
        "duplicates",
        "background",
        "alpha",
        "position",
        "size",
    ]
    result: Literal["pass", "issue", "uncertain"]
    remedy: Literal["none", "postprocess", "regenerate", "human_review"]
    frames: list[Index] = Field(default_factory=list, max_length=128)
    detail: str = Field(min_length=1, max_length=1200)


class Feedback(Strict):
    findings: list[Finding] = Field(min_length=1, max_length=30)
    suggestion: str = Field("", max_length=2000)


class BatchControl(Strict):
    paused: bool
    gpu_hours: float | None = Field(None, gt=0, le=24)
