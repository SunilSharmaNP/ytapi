"""Tests for SSRF protections, path traversal prevention, and Range parsing."""

import pytest

from app.errors import APIError
from app.services.storage import EphemeralStorage, parse_range_header
from app.utils.url_validator import validate_authorized_media_url, validate_job_id


def test_ssrf_blocks_disallowed_and_private_urls() -> None:
    allowed = frozenset({"media.example.com"})

    with pytest.raises(APIError) as exc_unlisted:
        validate_authorized_media_url("https://other.example.com/a.mp4", allowed, resolve_dns=False)
    assert exc_unlisted.value.code.value == "UNAUTHORIZED_CONTENT"

    with pytest.raises(APIError):
        validate_authorized_media_url("http://127.0.0.1/secret", allowed, resolve_dns=False)

    with pytest.raises(APIError):
        validate_authorized_media_url("http://169.254.169.254/latest/meta-data/", allowed, resolve_dns=False)

    with pytest.raises(APIError):
        validate_authorized_media_url("file:///etc/passwd", allowed, resolve_dns=False)

    with pytest.raises(APIError) as exc_disabled:
        validate_authorized_media_url("https://media.example.com/a.mp4", frozenset(), resolve_dns=False)
    assert exc_disabled.value.code.value == "UNSUPPORTED_MEDIA"


def test_job_id_and_path_traversal_guards(test_settings) -> None:
    storage = EphemeralStorage(test_settings)
    valid_id = "a" * 32
    storage.create_job_dir(valid_id)

    with pytest.raises(APIError):
        validate_job_id("../etc/passwd")

    with pytest.raises(APIError):
        storage.resolve_job_file(valid_id, "../secret.txt")

    with pytest.raises(APIError):
        storage.resolve_job_file(valid_id, "sub/file.mp4")


def test_range_header_parsing() -> None:
    assert parse_range_header(None, 100) is None
    assert parse_range_header("bytes=0-9", 100) == (0, 9)
    assert parse_range_header("bytes=50-", 100) == (50, 99)
    assert parse_range_header("bytes=-10", 100) == (90, 99)

    with pytest.raises(APIError) as exc:
        parse_range_header("bytes=200-300", 100)
    assert exc.value.status_code == 416
