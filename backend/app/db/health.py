"""Lightweight database connectivity probe used by ``GET /api/health``."""

from __future__ import annotations

from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger(__name__)

DatabaseStatus = Literal["ok", "unavailable"]

HEALTH_QUERY = text("SELECT 1")


def check_database_connection(session: Session) -> DatabaseStatus:
    """Run ``SELECT 1`` and report reachability.

    Failures are logged server-side and reduced to ``"unavailable"``. The
    driver error - which can reference host, port and database name - is never
    propagated to the caller.
    """
    try:
        session.execute(HEALTH_QUERY)
    except SQLAlchemyError:
        logger.warning("database_health_check_failed", exc_info=True)
        return "unavailable"
    return "ok"


__all__ = ["HEALTH_QUERY", "DatabaseStatus", "check_database_connection"]
