"""Run the offline integration test with isolated credentials, services and storage."""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.agent.tokens import SCOPES, issue
from backend.config import Settings


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--sdk-python", required=True, type=Path)
    a = p.parse_args()
    dest = a.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = Settings(
            _env_file=None, data_dir=Path(tmp) / "store", inference_backend="mock"
        )
        token = Path(tmp) / "mock.token"
        token.write_text(
            issue(cfg, "integration", SCOPES - {"operator"}), encoding="ascii"
        )
        url = f"http://127.0.0.1:{port}"
        env = {
            **os.environ,
            "PYTHONUTF8": "1",
            "INFERENCE_BACKEND": "mock",
            "DATA_DIR": str(cfg.data_dir),
            "STUDIO_PORT": str(port),
            "MOCK_STAGE_SECONDS": "0.06",
            "WORKER_POLL_SECONDS": "0.1",
            "FOXMOTION_URL": url,
            "FOXMOTION_TOKEN_FILE": str(token),
        }
        env.pop("RESULT_DIR", None)
        for service in ("backend", "backend.worker"):
            log = stack.enter_context(
                (dest / (service + ".log")).open("w", encoding="utf8")
            )
            proc = subprocess.Popen(
                [sys.executable, "-m", service],
                env=env,
                cwd=ROOT,
                stdout=log,
                stderr=log,
            )
            stack.callback(stop, proc)
        with httpx.Client(trust_env=False, timeout=1) as client:
            for _ in range(150):
                try:
                    if client.get(url + "/api/system").json()["worker"]["online"]:
                        break
                except (httpx.HTTPError, ValueError, KeyError):
                    pass
                time.sleep(0.2)
            else:
                raise TimeoutError("隔离 Mock 服务启动失败")
        subprocess.run(
            [
                str(a.sdk_python.resolve()),
                str(ROOT / "scripts/agent_acceptance.py"),
                str(a.manifest.resolve()),
                str(dest),
                "--key",
                "mock-fox-four",
            ],
            cwd=ROOT,
            check=True,
            env=env,
        )


if __name__ == "__main__":
    main()
