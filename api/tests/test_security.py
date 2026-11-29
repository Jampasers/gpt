import json
from dataclasses import replace

from sqlalchemy import select

from api.app.models import ApiKey
from api.manage_keys import main as manage_keys


def make_key(settings, capsys, permissions="jobs:read,jobs:write,stats:read"):
    status = manage_keys(
        ["create", "--name", "test-client", "--permissions", permissions],
        settings=settings,
    )
    assert status == 0
    output = capsys.readouterr().out.strip()
    payload = json.loads(output)
    return payload["id"], payload["secret"]


def test_authentication_failures_are_audited_without_key_material(client):
    from api.app.models import AuditEvent

    secret = "unrecognized-secret-value"
    response = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {secret}"})
    assert response.status_code == 401

    with client.app.state.session_factory() as session:
        event = session.query(AuditEvent).filter_by(event="authentication_failed").one()
        assert event.client_id is None
        assert event.request_id == response.headers["x-request-id"]
        assert secret not in event.event


def test_invalid_and_revoked_keys_are_rejected(client, settings, capsys):
    key_id, secret = make_key(settings, capsys)
    invalid = client.get("/api/v1/stats", headers={"Authorization": "Bearer wrong"})
    assert invalid.status_code == 401, invalid.json()

    assert manage_keys(["revoke", key_id], settings=settings) == 0
    capsys.readouterr()
    response = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {secret}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_permission_is_required_for_stats(client, settings, capsys):
    _, secret = make_key(settings, capsys, "jobs:read")

    response = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {secret}"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_key_secret_is_only_returned_on_creation_and_only_digest_is_stored(client, settings, capsys):
    key_id, secret = make_key(settings, capsys)
    capsys.readouterr()
    assert manage_keys(["list"], settings=settings) == 0
    listing = capsys.readouterr().out
    assert secret not in listing

    with client:
        with client.app.state.session_factory() as session:
            record = session.get(ApiKey, key_id)
            assert record is not None
            assert record.digest != secret
            assert len(record.digest) == 64
            assert session.scalar(select(ApiKey).where(ApiKey.digest == secret)) is None


def test_invalid_json_and_unknown_routes_use_error_envelope(client):
    invalid = client.post("/api/v1/jobs", content=b"{invalid", headers={"Content-Type": "application/json"})
    assert invalid.status_code == 422
    assert invalid.json()["success"] is False
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"

    missing = client.get("/api/v1/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["success"] is False
    assert missing.json()["error"]["code"] == "NOT_FOUND"


def test_rate_limiter_identity_state_is_bounded():
    from api.app.limiting import RateLimitError, RateLimiter

    limiter = RateLimiter(limit=10, window_seconds=60, max_entries=2)
    limiter.check("one")
    limiter.check("two")
    try:
        limiter.check("three")
    except RateLimitError:
        pass
    else:
        raise AssertionError("new identity should be rejected when limiter is full")
    assert len(limiter._windows) == 2


def test_failed_auth_audit_rows_are_capped(settings):
    from dataclasses import replace
    from api.app.main import create_app
    from api.app.models import AuditEvent
    from fastapi.testclient import TestClient

    settings = replace(settings, audit_max_rows=3, ip_rate_limit=100)
    with TestClient(create_app(settings)) as client:
        for index in range(5):
            client.get("/api/v1/stats", headers={"Authorization": f"Bearer invalid-{index}"})
        with client.app.state.session_factory() as session:
            assert session.query(AuditEvent).count() <= 3


def test_ip_rate_limit_applies_before_auth(settings):
    from api.app.main import create_app
    from fastapi.testclient import TestClient

    settings = replace(settings, ip_rate_limit=1)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/health").status_code == 200
        limited = client.get("/api/v1/health")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"


def test_body_limit_and_security_headers(settings):
    settings = replace(settings, max_request_bytes=16)
    from api.app.main import create_app
    from fastapi.testclient import TestClient

    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/jobs", content=b"x" * 17)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
        assert response.headers["x-content-type-options"] == "nosniff"


def test_chunked_body_limit_is_enforced(settings):
    import asyncio
    from api.app.middleware import BoundaryMiddleware

    settings = replace(settings, max_request_bytes=4)
    sent = []
    messages = iter([
        {"type": "http.request", "body": b"abc", "more_body": True},
        {"type": "http.request", "body": b"de", "more_body": False},
    ])

    async def app(scope, receive, send):
        raise AssertionError("oversized body reached the app")

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "client": ("testclient", 1), "state": {}}
    asyncio.run(BoundaryMiddleware(app, settings)(scope, receive, send))

    assert sent[0]["status"] == 413
    assert b"REQUEST_TOO_LARGE" in sent[1]["body"]


def test_ip_allowlist_denies_unlisted_address(settings):
    settings = replace(settings, ip_allowlist=("192.0.2.1",))
    from api.app.main import create_app
    from fastapi.testclient import TestClient

    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "IP_NOT_ALLOWED"


def test_cors_allows_only_configured_origin(settings):
    settings = replace(settings, cors_origins=("https://client.example",))
    from api.app.main import create_app
    from fastapi.testclient import TestClient

    with TestClient(create_app(settings)) as client:
        allowed = client.get("/api/v1/health", headers={"Origin": "https://client.example"})
        denied = client.get("/api/v1/health", headers={"Origin": "https://other.example"})
        assert allowed.headers["access-control-allow-origin"] == "https://client.example"
        assert "access-control-allow-origin" not in denied.headers


def test_request_logs_are_structured_and_redact_api_key(client, settings, caplog, capsys):
    import json
    import logging

    _, secret = make_key(settings, capsys)
    with caplog.at_level(logging.INFO, logger="api.request"):
        response = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {secret}"})

    records = [json.loads(record.message) for record in caplog.records if record.name == "api.request"]
    assert records
    assert records[-1]["status"] == response.status_code
    assert records[-1]["request_id"] == response.headers["x-request-id"]
    assert secret not in caplog.text
    assert "Authorization" not in caplog.text


def test_cors_configuration_rejects_wildcard(settings):
    import pytest

    with pytest.raises(ValueError, match="wildcard"):
        replace(settings, cors_origins=("*",))


def test_rate_limit_is_enforced_per_key(settings, capsys):
    settings = replace(settings, rate_limit=1)
    from api.app.main import create_app
    from fastapi.testclient import TestClient

    app = create_app(settings)
    with TestClient(app) as local_client:
        _, secret = make_key(settings, capsys)
        headers = {"Authorization": f"Bearer {secret}"}
        assert local_client.get("/api/v1/stats", headers=headers).status_code == 200
        limited = local_client.get("/api/v1/stats", headers=headers)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"
