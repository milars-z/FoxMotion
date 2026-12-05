"""Synchronous client for the loopback tunnel or an authenticated HTTPS gateway."""

import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from .models import (
    Batch,
    BatchControl,
    Character,
    Feedback,
    Project,
    Receipt,
    Recipe,
    Reference,
    Task,
)
from .responses import BatchState, Quality


class FoxMotionError(RuntimeError):
    def __init__(self, status: int, detail: object):
        self.status = status
        super().__init__(f"FoxMotion HTTP {status} · {detail}")


def identifier(value: UUID | str) -> str:
    return str(UUID(str(value)))


class Client:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        *,
        token_file: Path | None = None,
        poll_interval: float = 2,
        timeout: float = 90,
        connect_timeout: float = 8,
        retries: int = 2,
    ):
        url = (base_url or os.getenv("FOXMOTION_URL", "http://127.0.0.1:17860")).rstrip(
            "/"
        )
        parts = urlsplit(url)
        if (
            not parts.hostname
            or parts.username
            or parts.password
            or parts.path
            or parts.query
            or parts.fragment
            or not (
                parts.scheme == "https"
                or parts.scheme == "http"
                and parts.hostname in {"localhost", "127.0.0.1", "::1"}
            )
        ):
            raise ValueError("需要回环 HTTP 或 HTTPS 服务根地址")
        if not 0 <= retries <= 5 or min(poll_interval, timeout, connect_timeout) <= 0:
            raise ValueError("超时、轮询间隔或重试次数无效")
        filename = token_file or os.getenv("FOXMOTION_TOKEN_FILE")
        secret = token or (
            Path(filename).read_text(encoding="utf-8-sig").strip()
            if filename
            else os.getenv("FOXMOTION_TOKEN")
        )
        if not secret:
            raise ValueError("请设置 FOXMOTION_TOKEN_FILE")
        self.http = httpx.Client(
            base_url=url + "/api/v1/",
            headers={"Authorization": "Bearer " + secret},
            follow_redirects=False,
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
            trust_env=False,
        )
        self.poll_interval = poll_interval
        self.retries = retries

    def close(self):
        self.http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @staticmethod
    def check(r: httpx.Response):
        if not r.is_success:
            try:
                detail = r.json().get("detail", r.reason_phrase)
            except (ValueError, AttributeError):
                detail = r.reason_phrase
            raise FoxMotionError(r.status_code, detail)

    def _request(
        self, method: str, path: str, *, key: str | None = None, **kwargs
    ) -> Any:
        if key is not None and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,160}", key):
            raise ValueError("幂等键格式无效")
        retryable = key is not None or method in ("GET", "PUT", "PATCH", "DELETE")
        for attempt in range(self.retries + 1):
            try:
                for f in kwargs.get("files", {}).values():
                    f[1].seek(0)
                r = self.http.request(
                    method,
                    path,
                    headers={"Idempotency-Key": key} if key else {},
                    **kwargs,
                )
                if (
                    r.status_code not in (502, 503, 504)
                    or not retryable
                    or attempt == self.retries
                ):
                    self.check(r)
                    return r.json() if r.content else None
            except httpx.TransportError:
                if not retryable or attempt == self.retries:
                    raise
            time.sleep(min(2**attempt, 4))

    def workflows(self) -> dict:
        return self._request("GET", "workflows")

    def models(self) -> list[dict]:
        return self._request("GET", "models")

    def loras(self) -> list[dict]:
        return self._request("GET", "loras")

    def system(self) -> dict:
        return self._request("GET", "system")

    def batch_state(self, batch_id: UUID | str) -> BatchState:
        return BatchState.model_validate(self.batch(batch_id))

    def quality_report(self, asset_id: UUID | str) -> Quality:
        return Quality.model_validate(self.quality(asset_id))

    def project(self, project_id: UUID | str) -> dict:
        return self._request("GET", f"projects/{identifier(project_id)}")

    def rename_project(self, project_id: UUID | str, data: Project) -> UUID:
        return UUID(
            self._request(
                "PUT",
                f"projects/{identifier(project_id)}",
                json=Project.model_validate(data).model_dump(),
            )["id"]
        )

    def character(self, char_id: UUID | str) -> dict:
        return self._request("GET", f"characters/{identifier(char_id)}")

    def edit_character(self, char_id: UUID | str, data: Character) -> UUID:
        return UUID(
            self._request(
                "PUT",
                f"characters/{identifier(char_id)}",
                json=Character.model_validate(data).model_dump(),
            )["id"]
        )

    def edit_reference(self, ref_id: UUID | str, data: Reference) -> UUID:
        return UUID(
            self._request(
                "PUT",
                f"references/{identifier(ref_id)}",
                json=Reference.model_validate(data).model_dump(),
            )["id"]
        )

    def remove_reference(self, ref_id: UUID | str) -> None:
        self._request("DELETE", f"references/{identifier(ref_id)}")

    def order_references(self, char_id: UUID | str, order: list[UUID]) -> dict:
        return self._request(
            "PUT",
            f"characters/{identifier(char_id)}/reference-order",
            json=[identifier(i) for i in order],
        )

    def export_accepted(self, char_id: UUID | str, target: Path) -> Path:
        return self._download(f"characters/{identifier(char_id)}/export", target)

    def catalog(self) -> dict:
        return self._request("GET", "capabilities")

    def library(self) -> dict:
        return self._request("GET", "library")

    def costs(self) -> dict:
        return self._request("GET", "costs")

    def queue(self) -> dict:
        return self._request("GET", "queue")

    def gpu(self) -> dict:
        return self._request("GET", "gpu")

    def create_project(self, data: Project, key: str) -> UUID:
        return UUID(
            self._request(
                "POST",
                "projects",
                json=Project.model_validate(data).model_dump(),
                key=key,
            )["id"]
        )

    def create_character(
        self, project_id: UUID | str, data: Character, key: str
    ) -> UUID:
        return UUID(
            self._request(
                "POST",
                f"projects/{identifier(project_id)}/characters",
                json=Character.model_validate(data).model_dump(),
                key=key,
            )["id"]
        )

    def upload(
        self, char_id: UUID | str, path: Path, reference: Reference, key: str
    ) -> UUID:
        with Path(path).open("rb") as f:
            row = self._request(
                "POST",
                f"characters/{identifier(char_id)}/references",
                key=key,
                files={"file": (Path(path).name, f)},
                data={"payload": Reference.model_validate(reference).model_dump_json()},
            )
        return UUID(row["id"])

    def submit(self, data: Batch, key: str) -> Receipt:
        payload = Batch.model_validate(data).model_dump(mode="json", exclude_unset=True)
        return Receipt.model_validate(
            self._request("POST", "batches", key=key, json=payload)
        )

    def submit_one(
        self, task: Task, key: str, *, gpu_hours: float, tier: str = "draft"
    ) -> Receipt:
        return self.submit(Batch(tasks=[task], gpu_hours=gpu_hours, tier=tier), key)

    def batch(self, batch_id: UUID | str) -> dict:
        return self._request("GET", "batches/" + identifier(batch_id))

    def task(self, job_id: UUID | str) -> dict:
        return self._request("GET", "tasks/" + identifier(job_id))

    def control(self, batch_id: UUID | str, data: BatchControl) -> dict:
        return self._request(
            "PATCH",
            "batches/" + identifier(batch_id),
            json=BatchControl.model_validate(data).model_dump(),
        )

    def cancel(self, job_id: UUID | str) -> dict:
        return self._request("POST", f"tasks/{identifier(job_id)}/cancel")

    def retry(self, job_id: UUID | str, key: str) -> dict:
        return self._request("POST", f"tasks/{identifier(job_id)}/retry", key=key)

    def versions(self, job_id: UUID | str) -> list[dict]:
        return self._request("GET", f"tasks/{identifier(job_id)}/versions")

    def quality(self, asset_id: UUID | str) -> dict:
        return self._request("GET", f"assets/{identifier(asset_id)}/quality")

    def feedback(self, asset_id: UUID | str, data: Feedback, key: str) -> UUID:
        return UUID(
            self._request(
                "POST",
                f"assets/{identifier(asset_id)}/feedback",
                key=key,
                json=Feedback.model_validate(data).model_dump(),
            )["id"]
        )

    def process(self, job_id: UUID | str, recipe: Recipe, key: str) -> UUID:
        return UUID(
            self._request(
                "POST",
                f"tasks/{identifier(job_id)}/process",
                key=key,
                json=Recipe.model_validate(recipe).model_dump(mode="json"),
            )["id"]
        )

    def wait(self, batch_id: UUID | str, timeout: float = 3600) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            state = self.batch(batch_id)
            if state["status"] != "active":
                return state
            if time.monotonic() >= deadline:
                raise TimeoutError(f"批次 {batch_id} 仍在后台运行")
            time.sleep(min(self.poll_interval, max(0, deadline - time.monotonic())))

    def _download(self, route: str, target: Path) -> Path:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Immutable ZIPs and source videos support HTTP ranges. Bound each response
        # so slow SSH links can recover at the last verified range boundary.
        ranged = route.endswith(("/asset.zip", "/result"))
        offset = 0
        etag = None
        size = None
        failures = 0
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            temp = Path(handle.name)
        try:
            while True:
                headers = {"Accept-Encoding": "identity"}
                if ranged:
                    headers["Range"] = f"bytes={offset}-{offset + 1024 * 1024 - 1}"
                    if etag:
                        headers["If-Range"] = etag
                try:
                    with self.http.stream("GET", route, headers=headers) as response:
                        if not response.is_success:
                            response.read()
                        self.check(response)
                        partial = response.status_code == 206
                        if partial:
                            match = re.fullmatch(
                                r"bytes ([0-9]+)-([0-9]+)/([0-9]+)",
                                response.headers.get("content-range", ""),
                            )
                            if not match:
                                raise ValueError("无效的 Content-Range")
                            start, end, total = map(int, match.groups())
                            current = response.headers.get("etag")
                            if (
                                start != offset
                                or end < start
                                or end >= total
                                or size not in (None, total)
                                or etag not in (None, current)
                            ):
                                raise ValueError("下载过程中资源或范围发生变化")
                            size, etag = total, current
                        else:
                            offset = 0
                        with temp.open("r+b") as f:
                            f.seek(offset)
                            f.truncate()
                            for chunk in response.iter_bytes():
                                f.write(chunk)
                            received = f.tell()
                        if partial and received != end + 1:
                            raise httpx.ReadError("不完整的范围响应")
                    if not partial or received == size:
                        break
                    offset = received
                    failures = 0
                except (httpx.TransportError, FoxMotionError) as error:
                    if (
                        failures >= self.retries
                        or isinstance(error, FoxMotionError)
                        and error.status not in (502, 503, 504)
                    ):
                        raise
                    time.sleep(min(2**failures, 4))
                    failures += 1
            temp.replace(target)
            return target
        finally:
            temp.unlink(missing_ok=True)

    def download(self, asset_id: UUID | str, member: str, target: Path) -> Path:
        if not re.fullmatch(
            r"(?:asset\.zip|preview\.(?:gif|webp)|sprite_sheet\.png|seam\.png|animation\.(?:json|tscn)|sprite_frames\.tres|events\.gd|contact\.jpg|frames/frame_\d{3}\.png)",
            member,
        ):
            raise ValueError("无效的资产成员")
        return self._download(f"assets/{identifier(asset_id)}/{member}", target)

    def original(self, job_id: UUID | str, target: Path) -> Path:
        return self._download(f"tasks/{identifier(job_id)}/result", target)

    def reference(self, ref_id: UUID | str, target: Path) -> Path:
        return self._download(f"references/{identifier(ref_id)}", target)

    def export(self, batch_id: UUID | str, target: Path) -> Path:
        return self._download(f"batches/{identifier(batch_id)}/export", target)
