"""Tests for job expiry transitions and orphaned directory cleanup."""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.schemas.media import JobStatus, OutputFormat
from app.security import _sha256_hex, compute_owner_fingerprint
from tests.conftest import TEST_API_KEY


def test_expired_job_returns_file_expired_and_cleans_disk(client: TestClient) -> None:
    app = client.app
    key_fp = _sha256_hex(TEST_API_KEY)[:24]
    owner = compute_owner_fingerprint(key_fp, "session-owner-alpha-001")

    async def _seed_expired() -> tuple[str, str]:
        record = await app.state.job_store.create_job(owner, OutputFormat.WAV)
        job_dir = app.state.storage.create_job_dir(record.job_id)
        (job_dir / "output.wav").write_bytes(b"RIFF")
        await app.state.job_store.update_job(
            record.job_id,
            status=JobStatus.COMPLETED,
            progress=100,
            stage="completed",
            output_filename="output.wav",
            file_size_bytes=4,
        )
        # Force expiration timestamp in the past
        record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)

        orphan_id = "b" * 32
        app.state.storage.create_job_dir(orphan_id)
        expired_ids, active_ids = await app.state.job_store.expire_due_jobs()
        for eid in expired_ids:
            app.state.storage.remove_job_dir(eid)
        app.state.storage.cleanup_orphaned_dirs(active_ids)
        return record.job_id, orphan_id

    job_id, orphan_id = asyncio.run(_seed_expired())

    assert not (app.state.storage.base_dir / job_id).exists()
    assert not (app.state.storage.base_dir / orphan_id).exists()

    headers = {"X-API-Key": TEST_API_KEY, "X-Owner-Id": "session-owner-alpha-001"}
    dl = client.get(f"/api/v1/jobs/{job_id}/file", headers=headers)
    assert dl.status_code == 410
    assert dl.json()["error"]["code"] == "FILE_EXPIRED"
