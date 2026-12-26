"""Health endpoint schemas."""

from pydantic import BaseModel


class DependencyStatus(BaseModel):
    available: bool
    version: str | None = None


class HealthData(BaseModel):
    status: str
    version: str | None = None
    ffmpeg: DependencyStatus | None = None
    yt_dlp: DependencyStatus | None = None
    server_health: str | None = None
    active_jobs: int | None = None
    storage_ok: bool | None = None
