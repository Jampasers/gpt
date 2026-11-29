# ChatGPT Auto API

REST API untuk menjalankan dan memantau job ChatGPT Auto, mengelola akun/token, memeriksa offer, dan mengelola daftar proxy.

## Daftar isi

- [Kebutuhan](#kebutuhan)
- [Instalasi dan menjalankan](#instalasi-dan-menjalankan)
- [Konfigurasi](#konfigurasi)
- [Dokumentasi interaktif](#dokumentasi-interaktif)
- [Autentikasi](#autentikasi)
- [Format respons dan error](#format-respons-dan-error)
- [Contoh kode client](#contoh-kode-client)
- [Endpoint](#endpoint)
  - [Health dan statistik](#health-dan-statistik)
  - [Jobs](#jobs)
  - [Akun](#akun)
  - [Proxy](#proxy)
  - [Export](#export)
- [Status dan tipe job](#status-dan-tipe-job)
- [Penyimpanan dan catatan operasional](#penyimpanan-dan-catatan-operasional)

## Kebutuhan

- Python sesuai kompatibilitas dependency proyek.
- Dependency pada `requirements.txt`.
- Konfigurasi aplikasi yang dibutuhkan oleh mode operasi yang akan dijalankan, misalnya sumber email/IMAP atau penyedia OTP.

## Instalasi dan menjalankan

Buat virtual environment, aktifkan, lalu install dependency:

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Linux/macOS:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

Salin `.env.example` jika tersedia, atur nilainya, lalu jalankan API:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

Saat pengembangan, reload dapat diaktifkan dengan `--reload`. Secara default API tersedia di `http://localhost:8000`. Semua endpoint versi 1 berada di bawah `/api/v1`.

## Konfigurasi

Konfigurasi dibaca dari environment dan file `.env`. Atur sekurangnya konfigurasi yang dibutuhkan oleh mode yang dipakai. Nama berikut dibaca aplikasi:

| Variabel | Default | Keterangan |
| --- | --- | --- |
| `API_KEY` | kosong | Jika diisi, semua route `/api/v1` membutuhkan header `X-API-Key`. Jika kosong, autentikasi API key dinonaktifkan. |
| `API_HOST` | `0.0.0.0` | Nilai host konfigurasi aplikasi. Perintah Uvicorn juga dapat menentukan host secara langsung. |
| `API_PORT` | `8000` | Nilai port konfigurasi aplikasi. Perintah Uvicorn juga dapat menentukan port secara langsung. |
| `API_MAX_CONCURRENT_JOBS` | `1` | Jumlah job yang boleh berjalan bersamaan. Job dapat menjalankan browser; naikkan dengan mempertimbangkan RAM dan kapasitas mesin. |
| `PROXY_FILE` | `proxies.txt` | Nama/path file proxy yang dipakai konfigurasi proxy aplikasi. |
| `PROXY` | kosong | Nilai proxy tunggal yang dibaca konfigurasi aplikasi. |
| `PROXY_DISABLE` | `false` | Menonaktifkan penggunaan proxy jika bernilai `1`, `true`, `yes`, atau `y`. |
| `PROXY_RETRY` | `3` | Jumlah retry proxy yang dikonfigurasi aplikasi. |
| `IMAP_USER`, `IMAP_PASSWORD` | kosong | Kredensial IMAP ketika mode email memakai IMAP. |
| `IMAP_SERVER`, `IMAP_PORT` | `imap.gmail.com`, `993` | Server dan port IMAP. |
| `EMAIL_DOMAIN` | `dankastur.com` | Domain email default. |
| `SMSBOWER_API_KEY` | kosong | Mengaktifkan sumber email/OTP SMSBower jika dikonfigurasi. |
| `OTPINSTAN_API_KEY` | kosong | API key penyedia OTP Instan. |
| `OTPINSTAN_SERVICE_ID` | `0` | Service ID OTP Instan; harus lebih dari nol untuk mengaktifkannya. |

Nilai konfigurasi lain untuk timing, browser, OTP, router, dan retry tersedia di `config.py`. Jangan menyimpan kredensial atau API key di Git.

## Dokumentasi interaktif

Dengan server berjalan, buka:

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

## Autentikasi

Jika `API_KEY` tidak kosong, kirim key pada setiap request ke `/api/v1` melalui header:

```http
X-API-Key: nilai-api-key
```

Contoh:

```bash
curl http://localhost:8000/api/v1/health \
  -H "X-API-Key: nilai-api-key"
```

Jangan mengirim API key melalui URL atau menyimpannya di frontend publik. Route root `/` bukan bagian dari router API yang dilindungi key.

## Format respons dan error

Respons sukses mengikuti model masing-masing endpoint. Operasi hapus dan proxy memakai format berikut:

```json
{
  "ok": true,
  "message": "Proxy added"
}
```

- HTTP `401`: API key tidak dikirim atau nilainya salah ketika `API_KEY` aktif.

  ```json
  {
    "detail": "Invalid or missing X-API-Key"
  }
  ```

- HTTP `404`: resource seperti job atau akun tidak ditemukan.

  ```json
  {
    "detail": "Job id-job tidak ditemukan"
  }
  ```

- HTTP `422`: body atau query parameter tidak valid. Contoh `account_count` di luar rentang `1` sampai `100`:

  ```json
  {
    "detail": [
      {
        "loc": ["body", "account_count"],
        "msg": "Input should be less than or equal to 100",
        "type": "less_than_equal"
      }
    ]
  }
  ```

- HTTP `400`: pemeriksaan offer langsung tidak dapat dijalankan, misalnya akun tidak memiliki access token.
- HTTP `500`: pemeriksaan offer langsung mengalami error saat berjalan.

Beberapa operasi hapus mengembalikan `ok: false` dengan HTTP sukses ketika item tidak ditemukan atau tidak dapat dibatalkan. Periksa field `ok`, jangan hanya status HTTP.

## Contoh kode client

Semua contoh berikut menjalankan alur yang sama: mengirim job pembuatan satu akun, membaca `job_id` dari respons, lalu meminta status job. Status dapat berubah antara `queued`, `running`, dan status akhir sebelum request berikutnya.

Base URL contoh: `http://localhost:8000/api/v1`.

Payload:

```json
{
  "account_count": 1
}
```

Contoh respons saat job dibuat:

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "create",
  "status": "queued",
  "created_at": "2026-01-01T12:00:00Z"
}
```

Contoh respons saat membaca detail job:

```json
{
  "id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "create",
  "status": "success",
  "params": {
    "account_count": 1
  },
  "created_at": "2026-01-01T12:00:00Z",
  "started_at": "2026-01-01T12:00:01Z",
  "finished_at": "2026-01-01T12:01:00Z",
  "progress": {
    "lines_total": 8,
    "last_line": "Selesai"
  },
  "result": {
    "new_accounts": ["user@example.com"],
    "new_count": 1,
    "total_tokens": 1
  },
  "error": null
}
```

Jika API key aktif, isi variabel `API_KEY` di tiap contoh dengan key yang benar. Jangan gunakan key sungguhan di kode atau dokumentasi publik.

### Python

Memerlukan package `requests`:

```bash
pip install requests
```

```python
import os
import requests

base_url = "http://localhost:8000/api/v1"
headers = {"X-API-Key": os.getenv("API_KEY", "")}

response = requests.post(
    f"{base_url}/jobs/create",
    headers=headers,
    json={"account_count": 1},
    timeout=30,
)
response.raise_for_status()
job = response.json()
print(job)

response = requests.get(
    f"{base_url}/jobs/{job['job_id']}",
    headers=headers,
    timeout=30,
)
response.raise_for_status()
print(response.json())
```

### Node.js

Node.js 18 atau lebih baru menyediakan `fetch`:

```js
const baseUrl = "http://localhost:8000/api/v1";
const headers = {
  "Content-Type": "application/json",
  "X-API-Key": process.env.API_KEY ?? "",
};

const submitResponse = await fetch(`${baseUrl}/jobs/create`, {
  method: "POST",
  headers,
  body: JSON.stringify({ account_count: 1 }),
});
if (!submitResponse.ok) throw new Error(await submitResponse.text());
const job = await submitResponse.json();
console.log(job);

const statusResponse = await fetch(`${baseUrl}/jobs/${job.job_id}`, { headers });
if (!statusResponse.ok) throw new Error(await statusResponse.text());
console.log(await statusResponse.json());
```

### TypeScript

Contoh ini menggunakan `fetch` bawaan Node.js 18 atau lebih baru:

```typescript
type JobSubmitResponse = {
  job_id: string;
  type: "create" | "oauth" | "oauth-direct" | "refresh" | "check-offers";
  status: "queued" | "running" | "success" | "failed" | "cancelled";
  created_at: string;
};

const baseUrl = "http://localhost:8000/api/v1";
const headers = {
  "Content-Type": "application/json",
  "X-API-Key": process.env.API_KEY ?? "",
};

const submitResponse = await fetch(`${baseUrl}/jobs/create`, {
  method: "POST",
  headers,
  body: JSON.stringify({ account_count: 1 }),
});
if (!submitResponse.ok) throw new Error(await submitResponse.text());
const job = (await submitResponse.json()) as JobSubmitResponse;
console.log(job);

const statusResponse = await fetch(`${baseUrl}/jobs/${job.job_id}`, { headers });
if (!statusResponse.ok) throw new Error(await statusResponse.text());
console.log(await statusResponse.json());
```

### Go

```go
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
)

type JobSubmitResponse struct {
	JobID     string `json:"job_id"`
	Type      string `json:"type"`
	Status    string `json:"status"`
	CreatedAt string `json:"created_at"`
}

func main() {
	baseURL := "http://localhost:8000/api/v1"
	body := bytes.NewBufferString(`{"account_count":1}`)
	request, err := http.NewRequest(http.MethodPost, baseURL+"/jobs/create", body)
	if err != nil {
		panic(err)
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("X-API-Key", os.Getenv("API_KEY"))

	response, err := http.DefaultClient.Do(request)
	if err != nil {
		panic(err)
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		data, _ := io.ReadAll(response.Body)
		panic(string(data))
	}

	var job JobSubmitResponse
	if err := json.NewDecoder(response.Body).Decode(&job); err != nil {
		panic(err)
	}
	fmt.Printf("%+v\n", job)

	statusRequest, err := http.NewRequest(http.MethodGet, baseURL+"/jobs/"+job.JobID, nil)
	if err != nil {
		panic(err)
	}
	statusRequest.Header.Set("X-API-Key", os.Getenv("API_KEY"))
	statusResponse, err := http.DefaultClient.Do(statusRequest)
	if err != nil {
		panic(err)
	}
	defer statusResponse.Body.Close()
	if statusResponse.StatusCode < 200 || statusResponse.StatusCode >= 300 {
		data, _ := io.ReadAll(statusResponse.Body)
		panic(string(data))
	}
	data, err := io.ReadAll(statusResponse.Body)
	if err != nil {
		panic(err)
	}
	fmt.Println(string(data))
}
```

### curl

Buat job:

```bash
curl -X POST http://localhost:8000/api/v1/jobs/create \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"account_count":1}'
```

Baca status job dengan mengganti `<job_id>` menggunakan nilai `job_id` dari respons:

```bash
curl http://localhost:8000/api/v1/jobs/<job_id> \
  -H "X-API-Key: $API_KEY"
```

Jika autentikasi dinonaktifkan, header `X-API-Key` boleh dihilangkan.

## Endpoint

Semua endpoint berikut memakai prefix `/api/v1`. Body request bertipe JSON bila dicantumkan. Respons di bawah adalah contoh bentuk data; nilai yang dikembalikan mengikuti data dan kondisi runtime.

### Health dan statistik

#### `GET /health`

Memeriksa API dan jumlah job aktif/antri. Tidak memerlukan body.

Contoh respons `200`:

```json
{
  "status": "ok",
  "version": "1.0.0",
  "jobs_active": 0,
  "jobs_queued": 0
}
```

#### `GET /stats`

Ringkasan token serta job aktif dan antri. Tidak memerlukan body.

Contoh respons `200`:

```json
{
  "total_tokens": 12,
  "valid_tokens": 10,
  "expired_tokens": 2,
  "active_jobs": 0,
  "queued_jobs": 0
}
```

### Jobs

Job berjalan di latar belakang. Endpoint submit mengembalikan `job_id`; gunakan ID tersebut untuk membaca detail, logs, atau meminta pembatalan. Job disimpan di memori proses dan hilang saat aplikasi dimulai ulang.

#### `POST /jobs/create`

Memulai job pembuatan akun.

Request:

```json
{
  "account_count": 1
}
```

`account_count` opsional, default `1`, dengan rentang `1` sampai `100`.

#### `POST /jobs/oauth`

Memulai job OAuth dengan verifikasi telepon. `filter` merupakan substring email untuk membatasi akun yang diproses; string kosong berarti tidak menerapkan filter.

Request:

```json
{
  "filter": "user@example.com"
}
```

`filter` opsional dan default `""`.

#### `POST /jobs/oauth-direct`

Memulai job OAuth tanpa verifikasi telepon. Bentuk request sama dengan `/jobs/oauth`.

```json
{
  "filter": "user@example.com"
}
```

#### `POST /jobs/refresh`

Memulai refresh token. `filter` membatasi akun berdasarkan substring email. Filter kosong berarti tidak membatasi akun.

```json
{
  "filter": "user@example.com"
}
```

`filter` opsional dan default `""`.

#### `POST /jobs/check-offers`

Memulai pemeriksaan offer secara batch.

```json
{
  "filter": "user@example.com",
  "include_expired": false
}
```

Kedua field opsional. `filter` default `""`; `include_expired` default `false`.

Semua endpoint submit job di atas mengembalikan HTTP `200` dengan bentuk respons berikut:

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "create",
  "status": "queued",
  "created_at": "2026-01-01T12:00:00Z"
}
```

`type` berisi tipe job yang diminta. Job bisa sudah berubah status ketika client membaca respons berikutnya.

#### `GET /jobs`

Mengambil daftar job terbaru.

| Query | Default | Batas |
| --- | --- | --- |
| `limit` | `50` | `1` sampai `500` |

Respons `total` menunjukkan jumlah job yang dikembalikan setelah penerapan `limit`.

```json
{
  "total": 1,
  "jobs": [
    {
      "id": "8f03a5d1b8b94042a962b1e6c094d12f",
      "type": "create",
      "status": "running",
      "params": {
        "account_count": 1
      },
      "created_at": "2026-01-01T12:00:00Z",
      "started_at": "2026-01-01T12:00:01Z",
      "finished_at": null,
      "progress": {
        "lines_total": 3,
        "last_line": "Memulai proses"
      },
      "result": null,
      "error": null
    }
  ]
}
```

#### `GET /jobs/{job_id}`

Mengambil detail satu job. Mengembalikan HTTP `404` jika ID tidak ditemukan.

```json
{
  "id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "create",
  "status": "success",
  "params": {
    "account_count": 1
  },
  "created_at": "2026-01-01T12:00:00Z",
  "started_at": "2026-01-01T12:00:01Z",
  "finished_at": "2026-01-01T12:01:00Z",
  "progress": {
    "lines_total": 8,
    "last_line": "Selesai"
  },
  "result": {
    "new_accounts": ["user@example.com"],
    "new_count": 1,
    "total_tokens": 1
  },
  "error": null
}
```

`started_at`, `finished_at`, `result`, dan `error` dapat bernilai `null`. Job gagal menyimpan pesan kegagalan pada `error`.

#### `GET /jobs/{job_id}/logs`

Mengambil baris log terbaru dari job. Mengembalikan HTTP `404` jika ID tidak ditemukan.

| Query | Default | Batas |
| --- | --- | --- |
| `tail` | `200` | `1` sampai `5000` |

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "lines": [
    "Memulai proses",
    "Selesai"
  ]
}
```

#### `DELETE /jobs/{job_id}`

Meminta pembatalan job yang masih berjalan atau antri. Job yang sudah selesai tidak dapat dibatalkan. ID yang tidak dikenal mengembalikan HTTP `404`.

Respons ketika pembatalan diminta:

```json
{
  "ok": true,
  "message": "Cancel requested"
}
```

Respons ketika status job sudah tidak dapat dibatalkan tetap memakai HTTP `200`, tetapi `ok` bernilai `false`:

```json
{
  "ok": false,
  "message": "Job status: success (cannot cancel)"
}
```

### Akun

#### `GET /accounts`

Mengambil daftar ringkasan akun dari penyimpanan token. Token rahasia tidak dikembalikan.

| Query | Default | Keterangan |
| --- | --- | --- |
| `filter` | kosong | Filter substring pada email, tidak peka huruf besar/kecil. |
| `include_expired` | `true` | Jika `false`, akun kedaluwarsa dikecualikan. |

```json
{
  "total": 1,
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

`expires`, `plan_type`, `country`, dan `saved_at` dapat bernilai `null`.

#### `GET /accounts/{email}`

Mengambil detail satu akun. Access token, refresh token, dan ID token hanya ditampilkan sebagai preview, bukan nilai lengkap. Mengembalikan HTTP `404` jika email tidak ditemukan.

```json
{
  "email": "user@example.com",
  "expires": "2026-06-01T12:00:00Z",
  "is_expired": false,
  "access_token_preview": "eyJhbGciOi...",
  "refresh_token_preview": "def50200...",
  "id_token_preview": "eyJhbGciOi...",
  "plan_type": "plus",
  "country": "US",
  "user": {},
  "account": {},
  "saved_at": "2026-01-01T12:00:00Z"
}
```

Preview token memuat sebagian awal nilai token, jadi tetap perlakukan respons detail akun sebagai data sensitif.

#### `DELETE /accounts/{email}`

Menghapus akun dari penyimpanan token.

```json
{
  "ok": true,
  "message": "Deleted user@example.com"
}
```

Jika akun tidak ditemukan, HTTP tetap `200` dan responsnya seperti berikut:

```json
{
  "ok": false,
  "message": "Not found: user@example.com"
}
```

#### `POST /accounts/{email}/refresh`

Memulai job refresh untuk satu akun dengan email sebagai filter. Mengembalikan HTTP `404` jika akun tidak ditemukan. Respons sukses sama dengan respons submit job:

```json
{
  "job_id": "8f03a5d1b8b94042a962b1e6c094d12f",
  "type": "refresh",
  "status": "queued",
  "created_at": "2026-01-01T12:00:00Z"
}
```

#### `POST /accounts/{email}/check-offer`

Memeriksa offer satu akun secara langsung, tanpa membuat job. Membutuhkan access token. HTTP `404` jika akun tidak ditemukan, HTTP `400` jika akun tidak memiliki access token.

Contoh respons sukses:

```json
{
  "email": "user@example.com",
  "ok": true,
  "account": {
    "email": "user@example.com",
    "name": "User",
    "account_id": "account-id",
    "plan_type": "plus",
    "country": "US"
  },
  "plus": {
    "state": "eligible",
    "campaign": "assigned",
    "reason": "Eligible! Konfirmasi harga di checkout."
  },
  "business": {
    "state": "not_listed",
    "campaign": "not_listed",
    "reason": "Campaign tidak terdaftar."
  }
}
```

Nilai `state` offer dapat berupa `eligible`, `redeemed`, `not_eligible`, `not_listed`, atau `unknown`. Jika pemeriksaan gagal, respons dapat berisi `ok: false` dan `reason`.

### Proxy

Proxy ditulis ke file proxy yang digunakan helper, default `proxies.txt`. Gunakan string proxy dengan format yang didukung aplikasi, misalnya `ip:port`, `ip:port:user:pass`, `scheme://ip:port`, atau URL proxy dengan autentikasi. Nilai disimpan sesuai string request dan tidak dinormalisasi.

#### `POST /proxies`

Menambahkan proxy. Field `proxy` wajib berupa string tidak kosong.

Request:

```json
{
  "proxy": "http://proxy-user:proxy-password@127.0.0.1:8080"
}
```

Contoh curl:

```bash
curl -X POST http://localhost:8000/api/v1/proxies \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"proxy":"http://proxy-user:proxy-password@127.0.0.1:8080"}'
```

Respons ketika berhasil ditambahkan:

```json
{
  "ok": true,
  "message": "Proxy added"
}
```

Jika string yang sama sudah ada sebagai satu baris, tidak ditambahkan lagi:

```json
{
  "ok": false,
  "message": "Proxy already exists"
}
```

#### `DELETE /proxies`

Menghapus baris proxy yang sama persis dengan nilai `proxy` di body JSON. Tidak melakukan pencocokan substring atau normalisasi.

```json
{
  "proxy": "http://proxy-user:proxy-password@127.0.0.1:8080"
}
```

```bash
curl -X DELETE http://localhost:8000/api/v1/proxies \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"proxy":"http://proxy-user:proxy-password@127.0.0.1:8080"}'
```

Jika ditemukan dan dihapus:

```json
{
  "ok": true,
  "message": "Proxy deleted"
}
```

Jika tidak ditemukan atau file belum ada, HTTP tetap `200` dan `ok` bernilai `false`:

```json
{
  "ok": false,
  "message": "Proxy not found"
}
```

> Proxy dapat berisi username/password. Lindungi `proxies.txt`, jangan menaruh kredensial proxy di log atau dokumentasi publik, dan batasi akses API melalui `API_KEY` pada jaringan yang tidak tepercaya.

### Export

#### `POST /export`

Menyinkronkan token yang tersimpan ke file export router. Tidak memerlukan body.

```bash
curl -X POST http://localhost:8000/api/v1/export \
  -H "X-API-Key: $API_KEY"
```

Contoh respons:

```json
{
  "tokens_total": 12,
  "router_count": 12,
  "router_path": "9router.json"
}
```

## Status dan tipe job

Tipe job yang didukung: `create`, `oauth`, `oauth-direct`, `refresh`, `check-offers`.

Status job: `queued`, `running`, `success`, `failed`, `cancelled`.

- `queued`: menunggu worker.
- `running`: sedang dijalankan.
- `success`: selesai tanpa error.
- `failed`: berakhir dengan error; lihat field `error` dan endpoint logs.
- `cancelled`: dibatalkan atau dihentikan.

## Penyimpanan dan catatan operasional

- Endpoint API memakai autentikasi bersama yang dikonfigurasi pada router.
- Data job hanya berada di memori dan akan hilang saat proses restart.
- Akun/token dikelola melalui penyimpanan token aplikasi. Endpoint akun tidak menyajikan nilai token penuh, tetapi endpoint detail menampilkan preview token.
- Perubahan proxy memodifikasi file proxy lokal pada server. Jalankan API dengan direktori kerja dan izin file yang sesuai.
- Batasi `API_MAX_CONCURRENT_JOBS` sesuai sumber daya karena beberapa job dapat menjalankan browser.
- CORS saat ini mengizinkan semua origin, method, dan header. Untuk deployment yang menghadapi internet, tinjau pembatasan CORS dan lindungi API melalui jaringan/autentikasi yang sesuai.
- Jangan pernah mengekspos token, password, API key, atau kredensial proxy melalui respons, log, issue publik, maupun repository.
