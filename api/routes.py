"""api/routes.py — semua endpoint."""
from fastapi import APIRouter, Depends, HTTPException, Query

from api.jobs import job_manager
from api.models import (
    AccountDetail,
    AccountListResponse,
    AccountSummary,
    DeleteResponse,
    ExportResponse,
    HealthResponse,
    JobInfo,
    JobListResponse,
    JobLogsResponse,
    JobSubmitCheck,
    JobSubmitCreate,
    JobSubmitOAuth,
    JobSubmitRefresh,
    JobSubmitResponse,
    ProxyValidateRequest,
    ProxyValidateResponse,
    ProxyValidationInfo,
    StatsResponse,
)
from api.security import require_api_key
from config import config
from protocol_checker import check_offer_protocol
from proxy_helper import mask_proxy, validate_proxy
from token_store import (
    delete_token,
    find_token,
    is_expired,
    load_tokens,
    stats as token_stats,
    sync_all_exports,
)


router = APIRouter(dependencies=[Depends(require_api_key)])


# ============================================================
# HELPERS
# ============================================================
def _preview(s: str, n: int = 30) -> str:
    if not s:
        return "(kosong)"
    return s[:n] + "..."


def _account_summary(t: dict) -> AccountSummary:
    return AccountSummary(
        email=t.get("email", "?"),
        expires=t.get("expires"),
        is_expired=is_expired(t.get("expires")),
        has_access_token=bool(t.get("access_token")),
        has_refresh_token=bool(t.get("refresh_token")),
        has_id_token=bool(t.get("id_token")),
        plan_type=(t.get("account") or {}).get("plan_type"),
        country=t.get("country"),
        saved_at=t.get("saved_at"),
    )


def _validate_proxy_or_reject(proxy: str | None) -> ProxyValidationInfo | None:
    """Kalau proxy None → None. Kalau ada → validasi; gagal/latency > max → HTTPException 400."""
    if not proxy:
        return None

    info = validate_proxy(
        proxy,
        timeout=config.PROXY_VALIDATE_TIMEOUT,
        max_latency_ms=config.PROXY_MAX_LATENCY_MS,
    )

    if not info["ok"]:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "proxy_invalid",
                "reason": info["reason"],
                "message": info["error"],
                "proxy_masked": mask_proxy(proxy),
                "latency_ms": info.get("latency_ms"),
                "max_latency_ms": config.PROXY_MAX_LATENCY_MS,
            },
        )

    return ProxyValidationInfo(
        latency_ms=info["latency_ms"],
        exit_ip=info["exit_ip"],
    )


# ============================================================
# HEALTH & STATS
# ============================================================
@router.get("/health", response_model=HealthResponse)
def health():
    c = job_manager.counts()
    return HealthResponse(status="ok", version="1.0.0",
                          jobs_active=c["active"], jobs_queued=c["queued"])


@router.get("/stats", response_model=StatsResponse)
def stats():
    st = token_stats()
    c = job_manager.counts()
    return StatsResponse(
        total_tokens=st["total"], valid_tokens=st["valid"],
        expired_tokens=st["expired"],
        active_jobs=c["active"], queued_jobs=c["queued"],
    )


# ============================================================
# PROXY VALIDATE
# ============================================================
@router.post("/proxy/validate", response_model=ProxyValidateResponse)
def validate_proxy_endpoint(body: ProxyValidateRequest):
    """Test proxy standalone (tanpa submit job)."""
    info = validate_proxy(
        body.proxy,
        timeout=config.PROXY_VALIDATE_TIMEOUT,
        max_latency_ms=config.PROXY_MAX_LATENCY_MS,
    )
    return ProxyValidateResponse(
        ok=info["ok"],
        proxy_masked=mask_proxy(body.proxy),
        latency_ms=info.get("latency_ms"),
        exit_ip=info.get("exit_ip"),
        reason=info["reason"],
        error=info.get("error"),
        max_latency_ms=config.PROXY_MAX_LATENCY_MS,
    )


# ============================================================
# JOBS
# ============================================================
def _submit(type_: str, params: dict, proxy: str | None) -> JobSubmitResponse:
    # Validasi proxy — raise HTTP 400 kalau gagal / ping tinggi
    proxy_info = _validate_proxy_or_reject(proxy)

    params = dict(params)
    params["proxy"] = proxy

    job = job_manager.submit(type_, params)
    return JobSubmitResponse(
        job_id=job.id, type=job.type, status=job.status,
        created_at=job.created_at, proxy_info=proxy_info,
    )


@router.post("/jobs/create", response_model=JobSubmitResponse)
def submit_create(body: JobSubmitCreate):
    return _submit("create", {"account_count": body.account_count}, proxy=body.proxy)


