"""api/models.py — Pydantic schemas."""
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


JobType = Literal["create", "oauth", "oauth-direct", "refresh", "check-offers"]
JobStatus = Literal["queued", "running", "success", "failed", "cancelled"]


class _ProxyMixin(BaseModel):
    proxy: Optional[str] = Field(
        None,
        description=(
            "Proxy URL (format: ip:port:user:pass atau http://user:pass@ip:port). "
            "Akan divalidasi dulu: harus connect & latency ≤ PROXY_MAX_LATENCY_MS. "
            "Kalau tidak valid → job tidak dibuat, langsung error 400."
        ),
    )


class JobSubmitCreate(_ProxyMixin):
    account_count: int = Field(1, ge=1, le=100)


class JobSubmitOAuth(_ProxyMixin):
    filter: str = Field("", description="Filter email substring")


class JobSubmitRefresh(_ProxyMixin):
    filter: str = Field("", description="Filter email substring")


class JobSubmitCheck(_ProxyMixin):
    filter: str = Field("", description="Filter email substring")
    include_expired: bool = False


class ProxyValidationInfo(BaseModel):
    latency_ms: Optional[int] = None
    exit_ip: Optional[str] = None


class JobSubmitResponse(BaseModel):
    job_id: str
    type: JobType
    status: JobStatus
    created_at: datetime
    proxy_info: Optional[ProxyValidationInfo] = None


class JobProgress(BaseModel):
    lines_total: int
    last_line: Optional[str] = None


class JobInfo(BaseModel):
    id: str
    type: JobType
    status: JobStatus
    params: dict
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    progress: JobProgress
    result: Optional[Any] = None
    error: Optional[str] = None


class JobListResponse(BaseModel):
    total: int
    jobs: list[JobInfo]


class JobLogsResponse(BaseModel):
    job_id: str
    lines: list[str]


class ProxyValidateRequest(BaseModel):
    proxy: str = Field(..., description="Proxy URL yang mau ditest")


class ProxyValidateResponse(BaseModel):
    ok: bool
    proxy_masked: str
    latency_ms: Optional[int] = None
    exit_ip: Optional[str] = None
    reason: str
    error: Optional[str] = None
    max_latency_ms: int


class AccountSummary(BaseModel):
    email: str
    expires: Optional[str] = None
    is_expired: bool
    has_access_token: bool
    has_refresh_token: bool
    has_id_token: bool
    plan_type: Optional[str] = None
    country: Optional[str] = None
    saved_at: Optional[str] = None


class AccountDetail(BaseModel):
    email: str
    expires: Optional[str] = None
    is_expired: bool
    access_token_preview: str
    refresh_token_preview: str
    id_token_preview: str
    plan_type: Optional[str] = None
    country: Optional[str] = None
    user: dict = {}
    account: dict = {}
    saved_at: Optional[str] = None


class AccountListResponse(BaseModel):
    total: int
    accounts: list[AccountSummary]


class DeleteResponse(BaseModel):
    ok: bool
    message: str


class StatsResponse(BaseModel):
    total_tokens: int
    valid_tokens: int
    expired_tokens: int
    active_jobs: int
    queued_jobs: int


class ExportResponse(BaseModel):
    tokens_total: int
    router_count: int
    router_path: str


class HealthResponse(BaseModel):
    status: str
    version: str
    jobs_active: int
    jobs_queued: int