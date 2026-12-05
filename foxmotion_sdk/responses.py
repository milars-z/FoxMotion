"""Stable v1 response fields. Nested inference settings are supplied by the runtime catalog."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from .models import Recipe, Tier


class ObjectID(BaseModel):
    id: UUID


class BatchInfo(ObjectID):
    created: str
    tier: Tier
    paused: bool
    budget: float = Field(description="GPU worker wall-time budget, seconds")
    max_retries: int


class Progress(BaseModel):
    job_id: UUID
    asset_id: UUID
    status: Literal[
        "queued", "running", "completed", "failed", "canceled", "interrupted"
    ]
    stage: str
    error_message: str | None
    started_at: str | None
    finished_at: str | None
    backend: Literal["comfyui", "mock"]
    asset_status: Literal["queued", "running", "completed", "failed"]
    asset_stage: str
    cpu_seconds: float | None
    cpu_started: str | None = None
    cpu_ended: str | None = None
    attempt: int
    gpu: str | None
    vram_mib: int | None
    ram_mib: int | None
    parameters: dict[str, Any]


class Attempt(BaseModel):
    job_id: UUID
    attempt: int
    status: str
    started: str
    ended: str
    seconds: float
    engine_seconds: float | None = None
    rate: float
    cost: float
    error: str | None
    backend: str


class BatchState(BatchInfo):
    status: Literal["active", "completed", "failed", "paused", "budget_exhausted"]
    tasks: list[Progress]
    attempts: list[Attempt]
    gpu_seconds: float
    cost: float
    failed_cost: float


class Quality(BaseModel):
    asset_id: UUID
    job_id: UUID
    status: str
    stage: str
    recipe: Recipe
    human_accepted: bool
    references: list[UUID]
    summary: dict[str, Any]


class Version(ObjectID):
    created: str
    status: str
    stage: str
    accepted: bool
