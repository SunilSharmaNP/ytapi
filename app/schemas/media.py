"""Authorized media processing and job status schemas."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class OutputFormat(str, Enum):
    MP4 = "mp4"
    MKV = "mkv"
    WEBM = "webm"
    MP3 = "mp3"
    M4A = "m4a"
    WAV = "wav"
    FLAC = "flac"


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"


class CreateMediaJobRequest(BaseModel):
    source_url: str = Field(..., min_length=8, max_length=2048)
    audio_source_url: str | None = Field(default=None, max_length=2048)
    output_format: OutputFormat
    authorization_confirmed: bool = Field(
        default=False,
        description="Explicit confirmation that caller owns or is legally authorized to process the media.",
    )
    audio_bitrate_kbps: int | None = Field(default=None, ge=64, le=320)
    video_max_height: int | None = Field(default=None, ge=144, le=2160)


class JobData(BaseModel):
    job_id: str
    status: JobStatus
    progress: int = Field(ge=0, le=100)
    stage: str
    output_format: OutputFormat
    content_type: str | None = None
    file_size_bytes: int | None = None
    download_ready: bool = False
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    error_code: str | None = None
    error_message: str | None = None
