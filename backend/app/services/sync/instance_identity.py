"""Which ServiceNow instance this database belongs to - and the refusal to read another into it.

The database keeps positions (one per table), mirrored rows and claims, and none of the positions or
rows says which instance it came from. Point the application at another instance - the development
PDI today, the company's tomorrow - and the first round would read the new instance from the old
instance's positions and write its rows beside the old ones: demonstration records among the
company's, and a window read from a moment that means nothing there. Nothing would fail; a dashboard
would simply be wrong.

So the database remembers one instance, and the dispatch gate
(:mod:`app.services.sync.dispatch_gate`) refuses every request to a different one
(``instance_mismatch``) until an operator says, deliberately,
that this database now belongs to the new instance (``python -m app.jobs.servicenow_instance
--adopt <host> --confirm``) - or starts from an empty database, which is what the reviewed
specification asks for when moving from the demonstration to the company (section 22.3).

The first request on a database that remembers no instance adopts the instance it is addressed to:
that is what every existing database already is, and it is said in the log. The identity is a row of
``sync_state`` (``source_name = servicenow_instance``, the host in ``source_table``), so it needs
no table of its own. Only what *writes* is guarded: the read-only exploration tools (discovery,
the source comparison) are allowed to look at an instance the database does not belong to -
looking at it is how an operator decides whether to adopt it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.sync import SyncState

logger = get_logger(__name__)

SOURCE_NAME = "servicenow_instance"

STATE_OK = "ok"
STATE_ADOPTED = "adopted"
STATE_EMPTY = "empty"
STATE_MISMATCH = "mismatch"

#: Serialises the first adoption, so two processes starting together agree on one instance.
_LOCK_NAME = "cloudvision:servicenow:instance_identity"


@dataclass(frozen=True)
class Verdict:
    state: str
    #: The instance(s) the database remembers (empty when it remembers none).
    stored: tuple[str, ...] = ()


def _now() -> datetime:
    return datetime.now(UTC)


def stored_instances(session: Session) -> tuple[str, ...]:
    return tuple(
        sorted(
            session.execute(
                select(SyncState.source_table).where(SyncState.source_name == SOURCE_NAME)
            )
            .scalars()
            .all()
        )
    )


def _lock(session: Session) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": _LOCK_NAME})


def verify(
    session_factory: sessionmaker[Session],
    instance: str,
    *,
    adopt_if_empty: bool = True,
    clock: Callable[[], datetime] = _now,
) -> Verdict:
    """Whether this database belongs to ``instance``; a database that remembers none adopts it."""
    with session_factory() as session, session.begin():
        _lock(session)
        found = stored_instances(session)
        if found == (instance,):
            return Verdict(STATE_OK, found)
        if found:
            return Verdict(STATE_MISMATCH, found)
        if not adopt_if_empty:
            return Verdict(STATE_EMPTY)
        session.execute(
            pg_insert(SyncState)
            .values(
                source_name=SOURCE_NAME,
                source_table=instance,
                last_successful_watermark=clock(),
            )
            .on_conflict_do_nothing(constraint="uq_sync_state_source")
        )
    logger.warning(
        "servicenow_instance_adopted",
        extra={
            "component": "servicenow_instance",
            "sn_instance": instance,
            "detail": "this database had no instance on record and now belongs to this one",
        },
    )
    return Verdict(STATE_ADOPTED, (instance,))


def adopt(
    session_factory: sessionmaker[Session],
    instance: str,
    *,
    clock: Callable[[], datetime] = _now,
) -> tuple[str, ...]:
    """Say deliberately that this database now belongs to ``instance``.

    Returns what it replaced.
    """
    with session_factory() as session, session.begin():
        _lock(session)
        replaced = stored_instances(session)
        session.execute(delete(SyncState).where(SyncState.source_name == SOURCE_NAME))
        session.execute(
            pg_insert(SyncState).values(
                source_name=SOURCE_NAME,
                source_table=instance,
                last_successful_watermark=clock(),
            )
        )
    logger.warning(
        "servicenow_instance_replaced",
        extra={
            "component": "servicenow_instance",
            "sn_instance": instance,
            "replaced": list(replaced),
        },
    )
    return replaced


__all__ = [
    "SOURCE_NAME",
    "STATE_ADOPTED",
    "STATE_EMPTY",
    "STATE_MISMATCH",
    "STATE_OK",
    "Verdict",
    "adopt",
    "stored_instances",
    "verify",
]
