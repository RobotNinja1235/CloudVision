"""FastAPI application entry point.

Startup deliberately does nothing beyond wiring the application together: no
migrations are executed, no ServiceNow or Grafana connection is opened, no
WhatsApp export is parsed and no model is loaded.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.compression import CompressExceptFiles
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.static_frontend import mount_frontend
from app.db.session import dispose_engine

logger = get_logger(__name__)

API_PREFIX = "/api"


#: What this process is, said once at startup.
#:
#: CloudVision runs two long-lived Python processes and they are easy to
#: confuse in a terminal: both log the same component names, both talk to the
#: same database, both read the same settings. Only one of them serves HTTP,
#: and only the other one synchronises ServiceNow. A developer looking at the
#: wrong window is a routine way to lose ten minutes.
API_ROLE = "serves the CloudVision HTTP API"

#: Stated as a negative on purpose. "Does not own the scheduler" is the fact a
#: reader needs when they are wondering why no synchronisation is happening -
#: and the answer is that it lives in a separate process, on purpose.
API_NOT_ROLE = "does not run the ServiceNow sync scheduler"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Log a safe startup summary and release database connections on shutdown."""
    settings: Settings = app.state.settings
    started = time.perf_counter()
    logger.info(
        "cloudvision_api_starting",
        extra={"component": "api", "role": API_ROLE, "not_role": API_NOT_ROLE},
    )
    logger.info("application_started", extra=settings.safe_summary())
    logger.info(
        "cloudvision_api_ready",
        extra={
            "component": "api",
            "role": API_ROLE,
            "not_role": API_NOT_ROLE,
            # Monotonic: a wall clock can step backwards mid-startup and
            # produce a negative duration nobody would think to distrust.
            "startup_elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            **settings.safe_summary(),
        },
    )
    try:
        yield
    finally:
        dispose_engine()
        logger.info("application_stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the CloudVision FastAPI application."""
    settings = settings or get_settings()
    configure_logging(settings)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        summary="CloudVision - local-first cloud operations intelligence API",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(RequestContextMiddleware)
    # Smaller answers (the owner asked for speed, 2026-11-09): JSON and text of a kilobyte or more
    # are compressed; a client that does not ask for it gets them as they were.
    app.add_middleware(CompressExceptFiles, minimum_size=1024, compresslevel=5)

    allowed_origins = settings.allowed_origins
    if not allowed_origins and settings.is_production:
        raise RuntimeError("FRONTEND_ORIGIN must list at least one explicit origin in production.")
    app.add_middleware(
        CORSMiddleware,
        # Never a wildcard: browsers would otherwise be able to read API
        # responses from any origin.
        allow_origins=allowed_origins,
        allow_credentials=True,
        # Least privilege, widened deliberately and only for CloudVision's own
        # tables. Phase 01 exposed read-only endpoints; Phase 11 added
        # POST /api/ai/chat, which writes a conversation turn; Phase 15.2 adds
        # PATCH and DELETE on /api/ai/sessions/{id}, which rename a
        # conversation and hide one. Both act on ai_conversations and nothing
        # else, and the DELETE removes no row - it sets `deleted_at`, leaving
        # every message and every cited source in place. The coordination board
        # adds POST and DELETE on /api/activity-coordination/activities/{id}/
        # approval, which append to activity_approval_events and nothing else:
        # the DELETE writes a withdrawal row and removes none. PUT replaces one
        # knowledge item's content.
        #
        # ServiceNow remains read-only regardless. No route in this application
        # writes to it, and a browser CORS policy could not create one if there
        # were: this list says which verbs a page may *send here*, not what
        # CloudVision may send anywhere else.
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_PREFIX)
    # After the router, so that every route of the API wins over a file of the page.
    if mount_frontend(app, settings.frontend_dist_dir):
        logger.info("frontend_served", extra={"component": "api", "directory": "frontend_dist_dir"})
    return app


app = create_app()

__all__ = ["API_PREFIX", "app", "create_app"]
