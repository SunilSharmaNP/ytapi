"""Authorized media download, FFmpeg conversion/muxing, and progress tracking."""

import asyncio
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import shutil
from urllib.parse import urljoin

import httpx

from app.config import Settings
from app.errors import APIError, ErrorCode
from app.schemas.media import JobStatus, OutputFormat
from app.services.job_store import InMemoryJobStore
from app.services.storage import EphemeralStorage
from app.utils.url_validator import validate_authorized_media_url

logger = logging.getLogger(__name__)

ALLOWED_INPUT_EXTENSIONS = frozenset(
    {".mp4", ".mkv", ".webm", ".mov", ".avi", ".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac"}
)

ALLOWED_INPUT_CONTENT_TYPES = frozenset(
    {
        "video/mp4",
        "video/x-matroska",
        "video/webm",
        "video/quicktime",
        "video/x-msvideo",
        "audio/mpeg",
        "audio/mp4",
        "audio/x-m4a",
        "audio/wav",
        "audio/x-wav",
        "audio/flac",
        "audio/ogg",
        "audio/aac",
        "application/octet-stream",
    }
)

MAX_REDIRECT_HOPS = 3


@dataclass(frozen=True)
class MediaJobSpec:
    job_id: str
    output_format: OutputFormat
    input_path: Path | None = None
    audio_input_path: Path | None = None
    source_url: str | None = None
    audio_source_url: str | None = None
    audio_bitrate_kbps: int | None = None
    video_max_height: int | None = None


def safe_extension_from_name(filename: str | None, fallback: str = ".bin") -> str:
    if not filename:
        return fallback
    ext = Path(filename).suffix.lower()
    if ext in ALLOWED_INPUT_EXTENSIONS:
        return ext
    return fallback


def build_ffmpeg_command(
    *,
    input_path: Path,
    audio_input_path: Path | None,
    output_path: Path,
    output_format: OutputFormat,
    max_duration_seconds: int,
    audio_bitrate_kbps: int | None = None,
    video_max_height: int | None = None,
) -> list[str]:
    """Construct a strict FFmpeg argument list (never shell=True, local file protocol only)."""
    cmd: list[str] = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(input_path),
    ]

    if audio_input_path is not None:
        cmd.extend(["-protocol_whitelist", "file,pipe", "-i", str(audio_input_path)])

    # Enforce hard duration cap to protect dyno CPU/disk
    cmd.extend(["-t", str(max_duration_seconds)])

    bitrate = f"{audio_bitrate_kbps or 192}k"

    is_audio_only = output_format in {
        OutputFormat.MP3,
        OutputFormat.M4A,
        OutputFormat.WAV,
        OutputFormat.FLAC,
    }
    if audio_input_path is not None and not is_audio_only:
        cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-shortest"])

    if output_format == OutputFormat.MP3:
        cmd.extend(["-vn", "-c:a", "libmp3lame", "-b:a", bitrate])
    elif output_format == OutputFormat.M4A:
        cmd.extend(["-vn", "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart"])
    elif output_format == OutputFormat.WAV:
        cmd.extend(["-vn", "-c:a", "pcm_s16le"])
    elif output_format == OutputFormat.FLAC:
        cmd.extend(["-vn", "-c:a", "flac"])
    elif output_format == OutputFormat.MP4:
        if video_max_height:
            cmd.extend(["-vf", f"scale=-2:'min({video_max_height},ih)'"])
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                bitrate,
                "-movflags",
                "+faststart",
            ]
        )
    elif output_format == OutputFormat.MKV:
        if video_max_height:
            cmd.extend(["-vf", f"scale=-2:'min({video_max_height},ih)'"])
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                bitrate,
            ]
        )
    elif output_format == OutputFormat.WEBM:
        if video_max_height:
            cmd.extend(["-vf", f"scale=-2:'min({video_max_height},ih)'"])
        cmd.extend(
            [
                "-c:v",
                "libvpx-vp9",
                "-crf",
                "32",
                "-b:v",
                "0",
                "-c:a",
                "libopus",
                "-b:a",
                bitrate,
            ]
        )
    else:
        raise APIError(
            code=ErrorCode.FORMAT_NOT_AVAILABLE,
            message="The requested output format is not supported.",
            status_code=400,
        )

    cmd.extend(["-progress", "pipe:1", "-nostats", str(output_path)])
    return cmd


