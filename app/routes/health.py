"""Health check endpoint."""

from fastapi import APIRouter, Depends, Request

from app import __version__
from app.schemas.common import SuccessResponse
from app.schemas.health import DependencyStatus, HealthData
from app.security import optional_api_key_valid
from app.services.metadata import detect_ffmpeg_status, detect_ytdlp_status

router = APIRouter(prefix="/api/v1", tags=["Health"])


@router.get("/health", response_model=SuccessResponse[HealthData])
async def get_health(
    request: Request,
    authenticated: bool = Depends(optional_api_key_valid),
) -> SuccessResponse[HealthData]:
    """Return minimal liveness publicly for platform probes; full diagnostics require X-API-Key."""
    if not authenticated:
        return SuccessResponse(data=HealthData(status="ok"))

    ffmpeg_ok, ffmpeg_ver = detect_ffmpeg_status()
    ytdlp_ok, ytdlp_ver = detect_ytdlp_status()
    storage_ok = request.app.state.storage.is_healthy()
    active_jobs = await request.app.state.job_store.active_count()
    server_health = "healthy" if (ffmpeg_ok and storage_ok) else "degraded"

    return SuccessResponse(
        data=HealthData(
            status="ok",
            version=__version__,
            ffmpeg=DependencyStatus(available=ffmpeg_ok, version=ffmpeg_ver),
            yt_dlp=DependencyStatus(available=ytdlp_ok, version=ytdlp_ver),
            server_health=server_health,
            active_jobs=active_jobs,
            storage_ok=storage_ok,
        )
    )
