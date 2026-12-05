"""Local stdio tools. Files stay beneath FOXMOTION_ASSET_ROOT."""

import os
import tempfile
from pathlib import Path
from uuid import UUID

from mcp.server.fastmcp import FastMCP, Image

from .client import Client
from .models import (
    Batch,
    BatchControl,
    Character,
    Feedback,
    Project,
    Receipt,
    Recipe,
    Reference,
)

server = FastMCP("FoxMotion Game Studio")


def local(name: str) -> Path:
    root = Path(os.environ["FOXMOTION_ASSET_ROOT"]).resolve(strict=True)
    path = (root / name).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError("路径超出素材目录")
    return path


@server.tool()
def library() -> dict:
    """List projects, characters and reference images."""
    with Client() as c:
        return c.library()


@server.tool()
def create_project(project: Project, key: str) -> str:
    with Client() as c:
        return str(c.create_project(project, key))


@server.tool()
def create_character(project_id: UUID, character: Character, key: str) -> str:
    with Client() as c:
        return str(c.create_character(project_id, character, key))


@server.tool()
def upload_reference(
    character_id: UUID, path: str, reference: Reference, key: str
) -> str:
    with Client() as c:
        return str(c.upload(character_id, local(path), reference, key))


@server.tool()
def catalog() -> dict:
    """Inspect installed models, workflows, LoRAs and verified parameter choices."""
    with Client() as c:
        return c.catalog()


@server.tool()
def submit_batch(batch: Batch, key: str) -> Receipt:
    """Submit one or more animations and return IDs immediately. Reuse the key on disconnect."""
    with Client() as c:
        return c.submit(batch, key)


@server.tool()
def batch_status(batch_id: UUID) -> dict:
    with Client() as c:
        return c.batch(batch_id)


@server.tool()
def task_status(job_id: UUID) -> dict:
    with Client() as c:
        return c.task(job_id)


@server.tool()
def control_batch(batch_id: UUID, control: BatchControl) -> dict:
    with Client() as c:
        return c.control(batch_id, control)


@server.tool()
def cancel(job_id: UUID) -> dict:
    with Client() as c:
        return c.cancel(job_id)


@server.tool()
def retry(job_id: UUID, key: str) -> dict:
    with Client() as c:
        return c.retry(job_id, key)


@server.tool()
def quality(asset_id: UUID) -> dict:
    with Client() as c:
        return c.quality(asset_id)


@server.tool()
def screen_quality(asset_id: UUID) -> Feedback:
    """Screen ten QA categories. Compare images before resolving uncertain visual findings."""
    from .quality import screen

    with Client() as c:
        return screen(c.quality_report(asset_id))


@server.tool()
def preview(asset_id: UUID, frame: int | None = None) -> Image:
    """Return a contact sheet or an individual zero-based PNG frame."""
    if frame is not None and not 0 <= frame < 128:
        raise ValueError("帧号应在 0–127")
    with tempfile.TemporaryDirectory() as tmp, Client() as c:
        member = "contact.jpg" if frame is None else f"frames/frame_{frame:03d}.png"
        path = c.download(asset_id, member, Path(tmp) / "preview")
        return Image(data=path.read_bytes(), format="jpeg" if frame is None else "png")


@server.tool()
def quality_feedback(asset_id: UUID, feedback: Feedback, key: str) -> str:
    """Record candidate issues and remedies for human review."""
    with Client() as c:
        return str(c.feedback(asset_id, feedback, key))


@server.tool()
def postprocess(job_id: UUID, recipe: Recipe, key: str) -> str:
    """Queue a new CPU-only asset version from an existing video."""
    with Client() as c:
        return str(c.process(job_id, recipe, key))


@server.tool()
def versions(job_id: UUID) -> list[dict]:
    with Client() as c:
        return c.versions(job_id)


@server.tool()
def download_asset(asset_id: UUID, member: str, destination: str) -> str:
    with Client() as c:
        return str(c.download(asset_id, member, local(destination)))


@server.tool()
def original_video(job_id: UUID, destination: str) -> str:
    with Client() as c:
        return str(c.original(job_id, local(destination)))


@server.tool()
def reference_image(reference_id: UUID, destination: str) -> str:
    with Client() as c:
        return str(c.reference(reference_id, local(destination)))


@server.tool()
def export_batch(batch_id: UUID, destination: str) -> str:
    """Download the latest completed candidate Godot versions for a whole batch."""
    with Client() as c:
        return str(c.export(batch_id, local(destination)))


def main():
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
