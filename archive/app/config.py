from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote


API_DIR = Path(__file__).resolve().parents[1]


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(item.strip() for item in (value or "").split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str
    key_pepper: str
    cors_origins: tuple[str, ...] = ()
    ip_allowlist: tuple[str, ...] = ()
    rate_limit: int = 60
    rate_window_seconds: int = 60
    ip_rate_limit: int = 120
    max_request_bytes: int = 1_048_576
    queue_size: int = 32
    worker_count: int = 1
    audit_retention_days: int = 90
    audit_max_rows: int = 10000

    @classmethod
    def from_env(cls) -> Settings:
        pepper = os.environ.get("API_KEY_PEPPER", "")
        if len(pepper) < 32:
            raise ValueError("API_KEY_PEPPER must be at least 32 characters")
        default_db = API_DIR / "data" / "api.db"
        database_url = os.environ.get("API_DATABASE_URL", f"sqlite:///{default_db.as_posix()}")
        if database_url.startswith("sqlite:"):
            if not database_url.startswith("sqlite:///"):
                raise ValueError("Database URL must use SQLite or PostgreSQL")
            if database_url != "sqlite:///:memory:":
                raw_path = unquote(database_url.removeprefix("sqlite:///"))
                path = Path(raw_path or ".").resolve()
                if not path.is_relative_to(API_DIR.resolve()):
                    raise ValueError("SQLite database must be inside the api directory")
        elif not database_url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("Database URL must use SQLite or PostgreSQL")
        return cls(
            database_url=database_url,
            key_pepper=pepper,
            cors_origins=_csv(os.environ.get("API_CORS_ORIGINS")),
            ip_allowlist=_csv(os.environ.get("API_IP_ALLOWLIST")),
            rate_limit=int(os.environ.get("API_RATE_LIMIT", "60")),
            rate_window_seconds=int(os.environ.get("API_RATE_WINDOW_SECONDS", "60")),
            ip_rate_limit=int(os.environ.get("API_IP_RATE_LIMIT", "120")),
            max_request_bytes=int(os.environ.get("API_MAX_REQUEST_BYTES", "1048576")),
            queue_size=int(os.environ.get("API_QUEUE_SIZE", "32")),
            worker_count=int(os.environ.get("API_WORKER_COUNT", "1")),
            audit_retention_days=int(os.environ.get("API_AUDIT_RETENTION_DAYS", "90")),
            audit_max_rows=int(os.environ.get("API_AUDIT_MAX_ROWS", "10000")),
        )

    def __post_init__(self) -> None:
        if len(self.key_pepper) < 32:
            raise ValueError("API_KEY_PEPPER must be at least 32 characters")
        if min(self.rate_limit, self.rate_window_seconds, self.ip_rate_limit, self.max_request_bytes, self.queue_size, self.worker_count, self.audit_retention_days, self.audit_max_rows) < 1:
            raise ValueError("Limits must be positive")
        if "*" in self.cors_origins:
            raise ValueError("API_CORS_ORIGINS cannot contain wildcard origins")
