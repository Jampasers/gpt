from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.app.database import get_session
from api.app.envelopes import success
from api.app.models import ApiKey, Job
from api.app.security import require_permissions

router = APIRouter(prefix="/api/v1", tags=["stats"])


@router.get("/stats")
def stats(
    request: Request,
    key: ApiKey = Depends(require_permissions("stats:read")),
    session: Session = Depends(get_session),
):
    rows = session.execute(select(Job.status, func.count(Job.id)).where(Job.owner_key_id == key.id).group_by(Job.status)).all()
    return success({"jobs": {status: count for status, count in rows}, "total": sum(count for _, count in rows)}, request.state.request_id)
