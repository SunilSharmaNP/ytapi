"""Helper for yt-dlp options, mobile player clients, and cookie resolution."""

import base64
import os
from pathlib import Path
from typing import Any


def resolve_ytdlp_cookiefile() -> str | None:
    """Resolve path to Netscape format cookies file if configured."""
    # 1. Custom path in env
    custom_path = os.environ.get("YOUTUBE_COOKIES_FILE") or os.environ.get("COOKIES_FILE")
    if custom_path and os.path.isfile(custom_path):
        return custom_path

    # 2. Local cookies.txt in workspace or /app
    for p in [Path("cookies.txt"), Path("/app/cookies.txt"), Path("/tmp/cookies.txt")]:
        if p.is_file() and p.stat().st_size > 0:
            return str(p)

    # 3. Base64-encoded cookie in env (Heroku config var friendly)
    b64_content = os.environ.get("YOUTUBE_COOKIES_BASE64")
    if b64_content:
        try:
            decoded = base64.b64decode(b64_content).decode("utf-8")
            target = Path("/tmp/yt_cookies_b64.txt")
            target.write_text(decoded, encoding="utf-8")
            return str(target)
        except Exception:
            pass

    # 4. Raw text cookie in env
    raw_content = os.environ.get("YOUTUBE_COOKIES")
    if raw_content:
        target = Path("/tmp/yt_cookies.txt")
        target.write_text(raw_content, encoding="utf-8")
        return str(target)

    return None


def get_ytdlp_common_opts() -> dict[str, Any]:
    """Common yt-dlp options including tv/mweb/android player clients and cookies."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "extractor_args": {
            "youtube": {
                "player-client": ["tv", "mweb", "android", "ios"]
            }
        },
    }
    cookie_path = resolve_ytdlp_cookiefile()
    if cookie_path:
        opts["cookiefile"] = cookie_path
    return opts

