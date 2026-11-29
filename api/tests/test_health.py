import pytest
from uuid import UUID

from api.app.config import Settings
from api.app.database import Base, make_engine, make_session_factory
from api.app.models import ApiKey, AuditEvent
from datetime import datetime, timedelta, timezone


def test_missing_pepper_fails_configuration(monkeypatch):
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    monkeypatch.delenv("API_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="API_KEY_PEPPER"):
        Settings.from_env()


def test_short_pepper_is_rejected(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "too-short")
    monkeypatch.delenv("API_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="32 characters"):
        Settings.from_env()


def test_default_database_is_anchored_inside_api_directory(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.delenv("API_DATABASE_URL", raising=False)

    settings = Settings.from_env()

    assert "api/data/api.db" in settings.database_url.replace("\\", "/")


def test_default_database_url_resolves_inside_api_directory(monkeypatch):
    from pathlib import Path
    from sqlalchemy.engine import make_url
    from api.app.config import API_DIR

    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.delenv("API_DATABASE_URL", raising=False)
    database = make_url(Settings.from_env().database_url).database

    assert Path(database).resolve() == (API_DIR / "data" / "api.db").resolve()


def test_empty_sqlite_url_is_rejected(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.setenv("API_DATABASE_URL", "sqlite:///")

    with pytest.raises(ValueError, match="inside the api directory"):
        Settings.from_env()


def test_in_memory_sqlite_is_allowed(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.setenv("API_DATABASE_URL", "sqlite:///:memory:")

    assert Settings.from_env().database_url == "sqlite:///:memory:"


def test_nonapproved_database_dialects_are_rejected(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.setenv("API_DATABASE_URL", "mysql://user:pass@host/db")

    with pytest.raises(ValueError, match="SQLite or PostgreSQL"):
        Settings.from_env()


def test_alternate_sqlite_dialect_cannot_bypass_path_boundary(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.setenv("API_DATABASE_URL", f"sqlite+pysqlite:///{tmp_path / 'outside.db'}")

    with pytest.raises(ValueError, match="SQLite or PostgreSQL"):
        Settings.from_env()


def test_external_sqlite_database_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY_PEPPER", "test-pepper-32-characters-long-for-tests")
    monkeypatch.setenv("API_DATABASE_URL", f"sqlite:///{tmp_path / 'outside.db'}")

    with pytest.raises(ValueError, match="inside the api directory"):
        Settings.from_env()


def test_startup_prunes_expired_audit_events(tmp_path):
    from fastapi.testclient import TestClient
    from api.app.main import create_app

    database_url = f"sqlite:///{tmp_path / 'retention.db'}"
    settings = Settings(database_url, "test-pepper-32-characters-long-for-tests")
    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory.begin() as session:
        key = ApiKey(name="retention", digest="b" * 64, permissions='["stats:read"]')
        session.add(key)
        session.flush()
        session.add_all([
            AuditEvent(event="old", client_id=key.id, request_id="old", created_at=datetime.now(timezone.utc) - timedelta(days=91)),
            AuditEvent(event="new", client_id=key.id, request_id="new", created_at=datetime.now(timezone.utc)),
        ])
    engine.dispose()

    app = create_app(settings)
    with TestClient(app):
        with app.state.session_factory() as session:
            assert [event.event for event in session.query(AuditEvent).all()] == ["new"]


def test_health_has_standard_envelope_and_request_id(client):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"] == {"status": "ok"}
    assert UUID(body["meta"]["request_id"])
    assert response.headers["x-request-id"] == body["meta"]["request_id"]


def test_ready_checks_database_and_has_standard_envelope(client):
    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"] == {"status": "ready"}
    assert UUID(body["meta"]["request_id"])
