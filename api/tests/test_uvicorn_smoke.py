from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from api.app.config import API_DIR


def create_key(env: dict[str, str], name: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-m", "api.manage_keys", "create", "--name", name, "--permissions", "jobs:read,jobs:write,stats:read"],
        cwd=API_DIR.parent,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_uvicorn_http_job_flow_and_shutdown():
    data_dir = API_DIR / "data"
    data_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_dir) as temporary:
        database_path = Path(temporary) / "smoke.db"
        env = os.environ.copy()
        env.update({
            "API_KEY_PEPPER": "uvicorn-smoke-test-pepper-32-characters",
            "API_DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
            "API_RATE_LIMIT": "100",
            "API_IP_RATE_LIMIT": "100",
        })
        key_one = create_key(env, "smoke-one")
        key_two = create_key(env, "smoke-two")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api.app.main:app", "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
            cwd=API_DIR.parent,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        base_url = f"http://127.0.0.1:{port}"
        headers_one = {"Authorization": f"Bearer {key_one['secret']}"}
        headers_two = {"Authorization": f"Bearer {key_two['secret']}"}
        try:
            with httpx.Client(timeout=1) as client:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        assert client.get(f"{base_url}/api/v1/health").json()["data"]["status"] == "ok"
                        break
                    except (httpx.HTTPError, ValueError):
                        if process.poll() is not None or time.monotonic() >= deadline:
                            raise AssertionError("Uvicorn did not become healthy")
                        time.sleep(0.1)
                assert client.get(f"{base_url}/api/v1/ready").status_code == 200

                created = client.post(f"{base_url}/api/v1/jobs", headers=headers_one, json={"type": "self_check", "idempotency_key": "smoke-complete"})
                assert created.status_code == 202
                job_id = created.json()["data"]["id"]
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    status = client.get(f"{base_url}/api/v1/jobs/{job_id}", headers=headers_one)
                    if status.json()["data"]["status"] == "completed":
                        break
                    time.sleep(0.05)
                assert status.json()["data"]["status"] == "completed"
                assert client.get(f"{base_url}/api/v1/jobs/{job_id}", headers=headers_two).status_code == 404

                delayed = client.post(f"{base_url}/api/v1/jobs", headers=headers_one, json={"type": "self_check", "delay_seconds": 5})
                delayed_id = delayed.json()["data"]["id"]
                cancelled = client.post(f"{base_url}/api/v1/jobs/{delayed_id}/cancel", headers=headers_one)
                assert cancelled.status_code == 200
                assert cancelled.json()["data"]["status"] == "cancelled"
        finally:
            if os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.send_signal(signal.SIGINT)
            process.wait(timeout=10)
