# SSYtDl Private Media API

A standalone, server-to-server **Private REST API** built with Python 3.11, FastAPI, Pydantic, Uvicorn, and FFmpeg for the existing **SSYtDl** PHP website (`https://sunilweb.store/youtube/`).

> **Compliance & Platform Notice:** This service is built strictly for **legally authorized media processing**. It does **not** implement YouTube bot-check bypasses, cookie harvesting, player-client rotation, CAPTCHA circumvention, DRM circumvention, or unauthorized extraction of private/members-only content. The official YouTube Data API v3 returns metadata only — never downloadable MP4/MP3 URLs.

---

## Architecture Overview

```text
Browser (existing SSYtDl HTML/CSS/JS — unchanged)
        │  HTTPS (no private API keys in browser)
        ▼
PHP Website Backend (sunilweb.store/youtube/)
  api-info.php / api-formats.php / api-create-job.php / api-job-status.php / api-download.php
        │  Server-to-server HTTPS + X-API-Key + X-Owner-Id (SHA-256 session HMAC)
        ▼
FastAPI Private Media API (Heroku Container Stack)
  ├── Security Middleware (constant-time key check, rate limit, SSRF & path guards)
  ├── Metadata Service (official YouTube Data API v3)
  ├── Media Processor (FFmpeg subprocess, file-only protocol whitelist, progress pipe)
  ├── Job Store (Profile A: in-memory TTL | Profile B: Redis/Postgres)
  └── Ephemeral Storage (UUID-confined /tmp dirs, Range streaming, auto cleanup)
```

---

## Deployment Profiles & Heroku Limitations

### Important Heroku Limitations
1. **No free Heroku tier:** Heroku Eco/Basic dynos are paid services.
2. **Ephemeral filesystem:** Every dyno restart or daily cycle wipes `/tmp` completely.
3. **Request timeout (30s):** Heroku routers terminate any HTTP request that does not send bytes within 30 seconds. Long FFmpeg tasks run asynchronously via `POST /api/v1/media/jobs` + polling `GET /api/v1/jobs/{job_id}`.
4. **Memory & CPU caps:** Basic/Eco dynos have 512 MB RAM; heavy VP9/WebM encoding or concurrent jobs can trigger `R14`/`R15` memory errors. Default `MAX_CONCURRENT_JOBS=2` and `MAX_TOTAL_STORAGE_MB=350` are tuned conservatively.
5. **Single-dyno state:** In-memory jobs and rate limits reset on restart and are not shared across multiple dynos.

### Profile A — Minimal (Default)
- **Topology:** 1 `web` dyno via Heroku Container Registry (`Dockerfile` + `heroku.yml`).
- **Extra services:** None required (no Redis, database, or S3).
- **Best for:** Initial testing and low-volume authorized media conversion.
- **Limitations:** Jobs and temp files are lost on dyno restart; rate limiting is per-dyno.

### Profile B — Scalable (Paid Add-ons Required)
- **Topology:** Separate `web` dyno + `worker` dyno.
- **Additional paid dependencies:**
  - **Redis / Valkey** (e.g., Heroku Key-Value Store) — job queue & distributed rate limiting.
  - **PostgreSQL** (e.g., Heroku Postgres) — persistent job status history surviving restarts.
  - **Object Storage** (e.g., AWS S3 or Cloudflare R2) — durable output files with presigned download URLs (bypasses dyno disk limits and PHP proxy bandwidth).

---

## API Endpoints

All endpoints except minimal public liveness on `GET /api/v1/health` require:
```http
X-API-Key: YOUR_PRIVATE_API_KEY
X-Owner-Id: <optional per-session HMAC for owner isolation>
```

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Minimal `{"status":"ok"}` publicly; full FFmpeg/yt-dlp/storage status with valid `X-API-Key` |
| `POST` | `/api/v1/youtube/info` | Official YouTube Data API v3 metadata (video, Short, playlist) |
| `POST` | `/api/v1/youtube/formats` | Metadata + legitimately available authorized processing targets |
| `POST` | `/api/v1/media/jobs` | Create async FFmpeg job (multipart upload or allowlisted approved-host URL) |
| `GET` | `/api/v1/jobs/{job_id}` | Job status, progress (0–100%), stage, format, errors |
| `GET` | `/api/v1/jobs/{job_id}/file` | Chunked file stream with `HTTP Range` (`206 Partial Content`) |
| `DELETE` | `/api/v1/jobs/{job_id}` | Delete job record and remove temporary files immediately |

### Standard Error Envelope
```json
{
  "success": false,
  "error": {
    "code": "INVALID_URL",
    "message": "The supplied URL is not a supported YouTube URL."
  }
}
```
Supported codes: `INVALID_URL`, `INVALID_API_KEY`, `UNSUPPORTED_MEDIA`, `UNAUTHORIZED_CONTENT`, `FORMAT_NOT_AVAILABLE`, `PROCESSING_FAILED`, `JOB_NOT_FOUND`, `FILE_EXPIRED`, `RATE_LIMIT_EXCEEDED`, `SERVER_BUSY`, `STORAGE_LIMIT_EXCEEDED`, `VALIDATION_ERROR`, `CONFIGURATION_ERROR`, `INTERNAL_ERROR`.

---

## Local Installation & Testing

```bash
cd private-media-api
cp .env.example .env
# Edit .env and set PRIVATE_API_KEY (e.g., output of: openssl rand -hex 32)
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Run locally with Uvicorn:
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Run automated tests with `pytest`:
```bash
pytest -v
```

Run with Docker Compose:
```bash
docker compose up --build
```

---

## Heroku Container Registry Deployment

```bash
# 1. Login to Heroku and Container Registry
heroku login
heroku container:login

