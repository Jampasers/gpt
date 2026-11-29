from fastapi import APIRouter, Request
from sqlalchemy import text

from api.app.database import get_session
from api.app.envelopes import success

router = APIRouter(prefix="/api/v1", tags=["health"])


@router.get("/health")
def health(request: Request):
    return success({"status": "ok"}, request.state.request_id)


@router.get("/ready")
def ready(request: Request):
    with request.app.state.session_factory() as session:
        session.execute(text("SELECT 1"))
    return success({"status": "ready"}, request.state.request_id)
