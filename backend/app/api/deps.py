"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.health import DatabaseStatus, check_database_connection
from app.db.session import get_db, get_session_factory

SessionDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

#: The session *factory*, for the few handlers that own their own transactions.
#:
#: Distinct from `SessionDep` on purpose. A request-scoped session is one
#: transaction that FastAPI opens and closes around the handler, which is right
#: for a read. Ingestion is many transactions - a page of messages and the
#: watermark commit together, repeatedly - and it has to be able to commit
#: mid-request so a crash leaves the work that succeeded. Handing it the
#: request's session would make one enormous transaction whose failure discarded
#: everything, which is the opposite of what the importer is built to do.
SessionFactoryDep = Annotated[sessionmaker[Session], Depends(get_session_factory)]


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
    "SessionFactoryDep",
    "SettingsDep",
    "get_database_status",
]
