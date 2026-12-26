"""Private API key authentication, owner scoping, and sliding-window rate limiting."""

import asyncio
from collections import defaultdict, deque
from dataclasses import dataclass
import hashlib
import hmac
import re
import time

from fastapi import Depends, Header, Request

from app.config import Settings, get_settings
from app.errors import APIError, ErrorCode

_OWNER_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


@dataclass(frozen=True)
class AuthContext:
    api_key_fingerprint: str
    owner_fingerprint: str
    rate_limit_key: str


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def verify_secret_key(provided: str, expected_keys: tuple[str, ...]) -> str | None:
    """Compare provided API key against configured keys using constant-time comparison."""
    if not provided or not expected_keys:
        return None
    provided_bytes = provided.encode("utf-8")
    matched_key: str | None = None
    for candidate in expected_keys:
        if hmac.compare_digest(provided_bytes, candidate.encode("utf-8")):
            matched_key = candidate
    return matched_key


def compute_owner_fingerprint(
    api_key_fingerprint: str,
    owner_header: str | None,
) -> str:
    """Derive a non-reversible job owner fingerprint scoped to the API key."""
    if owner_header:
        cleaned = owner_header.strip()
        if _OWNER_ID_RE.fullmatch(cleaned):
            return _sha256_hex(f"{api_key_fingerprint}:{cleaned}")[:32]
    return _sha256_hex(f"{api_key_fingerprint}:default")[:32]


def _extract_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        # Heroku appends the real client IP as the rightmost entry
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts:
            return parts[-1]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class SlidingWindowRateLimiter:
    """In-memory per-process sliding-window rate limiter (Profile A).

    Note: For multi-dyno production deployments (Profile B), replace with Redis.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after

            bucket.append(now)
            # Prune empty/stale keys periodically to bound memory usage
            if len(self._buckets) > 2000:
                stale_keys = [
                    k for k, v in self._buckets.items() if not v or v[-1] <= cutoff
                ]
                for stale in stale_keys:
                    self._buckets.pop(stale, None)
            return True, 0


rate_limiter = SlidingWindowRateLimiter()


async def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_owner_id: str | None = Header(default=None, alias="X-Owner-Id"),
    settings: Settings = Depends(get_settings),
) -> AuthContext:
    """Authenticate server-to-server PHP backend requests and apply rate limits."""
    expected_keys = settings.api_keys
    if not expected_keys:
        raise APIError(
            code=ErrorCode.CONFIGURATION_ERROR,
            message="Private API key is not configured on the server.",
            status_code=503,
        )

    if settings.allowed_client_ips_set:
        client_ip = _extract_client_ip(request)
        if client_ip not in settings.allowed_client_ips_set:
            raise APIError(
                code=ErrorCode.INVALID_API_KEY,
                message="Request source is not authorized.",
                status_code=403,
            )

    matched = verify_secret_key((x_api_key or "").strip(), expected_keys)
    if matched is None:
        raise APIError(
            code=ErrorCode.INVALID_API_KEY,
            message="A valid X-API-Key header is required.",
            status_code=401,
        )

    key_fingerprint = _sha256_hex(matched)[:24]
    owner_fingerprint = compute_owner_fingerprint(key_fingerprint, x_owner_id)
    rate_limit_key = f"{key_fingerprint}:{owner_fingerprint}"

    allowed, retry_after = await rate_limiter.check(
        key=rate_limit_key,
        max_requests=settings.RATE_LIMIT_REQUESTS,
        window_seconds=settings.RATE_LIMIT_WINDOW_SECONDS,
    )
    if not allowed:
        raise APIError(
            code=ErrorCode.RATE_LIMIT_EXCEEDED,
            message="Too many requests. Please retry shortly.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )

    return AuthContext(
        api_key_fingerprint=key_fingerprint,
        owner_fingerprint=owner_fingerprint,
        rate_limit_key=rate_limit_key,
    )


async def optional_api_key_valid(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> bool:
    """Return True when a valid API key is supplied; used by health endpoint detail gating."""
    if not x_api_key or not settings.api_keys:
        return False
    return verify_secret_key(x_api_key.strip(), settings.api_keys) is not None
