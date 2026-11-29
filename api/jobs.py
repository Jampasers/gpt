"""
api/jobs.py — In-memory background job manager.

Max concurrent jobs configurable via API_MAX_CONCURRENT_JOBS (default 1).
Karena tiap job launch browser, jangan naikkan >2-3 kecuali RAM besar.
"""
import asyncio
import io
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from config import config
from logger import update_email_status
from token_store import load_tokens


# ============================================================
# STDOUT CAPTURE
# ============================================================
class JobLogCapture(io.TextIOBase):
    """Capture print() ke list logs per job, sekaligus tetap ke stdout asli."""

    def __init__(self, job: "Job", original, max_lines: int = 5000):
        self.job = job
        self.original = original
        self.max_lines = max_lines
        self._buf = ""

    def write(self, s: str) -> int:
        try:
            self.original.write(s)
        except Exception:
            pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._append(line)
        return len(s)

    def flush(self):
        try:
            self.original.flush()
        except Exception:
            pass
        if self._buf:
            self._append(self._buf)
            self._buf = ""

    def _append(self, line: str):
        line = line.rstrip("\r")
        if not line:
            return
        self.job.logs.append(line)
        # Trim kalau kebanyakan
        if len(self.job.logs) > self.max_lines:
            self.job.logs = self.job.logs[-self.max_lines:]

    def isatty(self) -> bool:
        return False


# ============================================================
# JOB
# ============================================================
class Job:
    def __init__(self, type_: str, params: dict):
        self.id = uuid.uuid4().hex
        self.type = type_
        self.params = params
        self.status = "queued"
        self.created_at = datetime.now(timezone.utc)
        self.started_at: Optional[datetime] = None
        self.finished_at: Optional[datetime] = None
        self.logs: list[str] = []
        self.result: Any = None
        self.error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None
        self._cancel_requested = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type,
            "status": self.status,
            "params": self.params,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "progress": {
                "lines_total": len(self.logs),
                "last_line": self.logs[-1] if self.logs else None,
            },
            "result": self.result,
            "error": self.error,
        }


# ============================================================
# JOB MANAGER
# ============================================================
class JobManager:
    def __init__(self, max_concurrent: int = 1):
        self._jobs: dict[str, Job] = {}
        self._queue: asyncio.Queue[Job] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._max_concurrent = max_concurrent
        self._started = False

    # ---------- lifecycle ----------
    async def start(self):
        if self._started:
            return
        self._started = True
        for i in range(self._max_concurrent):
            t = asyncio.create_task(self._worker_loop(i), name=f"job-worker-{i}")
            self._workers.append(t)

    async def stop(self):
        for job in self._jobs.values():
            if job._task and not job._task.done():
                job._task.cancel()
        for t in self._workers:
            t.cancel()
        for t in self._workers:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._workers.clear()
        self._started = False

    # ---------- public ----------
    def submit(self, type_: str, params: dict) -> Job:
        job = Job(type_, params)
        self._jobs[job.id] = job
        self._queue.put_nowait(job)
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        return jobs

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job:
            return False
        if job.status in ("success", "failed", "cancelled"):
            return False
        job._cancel_requested = True
        if job._task and not job._task.done():
            job._task.cancel()
        elif job.status == "queued":
            # Belum mulai — langsung tandai cancelled
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc)
        return True

    def counts(self) -> dict:
        active = sum(1 for j in self._jobs.values() if j.status == "running")
        queued = sum(1 for j in self._jobs.values() if j.status == "queued")
        return {"active": active, "queued": queued}

    # ---------- internals ----------
    async def _worker_loop(self, worker_id: int):
        while True:
            job = await self._queue.get()
            try:
                await self._run_job(job)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                job.status = "failed"
                job.error = f"{type(e).__name__}: {e}"
                job.finished_at = datetime.now(timezone.utc)
            finally:
                self._queue.task_done()

    async def _run_job(self, job: Job):
        if job._cancel_requested:
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc)
            return

        job.status = "running"
        job.started_at = datetime.now(timezone.utc)

        old_stdout = sys.stdout
        sys.stdout = JobLogCapture(job, original=old_stdout)

        try:
            # Snapshot token sebelum
            before_emails = {t.get("email", "").lower() for t in load_tokens()}

            if job.type == "create":
                from chatgpt_auto import run_create_mode
                count = int(job.params.get("account_count", 1))
                await run_create_mode(count)

            elif job.type == "oauth":
                from chatgpt_auto import run_oauth_mode
                await run_oauth_mode(
                    job.params.get("filter", ""),
                    skip_phone=False,
                )

            elif job.type == "oauth-direct":
                from chatgpt_auto import run_oauth_mode
                await run_oauth_mode(
                    job.params.get("filter", ""),
                    skip_phone=True,
                )

            elif job.type == "refresh":
                from token_refresher import refresh_all_tokens
                result = await refresh_all_tokens(job.params.get("filter", ""))
                job.result = result

            elif job.type == "check-offers":
                from protocol_checker import check_offer_batch
                result = await asyncio.to_thread(
                    check_offer_batch,
                    job.params.get("filter", ""),
                    None,
                    False,
                    job.params.get("include_expired", False),
                )
                # Bersihkan field internal biar JSON-serializable
                safe = []
                for r in result:
                    r = dict(r)
                    safe.append(r)
                job.result = safe

            else:
                raise ValueError(f"Unknown job type: {job.type}")

            # Snapshot token sesudah (untuk create/oauth/oauth-direct)
            if job.type in ("create", "oauth", "oauth-direct"):
                after = load_tokens()
                after_emails = {t.get("email", "").lower() for t in after}
                added = sorted(after_emails - before_emails)
                job.result = {
                    "new_accounts": added,
                    "new_count": len(added),
                    "total_tokens": len(after),
                }

            if not job._cancel_requested:
                job.status = "success"

        except asyncio.CancelledError:
            job.status = "cancelled"
            job.error = "Cancelled by user"
            raise
        except Exception as e:
            job.status = "failed"
            job.error = f"{type(e).__name__}: {e}"
            raise
        finally:
            try:
                sys.stdout.flush()
            except Exception:
                pass
            sys.stdout = old_stdout
            job.finished_at = datetime.now(timezone.utc)


# Singleton — pakai config
job_manager = JobManager(max_concurrent=max(1, config.API_MAX_CONCURRENT_JOBS))