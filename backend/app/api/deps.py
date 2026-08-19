"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.health import DatabaseStatus, check_database_connection
from app.db.session import get_db

SessionDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_database_status(session: SessionDep) -> DatabaseStatus:
    """Report database reachability.

    Exposed as a dependency so tests can substitute a degraded database without
    a live PostgreSQL instance.
    """
    return check_database_connection(session)


DatabaseStatusDep = Annotated[DatabaseStatus, Depends(get_database_status)]

__all__ = [
    "DatabaseStatusDep",
    "SessionDep",
    "SettingsDep",
    "get_database_status",
]
