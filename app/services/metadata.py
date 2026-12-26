"""YouTube metadata retrieval via official YouTube Data API v3 and optional authorized inspection."""

import asyncio
import importlib.util
import re
import shutil
from typing import Any

import httpx

from app.config import Settings
from app.errors import APIError, ErrorCode
from app.schemas.youtube import FormatOption, VideoMetadata, YouTubeFormatsData
from app.utils.url_validator import ParsedYouTubeURL, parse_youtube_url

_ISO_DURATION_RE = re.compile(
    r"^PT(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?$"
)

# Standardized FFmpeg processing targets supported for legally authorized source media.
AUTHORIZED_PROCESSING_TARGETS: tuple[FormatOption, ...] = (
    FormatOption(
        format_id="target_mp4",
        container="mp4",
        kind="authorized_processing_target",
        video_codec="h264 (libx264 / stream copy)",
        audio_codec="aac",
        requires_authorized_source=True,
        notes="Available when processing uploaded or approved-host authorized media.",
    ),
    FormatOption(
        format_id="target_mkv",
        container="mkv",
        kind="authorized_processing_target",
        video_codec="h264 / copy",
        audio_codec="aac / copy",
        requires_authorized_source=True,
        notes="Available when processing uploaded or approved-host authorized media.",
    ),
    FormatOption(
        format_id="target_webm",
        container="webm",
        kind="authorized_processing_target",
        video_codec="vp9 / libvpx-vp9",
        audio_codec="opus",
        requires_authorized_source=True,
        notes="Available when processing uploaded or approved-host authorized media.",
    ),
    FormatOption(
        format_id="target_mp3",
        container="mp3",
        kind="authorized_processing_target",
        audio_codec="mp3 (libmp3lame)",
        audio_bitrate_kbps=192,
        requires_authorized_source=True,
        notes="Audio extraction from authorized source media.",
    ),
    FormatOption(
        format_id="target_m4a",
        container="m4a",
        kind="authorized_processing_target",
        audio_codec="aac",
        audio_bitrate_kbps=192,
        requires_authorized_source=True,
        notes="Audio extraction from authorized source media.",
    ),
    FormatOption(
        format_id="target_wav",
        container="wav",
        kind="authorized_processing_target",
        audio_codec="pcm_s16le",
        requires_authorized_source=True,
        notes="Uncompressed audio extraction from authorized source media.",
    ),
    FormatOption(
        format_id="target_flac",
        container="flac",
        kind="authorized_processing_target",
        audio_codec="flac",
        requires_authorized_source=True,
        notes="Lossless audio extraction from authorized source media.",
    ),
)


def parse_iso8601_duration(duration: str | None) -> int | None:
    if not duration:
        return None
    match = _ISO_DURATION_RE.fullmatch(duration.strip())
    if not match:
        return None
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return hours * 3600 + minutes * 60 + seconds


def _pick_best_thumbnail(thumbnails: dict[str, Any] | None) -> str | None:
    if not thumbnails:
        return None
    for key in ("maxres", "standard", "high", "medium", "default"):
        entry = thumbnails.get(key)
        if isinstance(entry, dict) and entry.get("url"):
            return str(entry["url"])
    return None


def detect_ffmpeg_status() -> tuple[bool, str | None]:
    path = shutil.which("ffmpeg")
    return (path is not None, None)


def detect_ytdlp_status() -> tuple[bool, str | None]:
    available = importlib.util.find_spec("yt_dlp") is not None
    if not available:
        return False, None
    try:
        import yt_dlp  # type: ignore[import-not-found]

        version = getattr(getattr(yt_dlp, "version", None), "__version__", None)
        return True, version
    except Exception:
        return False, None


