"""Tests for GET /api/v1/health."""

from fastapi.testclient import TestClient


def test_health_public_minimal_liveness(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ok"
    # Sensitive or internal diagnostic details must stay hidden when unauthenticated
    assert body["data"].get("version") is None
    assert body["data"].get("ffmpeg") is None


def test_health_authenticated_diagnostics(client: TestClient, auth_headers: dict[str, str]) -> None:
    response = client.get("/api/v1/health", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    data = body["data"]
    assert data["status"] == "ok"
    assert isinstance(data["version"], str)
    assert isinstance(data["ffmpeg"]["available"], bool)
    assert isinstance(data["yt_dlp"]["available"], bool)
    assert data["storage_ok"] is True
    assert data["server_health"] in {"healthy", "degraded"}
