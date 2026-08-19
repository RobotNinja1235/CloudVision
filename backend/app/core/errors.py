"""Minimal API error foundation.

Unexpected server-side failures are logged with their request id and answered
with a generic JSON payload. Stack traces, database DSNs and source-system
credentials never reach a client.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.logging import get_logger, request_id_ctx
from app.core.middleware import REQUEST_ID_HEADER

logger = get_logger(__name__)

INTERNAL_ERROR_DETAIL = "Internal server error"


def _current_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log the failure server-side and return an opaque 500 response."""
    request_id = _current_request_id(request)
    logger.exception(
        "unhandled_exception",
        extra={
            "http_method": request.method,
            "http_path": request.url.path,
            "request_id": request_id,
        },
    )
    headers = {REQUEST_ID_HEADER: request_id} if request_id else None
    return JSONResponse(
        status_code=500,
        content={"detail": INTERNAL_ERROR_DETAIL, "request_id": request_id},
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach CloudVision's error handlers.

    FastAPI's default handling of ``HTTPException`` and request validation
    errors is intentionally left in place.
    """
    app.add_exception_handler(Exception, unhandled_exception_handler)


__all__ = [
    "INTERNAL_ERROR_DETAIL",
    "register_exception_handlers",
    "unhandled_exception_handler",
]
