import asyncio

from conftest import request_data, submit

from backend.game.production import register
from backend.worker import Worker


def test_pause_priority_retry_and_cost(client, cfg):
    first = submit(client).json()["job_id"]
    high = submit(client, request_data(prompt="[mock:fail]")).json()["job_id"]
    worker = Worker(cfg)
    with worker.store.connection(True) as db:
        register(db, first, {"priority": 0})
        register(db, high, {"priority": 5, "retries": 1})
    client.put("/api/game/production", json={"paused": True, "hourly": 1})
    assert worker.store.claim() is None
    client.put("/api/game/production", json={"paused": False, "hourly": 1})
    for _ in range(2):
        row = worker.store.claim()
        assert row["job_id"] == high
        asyncio.run(worker.execute(row))
    assert worker.store.get(high)["status"] == "failed"
    assert worker.store.claim()["job_id"] == first
    metrics = client.get("/api/game/production").json()
    assert len(metrics["attempts"]) == 2 and metrics["total_cost"] == 0
