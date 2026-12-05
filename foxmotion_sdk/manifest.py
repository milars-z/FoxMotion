"""Repeatable JSON or YAML library setup and multi-character submission."""

import hashlib
import json
from pathlib import Path
from uuid import UUID

from pydantic import Field

from .client import Client
from .models import Batch, Character, Project, Receipt, Reference, Strict, Task, Tier
from .sideview import SideView


class ImageInput(Reference):
    path: Path


class Action(Task):
    character_id: None = None
    sideview: SideView | None = None


class Entry(Strict):
    character: Character
    images: list[ImageInput] = Field(min_length=1, max_length=9)
    actions: list[Action] = Field(min_length=1, max_length=32)


class Manifest(Strict):
    project: Project
    characters: list[Entry] = Field(min_length=1, max_length=32)
    tier: Tier = "draft"
    gpu_hours: float = Field(gt=0, le=24)
    max_tasks: int = Field(32, ge=1, le=32)
    max_retries: int = Field(0, ge=0, le=3)


def read(path: Path):
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".yaml", ".yml"):
        import yaml

        return yaml.safe_load(text)
    return json.loads(text)


def submit_manifest(
    client: Client, path: Path, key: str, asset_root: Path | None = None
) -> Receipt:
    path = Path(path)
    spec = Manifest.model_validate(read(path))
    limits = spec.model_dump(exclude={"project", "characters"})

    def make_task(a, entry, cid, ref_ids):
        fields = a.model_dump(exclude={"character_id", "sideview"}, exclude_unset=True)
        if a.sideview is None:
            return Task(character_id=cid, **fields)
        side = a.sideview
        indices = [side.reference_index]
        if side.contact_pose_index is not None:
            indices.append(side.contact_pose_index)
        if max(indices) >= len(ref_ids) or len(set(indices)) != len(indices):
            raise ValueError("sideview 参考图序号越界或重复")
        if a.direction != "右" or a.references is not None or a.prompt_override:
            raise ValueError(
                "横版模板使用向右参考图；请用 reference_index 选图，用 instruction 补充动作"
            )
        description = " ".join(
            filter(
                None,
                (
                    entry.character.proportions,
                    entry.character.style,
                    entry.character.weapon,
                    entry.character.prompt,
                    a.description,
                    a.stages,
                    a.effects,
                ),
            )
        )
        defaults = side.defaults(description, entry.character.background)
        if "recipe" in fields:
            fields["recipe"] = {**defaults["recipe"].model_dump(), **fields["recipe"]}
        return Task(
            character_id=cid,
            **{**defaults, **fields, "references": [ref_ids[i] for i in indices]},
        )

    # Check the whole manifest and all input paths before the first HTTP write.
    Batch(
        tasks=[
            make_task(
                a, c, UUID(int=0), [UUID(int=j + 1) for j in range(len(c.images))]
            )
            for c in spec.characters
            for a in c.actions
        ],
        **limits,
    )
    paths = []
    for c in spec.characters:
        group = [(path.parent / r.path).resolve() for r in c.images]
        if asset_root and any(
            not p.is_relative_to(asset_root.resolve()) for p in group
        ):
            raise ValueError("素材越出允许目录")
        if any(not p.is_file() for p in group):
            raise ValueError("找不到清单中的本地参考图")
        paths.append(group)
    prefix = hashlib.sha256(("manifest/" + key).encode()).hexdigest()
    project = client.create_project(spec.project, prefix + "/project")
    tasks = []
    for i, (entry, group) in enumerate(zip(spec.characters, paths, strict=True)):
        stem = f"{prefix}/{i}"
        cid = client.create_character(project, entry.character, stem + "/character")
        ref_ids = []
        for j, (image, p) in enumerate(zip(entry.images, group, strict=True)):
            ref = Reference(**image.model_dump(exclude={"path"}))
            ref_ids.append(client.upload(cid, p, ref, f"{stem}/ref/{j}"))
        tasks.extend(make_task(a, entry, cid, ref_ids) for a in entry.actions)
    return client.submit(Batch(tasks=tasks, **limits), prefix + "/batch")
