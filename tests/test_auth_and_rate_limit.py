"""Tests for private API key authentication and sliding-window rate limiting."""

from pathlib import Path
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security import rate_limiter


def test_missing_api_key_rejected(client: TestClient) -> None:
    response = client.post("/api/v1/youtube/info", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
    assert response.status_code == 401
    assert response.json() == {
        "success": False,
        "error": {
            "code": "INVALID_API_KEY",
            "message": "A valid X-API-Key header is required.",
        },
    }


def test_invalid_api_key_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/v1/youtube/info",
        headers={"X-API-Key": "wrong-key"},
        json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_API_KEY"


def test_rate_limit_exceeded(tmp_path: Path) -> None:
    rate_limiter._buckets.clear()
    settings = Settings(
        APP_ENV="test",
        PRIVATE_API_KEY="rate-limit-test-key",
        TEMP_STORAGE_DIR=str(tmp_path / "jobs"),
        RATE_LIMIT_REQUESTS=2,
        RATE_LIMIT_WINDOW_SECONDS=60,
    )
    app = create_app(settings_override=settings)
    headers = {"X-API-Key": "rate-limit-test-key", "X-Owner-Id": "owner-rate-test-1"}

    with TestClient(app) as client:
        r1 = client.post("/api/v1/youtube/info", headers=headers, json={"url": "https://invalid.example/x"})
        r2 = client.post("/api/v1/youtube/info", headers=headers, json={"url": "https://invalid.example/x"})
        r3 = client.post("/api/v1/youtube/info", headers=headers, json={"url": "https://invalid.example/x"})

    assert r1.status_code == 400
    assert r2.status_code == 400
    assert r3.status_code == 429
    assert r3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert "Retry-After" in r3.headers
