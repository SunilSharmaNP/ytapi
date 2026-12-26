"""Ephemeral temporary storage management, path confinement, and Range streaming."""

import os
from pathlib import Path
import re
import shutil
from typing import Iterator

from app.config import Settings
from app.errors import APIError, ErrorCode
from app.utils.url_validator import validate_job_id

CHUNK_SIZE = 64 * 1024  # 64 KiB
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

OUTPUT_CONTENT_TYPES: dict[str, str] = {
    "mp4": "video/mp4",
    "mkv": "video/x-matroska",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "flac": "audio/flac",
}


class EphemeralStorage:
    """Manages isolated per-job temp directories inside a confined base directory."""

    def __init__(self, settings: Settings) -> None:
        self.base_dir: Path = settings.temp_storage_path
        self.max_total_bytes: int = settings.max_total_storage_bytes
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _confine(self, target: Path) -> Path:
        resolved_base = self.base_dir.resolve()
        resolved_target = target.resolve()
        if resolved_target == resolved_base or not resolved_target.is_relative_to(resolved_base):
            raise APIError(
                code=ErrorCode.JOB_NOT_FOUND,
                message="Invalid storage reference.",
                status_code=404,
            )
        return resolved_target

    def total_usage_bytes(self) -> int:
        if not self.base_dir.exists():
            return 0
        total = 0
        for root, _, files in os.walk(self.base_dir):
            for name in files:
                file_path = Path(root) / name
                try:
                    total += file_path.stat().st_size
                except OSError:
                    continue
        return total

    def ensure_capacity(self, required_bytes: int = 0) -> None:
        current = self.total_usage_bytes()
        if current + required_bytes > self.max_total_bytes:
            raise APIError(
                code=ErrorCode.STORAGE_LIMIT_EXCEEDED,
                message="Temporary storage capacity is currently full. Please retry later.",
                status_code=507,
            )

    def is_healthy(self) -> bool:
        try:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            return os.access(self.base_dir, os.W_OK | os.R_OK)
        except OSError:
            return False

    def create_job_dir(self, job_id: str) -> Path:
        safe_id = validate_job_id(job_id)
        job_dir = self._confine(self.base_dir / safe_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_dir

    def resolve_job_file(self, job_id: str, filename: str) -> Path:
        safe_id = validate_job_id(job_id)
        # Disallow directory separators or traversal tokens in filenames
        if "/" in filename or "\\" in filename or ".." in filename or not filename:
            raise APIError(
                code=ErrorCode.JOB_NOT_FOUND,
                message="The requested file was not found.",
                status_code=404,
            )
        job_dir = self._confine(self.base_dir / safe_id)
        target = self._confine(job_dir / filename)
        if not target.is_file():
            raise APIError(
                code=ErrorCode.FILE_EXPIRED,
                message="The requested output file is no longer available.",
                status_code=410,
            )
        return target

    def remove_job_dir(self, job_id: str) -> None:
        safe_id = validate_job_id(job_id)
        job_dir = self._confine(self.base_dir / safe_id)
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)

    def cleanup_orphaned_dirs(self, active_job_ids: set[str]) -> int:
        if not self.base_dir.exists():
            return 0
        removed = 0
        for entry in list(self.base_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name not in active_job_ids:
                try:
                    resolved = self._confine(entry)
                    shutil.rmtree(resolved, ignore_errors=True)
                    removed += 1
                except APIError:
                    continue
        return removed


def parse_range_header(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    """Parse a single HTTP Range header; returns (start, end) inclusive or None."""
    if not range_header or file_size <= 0:
        return None
    match = _RANGE_RE.fullmatch(range_header.strip())
    if not match:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Unsupported HTTP Range header format.",
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    start_str, end_str = match.groups()
    if not start_str and not end_str:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid HTTP Range header.",
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if start_str == "":
        # Suffix range: bytes=-N
        suffix = int(end_str)
        if suffix <= 0:
            raise APIError(
                code=ErrorCode.VALIDATION_ERROR,
                message="Invalid suffix byte range.",
                status_code=416,
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or start < 0 or end < start:
        raise APIError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Requested byte range is not satisfiable.",
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    end = min(end, file_size - 1)
    return start, end


def stream_file_range(path: Path, start: int, end: int) -> Iterator[bytes]:
    """Yield file bytes between inclusive [start, end] without loading full file into RAM."""
    remaining = end - start + 1
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