# 2. Create app on container stack
heroku create ssytdl-private-api --stack=container

# 3. Configure required environment secrets (never commit .env!)
heroku config:set -a ssytdl-private-api \
  APP_ENV=production \
  PRIVATE_API_KEY="$(openssl rand -hex 32)" \
  YOUTUBE_DATA_API_KEY="YOUR_GOOGLE_YOUTUBE_DATA_API_V3_KEY" \
  ALLOWED_MEDIA_HOSTS="" \
  ENABLE_AUTHORIZED_YTDLP_METADATA=false \
  ENABLE_AUTHORIZED_YTDLP_DOWNLOAD=false \
  MAX_UPLOAD_SIZE_MB=100 \
  MAX_TOTAL_STORAGE_MB=350 \
  MAX_CONCURRENT_JOBS=2 \
  JOB_RETENTION_SECONDS=1800

# 4. Build, push, and release Docker image
heroku container:push web -a ssytdl-private-api
heroku container:release web -a ssytdl-private-api

# 5. Verify health and logs
heroku logs --tail -a ssytdl-private-api
curl -sS -H "X-API-Key: YOUR_KEY" https://ssytdl-private-api.herokuapp.com/api/v1/health
```

---

## Sample cURL Requests

### Authenticated Health Check
```bash
curl -sS -H "X-API-Key: $PRIVATE_API_KEY" \
  https://your-app.herokuapp.com/api/v1/health
```

### YouTube Metadata
```bash
curl -sS -X POST https://your-app.herokuapp.com/api/v1/youtube/info \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $PRIVATE_API_KEY" \
  -d '{"url":"https://www.youtube.com/watch?v=dQw4w9WgXcQ"}'
```

### Authorized File Upload Job (MP3 Extraction)
```bash
curl -sS -X POST https://your-app.herokuapp.com/api/v1/media/jobs \
  -H "X-API-Key: $PRIVATE_API_KEY" \
  -H "X-Owner-Id: session-owner-demo-001" \
  -F "authorization_confirmed=true" \
  -F "output_format=mp3" \
  -F "audio_bitrate_kbps=192" \
  -F "file=@./authorized_sample.mp4"
```

### Job Status & Partial Download
```bash
curl -sS -H "X-API-Key: $PRIVATE_API_KEY" -H "X-Owner-Id: session-owner-demo-001" \
  https://your-app.herokuapp.com/api/v1/jobs/<JOB_ID>

curl -sS -H "X-API-Key: $PRIVATE_API_KEY" -H "X-Owner-Id: session-owner-demo-001" \
  -H "Range: bytes=0-65535" \
  https://your-app.herokuapp.com/api/v1/jobs/<JOB_ID>/file -o chunk.mp3
```

---

## Sample PHP cURL Usage

```php
require_once __DIR__ . '/php-integration/api-client.php';

$client = new SSYtDlApiClient();
$result = $client->requestJson('POST', '/api/v1/youtube/info', [
    'url' => 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
]);
SSYtDlApiClient::sendJson($result['status'], $result['body']);
```

---

## Security Checklist
- [x] API key loaded exclusively from environment variables (`PRIVATE_API_KEY`), never hardcoded.
- [x] Constant-time key comparison (`hmac.compare_digest`) + secondary key support for rotation.
- [x] CORS is **not** used for authentication; interactive Swagger docs disabled in production.
- [x] Per-owner HMAC job isolation (`X-Owner-Id`) returning `404` on mismatch.
- [x] Strict SSRF protections: `ALLOWED_MEDIA_HOSTS` fail-closed allowlist, DNS resolution check blocking private/loopback/link-local IPs, manual redirect hop re-validation.
- [x] FFmpeg invoked via argument array (no `shell=True`) with `-protocol_whitelist file,pipe`.
- [x] Confined UUID job directories (`Path.is_relative_to`) with automatic TTL cleanup.
- [x] Structured JSON logs with automatic secret/key redaction; no tracebacks returned to callers.
- [x] PHP `.htaccess` blocks direct web access to `api-config.php` and `api-client.php`.
- [ ] Optional: configure `ALLOWED_CLIENT_IPS` with your PHP hosting egress IP.
- [ ] Optional: rotate `PRIVATE_API_KEY` every 90 days via `PRIVATE_API_KEY_SECONDARY`.

---

## Troubleshooting
- **`503 CONFIGURATION_ERROR` on protected endpoints:** Set `PRIVATE_API_KEY` on Heroku (`heroku config:set`).
- **`503 CONFIGURATION_ERROR` on `/youtube/info`:** Set `YOUTUBE_DATA_API_KEY` with a valid Google Cloud YouTube Data API v3 key.
- **`403 UNSUPPORTED_MEDIA` on JSON `source_url`:** `ALLOWED_MEDIA_HOSTS` is empty by default. Add only hosts you own or approve (e.g., your CDN/S3 bucket).
- **Heroku `R14 Memory quota exceeded`:** Keep `MAX_CONCURRENT_JOBS=1` or `2` on 512 MB dynos, or upgrade to Standard-2X / Profile B worker dyno.
- **`410 FILE_EXPIRED`:** Increase `JOB_RETENTION_SECONDS` or move output files to S3/R2 (Profile B).
- **Periodic `yt-dlp` updates:** Update the pinned version in `requirements.txt` and rebuild/push the Docker container if using authorized inspection.
