import concurrent.futures
from uuid import uuid4

import pytest

from backend.agent.tokens import issue, vault
from backend.game import production
from foxmotion_sdk.models import Batch


def login(client, cfg, scopes, name="agent"):
    token = issue(cfg, name, scopes)
    client.headers.update({"Authorization": "Bearer " + token})
    return token


def setup_character(client, png):
    def make(path, data, key):
        return client.post(
            "/api/v1/" + path, json=data, headers={"Idempotency-Key": key}
        ).json()["id"]

    p = make("projects", {"name": "狐法师"}, "project")
    c = make(f"projects/{p}/characters", {"name": "fox"}, "char")
    ref = client.post(
        f"/api/v1/characters/{c}/references",
        files={"file": ("ref.png", png, "image/png")},
        headers={"Idempotency-Key": "ref"},
    )
    assert ref.status_code == 201
    return c


def test_auth_revocation_and_operator_boundary(client, cfg, png, operator_auth):
    assert client.get("/api/v1/library").status_code == 401
    cfg.inference_backend = "comfyui"
    assert client.post("/api/game/generate", json=[]).status_code == 401
    assert client.post("/api/jobs", json={}).status_code == 401
    token = login(client, cfg, {"read"})
    assert client.get("/api/v1/library").is_success
    assert client.post("/api/v1/batches", json={}).status_code == 403
    assert (
        client.put(
            f"/api/game/assets/{uuid4()}/review", json={"accepted": True}
        ).status_code
        == 403
    )
    assert client.post("/api/game/generate", json=[]).status_code == 403
    with vault(cfg) as db:
        assert token not in str(db.execute("SELECT * FROM credentials").fetchall())
        db.execute("DELETE FROM credentials WHERE name='agent'")
    assert client.get("/api/v1/library").status_code == 401
    client.headers.pop("authorization")
    assert (
        client.post("/api/game/generate", auth=operator_auth, json=[]).status_code
        == 422
    )


def test_concurrent_replay_pause_retry_and_budget(client, cfg, png):
    login(client, cfg, {"read", "library", "generate"})
    char = setup_character(client, png)
    task = {
        "character_id": char,
        "description": "walk",
        "recipe": {"animation_name": "walk", "count": 8},
    }
    payload = {"tasks": [task, task], "gpu_hours": 0.01, "max_retries": 1}

    def send():
        resp = client.post(
            "/api/v1/batches", json=payload, headers={"Idempotency-Key": "stable"}
        )
        assert resp.status_code == 202, resp.text
        return resp.json()

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: send(), range(4)))
    receipt = results[0]
    assert all(r == receipt for r in results)
    route = "/api/v1/batches/" + receipt["batch_id"]
    status = client.get(route).json()
    assert len(status["tasks"]) == 2
    assert (
        client.post(
            "/api/v1/batches",
            json={**payload, "gpu_hours": 1},
            headers={"Idempotency-Key": "stable"},
        ).status_code
        == 409
    )
    assert client.post("/api/v1/batches", json=payload).status_code == 422
    assert client.patch(route, json={"paused": True}).json()["status"] == "paused"
    store = client.app.state.store
    assert store.claim() is None
    assert client.patch(route, json={"paused": False}).is_success
    job = receipt["tasks"][0]["job_id"]
    assert client.post(f"/api/v1/tasks/{job}/cancel").is_success

    def retry(key):
        return client.post(
            f"/api/v1/tasks/{job}/retry", headers={"Idempotency-Key": key}
        )

    assert (
        retry("again").json() == retry("again").json() == {"job_id": job, "attempt": 1}
    )
    assert client.post(f"/api/v1/tasks/{job}/cancel").is_success
    assert retry("again2").status_code == 409
    running = store.claim()
    with store.connection(True) as db:
        db.execute(
            "UPDATE jobs SET backend='comfyui',started_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now','-1 minute') WHERE job_id=?",
            (running["job_id"],),
        )
        production.clock_tick(db, 2)
        assert db.execute(
            "SELECT cancel_requested FROM jobs WHERE job_id=?", (running["job_id"],)
        ).fetchone()[0]
    store.field(running["job_id"], "comfy_prompt_id", "confirmed-prompt")
    assert store.recover()["comfy_prompt_id"] == "confirmed-prompt"
    store.finish(running["job_id"], "canceled", "预算已到")
    state = client.get(route).json()
    assert state["gpu_seconds"] >= 58 and len(state["attempts"]) == 1
    assert store.claim() is None
    assert len(list((store.root / "inputs").iterdir())) == 2


