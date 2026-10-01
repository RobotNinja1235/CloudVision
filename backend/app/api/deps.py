"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Query
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.health import DatabaseStatus, check_database_connection
from app.db.session import get_db, get_session_factory, get_snapshot_db

SessionDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

#: A read-only session whose statements all see one snapshot - for a response
#: built from several queries that must agree with each other. See
#: `app.db.session.get_snapshot_db`.
SnapshotSessionDep = Annotated[Session, Depends(get_snapshot_db)]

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

#: The page-level team filter every dashboard but Change shares: one assignment
#: group, by its ServiceNow `sys_id`.
#:
#: An identity and not a name, because the names are resolved after the counts
#: (see `analytics.common.team_resolution`) and a group nobody can name has to be
#: just as selectable as one somebody can. Absent - or empty - means every team,
#: which is the one spelling of the default; a `team=all` sentinel would be a
#: second one that could disagree with it.
TeamQuery = Annotated[
    str | None,
    Query(
        max_length=64,
        description=(
            "Narrow the whole response to one assignment group, by its ServiceNow "
            "sys_id. Absent means every team."
        ),
    ),
]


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
    "SnapshotSessionDep",
    "TeamQuery",
    "get_database_status",
]
