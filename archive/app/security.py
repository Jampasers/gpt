from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from api.app.database import get_session
from api.app.models import ApiKey, AuditEvent

ALLOWED_PERMISSIONS = frozenset({"jobs:read", "jobs:write", "stats:read"})


def generate_api_key() -> tuple[str, str]:
    key_id = secrets.token_hex(16)
    return f"ak_{key_id}_{secrets.token_urlsafe(32)}", key_id


def key_digest(secret: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), secret.encode(), hashlib.sha256).hexdigest()


def authenticate_key(session: Session, secret: str, pepper: str) -> ApiKey | None:
    parts = secret.split("_", 2)
    if len(parts) != 3 or parts[0] != "ak":
        return None
    record = session.get(ApiKey, parts[1])
    digest = key_digest(secret, pepper)
    if record is None or record.revoked_at is not None or not hmac.compare_digest(record.digest, digest):
        return None
    return record


def require_permissions(*permissions: str):
    required = set(permissions)
    if not required <= ALLOWED_PERMISSIONS:
        raise ValueError("Unknown permission")

    def dependency(request: Request, session: Annotated[Session, Depends(get_session)]) -> ApiKey:
        authorization = request.headers.get("authorization", "")
        scheme, _, secret = authorization.partition(" ")
        key = authenticate_key(session, secret, request.app.state.settings.key_pepper) if scheme.lower() == "bearer" and secret else None
        if key is None:
            record_audit(session, request, "authentication_failed", None)
            raise ApiError("UNAUTHORIZED", "A valid API key is required", 401)
        request.app.state.limiter.check(key.id)
        permissions_set = set(json.loads(key.permissions))
        if not required <= permissions_set:
            record_audit(session, request, "permission_denied", key.id)
            raise ApiError("FORBIDDEN", "API key lacks required permission", 403)
        request.state.api_key = key
        record_audit(session, request, "authenticated_request", key.id)
        return key

    return dependency


class ApiError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        self.code = code
        self.message = message
        self.status_code = status_code


def record_audit(session: Session, request: Request, event: str, client_id: str | None) -> None:
    session.add(AuditEvent(event=event, client_id=client_id, request_id=request.state.request_id))
    session.flush()
    maximum = request.app.state.settings.audit_max_rows
    excess = (session.scalar(select(func.count(AuditEvent.id))) or 0) - maximum
    if excess > 0:
        oldest = select(AuditEvent.id).order_by(AuditEvent.created_at, AuditEvent.id).limit(excess)
        session.execute(delete(AuditEvent).where(AuditEvent.id.in_(oldest)))
    session.commit()
