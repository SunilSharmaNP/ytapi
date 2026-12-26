"""Tests for job creation, authorization, ownership isolation, and download responses."""

from fastapi.testclient import TestClient

from app.schemas.media import JobStatus, OutputFormat
from tests.conftest import TEST_API_KEY


def test_job_creation_requires_authorization_confirmation(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/media/jobs",
        headers=auth_headers,
        json={
            "source_url": "https://media.example.com/clip.mp4",
            "output_format": "mp3",
            "authorization_confirmed": False,
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "UNAUTHORIZED_CONTENT"


def test_job_creation_rejects_unsupported_format(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/media/jobs",
        headers=auth_headers,
        data={
            "output_format": "exe",
            "authorization_confirmed": "true",
        },
        files={"file": ("sample.mp4", b"fake-bytes", "video/mp4")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "FORMAT_NOT_AVAILABLE"


def test_job_ownership_isolation_and_range_download(client: TestClient) -> None:
    import asyncio
    from app.security import compute_owner_fingerprint, _sha256_hex

    app = client.app
    key_fp = _sha256_hex(TEST_API_KEY)[:24]
    owner_a = compute_owner_fingerprint(key_fp, "session-owner-alpha-001")

    async def _seed_completed_job() -> str:
        record = await app.state.job_store.create_job(owner_a, OutputFormat.MP3)
        job_dir = app.state.storage.create_job_dir(record.job_id)
        output_file = job_dir / "output.mp3"
        output_file.write_bytes(b"0123456789ABCDEF")
        await app.state.job_store.update_job(
            record.job_id,
            status=JobStatus.COMPLETED,
            progress=100,
            stage="completed",
            output_filename="output.mp3",
            file_size_bytes=16,
        )
        return record.job_id

    job_id = asyncio.run(_seed_completed_job())

    headers_a = {"X-API-Key": TEST_API_KEY, "X-Owner-Id": "session-owner-alpha-001"}
    headers_b = {"X-API-Key": TEST_API_KEY, "X-Owner-Id": "session-owner-bravo-002"}

    # Owner A sees completed job
    status_a = client.get(f"/api/v1/jobs/{job_id}", headers=headers_a)
    assert status_a.status_code == 200
    assert status_a.json()["data"]["status"] == "completed"
    assert status_a.json()["data"]["download_ready"] is True

    # Owner B cannot access Owner A's job
    status_b = client.get(f"/api/v1/jobs/{job_id}", headers=headers_b)
    assert status_b.status_code == 404
    assert status_b.json()["error"]["code"] == "JOB_NOT_FOUND"

    # Full download by Owner A
    full_dl = client.get(f"/api/v1/jobs/{job_id}/file", headers=headers_a)
    assert full_dl.status_code == 200
    assert full_dl.content == b"0123456789ABCDEF"
    assert full_dl.headers["accept-ranges"] == "bytes"

    # Partial Range download by Owner A
    partial_dl = client.get(
        f"/api/v1/jobs/{job_id}/file",
        headers={**headers_a, "Range": "bytes=4-7"},
    )
    assert partial_dl.status_code == 206
    assert partial_dl.content == b"4567"
    assert partial_dl.headers["content-range"] == "bytes 4-7/16"
