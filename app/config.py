"""Environment-based application configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server configuration loaded strictly from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "SSYtDl Private Media API"
    APP_ENV: Literal["development", "staging", "production", "test"] = "production"
    LOG_LEVEL: str = "INFO"

    # Server (Heroku injects PORT dynamically)
    HOST: str = "0.0.0.0"
    PORT: int = Field(default=8000, ge=1, le=65535)

    # Authentication (MUST be set via environment variable; never hardcoded)
    PRIVATE_API_KEY: str = ""
    # Optional comma-separated list of rotated keys for zero-downtime key rotation
    PRIVATE_API_KEY_SECONDARY: str = ""

    # Official YouTube Data API v3 (metadata only; never returns download URLs)
    YOUTUBE_DATA_API_KEY: str = ""

    # Explicit opt-in flags for authorized yt-dlp inspection/processing ONLY.
    # Strict compliance: never enables bypasses, cookies, or client rotation.
    ENABLE_AUTHORIZED_YTDLP_METADATA: bool = True
    ENABLE_AUTHORIZED_YTDLP_DOWNLOAD: bool = False

    # Approved hosts for direct authorized media URL fetching (comma-separated).
    # Empty by default (fail closed to prevent arbitrary URL fetching / SSRF).
    ALLOWED_MEDIA_HOSTS: str = "sunilweb.store,youtube.com,youtu.be,googlevideo.com"

    # Optional allowlist of PHP backend egress IPs (comma-separated). Empty = disabled.
    ALLOWED_CLIENT_IPS: str = ""

    # Rate limiting (per API key fingerprint + optional client identifier)
    RATE_LIMIT_REQUESTS: int = Field(default=60, ge=1, le=10000)
    RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)

    # Job processing & resource limits (tuned for single Heroku dyno defaults)
    TEMP_STORAGE_DIR: str = "/tmp/ssytdl_jobs"
    MAX_UPLOAD_SIZE_MB: int = Field(default=100, ge=1, le=2048)
    MAX_REMOTE_DOWNLOAD_MB: int = Field(default=100, ge=1, le=2048)
    MAX_TOTAL_STORAGE_MB: int = Field(default=350, ge=50, le=10240)
    MAX_MEDIA_DURATION_SECONDS: int = Field(default=900, ge=10, le=14400)
    MAX_CONCURRENT_JOBS: int = Field(default=2, ge=1, le=16)
    JOB_RETENTION_SECONDS: int = Field(default=1800, ge=60, le=86400)
    CLEANUP_INTERVAL_SECONDS: int = Field(default=120, ge=15, le=3600)
    FFMPEG_TIMEOUT_SECONDS: int = Field(default=300, ge=15, le=3600)
    HTTP_TIMEOUT_SECONDS: float = Field(default=15.0, ge=1.0, le=120.0)
    MAX_JOBS_IN_MEMORY: int = Field(default=200, ge=10, le=10000)

    @field_validator("LOG_LEVEL")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = value.strip().upper()
        return upper if upper in allowed else "INFO"

    @property
    def api_keys(self) -> tuple[str, ...]:
        keys = [self.PRIVATE_API_KEY.strip(), self.PRIVATE_API_KEY_SECONDARY.strip()]
        return tuple(k for k in keys if k)

    @property
    def allowed_media_hosts_set(self) -> frozenset[str]:
        return frozenset(
            host.strip().lower().rstrip(".")
            for host in self.ALLOWED_MEDIA_HOSTS.split(",")
            if host.strip()
        )

    @property
    def allowed_client_ips_set(self) -> frozenset[str]:
        return frozenset(
            ip.strip() for ip in self.ALLOWED_CLIENT_IPS.split(",") if ip.strip()
        )

    @property
    def temp_storage_path(self) -> Path:
        return Path(self.TEMP_STORAGE_DIR).resolve()

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024

    @property
    def max_remote_download_bytes(self) -> int:
        return self.MAX_REMOTE_DOWNLOAD_MB * 1024 * 1024

    @property
    def max_total_storage_bytes(self) -> int:
        return self.MAX_TOTAL_STORAGE_MB * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