def test_manifest_limits():
    t = {"character_id": str(uuid4()), "description": "walk"}
    for change in ({"max_tasks": 1}, {"gpu_hours": 0}, {"max_retries": 4}):
        with pytest.raises(ValueError):
            Batch.model_validate({"tasks": [t, t], "gpu_hours": 1, **change})


def test_volume_restore_preserves_batch_and_receipt(client, cfg, png, tmp_path):
    from deploy.runpod import snapshot
    from backend.services.store import Store
    from backend.agent.batches import batch_state

    login(client, cfg, {"read", "library", "generate"})
    cid = setup_character(client, png)
    ticket = client.post(
        "/api/v1/batches",
        headers={"Idempotency-Key": "restore-test"},
        json={
            "tasks": [{"description": "walk", "character_id": cid}],
            "gpu_hours": 0.1,
        },
    ).json()
    backups = tmp_path / "backups"
    backups.mkdir()
    stamp = snapshot.backup(cfg.data_dir, backups)
    recovered = tmp_path / "restored"
    snapshot.restore(recovered, backups, tmp_path / "outputs", stamp)
    store = Store(recovered)
    assert store.claim() is None
    with store.connection() as db:
        assert batch_state(db, ticket["batch_id"])["status"] == "paused"
        response = db.execute(
            "SELECT response FROM agent_receipts WHERE scope='batch' AND key='restore-test'"
        ).fetchone()[0]
        import json

        assert json.loads(response) == ticket


def test_engine_clock_uses_terminal_event(client, cfg, png):
    login(client, cfg, {"read", "library", "generate"})
    cid = setup_character(client, png)
    ticket = client.post(
        "/api/v1/batches",
        headers={"Idempotency-Key": "engine-clock"},
        json={
            "tasks": [{"description": "walk", "character_id": cid}],
            "gpu_hours": 0.1,
        },
    ).json()
    store = client.app.state.store
    job = store.claim()["job_id"]
    with store.connection(True) as db:
        production.record_engine(
            db,
            job,
            [
                ["execution_start", {"timestamp": 2000}],
                ["execution_success", {"timestamp": 5600}],
            ],
        )
    store.finish(job, "completed", "mock")
    state = client.get("/api/v1/batches/" + ticket["batch_id"]).json()
    assert state["attempts"][0]["engine_seconds"] == 3.6


def test_sdk_resumes_partial_range_without_publishing_incomplete_file(
    tmp_path, monkeypatch
):
    import httpx
    from foxmotion_sdk.client import Client
    from uuid import uuid4

    contents = b"A" * (1024 * 1024) + b"done"
    calls = []
    target = tmp_path / "asset.zip"
    target.write_bytes(b"old")

    def handle(request):
        assert target.read_bytes() == b"old"
        header = request.headers["range"]
        calls.append(header)
        start = int(header.split("=")[1].split("-")[0])
        if start and len(calls) == 2:
            raise httpx.ReadError("connection lost")
        end = min(start + 1024 * 1024, len(contents)) - 1
        if start:
            assert request.headers["if-range"] == '"stable"'
        return httpx.Response(
            206,
            content=contents[start : end + 1],
            headers={
                "etag": '"stable"',
                "content-range": f"bytes {start}-{end}/{len(contents)}",
            },
        )

    monkeypatch.setattr("foxmotion_sdk.client.time.sleep", lambda _: None)
    with Client("http://127.0.0.1", "test") as c:
        c.http.close()
        c.http = httpx.Client(
            base_url="http://127.0.0.1/api/v1/", transport=httpx.MockTransport(handle)
        )
        c.download(uuid4(), "asset.zip", target)
    assert calls == [
        "bytes=0-1048575",
        "bytes=1048576-2097151",
        "bytes=1048576-2097151",
    ]
    assert target.read_bytes() == contents


def test_recipe_rejects_invalid_manual_timing_before_enqueue():
    from foxmotion_sdk.models import Recipe

    with pytest.raises(ValueError):
        Recipe(count=12, durations=[100] * 36)
    assert Recipe(count=36, durations=[100] * 36).count == 36
