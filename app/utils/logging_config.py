"""Structured logging configuration with secret redaction."""

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any


_SENSITIVE_KEY_PATTERN = re.compile(
    r"(api[_-]?key|authorization|secret|token|password|cookie|x-api-key)",
    re.IGNORECASE,
)


def _redact_string(text: str) -> str:
    text = re.sub(
        r"(?i)(x-api-key\s*[:=]\s*)([^\s,;'\"]+)",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)(key=)([^&\s'\"]+)",
        r"\1[REDACTED]",
        text,
    )
    return text


class JsonLogFormatter(logging.Formatter):
    """Formats logs as single-line JSON safe for Heroku Logplex."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact_string(record.getMessage()),
        }

        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            for key, value in extra_fields.items():
                if _SENSITIVE_KEY_PATTERN.search(str(key)):
                    payload[key] = "[REDACTED]"
                elif isinstance(value, str):
                    payload[key] = _redact_string(value)
                else:
                    payload[key] = value

        # Never dump raw tracebacks in production logs unless explicitly DEBUG
        if record.exc_info and logging.getLogger().isEnabledFor(logging.DEBUG):
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())

    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    # Reduce noisy third-party logs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
