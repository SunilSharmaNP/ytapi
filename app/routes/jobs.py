"""Job status, streaming file delivery (with HTTP Range), and cleanup endpoints."""

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse

from app.errors import APIError, ErrorCode
from app.schemas.common import SuccessResponse
from app.schemas.media import JobData, JobStatus
from app.security import AuthContext, require_api_key
from app.services.storage import (
    OUTPUT_CONTENT_TYPES,
    parse_range_header,
    stream_file_range,
)
from app.utils.url_validator import validate_job_id

router = APIRouter(prefix="/api/v1/jobs", tags=["Jobs"])


@router.get("/{job_id}", response_model=SuccessResponse[JobData])
async def get_job_status(
    job_id: str,
    request: Request,
    auth: AuthContext = Depends(require_api_key),
) -> SuccessResponse[JobData]:
    """Return status, progress percentage, stage, and metadata for an owned job."""
    safe_id = validate_job_id(job_id)
    record = await request.app.state.job_store.get_job_for_owner(
        safe_id, auth.owner_fingerprint
    )
    return SuccessResponse(data=record.to_schema())


@router.get("/{job_id}/file")
async def download_job_file(
    job_id: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
    auth: AuthContext = Depends(require_api_key),
) -> Response:
    """Stream completed job output with HTTP Range support and zero full-RAM buffering."""
    safe_id = validate_job_id(job_id)
    record = await request.app.state.job_store.get_job_for_owner(
        safe_id, auth.owner_fingerprint
    )

    if record.status == JobStatus.EXPIRED:
        raise APIError(
            code=ErrorCode.FILE_EXPIRED,
            message="The requested output file has expired and was removed.",
            status_code=410,
        )

    if record.status != JobStatus.COMPLETED or not record.output_filename:
        raise APIError(
            code=ErrorCode.PROCESSING_FAILED,
            message="The output file is not ready for download yet.",
            status_code=409,
        )

    file_path = request.app.state.storage.resolve_job_file(
        safe_id, record.output_filename
    )
    file_size = file_path.stat().st_size
    content_type = record.content_type or OUTPUT_CONTENT_TYPES.get(
        record.output_format.value, "application/octet-stream"
    )
    download_name = f"ssytdl-{safe_id[:12]}.{record.output_format.value}"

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


@router.delete("/{job_id}")
async def delete_job(
    job_id: str,
    request: Request,
    auth: AuthContext = Depends(require_api_key),
) -> SuccessResponse[dict[str, str]]:
    """Explicitly remove an owned job and delete its temporary files immediately."""
    safe_id = validate_job_id(job_id)
    await request.app.state.job_store.delete_job_for_owner(
        safe_id, auth.owner_fingerprint
    )
    request.app.state.storage.remove_job_dir(safe_id)
    return SuccessResponse(data={"job_id": safe_id, "deleted": "true"})
