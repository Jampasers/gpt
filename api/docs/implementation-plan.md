# Isolated API Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an independently runnable, API-local FastAPI service with hashed local-managed API keys, permission checks, persistent audit/job state, and a synthetic self-check job without accessing root scripts or data.

**Architecture:** FastAPI routes use a SQLAlchemy session factory against API-configured SQLite/PostgreSQL storage. API keys are created/revoked by a local CLI and authenticated by HMAC digest; jobs use one bounded in-process worker queue and persist status, ownership, idempotency, and safe results. No root-level module is imported, and interrupted jobs are failed at startup.

**Tech Stack:** Python, FastAPI, Uvicorn, SQLAlchemy 2, SQLite (default), PostgreSQL driver, pytest, FastAPI TestClient.

**Spec:** `api/docs/api-design.md`

## Global Constraints

- All created/modified files stay inside `api/`; all existing files outside `api/` are read-only.
- No import or invocation of root scripts, `.env`, token files, account data, proxy data, mailboxes, or existing storage.
- Expose only public health/readiness and authenticated API-only stats and fixed synthetic `self_check` jobs; no account/OAuth/OTP/token/offer/export functionality.
- API keys are random, displayed only once by a local CLI, stored only as HMAC-SHA-256 digests using a required environment pepper, revocable and replaceable.
- Job ownership is scoped to the authenticated API key; persist idempotency per owner; fail interrupted jobs on startup with `worker_interrupted`.
- Single API process only; bounded request bodies, in-process per-key limits, strict configured CORS origins, optional IP allowlist, safe errors, and redacted logs.
- No commits unless explicitly requested.

## Review Focus

1. Duplicate concurrent submissions with the same owner/idempotency key must yield one persisted job and one execution. Pin with concurrent POST submissions in Task 3.
2. Cancel-vs-complete and cancel-vs-start races must end in one valid terminal status. Pin queued and running cancellation plus completion race assertions in Task 3.
3. Malformed, oversized, and chunked request bodies must be rejected with the standard error envelope and no application side effects. Pin in Task 4.
4. Missing/wrong/revoked keys, missing permissions, and cross-owner job IDs must not reveal protected data; pin in Task 2/3.
5. A restart with queued/running rows must mark them failed without exposing internal errors; pin with temporary-database startup test in Task 3.

---

## File Map

- `api/requirements.txt`: runtime and test dependencies, kept isolated from root.
- `api/app/__init__.py`: package marker.
- `api/app/config.py`: environment parsing, required pepper, database URL, CORS/IP/rate/body/queue limits.
- `api/app/database.py`: engine, session factory, session dependency, API-local schema setup.
- `api/app/models.py`: API keys, jobs, and audit records with unique/index constraints.
- `api/app/envelopes.py`: success/error response helpers and request ID context.
- `api/app/security.py`: API key generation/digest, constant-time authentication, permission checks.
- `api/app/middleware.py`: request IDs, request-size enforcement, IP allowlist and security headers.
- `api/app/limiting.py`: bounded per-key in-process rate limiter.
- `api/app/jobs.py`: bounded queue, worker lifecycle, synthetic job execution, startup recovery, cancellation.
- `api/app/main.py`: app factory/lifespan, middleware, exception handlers, routers.
- `api/app/routes/health.py`: public health and readiness.
- `api/app/routes/jobs.py`: authenticated job create/list/get/cancel.
- `api/app/routes/stats.py`: authenticated API-only aggregate stats.
- `api/manage_keys.py`: local create/list/revoke CLI; never provides public key management.
- `api/tests/conftest.py`: temporary DB, test app, synthetic key fixtures.
- `api/tests/test_health.py`: health/readiness/request IDs.
- `api/tests/test_security.py`: key lifecycle, permissions, rate/body/IP/CORS/error redaction.
- `api/tests/test_jobs.py`: ownership, pagination, idempotency, lifecycle, cancellation, restart recovery, concurrency.
- `api/docs/api-design.md`: approved scope and design, updated only if builder decisions require clarifying exact behavior.
- `api/docs/deployment.md`: Docker/proxy/TLS/backup/security operations.
- `api/README.md`: install/run/key management/permissions/endpoints/examples/errors/limits/troubleshooting/limitations.
- `api/Dockerfile`: API-only image and persistent data directory.
- `api/docker-compose.yml`: single API process and API database volume.

## Task 1: API Foundation and Envelopes

**Files:** Map entries for requirements, app package, config, database, models, envelopes, main, health route, test fixtures, and health tests.

**Interfaces:**
- `create_app(settings: Settings | None = None) -> FastAPI` in `api/app/main.py`.
- `Settings.from_env() -> Settings` requires a non-empty `API_KEY_PEPPER`; default database is `sqlite:///.../api/data/api.db`, anchored under the API directory, with explicit `API_DATABASE_URL` override.
- `get_session()` yields a SQLAlchemy `Session`.
- `success(data, request_id, meta=None)` / `error(code, message, request_id, status_code)` produce the approved envelopes.
- Models `ApiKey`, `Job`, `AuditEvent` use UUID string IDs and UTC timestamps; unique `(owner_key_id, idempotency_key)` for non-null keys.

- [ ] **Step 1: Write health/readiness envelope tests** asserting public `GET /api/v1/health`, DB-backed `GET /api/v1/ready`, UUID request ID header/meta match, and each response has the standard envelope.
- [ ] **Step 2: Run `python -m pytest api/tests/test_health.py -q`** and verify failure before implementation.
- [ ] **Step 3: Implement isolated requirements, settings, SQLAlchemy models/session, envelope helpers, app factory, request ID middleware, and health routes.** Do not import root modules; health returns no config/secrets.
- [ ] **Step 4: Run the focused health tests and verify pass.** Also verify missing pepper fails app configuration and does not create a root-level database.

