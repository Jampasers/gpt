import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from api.app.config import Settings
from api.app.database import Base, make_engine, make_session_factory
from api.app.main import create_app
from api.app.models import ApiKey, AuditEvent, Job
from api.app.security import generate_api_key, key_digest


def provision_key(client, settings, permissions="jobs:read,jobs:write"):
    secret, key_id = generate_api_key()
    with client.app.state.session_factory.begin() as session:
        session.add(ApiKey(id=key_id, name="job-client", digest=key_digest(secret, settings.key_pepper), permissions=json.dumps(permissions.split(","))))
    return {"Authorization": f"Bearer {secret}"}, key_id


def wait_for_status(client, headers, job_id, status, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
        if response.status_code == 200 and response.json()["data"]["status"] == status:
            return response.json()["data"]
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {status}")


def test_job_lifecycle_and_rejects_unknown_type(client, settings):
    headers, _ = provision_key(client, settings)
    invalid = client.post("/api/v1/jobs", headers=headers, json={"type": "arbitrary"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"

    created = client.post("/api/v1/jobs", headers=headers, json={"type": "self_check"})
    assert created.status_code == 202
    job = created.json()["data"]
    completed = wait_for_status(client, headers, job["id"], "completed")
    assert completed["result"] == {"check": "passed"}
    assert completed["error_category"] is None


def test_job_mutations_are_audited_without_secret_or_payload(client, settings):
    headers, key_id = provision_key(client, settings)
    secret = headers["Authorization"].split(" ", 1)[1]
    response = client.post("/api/v1/jobs", headers=headers, json={"type": "self_check", "idempotency_key": "audit-marker"})
    assert response.status_code == 202

    with client.app.state.session_factory() as session:
        events = session.query(AuditEvent).all()
        assert events
        assert all(event.client_id == key_id for event in events)
        assert any(event.event == "job_created" for event in events)
        assert all(event.request_id for event in events)
        assert all(secret not in event.event for event in events)
        assert all("audit-marker" not in event.event for event in events)


def test_idempotency_returns_same_owner_job(client, settings):
    headers, _ = provision_key(client, settings)
    payload = {"type": "self_check", "delay_seconds": 1, "idempotency_key": "same-request"}

    first = client.post("/api/v1/jobs", headers=headers, json=payload)
    second = client.post("/api/v1/jobs", headers=headers, json=payload)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["data"]["id"] == second.json()["data"]["id"]


def test_job_ownership_and_cancel(client, settings):
    owner_headers, _ = provision_key(client, settings)
    other_headers, _ = provision_key(client, settings)
    created = client.post("/api/v1/jobs", headers=owner_headers, json={"type": "self_check", "delay_seconds": 5})
    job_id = created.json()["data"]["id"]

    hidden = client.get(f"/api/v1/jobs/{job_id}", headers=other_headers)
    assert hidden.status_code == 404
    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=owner_headers)
    assert cancelled.status_code == 200
    assert wait_for_status(client, owner_headers, job_id, "cancelled")["status"] == "cancelled"
    terminal_cancel = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=owner_headers)
    assert terminal_cancel.status_code == 409


def test_worker_failure_is_categorized_and_worker_continues(client, settings):
    headers, _ = provision_key(client, settings)
    async def fail_once(job_id):
        raise RuntimeError("sensitive internal failure")
    client.app.state.jobs._process = fail_once

    failed = client.post("/api/v1/jobs", headers=headers, json={"type": "self_check"})
    failed_id = failed.json()["data"]["id"]
    failed_job = wait_for_status(client, headers, failed_id, "failed")
    assert failed_job["error_category"] == "job_failed"
    assert "sensitive internal failure" not in str(failed_job)

    second = client.post("/api/v1/jobs", headers=headers, json={"type": "self_check"})
    assert second.status_code == 202
    assert wait_for_status(client, headers, second.json()["data"]["id"], "failed")["status"] == "failed"


def test_running_job_can_be_cancelled(client, settings):
    headers, _ = provision_key(client, settings)
    created = client.post("/api/v1/jobs", headers=headers, json={"type": "self_check", "delay_seconds": 5})
    job_id = created.json()["data"]["id"]
    wait_for_status(client, headers, job_id, "running")

    cancelled = client.post(f"/api/v1/jobs/{job_id}/cancel", headers=headers)

    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "cancelled"
    assert wait_for_status(client, headers, job_id, "cancelled")["status"] == "cancelled"


def test_jobs_list_is_paginated_and_owner_scoped(client, settings):
    headers, _ = provision_key(client, settings)
    other_headers, _ = provision_key(client, settings)
    client.post("/api/v1/jobs", headers=headers, json={"type": "self_check", "delay_seconds": 1})
    client.post("/api/v1/jobs", headers=other_headers, json={"type": "self_check"})

    response = client.get("/api/v1/jobs?limit=1&offset=0", headers=headers)

    assert response.status_code == 200
    assert len(response.json()["data"]) == 1
    assert response.json()["meta"]["total"] == 1


def test_concurrent_idempotent_submissions_create_one_job(client, settings):
    headers, _ = provision_key(client, settings)
    payload = {"type": "self_check", "delay_seconds": 1, "idempotency_key": "parallel-key"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: client.post("/api/v1/jobs", headers=headers, json=payload), range(8)))

    assert all(response.status_code == 202 for response in responses)
    assert len({response.json()["data"]["id"] for response in responses}) == 1


def test_startup_marks_interrupted_jobs_failed(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'restart.db'}"
    settings = Settings(database_url, "restart-test-pepper-32-characters-long")
    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory.begin() as session:
        key = ApiKey(name="restart", digest="a" * 64, permissions='["jobs:read"]')
        session.add(key)
        session.flush()
        session.add_all([
            Job(owner_key_id=key.id, type="self_check", status="queued"),
            Job(owner_key_id=key.id, type="self_check", status="running", started_at=datetime.now(timezone.utc)),
        ])
    engine.dispose()

    app = create_app(settings)
    with TestClient(app):
        with app.state.session_factory() as session:
            jobs = session.query(Job).order_by(Job.status).all()
            assert len(jobs) == 2
            assert all(job.status == "failed" for job in jobs)
            assert all(job.error_category == "worker_interrupted" for job in jobs)
