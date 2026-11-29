# API Design: Isolated Local Service

## Intent
Add an independently runnable HTTP service under `api/` for authorized clients to exercise a small, safe API surface, without changing or invoking the existing account automation scripts. The API is not an interface to signup, OAuth/token management, OTP, promotion checks, or exports.

## Goals
- FastAPI application under `api/` with versioned `/api/v1` routes and standard success/error envelopes plus request IDs.
- API-local SQLite persistence for API client key metadata, permissions, audit events, and fixed synthetic self-check jobs; no reads or writes to root data.
- Keys generated through a local command, shown once, persisted only as keyed hashes, and revocable/rotatable.
- Permission checks, bounded request bodies, CORS allowlist, per-key rate limiting, safe errors, and ownership-scoped job reads/cancel.
- Runnable tests and API-only deployment/run documentation.

## Non-goals and safety boundaries
- Do not import or invoke any root-level scripts, their configuration, `.env`, tokens, logs, mailboxes, proxies, or account data.
- Do not expose account creation, OAuth, OTP, token/resource listing, offer checks, token refresh, deletion, export, or arbitrary command/script execution.
- No production account credentials or external integrations in the synthetic job.
- Do not alter files outside `api/`.

## Repository findings
The root contains a Playwright account automation CLI (`chatgpt_auto.py`) with modes for account creation, offer checks, token refresh/export, and OAuth/phone verification. It creates `output/` at import and depends on root configuration and external accounts. `token_store.py` reads and mutates root `tokens.json` and `9router.json`; `logger.py` writes email/password data. `protocol_checker.py` sends bearer credentials to external services and prints proxy/error details. These are not safe API integration boundaries. The existing CLI dispatches only under its `__main__` guard, but importing its module still has side effects. The API therefore remains independent and has no core adapter.

## Approaches considered
1. **FastAPI + SQLite (selected):** Persistent key metadata, job history, and audit events; more robust lifecycle and practical single-instance use, while keeping implementation self-contained in `api/`.
2. **In-memory minimum:** Fewer dependencies and files, but all key/job state disappears on restart and key revocation cannot be durable. Rejected because persistence is required for a useful API service.
3. **Integrate existing core operations:** Rejected because current imports/storage and credential-handling side effects violate the read-only boundary and would expose sensitive account automation through HTTP.

## Proposed API behavior
- `GET /api/v1/health`: public process health.
- `GET /api/v1/ready`: database availability/readiness.
- `GET /api/v1/stats`: authenticated, permission-checked aggregate API job counts only.
- `POST /api/v1/jobs`: requires `jobs:write`; accepts only fixed `self_check` job type, optional bounded delay, and optional idempotency key. Reject all other job types.
- `GET /api/v1/jobs`: requires `jobs:read`; paginated list of only the caller's jobs.
- `GET /api/v1/jobs/{job_id}`: requires `jobs:read`; hide other clients' jobs as not found.
- `POST /api/v1/jobs/{job_id}/cancel`: requires `jobs:write`; only queued/running caller-owned synthetic jobs can be cancelled.
- No OAuth/resource/operation routes are included because no safe, supported operation is being exposed.
- Envelopes follow the requested `{success,data,meta:{request_id}}` and `{success:false,error:{code,message},meta:{request_id}}` formats. Never return key hashes or stack traces.

## Persistence and execution
- Use SQLAlchemy with SQLite file location configurable by `API_DATABASE_URL`, defaulting to `api/data/api.db`; create schema on app startup for this contained initial service (no Alembic until schema evolution needs it).
- Tables: API keys (id, name, hash, permission set, created/revoked timestamps), jobs (id, owner key id, fixed type, status, safe result/error category, timestamps, idempotency key), audit records (event, client id, request id, timestamp; no secrets/body values).
- Run the fixed synthetic job through a bounded in-process worker queue started/stopped in FastAPI lifespan. State changes are persisted; no arbitrary work function is addressable. At startup, persisted `queued` or `running` jobs are marked `failed` with safe `worker_interrupted` category, not retried. Single-process deployment only; multiple workers/replicas are unsupported with SQLite and in-process queue.
- Key hash uses HMAC-SHA-256 with mandatory API pepper from environment; compare digests in constant time. The key secret is returned only by the local creation command. Admin key management remains offline/local; no public key-create route.
- Idempotency is unique per client and key; a repeated submission returns the original job rather than enqueuing again.

## Security and operational choices
- Key permissions: `jobs:read`, `jobs:write`, `stats:read`; CLI defaults to least privilege and accepts explicit permissions.
- Per-key in-process rate limit, request body limit, schema constraints, strict configured CORS origins, optional IP allowlist, security headers, and audit rows for auth/mutation events.
- Require API pepper and at least one configured API key created locally; fail closed if required secrets/configuration are missing. Hash at rest only; support revocation and rotation by creating a replacement and revoking the old key.
- Health is public and returns no configuration. Readiness returns only an availability status. Errors are normalized and logs redact authorization headers/key material.
- Workers must run one API process. HTTPS is terminated by a trusted reverse proxy; docs cover trusted proxy and database backup considerations.

## Tests and documentation
- Tests under `api/tests/` use temporary SQLite databases and synthetic data only. Cover startup/readiness, key auth/permission/revocation, rate limiting, validation/body limits, error envelopes, job lifecycle/cancel/idempotency/ownership, concurrency basics, redaction, and local key CLI hashing.
- `api/README.md` and `api/docs/` document installation, environment, key management, endpoint examples (curl/Python/Node), permissions/errors/rate limits, Docker/run instructions, deployment/security, troubleshooting, and unsupported core features.
- Keep dependencies and runtime config in `api/requirements.txt` and `api/` only.

## Acceptance and verification
- Every created/modified file is inside `api/`; check final `git status` and full changed-path list.
- API tests pass; lint/typecheck run if configured in `api/`.
- Startup/readiness and one authenticated job submit/status/cancel flow are exercised locally.
- Existing core files remain untouched; no root scripts are imported by the API.

## Builder decisions
The builder may choose exact file layout, SQLAlchemy model implementation, conservative rate limits/default job delay, and container layout, provided the goals, API surface, no-core boundary, and single-process limitation above remain true.