## Task 2: API Key Management and Authorization

**Files:** `api/app/security.py`, `api/app/limiting.py`, `api/app/middleware.py`, `api/app/main.py`, `api/app/routes/stats.py`, `api/manage_keys.py`, `api/tests/test_security.py`.

**Interfaces:**
- `generate_api_key() -> tuple[str, str]` returns secret and public key ID; persist only `hmac.new(pepper, secret, sha256).hexdigest()`.
- `authenticate_key(session, secret, pepper) -> ApiKey | None` compares digest with `hmac.compare_digest` and excludes revoked rows.
- `require_permissions(*permissions)` is a FastAPI dependency; 401 for absent/invalid/revoked key and 403 for missing permission.
- CLI: `python -m api.manage_keys create --name NAME [--permissions jobs:read,jobs:write,stats:read]`, `list`, and `revoke KEY_ID`; secret printed only on create.
- Default rate limit is a builder-chosen conservative per-key fixed window and is independently configurable; store no raw authorization header or secret in audit/log events.

- [ ] **Step 1: Write tests** for generated key authentication, invalid/revoked key, missing permissions, CLI create/revoke and one-time secret visibility, rate limits, and stats requiring `stats:read`.
- [ ] **Step 2: Run focused security tests** and verify expected failures.
- [ ] **Step 3: Implement key digest verification, key CLI, permission dependency, bounded per-key limiter, optional IP allowlist, and API-only stats counts.** Fail closed on required pepper; support zero active keys during local bootstrap, with protected routes rejecting all requests until a key is created.
- [ ] **Step 4: Run focused security tests** and assert a persisted key row never contains the returned secret or raw authorization header.

## Task 3: Persisted Synthetic Jobs and Worker Lifecycle

**Files:** `api/app/jobs.py`, `api/app/routes/jobs.py`, `api/app/main.py`, `api/tests/test_jobs.py`.

**Interfaces:**
- `POST /api/v1/jobs` body: `{ "type": "self_check", "delay_seconds": 0..5, "idempotency_key": optional string <= 128 }`; requires `jobs:write`.
- `GET /api/v1/jobs?limit=1..100&offset>=0` and `GET /api/v1/jobs/{job_id}` require `jobs:read`; return only caller-owned rows.
- `POST /api/v1/jobs/{job_id}/cancel` requires `jobs:write`; queued/running jobs can be cancelled, terminal jobs return conflict; foreign IDs return 404.
- Worker queue capacity and worker count are configurable bounded positive integers; default one worker and one process.
- Job states are `queued`, `running`, `completed`, `failed`, `cancelled`; safe result is fixed synthetic metadata only; only error category `worker_interrupted` is persisted for startup recovery.

- [ ] **Step 1: Write tests** for validation/unknown type, enqueue→running→completed, queued/running cancel, terminal cancel, pagination, ownership privacy, idempotency, concurrent duplicate submissions, and restart recovery.
- [ ] **Step 2: Run focused job tests** and verify expected failures.
- [ ] **Step 3: Implement a bounded asyncio queue with lifespan-managed workers and persisted state transitions.** Insert/commit job before enqueue, handle unique idempotency races by returning the existing owner job, cancel queued work by marking it terminal and skipping it when dequeued, cancel running per-job execution task, and on startup fail stale queued/running rows as `worker_interrupted`.
- [ ] **Step 4: Run focused job tests repeatedly** to check cancellation and idempotency races; verify only one job executes for concurrent duplicate submissions.

## Task 4: Request Boundaries, Deployment, Documentation, Full Verification

**Files:** `api/app/middleware.py`, `api/app/main.py`, `api/tests/test_security.py`, `api/README.md`, `api/docs/deployment.md`, `api/Dockerfile`, `api/docker-compose.yml`.

**Interfaces:**
- Request limit configurable in bytes; enforce even for chunked bodies and return HTTP 413 in standard envelope before route side effects.
- CORS origins are explicit environment values; no wildcard with credentials. Security headers are applied on responses.
- Docker build context is `api/` only; default database volume is API service data at `/srv/api/data`; one Uvicorn worker only.
- Docs include curl, Python `httpx`, and Node `fetch` examples, API key lifecycle, all routes/permissions, envelopes/error codes/rate limits, Docker, trusted reverse proxy/TLS, backup, security checklist, troubleshooting, and excluded functionality.

- [ ] **Step 1: Add request size/IP/CORS/header tests** including oversized and chunked bodies, invalid JSON, denied IP, and absence of wildcard credentialed CORS.
- [ ] **Step 2: Implement bounded body middleware and deployment/documentation files**; ensure no Docker copy pattern includes root sources or root data.
- [ ] **Step 3: Run `python -m pytest api/tests -q`** and fix only files under `api/`.
- [ ] **Step 4: Run startup smoke flow:** create a local key, start Uvicorn against a temporary API DB, call health/readiness, create an authenticated `self_check`, poll completion, verify cancellation/ownership with a second key, and stop the server cleanly.
- [ ] **Step 5: Inspect `git status --short` and `git diff --name-only`; verify every changed path starts with `api/` and no original file changed.** Report actual test/startup results; do not claim unrun checks.

## Verification Notes

- Run commands from the repository root with Python 3.11+; install only `api/requirements.txt` when implementation is approved.
- The root repository has no API lint/typecheck configuration. If no API-local linter/type checker is added, report pytest and startup results without claiming lint/typecheck.
- Never run the root account automation or read/write root `.env`, `tokens.json`, `9router.json`, `output/`, proxies, or account records during API tests.
