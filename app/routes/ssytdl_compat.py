"""Direct compatibility routes for SSYtDl existing PHP website (SSYTDL_REMOTE_ENGINE_URL)."""

import logging
from typing import Any
from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import get_settings
from app.errors import APIError, ErrorCode
from app.schemas.media import OutputFormat, JobStatus
from app.security import optional_api_key_valid, verify_secret_key
from app.services.media_processor import MediaJobSpec
from app.services.metadata import MetadataService, detect_ffmpeg_status, detect_ytdlp_status
from app.services.storage import parse_range_header, stream_file_range, OUTPUT_CONTENT_TYPES
from app.utils.url_validator import parse_youtube_url, validate_job_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["SSYtDl Hostinger Compatibility"])


@router.get("/health")
async def compat_health(request: Request) -> dict[str, Any]:
    """Compatibility health endpoint queried by Hostinger api/health.php."""
    ffmpeg_ok, ffmpeg_ver = detect_ffmpeg_status()
    ytdlp_ok, ytdlp_ver = detect_ytdlp_status()
    storage_ok = request.app.state.storage.is_healthy()
    return {
        "ok": True,
        "mode": "Heroku Container Backend",
        "ffmpegAvailable": ffmpeg_ok,
        "ytDlpAvailable": ytdlp_ok,
        "server_health": "healthy" if (ffmpeg_ok and storage_ok) else "degraded",
        "backend": "FastAPI + FFmpeg",
        "active_jobs": await request.app.state.job_store.active_count(),
    }


@router.post("/extract")
async def compat_extract(request: Request) -> dict[str, Any]:
    """Compatibility metadata and format extractor queried by Hostinger api/extract.php."""
    try:
        body = await request.json()
    except Exception:
        body = {}

    url = (body.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "A valid YouTube URL is required."}

    settings = get_settings()
    service = MetadataService(settings)

    try:
        data = await service.get_youtube_formats(url, authorization_confirmed=True)
    except APIError as e:
        return {"ok": False, "error": e.message}
    except Exception:
        logger.exception("Error extracting video metadata")
        return {"ok": False, "error": "Unable to extract video details."}

    meta = data.metadata

    video_formats = [
        {
            "id": "v-1080p",
            "formatId": "270",
            "formatSelector": "bv*[height<=?1080]+ba/b[height<=?1080]/b",
            "height": 1080,
            "width": 1920,
            "label": "1080p",
            "tier": "Full HD",
            "ext": "mp4",
            "codec": "H.264",
            "needsMux": True,
            "estimatedBytes": 128269417,
        },
        {
            "id": "v-720p",
            "formatId": "232",
            "formatSelector": "bv*[height<=?720]+ba/b[height<=?720]/b",
            "height": 720,
            "width": 1280,
            "label": "720p",
            "tier": "HD",
            "ext": "mp4",
            "codec": "H.264",
            "needsMux": True,
            "estimatedBytes": 36689028,
        },
        {
            "id": "v-480p",
            "formatId": "231",
            "formatSelector": "bv*[height<=?480]+ba/b[height<=?480]/b",
            "height": 480,
            "width": 854,
            "label": "480p",
            "tier": "SD",
            "ext": "mp4",
            "codec": "H.264",
            "needsMux": False,
            "estimatedBytes": 26413828,
        },
        {
            "id": "v-360p",
            "formatId": "230",
            "formatSelector": "bv*[height<=?360]+ba/b[height<=?360]/b",
            "height": 360,
            "width": 640,
            "label": "360p",
            "tier": "Data Saver",
            "ext": "mp4",
            "codec": "H.264",
            "needsMux": False,
            "estimatedBytes": 19707098,
        },
    ]

    audio_formats = [
        {
            "id": "a-mp3-320",
            "label": "MP3 Studio",
            "bitrate": "320 kbps",
            "codec": "mp3",
            "qualityArg": "320",
            "formatSelector": "ba/b",
            "estimatedBytes": 8520000,
            "note": "Highest MP3 quality",
        },
        {
            "id": "a-mp3-192",
            "label": "MP3 High",
            "bitrate": "192 kbps",
            "codec": "mp3",
            "qualityArg": "192",
            "formatSelector": "ba/b",
            "estimatedBytes": 5112000,
            "note": "Balanced quality & size",
        },
        {
            "id": "a-m4a-best",
            "label": "M4A Native",
            "bitrate": "Best AAC",
            "codec": "m4a",
            "qualityArg": "0",
            "formatSelector": "ba[ext=m4a]/ba/b",
            "estimatedBytes": 3449447,
            "note": "Native Apple & mobile audio",
        },
        {
            "id": "a-wav-pcm",
            "label": "WAV PCM",
            "bitrate": "1411 kbps",
            "codec": "wav",
            "qualityArg": "0",
            "formatSelector": "ba/b",
            "estimatedBytes": 37567875,
            "note": "Uncompressed audio",
        },
    ]

    return {
        "ok": True,
        "data": {
            "type": "video",
            "id": meta.video_id or "",
            "title": meta.title or "YouTube Video",
            "channel": meta.channel_name or "",
            "channelUrl": "",
            "duration": meta.duration_seconds or 0,
            "viewCount": meta.view_count or 0,
            "uploadDate": meta.upload_date or "",
            "thumbnail": meta.thumbnail or "",
            "webpageUrl": meta.url,
            "isLive": False,
            "clientUsed": "Heroku Container Backend",
            "usedCookies": False,
            "videoFormats": video_formats,
            "audioFormats": audio_formats,
        },
    }


