from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-not-for-production-32-bytes")

import pytest
from fastapi.testclient import TestClient

from api.app.config import Settings
from api.app.main import create_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        key_pepper="test-pepper-not-for-production-32-bytes",
        cors_origins=(),
        ip_allowlist=(),
        rate_limit=100,
        rate_window_seconds=60,
        ip_rate_limit=100,
        max_request_bytes=4096,
        queue_size=8,
        worker_count=1,
    )


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client
