# Isolated API Service

This is a separate HTTP service for API client management and synthetic job lifecycle checks. It does not import or invoke the repository's account automation scripts and does not read root `.env`, account records, tokens, proxies, mailboxes, or output files. Account creation, OAuth, OTP, token operations, offer checks, and exports are intentionally not exposed.

## Install and configure

Use Python 3.11 or newer. From the repository root:

```sh
python -m venv api/.venv
api/.venv/bin/python -m pip install -r api/requirements.txt
```

On Windows PowerShell, use `api\\.venv\\Scripts\\python.exe` in place of `api/.venv/bin/python`.

Set a stable, randomly generated API pepper (at least 32 characters) outside source control. Keep the same pepper for the lifetime of the key database; to rotate access, create a replacement key and revoke the old key.

```sh
export API_KEY_PEPPER="replace-with-a-random-secret-of-at-least-32-characters"
export API_DATABASE_URL="sqlite:///api/data/api.db"
export API_CORS_ORIGINS="https://your-client.example"
```

PowerShell:

```powershell
$env:API_KEY_PEPPER = "replace-with-a-random-secret-of-at-least-32-characters"
$env:API_DATABASE_URL = "sqlite:///api/data/api.db"
$env:API_CORS_ORIGINS = "https://your-client.example"
```

SQLite file URLs are restricted to the `api/` directory. For PostgreSQL, configure a `postgresql://` URL and store credentials in the runtime environment/secret manager. No root-level config or environment file is loaded.

## Create and revoke API keys

Run key management locally from the repository root; it does not expose a public management route. New keys default to `jobs:read` (least privilege). The returned secret is shown only once; copy it to a secret manager immediately.

```sh
python -m api.manage_keys create --name automation-client --permissions jobs:read,jobs:write,stats:read
python -m api.manage_keys list
python -m api.manage_keys revoke KEY_ID
```

Available permissions:

- `jobs:read`: list and read jobs belonging to this key.
- `jobs:write`: submit or cancel jobs belonging to this key.
- `stats:read`: read that key's aggregate job counts.

Rotation: create a replacement key, update the client secret, verify use, then revoke the previous key. Revocation takes effect on the next authenticated request.

## Run

```sh
python -m uvicorn api.app.main:app --host 127.0.0.1 --port 8000
```

The default database is `api/data/api.db`. The server creates API tables on startup. Only one API process is supported because the worker queue and rate limiter are in-process; do not set multiple Uvicorn workers or replicas. OpenAPI is available at `/docs` and `/openapi.json` when the service is reachable.

## Endpoints

All endpoints are versioned under `/api/v1`.

| Method | Path | Auth/permission | Description |
|---|---|---|---|
| GET | `/health` | Public | Process health only |
| GET | `/ready` | Public | Database readiness |
| GET | `/stats` | Bearer / `stats:read` | Caller-owned job status counts |
| POST | `/jobs` | Bearer / `jobs:write` | Submit fixed `self_check` job |
| GET | `/jobs?limit=50&offset=0` | Bearer / `jobs:read` | Caller-owned paginated jobs |
| GET | `/jobs/{job_id}` | Bearer / `jobs:read` | Read caller-owned job |
| POST | `/jobs/{job_id}/cancel` | Bearer / `jobs:write` | Cancel a queued/running caller-owned job |

`POST /jobs` accepts only:

```json
{"type":"self_check","delay_seconds":0,"idempotency_key":"optional-client-request-id"}
```

`delay_seconds` is 0–5, `idempotency_key` is optional and at most 128 characters. Unknown fields and all other job types are rejected. This synthetic job performs no external work and returns `{"check":"passed"}`. Duplicate idempotency keys from the same API key return the existing job.

### cURL

```sh
curl http://127.0.0.1:8000/api/v1/health
curl -H "Authorization: Bearer $API_KEY" http://127.0.0.1:8000/api/v1/jobs
curl -X POST http://127.0.0.1:8000/api/v1/jobs \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"type":"self_check","idempotency_key":"demo-001"}'
```

### Python

```python
import httpx

headers = {"Authorization": f"Bearer {api_key}"}
with httpx.Client(base_url="http://127.0.0.1:8000", headers=headers) as client:
    job = client.post("/api/v1/jobs", json={"type": "self_check"}).json()["data"]
    status = client.get(f"/api/v1/jobs/{job['id']}").json()["data"]
```

