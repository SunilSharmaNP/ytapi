"""YouTube metadata and format inspection schemas."""

from pydantic import BaseModel, Field


class YouTubeInfoRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=2048)


class YouTubeFormatsRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=2048)
    authorization_confirmed: bool = Field(
        default=False,
        description="Must be true only when requesting inspection for content you own or are authorized to process.",
    )


class VideoMetadata(BaseModel):
    video_id: str | None = None
    playlist_id: str | None = None
    url: str
    is_short: bool = False
    is_playlist: bool = False
    title: str | None = None
    thumbnail: str | None = None
    duration_seconds: int | None = None
    channel_name: str | None = None
    description: str | None = None
    upload_date: str | None = None
    view_count: int | None = None
    metadata_source: str
    download_urls_provided: bool = False
    notice: str | None = None


class FormatOption(BaseModel):
    format_id: str
    container: str
    kind: str  # "authorized_processing_target" | "video" | "audio" | "video+audio"
    resolution: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_bitrate_kbps: int | None = None
    estimated_size_bytes: int | None = None
    requires_authorized_source: bool = True
    notes: str | None = None


class YouTubeFormatsData(BaseModel):
    metadata: VideoMetadata
    formats: list[FormatOption]
    source_inspection_used: bool = False
    notice: str
