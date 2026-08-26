"""FastAPI application entry point.

Startup deliberately does nothing beyond wiring the application together: no
migrations are executed, no ServiceNow or Grafana connection is opened, no
WhatsApp export is parsed and no model is loaded.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.db.session import dispose_engine

logger = get_logger(__name__)

API_PREFIX = "/api"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Log a safe startup summary and release database connections on shutdown."""
    settings: Settings = app.state.settings
    logger.info("application_started", extra=settings.safe_summary())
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

    allowed_origins = settings.allowed_origins
    if not allowed_origins and settings.is_production:
        raise RuntimeError("FRONTEND_ORIGIN must list at least one explicit origin in production.")
    app.add_middleware(
        CORSMiddleware,
        # Never a wildcard: browsers would otherwise be able to read API
        # responses from any origin.
        allow_origins=allowed_origins,
        allow_credentials=True,
        # Least privilege, widened once. Phase 01 exposed read-only endpoints
        # only; Phase 11 adds POST /api/ai/chat, which writes a conversation
        # turn to CloudVision's own tables. That is the case the original
        # comment anticipated, and it is the only reason POST is here.
        #
        # ServiceNow remains read-only regardless: no route in this application
        # writes to it, and widening a browser CORS policy could not create one.
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_PREFIX)
    return app


app = create_app()

__all__ = ["API_PREFIX", "app", "create_app"]
