# ChatGPT Auto API

REST API untuk menjalankan dan memantau job ChatGPT Auto, mengelola akun/token, memeriksa offer, dan mengelola proxy.

**Base URL default:** `http://localhost:8000/api/v1`

---

## Daftar Isi

- [Ringkasan](#ringkasan)
- [Instalasi & Menjalankan](#instalasi--menjalankan)
- [Konfigurasi](#konfigurasi)
- [Autentikasi](#autentikasi)
- [Konsep Global](#konsep-global)
  - [Format Respons](#format-respons)
  - [Format Error](#format-error)
  - [Job Lifecycle](#job-lifecycle)
  - [Proxy per Job](#proxy-per-job)
  - [Result per Job Type](#result-per-job-type)
- [Referensi Endpoint](#referensi-endpoint)
  - [Health & Statistik](#health--statistik)
  - [Jobs](#jobs)
  - [Akun](#akun)
  - [Proxy](#proxy)
  - [Export](#export)
- [Contoh Client](#contoh-client)
- [Catatan Operasional](#catatan-operasional)

---

## Ringkasan

- Semua endpoint di bawah prefix `/api/v1`.
- Job berjalan di background. Endpoint submit langsung return `job_id`.
- Time format: **ISO 8601 UTC** (`2026-01-01T12:00:00Z`).
- Token rahasia di endpoint akun tampil sebagai **preview** (30 char pertama).
- **Pengecualian:** `result.router_entries` di job result berisi token **lengkap** (dibutuhkan untuk import ke 9router).
- Data job in-memory; hilang saat restart.

---

## Instalasi & Menjalankan

```bash
python -m venv .venv
source .venv/bin/activate          # Linux/macOS
# .venv\Scripts\Activate.ps1       # Windows PowerShell

pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

Dokumentasi interaktif: `/docs`, `/redoc`, `/openapi.json`.

---

## Konfigurasi

| Variabel | Default | Keterangan |
|---|---|---|
| `API_KEY` | kosong | Kalau diisi, semua route `/api/v1` wajib `X-API-Key`. Kosong = auth off. |
| `API_HOST` | `0.0.0.0` | Host aplikasi. |
| `API_PORT` | `8000` | Port aplikasi. |
| `API_MAX_CONCURRENT_JOBS` | `1` | Jumlah job boleh paralel. |
| `PROXY_FILE` | `proxies.txt` | Path file daftar proxy. |
| `PROXY` | kosong | Single proxy fallback. |
| `PROXY_DISABLE` | `false` | `true` = semua direct. |
| `PROXY_MAX_LATENCY_MS` | `500` | Batas latency proxy per job. |
| `PROXY_VALIDATE_TIMEOUT` | `8` | Timeout validasi proxy (detik). |
| `IMAP_USER`, `IMAP_PASSWORD` | kosong | Kredensial IMAP. |
| `IMAP_SERVER`, `IMAP_PORT` | `imap.gmail.com`, `993` | Server & port IMAP. |
| `EMAIL_DOMAIN` | `dankastur.com` | Domain email default. |
| `SMSBOWER_API_KEY` | kosong | Aktifkan SMSBower. |
| `OTPINSTAN_API_KEY` | kosong | API key OTP Instan. |
| `OTPINSTAN_SERVICE_ID` | `0` | Service ID OTP Instan. |
| `OTPINSTAN_REUSE_COUNT` | `1` | Akun per 1 nomor OTP. |

---

## Autentikasi

Kalau `API_KEY` tidak kosong:

```http
X-API-Key: <nilai-api-key>
```

**401:**

```json
{ "detail": "Invalid or missing X-API-Key" }
```

---

## Konsep Global

### Format Respons

Endpoint destruktif (delete proxy, cancel job):

```json
{ "ok": true, "message": "..." }
```

**Selalu cek `ok`** — beberapa error logis tetap return HTTP 200 tapi `ok: false`.

### Format Error

| HTTP | Kapan |
|---|---|
| `400` | Validasi input gagal (proxy invalid, akun tanpa access token) |
| `401` | API key salah / kosong |
| `404` | Resource tidak ditemukan |
| `422` | Pydantic validation (body/query invalid) |
| `500` | Runtime error |

**Contoh 400 — proxy invalid:**

```json
{
  "detail": {
    "error": "proxy_invalid",
    "reason": "latency_too_high",
    "message": "latency 1240ms > 500ms",
    "proxy_masked": "http://***@1.2.3.4:8080",
    "latency_ms": 1240,
    "max_latency_ms": 500
  }
}
```

### Job Lifecycle

```
queued ──▶ running ──▶ success
                    ├──▶ failed
                    └──▶ cancelled
```

Job disimpan in-memory → hilang saat restart.

### Proxy per Job

Field opsional `proxy` di semua `POST /jobs/*`:

- **Dikirim** → validasi connect + latency. Gagal / latency > 500ms → **HTTP 400**. Lolos → semua operasi pakai proxy tsb.
- **Tidak dikirim** → `proxies.txt` (random per akun) → `PROXY` env → direct.

Format: `ip:port`, `ip:port:user:pass`, `scheme://ip:port`, `scheme://user:pass@ip:port`, `scheme://ip:port:user:pass`.

### Result per Job Type

| Job type | Result shape |
|---|---|
| `create` / `oauth` / `oauth-direct` | `{new_count, total_tokens, router_entries[], accounts[]}` |
| `refresh` | `{refreshed, failed, skipped}` |
| `check-offers` | `[{email, ok, account, plus, business}]` |

**Result untuk `oauth` (juga `create`/`oauth-direct`):**

```json
{
  "new_count": 2,
  "total_tokens": 15,
  "router_entries": [
    {
      "email": "user1@mail.com",
      "accessToken": "eyJhbGciOi...",
      "refreshToken": "v1.MjQ3...",
      "idToken": "eyJhbGciOi..."
    },
    {
      "email": "user2@mail.com",
      "accessToken": "eyJhbGciOi...",
      "refreshToken": "v1.MjQ3...",
      "idToken": "eyJhbGciOi..."
    }
  ],
  "accounts": [
    {
      "email": "user1@mail.com",
      "expires": "2026-06-01T12:00:00Z",
      "is_expired": false,
      "plan_type": "plus",
      "country": "US",
      "has_access_token": true,
      "has_refresh_token": true,
      "has_id_token": true,
      "user": {
        "id": "u-123",
        "name": "User One",
        "email": "user1@mail.com",
        "idp": "auth0"
      },
      "account": {
        "id": "acc-123",
        "plan_type": "plus",
        "structure": "personal"
      },
      "saved_at": "2026-01-01T12:01:00Z"
    },
    {
      "email": "user2@mail.com",
      "expires": "2026-06-01T12:00:00Z",
      "is_expired": false,
      "plan_type": "free",
      "country": "ID",
      "has_access_token": true,
      "has_refresh_token": true,
      "has_id_token": true,
      "user": { "id": "u-124", "name": "User Two", "email": "user2@mail.com", "idp": "auth0" },
      "account": { "id": "acc-124", "plan_type": "free", "structure": "personal" },
      "saved_at": "2026-01-01T12:02:00Z"
    }
  ]
}
```

**Penjelasan 2 bagian:**

1. **`router_entries`** — format siap import ke 9router:
   - `email`, `accessToken`, `refreshToken`, `idToken`
   - Langsung copy-paste ke 9router dashboard / POST ke API 9router.
   - **Token LENGKAP**, bukan preview.
2. **`accounts`** — detail akun:
   - Metadata: `plan_type`, `country`, `expires`, `is_expired`.
   - Status token: `has_access_token` / `has_refresh_token` / `has_id_token` (bool).
   - Raw `user` dan `account` object dari session.
   - `saved_at` — kapan terakhir disimpan.

Hanya akun **baru** (yang belum ada di `tokens.json` sebelum job mulai) yang masuk list. Akun yang sudah ada di-skip.

**Kalau ada akun yang gagal** (signup / oauth error), akun tsb tidak muncul di `router_entries` maupun `accounts` — tetap gagal, tidak ada token disimpan.

---

## Referensi Endpoint

### Health & Statistik

#### `GET /health`

Cek API up + jumlah job aktif.

**Response `200`:**

| Field | Type |
|---|---|
| `status` | string (`"ok"`) |
| `version` | string |
| `jobs_active` | int |
| `jobs_queued` | int |

```json
{ "status": "ok", "version": "1.0.0", "jobs_active": 1, "jobs_queued": 0 }
```

---

#### `GET /stats`

Statistik token + job.

**Response `200`:**

```json
{
  "total_tokens": 12,
  "valid_tokens": 10,
  "expired_tokens": 2,
  "active_jobs": 0,
  "queued_jobs": 0
}
```

---

### Jobs

#### `POST /jobs/create`

Buat akun baru.

**Request body:**

| Field | Type | Required | Default | Range |
|---|---|---|---|---|
| `account_count` | int | ❌ | `1` | `1`–`100` |
| `proxy` | string | ❌ | `null` | — |

```json
{ "account_count": 3, "proxy": "1.2.3.4:8080:user:pass" }
```

**Response `200`:**

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "create",
  "status": "queued",
  "created_at": "2026-01-01T12:00:00Z",
  "proxy_info": { "latency_ms": 342, "exit_ip": "103.28.14.55" }
}
```

**Result akhir:** lihat [Result per Job Type](#result-per-job-type).

---

#### `POST /jobs/oauth`

OAuth dengan verifikasi nomor telepon (OTP Instan).

**Request body:**

```json
{ "filter": "user@example.com", "proxy": null }
```

`filter` substring email, `proxy` opsional.

**Response `200`:** `type: "oauth"`.

**Result akhir:** `{new_count, total_tokens, router_entries[], accounts[]}` — lihat [Result per Job Type](#result-per-job-type).

---

#### `POST /jobs/oauth-direct`

Sama seperti `/jobs/oauth`, tanpa verifikasi nomor.

**Request body:** sama.

**Response `200`:** `type: "oauth-direct"`.

**Result akhir:** sama.

---

#### `POST /jobs/refresh`

Refresh accessToken/idToken via browser.

**Request body:**

```json
{ "filter": "user@example.com", "proxy": null }
```

**Response `200`:** `type: "refresh"`.

**Result akhir:**

```json
{ "refreshed": 3, "failed": 0, "skipped": 9 }
```

---

#### `POST /jobs/check-offers`

Cek offer batch via protokol murni.

**Request body:**

| Field | Type | Required | Default |
|---|---|---|---|
| `filter` | string | ❌ | `""` |
| `include_expired` | bool | ❌ | `false` |
| `proxy` | string | ❌ | `null` |

```json
{ "filter": "user@", "include_expired": false, "proxy": null }
```

**Result akhir:** array per akun:

```json
[
  {
    "email": "user@example.com",
    "ok": true,
    "account": { "email": "user@example.com", "name": "User", "account_id": "acc-123", "plan_type": "plus", "country": "US" },
    "plus": { "state": "eligible", "campaign": "assigned", "reason": "Eligible!" },
    "business": { "state": "not_listed", "campaign": "not_listed", "reason": "Campaign tidak terdaftar." }
  }
]
```

`state` bisa: `eligible`, `redeemed`, `not_eligible`, `not_listed`, `unknown`.

---

#### `GET /jobs`

List job terbaru.

**Query params:**

| Param | Type | Default | Range |
|---|---|---|---|
| `limit` | int | `50` | `1`–`500` |

**Response `200`:**

```json
{
  "total": 1,
  "jobs": [
    {
      "id": "8f03a5d1b8b94042a962b1e6c094d12f",
      "type": "oauth",
      "status": "success",
      "params": { "filter": "", "proxy": "http://***@1.2.3.4:8080" },
      "created_at": "2026-01-01T12:00:00Z",
      "started_at": "2026-01-01T12:00:01Z",
      "finished_at": "2026-01-01T12:05:00Z",
      "progress": { "lines_total": 42, "last_line": "Selesai" },
      "result": {
        "new_count": 1,
        "total_tokens": 12,
        "router_entries": [
          {
            "email": "user@example.com",
            "accessToken": "eyJhbGciOi...",
            "refreshToken": "v1.MjQ3...",
            "idToken": "eyJhbGciOi..."
          }
        ],
        "accounts": [
          {
            "email": "user@example.com",
            "expires": "2026-06-01T12:00:00Z",
            "is_expired": false,
            "plan_type": "plus",
            "country": "US",
            "has_access_token": true,
            "has_refresh_token": true,
            "has_id_token": true,
            "user": { "id": "u-123", "name": "User", "email": "user@example.com", "idp": "auth0" },
            "account": { "id": "acc-123", "plan_type": "plus", "structure": "personal" },
            "saved_at": "2026-01-01T12:05:00Z"
          }
        ]
      },
      "error": null
    }
  ]
}
```

---

#### `GET /jobs/{job_id}`

Detail satu job.

**Path params:** `job_id`.

**Response `200`:** objek job (sama seperti item di list).

Contoh untuk `type: "oauth"`:

```json
{
  "id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "oauth",
  "status": "success",
  "params": { "filter": "", "proxy": "http://***@1.2.3.4:8080" },
  "created_at": "2026-01-01T12:00:00Z",
  "started_at": "2026-01-01T12:00:01Z",
  "finished_at": "2026-01-01T12:05:00Z",
  "progress": { "lines_total": 42, "last_line": "Selesai" },
  "result": {
    "new_count": 2,
    "total_tokens": 15,
    "router_entries": [
      {
        "email": "user1@mail.com",
        "accessToken": "eyJhbGciOi...",
        "refreshToken": "v1.MjQ3...",
        "idToken": "eyJhbGciOi..."
      },
      {
        "email": "user2@mail.com",
        "accessToken": "eyJhbGciOi...",
        "refreshToken": "v1.MjQ3...",
        "idToken": "eyJhbGciOi..."
      }
    ],
    "accounts": [
      {
        "email": "user1@mail.com",
        "expires": "2026-06-01T12:00:00Z",
        "is_expired": false,
        "plan_type": "plus",
        "country": "US",
        "has_access_token": true,
        "has_refresh_token": true,
        "has_id_token": true,
        "user": { "id": "u-1", "name": "User One", "email": "user1@mail.com", "idp": "auth0" },
        "account": { "id": "acc-1", "plan_type": "plus", "structure": "personal" },
        "saved_at": "2026-01-01T12:03:00Z"
      },
      {
        "email": "user2@mail.com",
        "expires": "2026-06-01T12:00:00Z",
        "is_expired": false,
        "plan_type": "free",
        "country": "ID",
        "has_access_token": true,
        "has_refresh_token": true,
        "has_id_token": true,
        "user": { "id": "u-2", "name": "User Two", "email": "user2@mail.com", "idp": "auth0" },
        "account": { "id": "acc-2", "plan_type": "free", "structure": "personal" },
        "saved_at": "2026-01-01T12:04:30Z"
      }
    ]
  },
  "error": null
}
```

**Error:** `404` kalau `job_id` tidak dikenal.

---

#### `GET /jobs/{job_id}/logs`

Ambil baris log terbaru.

**Query params:**

| Param | Type | Default | Range |
|---|---|---|---|
| `tail` | int | `200` | `1`–`5000` |

**Response `200`:**

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "lines": [
    "[10:30:01] [OAUTH] Buka auth URL...",
    "[10:30:17] [OAUTH] ✅ TOKEN DISIMPAN: user@mail.com"
  ]
}
```

**Error:** `404` kalau `job_id` tidak dikenal. Log maksimal 5000 baris per job.

---

#### `DELETE /jobs/{job_id}`

Request pembatalan job `queued` / `running`.

**Response `200` (diterima):**

```json
{ "ok": true, "message": "Cancel requested" }
```

**Response `200` (tidak bisa):**

```json
{ "ok": false, "message": "Job status: success (cannot cancel)" }
```

**Error:** `404` kalau `job_id` tidak dikenal.

---

### Akun

#### `GET /accounts`

List ringkasan akun.

**Query params:**

| Param | Type | Default | Keterangan |
|---|---|---|---|
| `filter` | string | `""` | Substring email |
| `include_expired` | bool | `true` | Kalau `false`, akun expired di-skip |

**Response `200`:**

```json
{
  "total": 2,
  "accounts": [
    {
      "email": "user@example.com",
      "expires": "2026-06-01T12:00:00Z",
      "is_expired": false,
      "has_access_token": true,
      "has_refresh_token": true,
      "has_id_token": true,
      "plan_type": "plus",
      "country": "US",
      "saved_at": "2026-01-01T12:00:00Z"
    }
  ]
}
```

---

#### `GET /accounts/{email}`

Detail satu akun (token di-preview).

**Response `200`:**

```json
{
  "email": "user@example.com",
  "expires": "2026-06-01T12:00:00Z",
  "is_expired": false,
  "access_token_preview": "eyJhbGciOiJSUzI1NiIs...",
  "refresh_token_preview": "v1.MjQ3NjU4NzY1...",
  "id_token_preview": "eyJhbGciOiJSUzI1NiIs...",
  "plan_type": "plus",
  "country": "US",
  "user": { "name": "User", "email": "user@example.com" },
  "account": { "plan_type": "plus", "structure": "personal" },
  "saved_at": "2026-01-01T12:00:00Z"
}
```

**Error:** `404`.

---

#### `DELETE /accounts/{email}`

Hapus akun dari `tokens.json` + re-export `9router.json`.

**Response `200` (dihapus):**

```json
{ "ok": true, "message": "Deleted user@example.com" }
```

**Response `200` (tidak ada):**

```json
{ "ok": false, "message": "Not found: user@example.com" }
```

---

#### `POST /accounts/{email}/refresh`

Submit job refresh untuk satu akun.

**Response `200`:**

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "refresh",
  "status": "queued",
  "created_at": "2026-01-01T12:00:00Z",
  "proxy_info": null
}
```

**Error:** `404`.

---

#### `POST /accounts/{email}/check-offer`

Cek offer 1 akun **sync**.

**Query params:**

| Param | Type | Required | Default |
|---|---|---|---|
| `proxy` | string | ❌ | `null` |

**Response `200`:**

```json
{
  "email": "user@example.com",
  "ok": true,
  "account": { "email": "user@example.com", "name": "User", "account_id": "acc-123", "plan_type": "plus", "country": "US" },
  "plus": { "state": "eligible", "campaign": "assigned", "reason": "Eligible!" },
  "business": { "state": "not_listed", "campaign": "not_listed", "reason": "Campaign tidak terdaftar." }
}
```

**Error:** `400` (tanpa access_token / proxy invalid), `404`, `500`.

---

### Proxy

#### `POST /proxy/validate`

Test proxy standalone (tidak simpan ke file).

**Request body:**

```json
{ "proxy": "1.2.3.4:8080:user:pass" }
```

**Response `200` (valid):**

```json
{
  "ok": true,
  "proxy_masked": "http://***@1.2.3.4:8080",
  "latency_ms": 342,
  "exit_ip": "103.28.14.55",
  "reason": "ok",
  "error": null,
  "max_latency_ms": 500
}
```

**Response `200` (latency tinggi):**

```json
{
  "ok": false,
  "proxy_masked": "http://***@1.2.3.4:8080",
  "latency_ms": 1240,
  "exit_ip": "103.28.14.55",
  "reason": "latency_too_high",
  "error": "latency 1240ms > 500ms",
  "max_latency_ms": 500
}
```

---

#### `POST /proxies`

Tambah proxy ke `proxies.txt`.

**Request body:**

```json
{ "proxy": "http://user:pass@1.2.3.4:8080" }
```

**Response `200` (ditambahkan):**

```json
{ "ok": true, "message": "Proxy added" }
```

**Response `200` (sudah ada):**

```json
{ "ok": false, "message": "Proxy already exists" }
```

---

#### `DELETE /proxies`

Hapus proxy dari file (exact string match).

**Request body:**

```json
{ "proxy": "http://user:pass@1.2.3.4:8080" }
```

**Response `200`:**

```json
{ "ok": true, "message": "Proxy deleted" }
```

atau

```json
{ "ok": false, "message": "Proxy not found" }
```

---

### Export

#### `POST /export`

Sync `tokens.json` → `9router.json`.

**Response `200`:**

```json
{ "tokens_total": 12, "router_count": 12, "router_path": "9router.json" }
```

---

## Contoh Client

### Python — ambil 2 bagian dari job oauth

```python
import os
import time
import requests

BASE = "http://localhost:8000/api/v1"
H = {"X-API-Key": os.getenv("API_KEY", "")}

# 1. Submit job oauth
r = requests.post(
    f"{BASE}/jobs/oauth",
    headers=H,
    json={"filter": "", "proxy": "1.2.3.4:8080:user:pass"},
    timeout=30,
)
r.raise_for_status()
job = r.json()
job_id = job["job_id"]

# 2. Poll sampai selesai
while True:
    r = requests.get(f"{BASE}/jobs/{job_id}", headers=H, timeout=10)
    info = r.json()
    if info["status"] in ("success", "failed", "cancelled"):
        break
    time.sleep(3)

# 3. Ambil 2 bagian dari result
if info["status"] == "success":
    result = info["result"]

    # Bagian 1: untuk di-add ke 9router
    print("=== router_entries ===")
    for entry in result["router_entries"]:
        print(f"  {entry['email']}")
        print(f"    accessToken : {entry['accessToken'][:30]}...")
        print(f"    refreshToken: {entry['refreshToken'][:30]}...")
        print(f"    idToken     : {entry['idToken'][:30]}...")
        # Atau POST ke API 9router:
        # requests.post(f"{NINE_ROUTER_API}/accounts", json=entry, headers={...})

    # Bagian 2: detail akun
    print("\n=== accounts ===")
    for acc in result["accounts"]:
        print(f"  {acc['email']}")
        print(f"    plan      : {acc['plan_type']}")
        print(f"    country   : {acc['country']}")
        print(f"    expires   : {acc['expires']}")
        print(f"    is_expired: {acc['is_expired']}")
```

### Python — submit job & auto-forward ke 9router

```python
import os
import time
import requests

API = "http://localhost:8000/api/v1"
NINE_ROUTER_API = "https://9router.example.com/api/accounts"  # ganti
H_API = {"X-API-Key": os.getenv("API_KEY", "")}
H_9R = {"Authorization": f"Bearer {os.getenv('NINE_ROUTER_KEY', '')}"}

# Submit
r = requests.post(f"{API}/jobs/oauth", headers=H_API, json={"filter": ""}, timeout=30)
job_id = r.json()["job_id"]

# Poll
while True:
    info = requests.get(f"{API}/jobs/{job_id}", headers=H_API).json()
    if info["status"] in ("success", "failed", "cancelled"):
        break
    time.sleep(3)

# Forward ke 9router
if info["status"] == "success":
    for entry in info["result"]["router_entries"]:
        r = requests.post(NINE_ROUTER_API, headers=H_9R, json=entry, timeout=30)
        print(entry["email"], "→", r.status_code)
```

---

## Catatan Operasional

| Topik | Detail |
|---|---|
| **Job storage** | In-memory. Hilang saat restart. |
| **Concurrent jobs** | Default 1. Naikkan sesuai RAM (~4GB/job). |
| **Token di result** | `router_entries` berisi **token lengkap** — jangan log response `/jobs/{id}` sembarangan. |
| **Akun existing** | Result hanya berisi akun **baru** dalam job tersebut. Akun lama tidak muncul. |
| **Akun gagal** | Tidak muncul di `router_entries` maupun `accounts`. Cek logs untuk detail error. |
| **Proxy di params** | Field `params.proxy` di-mask (`***@`), token tidak pernah masuk params. |
| **CORS** | Default `*`. Batasi di production. |
| **Error handling** | Selalu cek `ok` di response delete/cancel. |

---

## Versi

**1.1.0** — update result structure untuk job `create`/`oauth`/`oauth-direct`: split jadi `router_entries` (format 9router) + `accounts` (detail akun).