### JavaScript / Node.js

```js
const headers = {
  Authorization: `Bearer ${process.env.API_KEY}`,
  "Content-Type": "application/json",
};
const response = await fetch("http://127.0.0.1:8000/api/v1/jobs", {
  method: "POST",
  headers,
  body: JSON.stringify({ type: "self_check", idempotency_key: "demo-001" }),
});
const { data } = await response.json();
```

## Response and errors

Successful responses use `{ "success": true, "data": ..., "meta": { "request_id": "..." } }`. Paginated job lists also include `total`, `limit`, and `offset` in `meta`.

Errors use `{ "success": false, "error": { "code": "...", "message": "..." }, "meta": { "request_id": "..." } }`. The same request ID appears in `X-Request-ID`.

| HTTP | Example code | Meaning |
|---:|---|---|
| 400 | `INVALID_REQUEST` | Invalid content length |
| 401 | `UNAUTHORIZED` | Missing, invalid, or revoked API key |
| 403 | `FORBIDDEN`, `IP_NOT_ALLOWED` | Permission or IP policy denied |
| 404 | `NOT_FOUND` | Unknown route/job or job belongs to another key |
| 409 | `JOB_NOT_CANCELLABLE` | Job is already terminal |
| 413 | `REQUEST_TOO_LARGE` | Body exceeded configured byte limit |
| 422 | `VALIDATION_ERROR` | Body or query validation failed |
| 429 | `RATE_LIMITED` | Per-key request quota exceeded |
| 503 | `QUEUE_FULL` | Bounded synthetic job queue is full |
| 500 | `INTERNAL_ERROR` | Unexpected internal or database error; details are not returned |

## Configuration and limits

- `API_KEY_PEPPER`: required, stable secret of at least 32 characters.
- `API_DATABASE_URL`: defaults to API-local SQLite; external SQLite paths are rejected; PostgreSQL is supported.
- `API_CORS_ORIGINS`: comma-separated exact origins; wildcard is rejected.
- `API_IP_ALLOWLIST`: optional comma-separated IP addresses/CIDR ranges, applied to the direct peer address. Do not enable behind a proxy unless network-level access ensures the peer address is meaningful.
- `API_RATE_LIMIT`: requests per fixed window per key; default 60.
- `API_IP_RATE_LIMIT`: requests per fixed window per direct peer IP, applied before authentication; default 120.
- `API_RATE_WINDOW_SECONDS`: fixed window duration; default 60.
- `API_MAX_REQUEST_BYTES`: max request body; default 1 MiB.
- `API_QUEUE_SIZE`: max waiting jobs; default 32.
- `API_WORKER_COUNT`: in-process worker count; default 1.
- `API_AUDIT_RETENTION_DAYS`: remove audit records older than this at startup; default 90.
- `API_AUDIT_MAX_ROWS`: maximum retained audit rows; default 10,000.
- Both IP and per-key limiter tables cap at 10,000 identities and fail closed for new identities until entries expire.

## Tests

```sh
python -m pytest api/tests -q
```

Tests use temporary API-only SQLite databases and synthetic keys/jobs.

## Troubleshooting

- Missing/short `API_KEY_PEPPER`: set a random secret (32+ characters) before app or CLI startup.
- `401`: check Bearer header and that the key is active; key secrets cannot be recovered from storage.
- `403`: check key permissions and IP allowlist.
- `503 QUEUE_FULL`: wait for the synthetic queue to drain or lower submission rate.
- Jobs queued/running during process termination are marked `failed` with `worker_interrupted` at the next startup. Submit a new job if needed.
- SQLite is single-process only. Use PostgreSQL for external API deployment, but still run one API process with the in-process queue.

## Security and unsupported functionality

Use HTTPS in deployment, restrict network access, store pepper/API keys in a secret manager, back up only API state, and avoid exposing database files or `/docs` publicly unless intended. See `api/docs/deployment.md` for proxy and production guidance. This API has no access to the existing scripts or their data and deliberately does not implement real account operations, OAuth sessions, OTP, token resources, offer checks, or exports.