class MetadataService:
    """Fetches official YouTube metadata without bypassing platform controls."""

    YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def get_youtube_info(self, raw_url: str) -> VideoMetadata:
        parsed = parse_youtube_url(raw_url)
        api_key = self.settings.YOUTUBE_DATA_API_KEY.strip()

        if api_key:
            if parsed.video_id:
                return await self._fetch_video_via_official_api(parsed, api_key)
            if parsed.playlist_id:
                return await self._fetch_playlist_via_official_api(parsed, api_key)

        if self.settings.ENABLE_AUTHORIZED_YTDLP_METADATA and parsed.video_id:
            return await self._fetch_authorized_metadata_ytdlp(parsed)

        raise APIError(
            code=ErrorCode.CONFIGURATION_ERROR,
            message=(
                "Official YouTube Data API key (YOUTUBE_DATA_API_KEY) is not configured. "
                "Set YOUTUBE_DATA_API_KEY to retrieve video metadata."
            ),
            status_code=503,
        )

    async def _fetch_video_via_official_api(
        self,
        parsed: ParsedYouTubeURL,
        api_key: str,
    ) -> VideoMetadata:
        params = {
            "part": "snippet,contentDetails,statistics",
            "id": parsed.video_id,
            "key": api_key,
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.HTTP_TIMEOUT_SECONDS) as client:
                resp = await client.get(f"{self.YOUTUBE_API_BASE}/videos", params=params)
        except httpx.HTTPError as exc:
            raise APIError(
                code=ErrorCode.PROCESSING_FAILED,
                message="Unable to reach YouTube Data API at this time.",
                status_code=502,
            ) from exc

        if resp.status_code != 200:
            raise APIError(
                code=ErrorCode.PROCESSING_FAILED,
                message="YouTube Data API rejected the metadata request.",
                status_code=502,
            )

        payload = resp.json()
        items = payload.get("items", [])
        if not items:
            raise APIError(
                code=ErrorCode.UNAUTHORIZED_CONTENT,
                message="Video metadata is unavailable, private, or removed.",
                status_code=404,
            )

        item = items[0]
        snippet = item.get("snippet", {})
        content = item.get("contentDetails", {})
        stats = item.get("statistics", {})

        view_count_raw = stats.get("viewCount")
        view_count = int(view_count_raw) if str(view_count_raw).isdigit() else None

        return VideoMetadata(
            video_id=parsed.video_id,
            playlist_id=parsed.playlist_id,
            url=parsed.normalized_url,
            is_short=parsed.is_short,
            is_playlist=bool(parsed.playlist_id),
            title=snippet.get("title"),
            thumbnail=_pick_best_thumbnail(snippet.get("thumbnails")),
            duration_seconds=parse_iso8601_duration(content.get("duration")),
            channel_name=snippet.get("channelTitle"),
            description=snippet.get("description"),
            upload_date=snippet.get("publishedAt"),
            view_count=view_count,
            metadata_source="youtube_data_api_v3",
            download_urls_provided=False,
            notice=(
                "Official YouTube Data API v3 returns metadata only and does not provide "
                "downloadable MP4/MP3 URLs."
            ),
        )

    async def _fetch_playlist_via_official_api(
        self,
        parsed: ParsedYouTubeURL,
        api_key: str,
    ) -> VideoMetadata:
        params = {
            "part": "snippet,contentDetails",
            "id": parsed.playlist_id,
            "key": api_key,
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.HTTP_TIMEOUT_SECONDS) as client:
                resp = await client.get(f"{self.YOUTUBE_API_BASE}/playlists", params=params)
        except httpx.HTTPError as exc:
            raise APIError(
                code=ErrorCode.PROCESSING_FAILED,
                message="Unable to reach YouTube Data API at this time.",
                status_code=502,
            ) from exc

        if resp.status_code != 200:
            raise APIError(
                code=ErrorCode.PROCESSING_FAILED,
                message="YouTube Data API rejected the playlist metadata request.",
                status_code=502,
            )

        payload = resp.json()
        items = payload.get("items", [])
        if not items:
            raise APIError(
                code=ErrorCode.UNAUTHORIZED_CONTENT,
                message="Playlist metadata is unavailable, private, or removed.",
                status_code=404,
            )

        item = items[0]
        snippet = item.get("snippet", {})

        return VideoMetadata(
            video_id=None,
            playlist_id=parsed.playlist_id,
            url=parsed.normalized_url,
            is_short=False,
            is_playlist=True,
            title=snippet.get("title"),
            thumbnail=_pick_best_thumbnail(snippet.get("thumbnails")),
            duration_seconds=None,
            channel_name=snippet.get("channelTitle"),
            description=snippet.get("description"),
            upload_date=snippet.get("publishedAt"),
            view_count=None,
            metadata_source="youtube_data_api_v3",
            download_urls_provided=False,
            notice=(
                "Official YouTube Data API v3 returns playlist metadata only and does not provide "
                "downloadable media URLs."
            ),
        )

    async def _fetch_authorized_metadata_ytdlp(self, parsed: ParsedYouTubeURL) -> VideoMetadata:
        """Strictly standard yt-dlp metadata fetch with zero bypass/cookie/rotation flags."""
        try:
            import yt_dlp  # type: ignore[import-not-found]
        except ImportError as exc:
            raise APIError(
                code=ErrorCode.CONFIGURATION_ERROR,
                message="Optional yt-dlp dependency is not installed.",
                status_code=503,
            ) from exc

        def _extract() -> dict[str, Any]:
            opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "socket_timeout": int(self.settings.HTTP_TIMEOUT_SECONDS),
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(parsed.normalized_url, download=False)

        try:
            info = await asyncio.to_thread(_extract)
        except Exception as exc:
            raise APIError(
                code=ErrorCode.UNAUTHORIZED_CONTENT,
                message=(
                    "Media information could not be retrieved without restricted access. "
                    "Bot checks, DRM, private, and members-only content are not bypassed."
                ),
                status_code=403,
            ) from exc

        return VideoMetadata(
            video_id=info.get("id") or parsed.video_id,
            playlist_id=parsed.playlist_id,
            url=parsed.normalized_url,
            is_short=parsed.is_short,
            is_playlist=False,
            title=info.get("title"),
            thumbnail=info.get("thumbnail"),
            duration_seconds=info.get("duration"),
            channel_name=info.get("uploader") or info.get("channel"),
            description=info.get("description"),
            upload_date=info.get("upload_date"),
            view_count=info.get("view_count"),
            metadata_source="authorized_yt_dlp",
            download_urls_provided=False,
            notice="Metadata retrieved strictly without circumvention.",
        )

    async def get_youtube_formats(
        self,
        raw_url: str,
        authorization_confirmed: bool,
    ) -> YouTubeFormatsData:
        metadata = await self.get_youtube_info(raw_url)
        formats: list[FormatOption] = list(AUTHORIZED_PROCESSING_TARGETS)
        source_inspection_used = False
        notice = (
            "YouTube Data API provides metadata only. The listed entries are FFmpeg "
            "processing targets available when you supply legally authorized source media "
            "(upload or approved host URL)."
        )

        # Optional stream inspection ONLY when explicitly enabled AND authorized by caller.
        # Strictly zero bypasses, cookies, or player-client rotation.
        if (
            self.settings.ENABLE_AUTHORIZED_YTDLP_DOWNLOAD
            and authorization_confirmed
            and metadata.video_id
        ):
            try:
                inspected = await self._inspect_authorized_formats_ytdlp(metadata.url)
                if inspected:
                    formats = inspected + formats
                    source_inspection_used = True
                    notice = (
                        "Formats reflect what was legitimately exposed without circumvention, "
                        "plus supported FFmpeg conversion targets."
                    )
            except Exception:
                # If format inspection is blocked (e.g. YouTube bot challenge on datacenter IP),
                # continue with official metadata and default processing targets
                pass

        return YouTubeFormatsData(
            metadata=metadata,
            formats=formats,
            source_inspection_used=source_inspection_used,
            notice=notice,
        )

    async def _inspect_authorized_formats_ytdlp(self, url: str) -> list[FormatOption]:
        try:
            import yt_dlp  # type: ignore[import-not-found]
        except ImportError:
            return []

        from app.utils.ytdlp_helper import get_ytdlp_common_opts

        def _extract() -> dict[str, Any]:
            opts = get_ytdlp_common_opts()
            opts.update({
                "skip_download": True,
                "socket_timeout": int(self.settings.HTTP_TIMEOUT_SECONDS),
            })
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=False)

        try:
            info = await asyncio.to_thread(_extract)
        except Exception as exc:
            raise APIError(
                code=ErrorCode.FORMAT_NOT_AVAILABLE,
                message=(
                    "Stream formats cannot be legitimately retrieved for this URL. "
                    "Upload authorized source media to /api/v1/media/jobs instead."
                ),
                status_code=422,
            ) from exc

        results: list[FormatOption] = []
        for fmt in info.get("formats") or []:
            vcodec = fmt.get("vcodec")
            acodec = fmt.get("acodec")
            has_video = bool(vcodec and vcodec != "none")
            has_audio = bool(acodec and acodec != "none")
            if not has_video and not has_audio:
                continue

            kind = (
                "video+audio"
                if (has_video and has_audio)
                else ("video" if has_video else "audio")
            )
            height = fmt.get("height")
            resolution = f"{height}p" if height else None
            abr = fmt.get("abr")
            size = fmt.get("filesize") or fmt.get("filesize_approx")

            results.append(
                FormatOption(
                    format_id=str(fmt.get("format_id", "")),
                    container=str(fmt.get("ext", "")),
                    kind=kind,
                    resolution=resolution,
                    video_codec=vcodec if has_video else None,
                    audio_codec=acodec if has_audio else None,
                    audio_bitrate_kbps=int(abr) if abr else None,
                    estimated_size_bytes=int(size) if size else None,
                    requires_authorized_source=True,
                )
            )
        return results
