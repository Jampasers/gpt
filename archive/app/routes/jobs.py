from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.app.database import get_session
from api.app.envelopes import error, success
from api.app.jobs import JobQueueFull
from api.app.models import ApiKey, Job
from api.app.security import require_permissions

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


class CreateJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(pattern="^self_check$")
    delay_seconds: int = Field(default=0, ge=0, le=5)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


def serialize(job: Job) -> dict:
    return {
        "id": job.id,
        "type": job.type,
        "status": job.status,
        "result": json.loads(job.result) if job.result else None,
        "error_category": job.error_category,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


@router.post("", status_code=202)
async def create_job(
    body: CreateJob,
    request: Request,
    key: Annotated[ApiKey, Depends(require_permissions("jobs:write"))],
):
    try:
        job, created = await request.app.state.jobs.create(key.id, body.delay_seconds, body.idempotency_key, request.state.request_id)
    except JobQueueFull:
        return error("QUEUE_FULL", "Job queue is full", request.state.request_id, 503)
    return success(serialize(job), request.state.request_id, {"created": created})


@router.get("")
def list_jobs(
    request: Request,
    key: Annotated[ApiKey, Depends(require_permissions("jobs:read"))],
    session: Annotated[Session, Depends(get_session)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    total = session.scalar(select(func.count(Job.id)).where(Job.owner_key_id == key.id)) or 0
    jobs = session.scalars(select(Job).where(Job.owner_key_id == key.id).order_by(Job.created_at.desc()).limit(limit).offset(offset)).all()
    return success([serialize(job) for job in jobs], request.state.request_id, {"total": total, "limit": limit, "offset": offset})


@router.get("/{job_id}")
def get_job(
    job_id: str,
    request: Request,
    key: Annotated[ApiKey, Depends(require_permissions("jobs:read"))],
    session: Annotated[Session, Depends(get_session)],
):
    job = session.scalar(select(Job).where(Job.id == job_id, Job.owner_key_id == key.id))
    if job is None:
        return error("NOT_FOUND", "Job not found", request.state.request_id, 404)
    return success(serialize(job), request.state.request_id)


@router.post("/{job_id}/cancel")
async def cancel_job(
    job_id: str,
    request: Request,
    key: Annotated[ApiKey, Depends(require_permissions("jobs:write"))],
):
    result = await request.app.state.jobs.cancel(job_id, key.id, request.state.request_id)
    if result == "not_found":
        return error("NOT_FOUND", "Job not found", request.state.request_id, 404)
    if result == "conflict":
        return error("JOB_NOT_CANCELLABLE", "Job is already terminal", request.state.request_id, 409)
    with request.app.state.session_factory() as session:
        job = session.get(Job, job_id)
    return success(serialize(job), request.state.request_id)
