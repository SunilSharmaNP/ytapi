"""Strict URL validation for YouTube URLs and authorized direct media sources."""

from dataclasses import dataclass
import ipaddress
import re
import socket
from urllib.parse import parse_qs, urlparse

from app.errors import APIError, ErrorCode

YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
    }
)

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
_JOB_ID_RE = re.compile(r"^[a-f0-9]{24,32}$")


@dataclass(frozen=True)
class ParsedYouTubeURL:
    normalized_url: str
    video_id: str | None
    playlist_id: str | None
    is_short: bool
    is_playlist: bool


def validate_job_id(job_id: str) -> str:
    cleaned = (job_id or "").strip().lower()
    if not _JOB_ID_RE.fullmatch(cleaned):
        raise APIError(
            code=ErrorCode.JOB_NOT_FOUND,
            message="The requested job was not found.",
            status_code=404,
        )
    return cleaned


def parse_youtube_url(raw_url: str) -> ParsedYouTubeURL:
    """Validate and normalize a YouTube video, Shorts, or playlist URL."""
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="A valid YouTube URL is required.",
            status_code=400,
        )

    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Only HTTP and HTTPS YouTube URLs are supported.",
            status_code=400,
        )

    if parsed.username or parsed.password:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Embedded URL credentials are not permitted.",
            status_code=400,
        )

    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in YOUTUBE_HOSTS:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="The supplied URL is not a supported YouTube URL.",
            status_code=400,
        )

    if parsed.port not in (None, 80, 443):
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Non-standard ports are not supported for YouTube URLs.",
            status_code=400,
        )

    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)
    video_id: str | None = None
    playlist_id: str | None = None
    is_short = False
    is_playlist = False

    if host in {"youtu.be", "www.youtu.be"}:
        candidate = path.lstrip("/").split("/")[0]
        if candidate and _VIDEO_ID_RE.fullmatch(candidate):
            video_id = candidate
    elif path == "/watch":
        v_values = query.get("v", [])
        if v_values and _VIDEO_ID_RE.fullmatch(v_values[0]):
            video_id = v_values[0]
    elif path.startswith("/shorts/"):
        candidate = path.split("/shorts/", 1)[1].split("/")[0]
        if _VIDEO_ID_RE.fullmatch(candidate):
            video_id = candidate
            is_short = True
    elif path.startswith("/embed/") or path.startswith("/live/"):
        candidate = path.split("/", 2)[2].split("/")[0]
        if _VIDEO_ID_RE.fullmatch(candidate):
            video_id = candidate
    elif path == "/playlist":
        is_playlist = True

    list_values = query.get("list", [])
    if list_values and _PLAYLIST_ID_RE.fullmatch(list_values[0]):
        playlist_id = list_values[0]

    if not video_id and not playlist_id:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="No valid YouTube video or playlist ID was found in the URL.",
            status_code=400,
        )

    if video_id:
        normalized = (
            f"https://www.youtube.com/shorts/{video_id}"
            if is_short
            else f"https://www.youtube.com/watch?v={video_id}"
        )
    else:
        normalized = f"https://www.youtube.com/playlist?list={playlist_id}"
        is_playlist = True

    return ParsedYouTubeURL(
        normalized_url=normalized,
        video_id=video_id,
        playlist_id=playlist_id,
        is_short=is_short,
        is_playlist=is_playlist,
    )


def _is_ip_globally_routable(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _host_matches_allowlist(host: str, allowed_hosts: frozenset[str]) -> bool:
    normalized = host.lower().rstrip(".")
    for entry in allowed_hosts:
        cleaned = entry.lower().strip()
        if cleaned.startswith("*."):
            suffix = cleaned[1:]  # ".example.com"
            if normalized.endswith(suffix) and len(normalized) > len(suffix):
                return True
        elif normalized == cleaned or normalized.endswith("." + cleaned):
            return True
    return False


def validate_authorized_media_url(
    raw_url: str,
    allowed_hosts: frozenset[str],
    resolve_dns: bool = True,
) -> str:
    """Validate a direct authorized media URL against scheme, host allowlist, and SSRF rules."""
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="A valid media URL is required.",
            status_code=400,
        )

    if not allowed_hosts:
        raise APIError(
            code=ErrorCode.UNSUPPORTED_MEDIA,
            message="Remote media URL fetching is disabled until ALLOWED_MEDIA_HOSTS is configured.",
            status_code=403,
        )

    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Only HTTP and HTTPS media URLs are permitted.",
            status_code=400,
        )

    if parsed.username or parsed.password:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Embedded credentials in media URLs are not permitted.",
            status_code=400,
        )

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain"}:
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="The supplied media host is not permitted.",
            status_code=400,
        )

    if parsed.port not in (None, 80, 443):
        raise APIError(
            code=ErrorCode.INVALID_URL,
            message="Non-standard ports are not permitted for media URLs.",
            status_code=400,
        )

    if not _host_matches_allowlist(host, allowed_hosts):
        raise APIError(
            code=ErrorCode.UNAUTHORIZED_CONTENT,
            message="The supplied media host is not in the approved sources allowlist.",
            status_code=403,
        )

    # Reject raw private/loopback IP literals immediately
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not _is_ip_globally_routable(host):
            raise APIError(
                code=ErrorCode.INVALID_URL,
                message="Private, loopback, or reserved IP addresses are not permitted.",
                status_code=400,
            )

    if resolve_dns:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        try:
            addr_info = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise APIError(
                code=ErrorCode.INVALID_URL,
                message="Unable to resolve the supplied media host.",
                status_code=400,
            ) from exc

        if not addr_info:
            raise APIError(
                code=ErrorCode.INVALID_URL,
                message="Unable to resolve the supplied media host.",
                status_code=400,
            )

        for entry in addr_info:
            ip_str = entry[4][0]
            if not _is_ip_globally_routable(ip_str):
                raise APIError(
                    code=ErrorCode.INVALID_URL,
                    message="The supplied media host resolves to a restricted network address.",
                    status_code=400,
                )

    return url