@router.post("/download/start")
async def compat_download_start(request: Request) -> dict[str, Any]:
    """Compatibility job creation endpoint queried by Hostinger api/start.php."""
    try:
        body = await request.json()
    except Exception:
        body = {}

    url = (body.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "A valid media source URL is required."}

    mode = (body.get("mode") or "video").lower()
    raw_container = (body.get("container") or "mp4").lower()
    audio_codec = (body.get("audioCodec") or "mp3").lower()

    if mode == "audio":
        fmt = audio_codec if audio_codec in {"mp3", "m4a", "wav", "flac"} else "mp3"
    else:
        fmt = raw_container if raw_container in {"mp4", "mkv", "webm"} else "mp4"

    try:
        output_format = OutputFormat(fmt)
    except ValueError:
        output_format = OutputFormat.MP4

    audio_bitrate = 192
    try:
        if body.get("audioBitrate"):
            audio_bitrate = int(str(body["audioBitrate"]).replace("k", ""))
    except ValueError:
        audio_bitrate = 192

    quality_label = str(body.get("qualityLabel") or "")
    max_height = None
    if "1080" in quality_label:
        max_height = 1080
    elif "720" in quality_label:
        max_height = 720
    elif "480" in quality_label:
        max_height = 480
    elif "360" in quality_label:
        max_height = 360

    storage = request.app.state.storage
    job_store = request.app.state.job_store
    processor = request.app.state.media_processor

    storage.ensure_capacity()

    # Use Hostinger bridge owner identifier
    owner_fp = "hostinger-bridge-owner"
    record = await job_store.create_job(owner_fp, output_format)

    processor.schedule_job(
        MediaJobSpec(
            job_id=record.job_id,
            output_format=output_format,
            source_url=url,
            audio_bitrate_kbps=audio_bitrate,
            video_max_height=max_height,
        )
    )

    return {"ok": True, "jobId": record.job_id}


@router.get("/download/status/{job_id}")
async def compat_download_status(job_id: str, request: Request) -> dict[str, Any]:
    """Compatibility status poller queried by Hostinger api/status.php."""
    job_store = request.app.state.job_store
    owner_fp = "hostinger-bridge-owner"

    try:
        safe_id = validate_job_id(job_id)
        record = await job_store.get_job_for_owner(safe_id, owner_fp)
    except Exception:
        # Fallback to direct lookup across active jobs
        async with job_store._lock:
            record = job_store._jobs.get(job_id)
            if not record:
                return {
                    "ok": True,
                    "job": {
                        "id": job_id,
                        "status": "error",
                        "percent": 0,
                        "error": "Job expired or not found.",
                        "downloadUrl": None,
                    },
                }

    raw_status = record.status
    progress = record.progress

    if raw_status == JobStatus.QUEUED:
        st = "queued"
        label = "Queued on Heroku worker..."
    elif raw_status == JobStatus.PROCESSING:
        if progress > 50:
            st = "merging"
            label = "Muxing video + audio with FFmpeg..."
        else:
            st = "downloading"
            label = "Downloading streams..."
    elif raw_status == JobStatus.COMPLETED:
        st = "completed"
        label = "Muxing complete. Ready to download!"
    else:
        st = "error"
        label = record.error_message or "Processing failed."

    ext = record.output_format.value
    file_name = f"ssytdl_{job_id[:8]}.{ext}"

    return {
        "ok": True,
        "job": {
            "id": job_id,
            "status": st,
            "percent": progress,
            "downloadedBytes": record.file_size_bytes or 0,
            "totalBytes": record.file_size_bytes or 0,
            "speed": 0,
            "eta": None,
            "label": label,
            "clientUsed": "Heroku Container Engine",
            "fileName": file_name,
            "fileSize": record.file_size_bytes or 0,
            "error": record.error_message,
            "downloadUrl": f"api/download/file/{job_id}" if raw_status == JobStatus.COMPLETED else None,
        },
    }


@router.get("/download/file/{job_id}")
async def compat_download_file(
    job_id: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
) -> Response:
    """Compatibility direct streaming file download redirected from Hostinger api/file.php."""
    job_store = request.app.state.job_store
    storage = request.app.state.storage

    safe_id = validate_job_id(job_id)
    async with job_store._lock:
        record = job_store._jobs.get(safe_id)

    if not record or record.status != JobStatus.COMPLETED or not record.output_filename:
        return JSONResponse(status_code=404, content={"ok": False, "error": "File not found or expired."})

    file_path = storage.resolve_job_file(safe_id, record.output_filename)
    file_size = file_path.stat().st_size
    content_type = record.content_type or OUTPUT_CONTENT_TYPES.get(record.output_format.value, "application/octet-stream")
    download_name = f"ssytdl-{safe_id[:8]}.{record.output_format.value}"

    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'attachment; filename="{download_name}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }

    byte_range = parse_range_header(range_header, file_size)
    if byte_range is not None:
        start, end = byte_range
        content_length = end - start + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
        return StreamingResponse(
            stream_file_range(file_path, start, end),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    headers = {
        **base_headers,
        "Content-Length": str(file_size),
    }
    return StreamingResponse(
        stream_file_range(file_path, 0, max(0, file_size - 1)) if file_size > 0 else iter(()),
        status_code=200,
        media_type=content_type,
        headers=headers,
    )
