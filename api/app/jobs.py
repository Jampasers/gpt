from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update

from api.app.models import AuditEvent, Job


def now() -> datetime:
    return datetime.now(timezone.utc)


class JobQueueFull(Exception):
    pass


class JobManager:
    def __init__(self, session_factory, capacity: int, worker_count: int, audit_max_rows: int):
        self.session_factory = session_factory
        self.audit_max_rows = audit_max_rows
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=capacity)
        self.worker_count = worker_count
        self.workers: list[asyncio.Task] = []
        self.running: dict[str, asyncio.Task] = {}
        self.create_lock = asyncio.Lock()
        self.stopping = False

    async def start(self) -> None:
        self.stopping = False
        with self.session_factory.begin() as session:
            session.execute(
                update(Job)
                .where(Job.status.in_(("queued", "running")))
                .values(status="failed", error_category="worker_interrupted", finished_at=now())
            )
        self.workers = [asyncio.create_task(self._worker()) for _ in range(self.worker_count)]

    async def stop(self) -> None:
        self.stopping = True
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)

    def audit(self, event: str, owner_id: str, request_id: str) -> None:
        with self.session_factory.begin() as session:
            session.add(AuditEvent(event=event, client_id=owner_id, request_id=request_id))
            session.flush()
            excess = (session.scalar(select(func.count(AuditEvent.id))) or 0) - self.audit_max_rows
            if excess > 0:
                oldest = select(AuditEvent.id).order_by(AuditEvent.created_at, AuditEvent.id).limit(excess)
                session.execute(delete(AuditEvent).where(AuditEvent.id.in_(oldest)))

    async def create(self, owner_id: str, delay_seconds: int, idempotency_key: str | None, request_id: str) -> tuple[Job, bool]:
        async with self.create_lock:
            with self.session_factory() as session:
                if idempotency_key:
                    existing = session.scalar(select(Job).where(Job.owner_key_id == owner_id, Job.idempotency_key == idempotency_key))
                    if existing:
                        return existing, False
                if self.queue.full():
                    raise JobQueueFull
                job = Job(owner_key_id=owner_id, type="self_check", status="queued", delay_seconds=delay_seconds, idempotency_key=idempotency_key)
                session.add(job)
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                    if idempotency_key:
                        existing = session.scalar(select(Job).where(Job.owner_key_id == owner_id, Job.idempotency_key == idempotency_key))
                        if existing:
                            return existing, False
                    raise
                session.refresh(job)
                job_id = job.id
            self.queue.put_nowait(job_id)
            self.audit("job_created", owner_id, request_id)
            with self.session_factory() as session:
                return session.get(Job, job_id), True

    async def cancel(self, job_id: str, owner_id: str, request_id: str) -> str:
        with self.session_factory.begin() as session:
            result = session.execute(
                update(Job)
                .where(Job.id == job_id, Job.owner_key_id == owner_id, Job.status.in_(("queued", "running")))
                .values(status="cancelled", finished_at=now())
            )
            if result.rowcount:
                session.add(AuditEvent(event="job_cancelled", client_id=owner_id, request_id=request_id))
                session.flush()
                excess = (session.scalar(select(func.count(AuditEvent.id))) or 0) - self.audit_max_rows
                if excess > 0:
                    oldest = select(AuditEvent.id).order_by(AuditEvent.created_at, AuditEvent.id).limit(excess)
                    session.execute(delete(AuditEvent).where(AuditEvent.id.in_(oldest)))
                task = self.running.get(job_id)
                if task:
                    task.cancel()
                return "cancelled"
            job = session.scalar(select(Job).where(Job.id == job_id, Job.owner_key_id == owner_id))
            return "conflict" if job else "not_found"

    async def _worker(self) -> None:
        while True:
            try:
                job_id = await self.queue.get()
            except asyncio.CancelledError:
                return
            try:
                task = asyncio.create_task(self._process(job_id))
                self.running[job_id] = task
                await task
            except asyncio.CancelledError:
                if self.stopping:
                    raise
            except Exception:
                with self.session_factory.begin() as session:
                    session.execute(
                        update(Job)
                        .where(Job.id == job_id, Job.status.in_(("queued", "running")))
                        .values(status="failed", error_category="job_failed", finished_at=now())
                    )
            finally:
                self.running.pop(job_id, None)
                self.queue.task_done()

    async def _process(self, job_id: str) -> None:
        with self.session_factory.begin() as session:
            result = session.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "queued")
                .values(status="running", started_at=now())
            )
            if not result.rowcount:
                return
            delay = session.scalar(select(Job.delay_seconds).where(Job.id == job_id)) or 0
        if delay:
            await asyncio.sleep(delay)
        with self.session_factory.begin() as session:
            session.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "running")
                .values(status="completed", result=json.dumps({"check": "passed"}), finished_at=now())
            )