class MediaProcessor:
    """Executes authorized media conversion and muxing jobs under bounded concurrency."""

    def __init__(
        self,
        settings: Settings,
        job_store: InMemoryJobStore,
        storage: EphemeralStorage,
    ) -> None:
        self.settings = settings
        self.job_store = job_store
        self.storage = storage
        self._semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_JOBS)
        self._background_tasks: set[asyncio.Task[None]] = set()

    def schedule_job(self, spec: MediaJobSpec) -> None:
        task = asyncio.create_task(self._run_job(spec))
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def shutdown(self) -> None:
        if not self._background_tasks:
            return
        for task in list(self._background_tasks):
            task.cancel()
        await asyncio.gather(*self._background_tasks, return_exceptions=True)

    async def _download_approved_source(self, url: str, dest_path: Path) -> None:
        """Download authorized media with SSRF redirect checks and strict byte limit."""
        current_url = url
        max_bytes = self.settings.max_remote_download_bytes
        timeout = httpx.Timeout(self.settings.HTTP_TIMEOUT_SECONDS, read=60.0)

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECT_HOPS + 1):
                validate_authorized_media_url(
                    current_url,
                    self.settings.allowed_media_hosts_set,
                    resolve_dns=True,
                )
                async with client.stream("GET", current_url) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("location")
                        if not location:
                            raise APIError(
                                code=ErrorCode.PROCESSING_FAILED,
                                message="Remote media redirect target is missing.",
                                status_code=502,
                            )
                        current_url = urljoin(current_url, location)
                        continue

                    if resp.status_code != 200:
                        raise APIError(
                            code=ErrorCode.PROCESSING_FAILED,
                            message="Approved media source did not return HTTP 200.",
                            status_code=502,
                        )

                    content_length = resp.headers.get("content-length")
                    if content_length and content_length.isdigit():
                        if int(content_length) > max_bytes:
                            raise APIError(
                                code=ErrorCode.STORAGE_LIMIT_EXCEEDED,
                                message="Authorized source media exceeds the maximum allowed size.",
                                status_code=413,
                            )

                    written = 0
                    with dest_path.open("wb") as handle:
                        async for chunk in resp.aiter_bytes(64 * 1024):
                            written += len(chunk)
                            if written > max_bytes:
                                raise APIError(
                                    code=ErrorCode.STORAGE_LIMIT_EXCEEDED,
                                    message="Authorized source media exceeds the maximum allowed size.",
                                    status_code=413,
                                )
                            handle.write(chunk)
                    return

        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Too many redirects while fetching authorized source media.",
            status_code=400,
        )

    async def _download_authorized_yt_stream(
        self,
        url: str,
        job_dir: Path,
        output_format: OutputFormat,
        video_max_height: int | None = None,
    ) -> Path:
        """Downloads authorized media stream strictly without cookies, bot bypasses, or player rotation."""
        try:
            import yt_dlp  # type: ignore[import-not-found]
        except ImportError as exc:
            raise APIError(
                code=ErrorCode.CONFIGURATION_ERROR,
                message="Optional yt-dlp dependency is not installed.",
                status_code=503,
            ) from exc

        is_audio = output_format in {
            OutputFormat.MP3,
            OutputFormat.M4A,
            OutputFormat.WAV,
            OutputFormat.FLAC,
        }

        if is_audio:
            fmt_selector = "ba/b"
        elif video_max_height:
            fmt_selector = f"bv*[height<={video_max_height}]+ba/b[height<={video_max_height}]/b"
        else:
            fmt_selector = "bv*+ba/b"

        from app.utils.ytdlp_helper import get_ytdlp_common_opts

        out_template = str(job_dir / "input_source.%(ext)s")
        ydl_opts = get_ytdlp_common_opts()
        ydl_opts.update({
            "format": fmt_selector,
            "outtmpl": out_template,
            "socket_timeout": int(self.settings.HTTP_TIMEOUT_SECONDS),
            "max_filesize": self.settings.max_remote_download_bytes,
        })

        def _do_download() -> str:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                return ydl.prepare_filename(info)

        try:
            downloaded = await asyncio.to_thread(_do_download)
            downloaded_path = Path(downloaded)
            if downloaded_path.is_file():
                return downloaded_path
            for f in job_dir.glob("input_source.*"):
                if f.is_file() and f.stat().st_size > 0:
                    return f
            raise APIError(
                code=ErrorCode.PROCESSING_FAILED,
                message="Authorized stream could not be saved to disk.",
                status_code=500,
            )
        except APIError:
            raise
        except Exception as exc:
            raise APIError(
                code=ErrorCode.UNAUTHORIZED_CONTENT,
                message=f"Authorized stream processing error: {exc}",
                status_code=403,
            ) from exc

    async def _probe_duration(self, media_path: Path) -> float | None:
        if not shutil.which("ffprobe"):
            return None
        proc = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(media_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        except asyncio.TimeoutError:
            proc.kill()
            return None

        if proc.returncode != 0:
            return None
        try:
            data = json.loads(stdout.decode("utf-8", errors="ignore"))
            raw_duration = data.get("format", {}).get("duration")
            return float(raw_duration) if raw_duration is not None else None
        except (ValueError, TypeError):
            return None

    async def _run_job(self, spec: MediaJobSpec) -> None:
        job_dir = self.storage.create_job_dir(spec.job_id)
        try:
            async with self._semaphore:
                await self.job_store.update_job(
                    spec.job_id,
                    status=JobStatus.PROCESSING,
                    progress=5,
                    stage="validating",
                )

                if not shutil.which("ffmpeg"):
                    raise APIError(
                        code=ErrorCode.CONFIGURATION_ERROR,
                        message="FFmpeg is not available on this server.",
                        status_code=503,
                    )

                input_path = spec.input_path
                audio_input_path = spec.audio_input_path

                if spec.source_url:
                    await self.job_store.update_job(
                        spec.job_id, progress=12, stage="downloading_source"
                    )
                    is_yt = bool(re.search(r'(?:youtube\.com|youtu\.be)', spec.source_url, re.I))
                    if is_yt and self.settings.ENABLE_AUTHORIZED_YTDLP_DOWNLOAD:
                        input_path = await self._download_authorized_yt_stream(
                            spec.source_url,
                            job_dir,
                            spec.output_format,
                            spec.video_max_height,
                        )
                    else:
                        ext = safe_extension_from_name(spec.source_url.split("?", 1)[0], ".media")
                        input_path = job_dir / f"input_primary{ext}"
                        await self._download_approved_source(spec.source_url, input_path)

                if spec.audio_source_url:
                    await self.job_store.update_job(
                        spec.job_id, progress=20, stage="downloading_audio"
                    )
                    ext = safe_extension_from_name(
                        spec.audio_source_url.split("?", 1)[0], ".audio"
                    )
                    audio_input_path = job_dir / f"input_audio{ext}"
                    await self._download_approved_source(spec.audio_source_url, audio_input_path)

                if input_path is None or not input_path.is_file():
                    raise APIError(
                        code=ErrorCode.UNSUPPORTED_MEDIA,
                        message="No valid authorized source media was supplied.",
                        status_code=400,
                    )

                await self.job_store.update_job(spec.job_id, progress=25, stage="probing")
                duration = await self._probe_duration(input_path)
                if duration and duration > self.settings.MAX_MEDIA_DURATION_SECONDS:
                    raise APIError(
                        code=ErrorCode.UNSUPPORTED_MEDIA,
                        message=(
                            f"Media duration exceeds the maximum allowed limit of "
                            f"{self.settings.MAX_MEDIA_DURATION_SECONDS} seconds."
                        ),
                        status_code=422,
                    )

                output_filename = f"output.{spec.output_format.value}"
                output_path = job_dir / output_filename

                stage = "muxing" if audio_input_path else "converting"
                await self.job_store.update_job(spec.job_id, progress=30, stage=stage)

                cmd = build_ffmpeg_command(
                    input_path=input_path,
                    audio_input_path=audio_input_path,
                    output_path=output_path,
                    output_format=spec.output_format,
                    max_duration_seconds=self.settings.MAX_MEDIA_DURATION_SECONDS,
                    audio_bitrate_kbps=spec.audio_bitrate_kbps,
                    video_max_height=spec.video_max_height,
                )

                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

                async def _monitor_progress() -> None:
                    assert proc.stdout is not None
                    total_us = (duration * 1_000_000) if duration and duration > 0 else None
                    while True:
                        line_bytes = await proc.stdout.readline()
                        if not line_bytes:
                            break
                        line = line_bytes.decode("utf-8", errors="ignore").strip()
                        if total_us and line.startswith("out_time_us="):
                            raw_us = line.split("=", 1)[1]
                            if raw_us.isdigit():
                                ratio = min(1.0, int(raw_us) / total_us)
                                pct = 30 + int(ratio * 65)
                                await self.job_store.update_job(
                                    spec.job_id, progress=pct, stage=stage
                                )

                try:
                    await asyncio.wait_for(
                        asyncio.gather(_monitor_progress(), proc.wait()),
                        timeout=self.settings.FFMPEG_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    raise APIError(
                        code=ErrorCode.PROCESSING_FAILED,
                        message="Media processing exceeded the maximum execution time.",
                        status_code=504,
                    )

                if proc.returncode != 0 or not output_path.is_file():
                    raise APIError(
                        code=ErrorCode.PROCESSING_FAILED,
                        message="Media conversion failed. Ensure the input file is valid and supported.",
                        status_code=422,
                    )

                await self.job_store.update_job(spec.job_id, progress=96, stage="finalizing")

                # Remove input files immediately to minimize ephemeral dyno disk usage
                for temp_in in (input_path, audio_input_path):
                    if temp_in is not None and temp_in.exists():
                        try:
                            temp_in.unlink()
                        except OSError:
                            pass

                file_size = output_path.stat().st_size
                await self.job_store.update_job(
                    spec.job_id,
                    status=JobStatus.COMPLETED,
                    progress=100,
                    stage="completed",
                    output_filename=output_filename,
                    file_size_bytes=file_size,
                )

        except asyncio.CancelledError:
            self.storage.remove_job_dir(spec.job_id)
            await self.job_store.update_job(
                spec.job_id,
                status=JobStatus.FAILED,
                stage="failed",
                error_code=ErrorCode.PROCESSING_FAILED.value,
                error_message="Processing was interrupted by server shutdown.",
            )
            raise
        except APIError as exc:
            self.storage.remove_job_dir(spec.job_id)
            await self.job_store.update_job(
                spec.job_id,
                status=JobStatus.FAILED,
                stage="failed",
                error_code=exc.code.value,
                error_message=exc.message,
            )
        except Exception:
            logger.exception("Unexpected media processing error", extra={"extra_fields": {"job_id": spec.job_id}})
            self.storage.remove_job_dir(spec.job_id)
            await self.job_store.update_job(
                spec.job_id,
                status=JobStatus.FAILED,
                stage="failed",
                error_code=ErrorCode.PROCESSING_FAILED.value,
                error_message="An unexpected error occurred during media processing.",
            )
