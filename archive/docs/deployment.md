# Deployment and Operations

## Docker

Run Compose from the repository root; the build context is only `./api`, so the image does not include existing scripts, token files, account data, proxies, or root configuration.

```sh
export API_KEY_PEPPER="provide-a-secret-of-at-least-32-characters"
export API_CORS_ORIGINS="https://your-client.example"
docker compose -f api/docker-compose.yml up --build -d
```

The service binds to `127.0.0.1:8000` by default and persists its database in the named `api-data` volume. Provision/revoke keys through the running container so the CLI uses the service's persistent DB and pepper:

```sh
docker compose -f api/docker-compose.yml exec api python -m api.manage_keys create --name client --permissions jobs:read,jobs:write

docker compose -f api/docker-compose.yml exec api python -m api.manage_keys list
docker compose -f api/docker-compose.yml exec api python -m api.manage_keys revoke KEY_ID
```

The create command prints the secret once; move it to a secret manager. Do not put key secrets in the image or Compose file. `API_DATABASE_URL` is not configured by default inside the container, so its default SQLite DB is under `/srv/api/data/api.db`.

## Reverse proxy and HTTPS

Terminate TLS at a maintained reverse proxy and forward only to the loopback-bound service. Configure the proxy to preserve the client-facing host and request ID as needed. The app uses the direct peer IP for `API_IP_ALLOWLIST`; forwarded headers are not trusted or interpreted. For IP policies behind a proxy, enforce the allowlist at the proxy/network layer. Do not expose Uvicorn directly to the public internet.

## Production configuration

- Keep `API_KEY_PEPPER` and key secrets in a secret manager; pepper must be stable for existing stored digests.
- Use PostgreSQL for durable external deployment. Use one API process only; the job queue and rate limiter are process-local. Multiple processes/replicas are unsupported by this design.
- Set exact CORS origins and a deliberate body limit, request quota, queue capacity, and worker count.
- Keep `API_AUDIT_RETENTION_DAYS` and `API_AUDIT_MAX_ROWS` bounded for storage control; both IP/key limiter states also cap at 10,000 identities.
- Restrict `/docs`, `/redoc`, and `/openapi.json` if public schema disclosure is not desired.
- Keep the database accessible only to the API/admin surface and least-privileged operator.

## Backups and recovery

Back up the API database (and any PostgreSQL backup metadata) using your database's consistent backup mechanism. Protect backup encryption keys. Do not include root-level tokens/account data. On restart, unfinished jobs are marked failed with `worker_interrupted`; clients can safely submit a new self-check. Key digests are unusable without the stable pepper, so back up the pepper independently and securely.

## Production security checklist

- HTTPS enforced from client to trusted proxy.
- Strong 32+ character pepper injected from secret management, never stored in source/image.
- API keys have only needed permissions; rotate by creating and verifying replacement then revoking old key.
- Exact CORS origin allowlist; IP restrictions enforced at a trusted network boundary.
- Single API worker/process and bounded rate/body/queue settings.
- API database and backups protected; root core data not mounted into the container.
- Logs and error responses contain no authorization values, key digests, request bodies, or stack traces.
- Health/readiness probes reveal only availability and DB readiness.
