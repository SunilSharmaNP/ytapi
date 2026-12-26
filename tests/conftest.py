"""Shared pytest fixtures for SSYtDl Private Media API."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import rate_limiter

TEST_API_KEY = "test-only-api-key-not-a-real-secret-0001"


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    storage_dir = tmp_path / "jobs"
    storage_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        APP_ENV="test",
        PRIVATE_API_KEY=TEST_API_KEY,
        YOUTUBE_DATA_API_KEY="",
        ALLOWED_MEDIA_HOSTS="media.example.com",
        TEMP_STORAGE_DIR=str(storage_dir),
        RATE_LIMIT_REQUESTS=60,
        RATE_LIMIT_WINDOW_SECONDS=60,
        JOB_RETENTION_SECONDS=60,
        CLEANUP_INTERVAL_SECONDS=3600,
    )


@pytest.fixture()
def client(test_settings: Settings):
    # Reset sliding-window buckets between tests
    rate_limiter._buckets.clear()
    app = create_app(settings_override=test_settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def auth_headers() -> dict[str, str]:
    return {
        "X-API-Key": TEST_API_KEY,
        "X-Owner-Id": "session-owner-alpha-001",
    }
