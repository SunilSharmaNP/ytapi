"""Authorized media processing job creation endpoint."""

from pathlib import Path

from fastapi import APIRouter, Depends, Request, UploadFile, status
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.errors import APIError, ErrorCode
from app.schemas.common import SuccessResponse
from app.schemas.media import CreateMediaJobRequest, JobData, OutputFormat
from app.security import AuthContext, require_api_key
from app.services.media_processor import (
    ALLOWED_INPUT_CONTENT_TYPES,
    ALLOWED_INPUT_EXTENSIONS,
    MediaJobSpec,
    safe_extension_from_name,
)
from app.utils.url_validator import validate_authorized_media_url

router = APIRouter(prefix="/api/v1/media", tags=["Media Processing"])

UPLOAD_CHUNK_SIZE = 64 * 1024


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_optional_int(value: object, name: str, min_val: int, max_val: int) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = int(str(value).strip())
    except ValueError as exc:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message=f"Field '{name}' must be an integer.",
            status_code=400,
        ) from exc
    if parsed < min_val or parsed > max_val:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message=f"Field '{name}' must be between {min_val} and {max_val}.",
            status_code=400,
        )
    return parsed


async def _save_upload_stream(
    upload: UploadFile,
    dest_dir: Path,
    stem: str,
    max_bytes: int,
) -> tuple[Path, int]:
    filename = upload.filename or ""
    ext = Path(filename).suffix.lower()
    if ext and ext not in ALLOWED_INPUT_EXTENSIONS:
        raise APIError(
            code=ErrorCode.UNSUPPORTED_MEDIA,
            message="The uploaded file extension is not supported.",
            status_code=415,
        )

    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if content_type and content_type not in ALLOWED_INPUT_CONTENT_TYPES:
        raise APIError(
            code=ErrorCode.UNSUPPORTED_MEDIA,
            message="The uploaded media content type is not supported.",
            status_code=415,
        )

    safe_ext = safe_extension_from_name(filename, ".media")
    dest_path = dest_dir / f"{stem}{safe_ext}"
    written = 0

    try:
        with dest_path.open("wb") as handle:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise APIError(
                        code=ErrorCode.STORAGE_LIMIT_EXCEEDED,
                        message="Uploaded file exceeds the maximum allowed size.",
                        status_code=413,
                    )
                handle.write(chunk)
    except Exception:
        if dest_path.exists():
            dest_path.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()

    if written == 0:
        dest_path.unlink(missing_ok=True)
        raise APIError(
            code=ErrorCode.UNSUPPORTED_MEDIA,
            message="Uploaded file is empty.",
            status_code=400,
        )

    return dest_path, written


@router.post(
    "/jobs",
    response_model=SuccessResponse[JobData],
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_media_job(
    request: Request,
    auth: AuthContext = Depends(require_api_key),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[JobData]:
    """Create an authorized media conversion/muxing job via JSON URL or multipart upload."""
    storage = request.app.state.storage
    job_store = request.app.state.job_store
    processor = request.app.state.media_processor

    storage.ensure_capacity()

    content_type = (request.headers.get("content-type") or "").lower()

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        auth_confirmed = _parse_bool(form.get("authorization_confirmed"))
        if not auth_confirmed:
            raise APIError(
                code=ErrorCode.UNAUTHORIZED_CONTENT,
                message="You must confirm authorization (authorization_confirmed=true) to process media.",
                status_code=403,
            )

        raw_format = str(form.get("output_format") or "").strip().lower()
        try:
            output_format = OutputFormat(raw_format)
        except ValueError as exc:
            raise APIError(
                code=ErrorCode.FORMAT_NOT_AVAILABLE,
                message="Unsupported output format. Allowed: mp4, mkv, webm, mp3, m4a, wav, flac.",
                status_code=400,
            ) from exc

        audio_bitrate = _parse_optional_int(
            form.get("audio_bitrate_kbps"), "audio_bitrate_kbps", 64, 320
        )
        max_height = _parse_optional_int(
            form.get("video_max_height"), "video_max_height", 144, 2160
        )

        primary_file = form.get("file")
        audio_file = form.get("audio_file")
        if not isinstance(primary_file, UploadFile):
            raise APIError(
                code=ErrorCode.VALIDATION_ERROR,
                message="Multipart request must include a 'file' upload field.",
                status_code=400,
            )

        record = await job_store.create_job(auth.owner_fingerprint, output_format)
        job_dir = storage.create_job_dir(record.job_id)

        try:
            input_path, written_primary = await _save_upload_stream(
                primary_file, job_dir, "input_primary", settings.max_upload_bytes
            )
            audio_input_path = None
            if isinstance(audio_file, UploadFile) and audio_file.filename:
                remaining = max(1, settings.max_upload_bytes - written_primary)
                audio_input_path, _ = await _save_upload_stream(
                    audio_file, job_dir, "input_audio", remaining
                )
        except Exception:
            storage.remove_job_dir(record.job_id)
            await job_store.delete_job_for_owner(record.job_id, auth.owner_fingerprint)
            raise

        processor.schedule_job(
            MediaJobSpec(
                job_id=record.job_id,
                output_format=output_format,
                input_path=input_path,
                audio_input_path=audio_input_path,
                audio_bitrate_kbps=audio_bitrate,
                video_max_height=max_height,
            )
        )
        return SuccessResponse(data=record.to_schema())

    # Default JSON payload path (authorized approved-host direct URL)
    try:
        raw_body = await request.json()
        body = CreateMediaJobRequest.model_validate(raw_body)
    except ValidationError as exc:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid job request payload.",
            status_code=400,
        ) from exc
    except Exception as exc:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Request body must be valid JSON or multipart/form-data.",
            status_code=400,
        ) from exc

    if not body.authorization_confirmed:
        raise APIError(
            code=ErrorCode.UNAUTHORIZED_CONTENT,
            message="You must confirm authorization (authorization_confirmed=true) to process media.",
            status_code=403,
        )

    validated_source = validate_authorized_media_url(
        body.source_url,
        settings.allowed_media_hosts_set,
        resolve_dns=True,
    )
    validated_audio: str | None = None
    if body.audio_source_url:
        validated_audio = validate_authorized_media_url(
            body.audio_source_url,
            settings.allowed_media_hosts_set,
            resolve_dns=True,
        )

    record = await job_store.create_job(auth.owner_fingerprint, body.output_format)
    processor.schedule_job(
        MediaJobSpec(
            job_id=record.job_id,
            output_format=body.output_format,
            source_url=validated_source,
            audio_source_url=validated_audio,
            audio_bitrate_kbps=body.audio_bitrate_kbps,
            video_max_height=body.video_max_height,
        )
    )
    return SuccessResponse(data=record.to_schema())
