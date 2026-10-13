"""Is a browser open? The one fact that decides whether an interval synchronisation runs.

The API records it (:func:`touch`), the scheduler asks (:func:`browser_open`). They are separate
processes, so the fact lives in PostgreSQL. It is only ever *read* to decide whether to ask
ServiceNow less: nothing here, and nothing a browser sends, makes a request to ServiceNow.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.models.presence import PRESENCE_ROW, ClientPresence


def touch(session: Session, *, now: datetime | None = None) -> None:
    """Say a browser is open now. Idempotent, one statement."""
    moment = now or datetime.now(UTC)
    session.execute(
        insert(ClientPresence)
        .values(id=PRESENCE_ROW, last_seen_at=moment)
        .on_conflict_do_update(index_elements=[ClientPresence.id], set_={"last_seen_at": moment})
    )


def last_seen(session: Session) -> datetime | None:
    return session.execute(
        select(ClientPresence.last_seen_at).where(ClientPresence.id == PRESENCE_ROW)
    ).scalar_one_or_none()


def browser_open(
    session_factory: sessionmaker[Session], *, grace_seconds: int, now: datetime | None = None
) -> bool:
    """Whether a browser was seen within the last ``grace_seconds``."""
    moment = now or datetime.now(UTC)
    with session_factory() as session:
        seen = last_seen(session)
        session.commit()
    return seen is not None and moment - seen <= timedelta(seconds=grace_seconds)
