"""Thread/async-safe job state store (Profile A: in-memory with retention TTL).

For Profile B (multi-dyno/worker scaling), implement the same async interface
backed by Redis or PostgreSQL so job state survives dyno restarts.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import uuid

from app.errors import APIError, ErrorCode
from app.schemas.media import JobData, JobStatus, OutputFormat
from app.services.storage import OUTPUT_CONTENT_TYPES


@dataclass
class JobRecord:
    job_id: str
    owner_fingerprint: str
    status: JobStatus
    progress: int
    stage: str
    output_format: OutputFormat
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    output_filename: str | None = None
    content_type: str | None = None
    file_size_bytes: int | None = None
    error_code: str | None = None
    error_message: str | None = None

    def to_schema(self) -> JobData:
        return JobData(
            job_id=self.job_id,
            status=self.status,
            progress=self.progress,
            stage=self.stage,
            output_format=self.output_format,
            content_type=self.content_type,
            file_size_bytes=self.file_size_bytes,
            download_ready=(
                self.status == JobStatus.COMPLETED
                and self.output_filename is not None
            ),
            created_at=self.created_at,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            error_code=self.error_code,
            error_message=self.error_message,
        )


class InMemoryJobStore:
    """Bounded in-memory job store with owner isolation and expiration."""

    def __init__(self, retention_seconds: int, max_jobs: int = 200) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self._lock = asyncio.Lock()
        self._retention_seconds = retention_seconds
        self._max_jobs = max_jobs

    async def create_job(
        self,
        owner_fingerprint: str,
        output_format: OutputFormat,
    ) -> JobRecord:
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=self._retention_seconds)
        # 24-character hex ID matches Hostinger regex /^[a-f0-9]{24}$/
        job_id = uuid.uuid4().hex[:24]
        record = JobRecord(
            job_id=job_id,
            owner_fingerprint=owner_fingerprint,
            status=JobStatus.QUEUED,
            progress=0,
            stage="queued",
            output_format=output_format,
            content_type=OUTPUT_CONTENT_TYPES.get(output_format.value),
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        async with self._lock:
            self._evict_expired_locked(now)
            if len(self._jobs) >= self._max_jobs:
                # Evict oldest terminal job before rejecting
                terminal = [
                    j
                    for j in self._jobs.values()
                    if j.status in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.EXPIRED}
                ]
                if terminal:
                    oldest = min(terminal, key=lambda j: j.updated_at)
                    self._jobs.pop(oldest.job_id, None)
                else:
                    raise APIError(
                        code=ErrorCode.SERVER_BUSY,
                        message="Processing queue is currently full. Please retry later.",
                        status_code=503,
                    )
            self._jobs[job_id] = record
        return record

    def _evict_expired_locked(self, now: datetime) -> list[str]:
        expired_ids: list[str] = []
        for job_id, record in list(self._jobs.items()):
            if now >= record.expires_at:
                record.status = JobStatus.EXPIRED
                record.stage = "expired"
                record.output_filename = None
                # Keep metadata tombstone briefly so polling gets FILE_EXPIRED instead of 404
                if now >= record.expires_at + timedelta(seconds=self._retention_seconds):
                    self._jobs.pop(job_id, None)
                expired_ids.append(job_id)
        return expired_ids

    async def get_job_for_owner(
        self,
        job_id: str,
        owner_fingerprint: str,
    ) -> JobRecord:
        now = datetime.now(timezone.utc)
        async with self._lock:
            self._evict_expired_locked(now)
            record = self._jobs.get(job_id)
            if record is None:
                raise APIError(
                    code=ErrorCode.JOB_NOT_FOUND,
                    message="The requested job was not found.",
                    status_code=404,
                )
            # Constant-time owner check; return 404 on mismatch to avoid ID enumeration
            if not hmac.compare_digest(
                record.owner_fingerprint.encode("utf-8"),
                owner_fingerprint.encode("utf-8"),
            ):
                raise APIError(
                    code=ErrorCode.JOB_NOT_FOUND,
                    message="The requested job was not found.",
                    status_code=404,
                )
            return record

    async def update_job(
        self,
        job_id: str,
        *,
        status: JobStatus | None = None,
        progress: int | None = None,
        stage: str | None = None,
        output_filename: str | None = None,
        file_size_bytes: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> JobRecord | None:
        async with self._lock:
            record = self._jobs.get(job_id)
            if record is None or record.status == JobStatus.EXPIRED:
                return None
            if status is not None:
                record.status = status
            if progress is not None:
                record.progress = max(0, min(100, int(progress)))
            if stage is not None:
                record.stage = stage
            if output_filename is not None:
                record.output_filename = output_filename
            if file_size_bytes is not None:
                record.file_size_bytes = file_size_bytes
            if error_code is not None:
                record.error_code = error_code
            if error_message is not None:
                record.error_message = error_message
            record.updated_at = datetime.now(timezone.utc)
            return record

    async def delete_job_for_owner(
        self,
        job_id: str,
        owner_fingerprint: str,
    ) -> None:
        await self.get_job_for_owner(job_id, owner_fingerprint)
        async with self._lock:
            self._jobs.pop(job_id, None)

    async def expire_due_jobs(self) -> tuple[list[str], set[str]]:
        now = datetime.now(timezone.utc)
        async with self._lock:
            expired = self._evict_expired_locked(now)
            active = {
                job_id
                for job_id, record in self._jobs.items()
                if record.status != JobStatus.EXPIRED
            }
            return expired, active

    async def active_count(self) -> int:
        async with self._lock:
            return sum(
                1
                for record in self._jobs.values()
                if record.status in {JobStatus.QUEUED, JobStatus.PROCESSING}
            )
