"""Standardized error codes and JSON response helpers."""

from enum import Enum
from typing import Any

from fastapi.responses import JSONResponse


class ErrorCode(str, Enum):
    INVALID_URL = "INVALID_URL"
    INVALID_API_KEY = "INVALID_API_KEY"
    UNSUPPORTED_MEDIA = "UNSUPPORTED_MEDIA"
    UNAUTHORIZED_CONTENT = "UNAUTHORIZED_CONTENT"
    FORMAT_NOT_AVAILABLE = "FORMAT_NOT_AVAILABLE"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    FILE_EXPIRED = "FILE_EXPIRED"
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
    SERVER_BUSY = "SERVER_BUSY"
    STORAGE_LIMIT_EXCEEDED = "STORAGE_LIMIT_EXCEEDED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class APIError(Exception):
    """Domain exception serialized into the standard JSON error envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int = 400,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.headers = headers or {}


def error_payload(code: ErrorCode | str, message: str) -> dict[str, Any]:
    code_value = code.value if isinstance(code, ErrorCode) else str(code)
    return {
        "success": False,
        "error": {
            "code": code_value,
            "message": message,
        },
    }


def error_response(
    code: ErrorCode | str,
    message: str,
    status_code: int = 400,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_payload(code, message),
        headers=headers,
    )
