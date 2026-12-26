"""FastAPI application entrypoint for SSYtDl Private Media API."""

import asyncio
from contextlib import asynccontextmanager, suppress
import logging
import time
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.config import Settings, get_settings
from app.errors import APIError, ErrorCode, error_response
from app.routes import health, jobs, media, ssytdl_compat, youtube
from app.services.job_store import InMemoryJobStore
from app.services.media_processor import MediaProcessor
from app.services.storage import EphemeralStorage
from app.utils.logging_config import configure_logging

logger = logging.getLogger(__name__)


async def _cleanup_loop(app: FastAPI, interval_seconds: int) -> None:
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            expired_ids, active_ids = await app.state.job_store.expire_due_jobs()
            for expired_id in expired_ids:
                app.state.storage.remove_job_dir(expired_id)
            orphans = app.state.storage.cleanup_orphaned_dirs(active_ids)
            if expired_ids or orphans:
                logger.info(
                    "Temporary storage cleanup completed",
                    extra={
                        "extra_fields": {
                            "expired_jobs": len(expired_ids),
                            "orphan_dirs_removed": orphans,
                        }
                    },
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Cleanup loop error")


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    configure_logging(settings.LOG_LEVEL)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        storage = EphemeralStorage(settings)
        job_store = InMemoryJobStore(
            retention_seconds=settings.JOB_RETENTION_SECONDS,
            max_jobs=settings.MAX_JOBS_IN_MEMORY,
        )
        media_processor = MediaProcessor(settings, job_store, storage)

        app.state.settings = settings
        app.state.storage = storage
        app.state.job_store = job_store
        app.state.media_processor = media_processor

        if not settings.api_keys and settings.APP_ENV == "production":
            logger.warning(
                "PRIVATE_API_KEY is not set; protected endpoints will return 503 until configured."
            )

        cleanup_task = asyncio.create_task(
            _cleanup_loop(app, settings.CLEANUP_INTERVAL_SECONDS)
        )
        try:
            yield
        finally:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
            await media_processor.shutdown()
            # Best-effort sweep of expired/orphaned files during graceful shutdown
            _, active_ids = await job_store.expire_due_jobs()
            storage.cleanup_orphaned_dirs(active_ids)

    # Disable public interactive docs in production to minimize attack surface
    is_dev = settings.APP_ENV == "development"
    app = FastAPI(
        title=settings.APP_NAME,
        version=__version__,
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        openapi_url="/openapi.json" if is_dev else None,
        lifespan=lifespan,
    )

    # Override dependency when custom settings are injected (e.g., pytest)
    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next):
        start = time.monotonic()
        response = await call_next(request)
        duration_ms = round((time.monotonic() - start) * 1000, 1)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get(
            "Cache-Control", "no-store"
        )

        logger.info(
            "HTTP request processed",
            extra={
                "extra_fields": {
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return response

    @app.exception_handler(APIError)
    async def api_error_handler(_request: Request, exc: APIError) -> JSONResponse:
        return error_response(
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return error_response(
            code=ErrorCode.VALIDATION_ERROR,
            message="The request payload is invalid or missing required fields.",
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = ErrorCode.JOB_NOT_FOUND if exc.status_code == 404 else ErrorCode.VALIDATION_ERROR
        return error_response(
            code=code,
            message="The requested endpoint was not found."
            if exc.status_code == 404
            else "The request could not be completed.",
            status_code=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception")
        return error_response(
            code=ErrorCode.INTERNAL_ERROR,
            message="An internal server error occurred.",
            status_code=500,
        )

    app.include_router(health.router)
    app.include_router(youtube.router)
    app.include_router(media.router)
    app.include_router(jobs.router)
    app.include_router(ssytdl_compat.router)

    return app


app = create_app()
