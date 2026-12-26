"""Tests for YouTube URL parsing, Shorts/playlist support, and metadata validation."""

import pytest
from fastapi.testclient import TestClient

from app.errors import APIError
from app.services.metadata import parse_iso8601_duration
from app.utils.url_validator import parse_youtube_url


@pytest.mark.parametrize(
    "url,expected_video,expected_short,expected_playlist",
    [
        ("https://www.youtube.com/watch?v=abcdefghijk", "abcdefghijk", False, False),
        ("https://youtu.be/abcdefghijk", "abcdefghijk", False, False),
        ("https://www.youtube.com/shorts/abcdefghijk", "abcdefghijk", True, False),
        ("https://www.youtube.com/playlist?list=PL1234567890abcdef", None, False, True),
    ],
)
def test_parse_valid_youtube_urls(
    url: str,
    expected_video: str | None,
    expected_short: bool,
    expected_playlist: bool,
) -> None:
    parsed = parse_youtube_url(url)
    assert parsed.video_id == expected_video
    assert parsed.is_short is expected_short
    assert parsed.is_playlist is expected_playlist


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://evil.example.com/watch?v=abcdefghijk",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@www.youtube.com/watch?v=abcdefghijk",
        "https://www.youtube.com/watch?v=short",
    ],
)
def test_parse_invalid_youtube_urls(bad_url: str) -> None:
    with pytest.raises(APIError):
        parse_youtube_url(bad_url)


def test_parse_iso8601_duration() -> None:
    assert parse_iso8601_duration("PT1H2M3S") == 3723
    assert parse_iso8601_duration("PT45S") == 45
    assert parse_iso8601_duration("invalid") is None


def test_youtube_info_invalid_url_endpoint(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/youtube/info",
        headers=auth_headers,
        json={"url": "https://example.com/not-youtube"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_URL"


def test_youtube_info_requires_api_key_when_provider_unconfigured(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/youtube/info",
        headers=auth_headers,
        json={"url": "https://www.youtube.com/watch?v=abcdefghijk"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "CONFIGURATION_ERROR"
