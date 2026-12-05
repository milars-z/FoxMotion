import asyncio
import json

from backend.game.queue import claim, render
from backend.worker import Worker


def test_multi_reference_batch_and_restart(client, cfg, png):
    prefix = "/api/game"
    project = client.post(prefix + "/projects", json={"name": "黎明"}).json()["id"]
    char = client.post(
        f"{prefix}/projects/{project}/characters", json={"name": "法师", "width": 64}
    ).json()["id"]
    for i, use in enumerate(("main", "weapon")):
        response = client.post(
            f"{prefix}/characters/{char}/references",
            files={
                "file": ("mage.png", png, "image/png"),
                "payload": (None, json.dumps({"purpose": use, "position": i})),
            },
        )
        assert response.status_code == 201
    task = {
        "character_id": char,
        "description": "举起法杖",
        "recipe": {"animation_name": "cast", "count": 4},
    }
    preview = client.post(prefix + "/preview", json=task).json()
    assert (
        preview["request"]["mode"] == "reference"
        and "<Picture 2> 武器" in preview["request"]["prompt"]
    )
    assert preview["recipe"]["width"] == 64
    bad = {**task, "route": "image"}
    assert client.post(prefix + "/generate", json=[task, bad]).status_code == 422
    assert not client.get("/api/jobs").json()
    made = client.post(prefix + "/generate", json=[task, {**task, "seed": 8}]).json()
    assert len(made) == 2
    worker = Worker(cfg)
    for _ in made:
        asyncio.run(worker.execute(worker.store.claim()))
        render(cfg, worker.store, claim(worker.store))
    assert all(
        v["status"] == "completed" for v in client.get(prefix + "/assets").json()
    )
    assert len(client.get(prefix + "/library").json()["references"]) == 2


def test_multi_character_batch_priority_and_reference_ownership(client, cfg, png):
    project = client.post("/api/game/projects", json={"name": "角色批次"}).json()["id"]
    tasks = []
    for priority, name in enumerate(("法师", "精灵")):
        char = client.post(
            f"/api/game/projects/{project}/characters", json={"name": name}
        ).json()["id"]
        ref = client.post(
            f"/api/game/characters/{char}/references",
            files={"file": ("art.png", png, "image/png"), "payload": (None, "{}")},
        ).json()["id"]
        tasks.append(
            {
                "character_id": char,
                "references": [ref],
                "description": "原地待机",
                "priority": priority,
            }
        )
    bad = {**tasks[1], "references": tasks[0]["references"]}
    assert client.post("/api/game/generate", json=[tasks[0], bad]).status_code == 422
    assert client.get("/api/jobs").json() == []
    submitted = client.post("/api/game/generate", json=tasks).json()
    versions = {v["id"]: v for v in client.get("/api/game/assets").json()}
    assert [versions[v["id"]]["character_id"] for v in submitted] == [
        t["character_id"] for t in tasks
    ]
    assert Worker(cfg).store.claim()["job_id"] == submitted[1]["job_id"]
