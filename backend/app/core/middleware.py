"""Request middleware.

Adds an opaque request correlation id and emits one structured access log per
request. Request and response bodies are deliberately never inspected.

It also marks every request it serves as an HTTP request, which is what lets the
ServiceNow client refuse to make a request on a user's behalf
(:mod:`app.services.servicenow.access`): the application serves records from
PostgreSQL, and nothing a person does in the browser may reach ServiceNow.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger, request_id_ctx
from app.services.servicenow import access

REQUEST_ID_HEADER = "X-Request-ID"
_MAX_INBOUND_REQUEST_ID_LENGTH = 64

logger = get_logger(__name__)


def _resolve_request_id(request: Request) -> str:
    """Reuse a sane inbound correlation id, otherwise mint a new one."""
    inbound = request.headers.get(REQUEST_ID_HEADER, "").strip()
    if inbound and len(inbound) <= _MAX_INBOUND_REQUEST_ID_LENGTH and inbound.isprintable():
        return inbound
    return uuid.uuid4().hex


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Bind a request id to the logging context and log request completion."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request)
        token = request_id_ctx.set(request_id)
        serving = access.enter_http_request()
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception(
                    "request_failed",
                    extra={
                        "http_method": request.method,
                        "http_path": request.url.path,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    },
                )
                raise

            response.headers[REQUEST_ID_HEADER] = request_id
            logger.info(
                "request_completed",
                extra={
                    "http_method": request.method,
                    "http_path": request.url.path,
                    "http_status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            return response
        finally:
            # Reset only once the completion record has been emitted, so the
            # correlation id is present on every log line for this request.
            request_id_ctx.reset(token)
            access.leave(serving)


__all__ = ["REQUEST_ID_HEADER", "RequestContextMiddleware"]