@router.post("/jobs/oauth", response_model=JobSubmitResponse)
def submit_oauth(body: JobSubmitOAuth):
    return _submit("oauth", {"filter": body.filter}, proxy=body.proxy)


@router.post("/jobs/oauth-direct", response_model=JobSubmitResponse)
def submit_oauth_direct(body: JobSubmitOAuth):
    return _submit("oauth-direct", {"filter": body.filter}, proxy=body.proxy)


@router.post("/jobs/refresh", response_model=JobSubmitResponse)
def submit_refresh(body: JobSubmitRefresh):
    return _submit("refresh", {"filter": body.filter}, proxy=body.proxy)


@router.post("/jobs/check-offers", response_model=JobSubmitResponse)
def submit_check_offers(body: JobSubmitCheck):
    return _submit(
        "check-offers",
        {"filter": body.filter, "include_expired": body.include_expired},
        proxy=body.proxy,
    )


@router.get("/jobs", response_model=JobListResponse)
def list_jobs(limit: int = Query(50, ge=1, le=500)):
    jobs = job_manager.list()[:limit]
    return JobListResponse(total=len(jobs), jobs=[JobInfo(**j.to_dict()) for j in jobs])


@router.get("/jobs/{job_id}", response_model=JobInfo)
def get_job(job_id: str):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(404, f"Job {job_id} not found")
    return JobInfo(**job.to_dict())


@router.get("/jobs/{job_id}/logs", response_model=JobLogsResponse)
def get_job_logs(job_id: str, tail: int = Query(200, ge=1, le=5000)):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(404, f"Job {job_id} not found")
    return JobLogsResponse(job_id=job_id, lines=job.logs[-tail:])


@router.delete("/jobs/{job_id}", response_model=DeleteResponse)
def cancel_job(job_id: str):
    ok = job_manager.cancel(job_id)
    if not ok:
        job = job_manager.get(job_id)
        if not job:
            raise HTTPException(404, f"Job {job_id} not found")
        return DeleteResponse(ok=False, message=f"Job status: {job.status} (cannot cancel)")
    return DeleteResponse(ok=True, message="Cancel requested")


# ============================================================
# ACCOUNTS
# ============================================================
@router.get("/accounts", response_model=AccountListResponse)
def list_accounts(
    filter: str = Query("", description="Substring filter email"),
    include_expired: bool = Query(True),
):
    tokens = load_tokens()
    filt = filter.lower()
    result = []
    for t in tokens:
        email = t.get("email", "")
        if filt and filt not in email.lower():
            continue
        if not include_expired and is_expired(t.get("expires")):
            continue
        result.append(_account_summary(t))
    return AccountListResponse(total=len(result), accounts=result)


@router.get("/accounts/{email}", response_model=AccountDetail)
def get_account(email: str):
    t = find_token(email)
    if not t:
        raise HTTPException(404, f"Account {email} not found")
    return AccountDetail(
        email=t.get("email", email),
        expires=t.get("expires"),
        is_expired=is_expired(t.get("expires")),
        access_token_preview=_preview(t.get("access_token", "")),
        refresh_token_preview=_preview(t.get("refresh_token", "")),
        id_token_preview=_preview(t.get("id_token", "")),
        plan_type=(t.get("account") or {}).get("plan_type"),
        country=t.get("country"),
        user=t.get("user") or {},
        account=t.get("account") or {},
        saved_at=t.get("saved_at"),
    )


@router.delete("/accounts/{email}", response_model=DeleteResponse)
def delete_account(email: str):
    ok = delete_token(email)
    return DeleteResponse(ok=ok,
                          message=f"Deleted {email}" if ok else f"Not found: {email}")


@router.post("/accounts/{email}/refresh", response_model=JobSubmitResponse)
def refresh_one_account(email: str):
    t = find_token(email)
    if not t:
        raise HTTPException(404, f"Account {email} not found")
    return _submit("refresh", {"filter": email}, proxy=None)


@router.post("/accounts/{email}/check-offer")
def check_offer_one(email: str, proxy: str | None = Query(None)):
    t = find_token(email)
    if not t:
        raise HTTPException(404, f"Account {email} not found")
    at = t.get("access_token", "")
    if not at:
        raise HTTPException(400, f"Account {email} has no access_token")

    # Validasi proxy kalau dikirim (raise 400 kalau gagal)
    if proxy:
        _validate_proxy_or_reject(proxy)

    try:
        result = check_offer_protocol(at, proxy=proxy)
    except Exception as e:
        raise HTTPException(500, f"Check error: {e}")
    return {"email": email, **result}


# ============================================================
# EXPORT
# ============================================================
@router.post("/export", response_model=ExportResponse)
def export_router():
    result = sync_all_exports()
    return ExportResponse(
        tokens_total=result["tokens_total"],
        router_count=result["9router_count"],
        router_path=result["9router_path"],
    )