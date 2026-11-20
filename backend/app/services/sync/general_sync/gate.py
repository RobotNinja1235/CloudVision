"""Whether the hourly sync should wait for the first sync.

The hourly sync reads what changed since a position. On a database that was never loaded there is
none, and the rounds it would run are not harmless while the first sync is under way: a detection
stream that finds no position starts one *now*, which is later than the anchor the first sync reads
up to, and what changed in between would be lost to it. So the hourly rounds wait:

* while a general sync is **running** (it wrote something in the last six hours - one that has gone
  quiet longer than that was abandoned, and does not hold the rounds up);
* on a database with **no position at all and no general sync ever begun** - an empty database whose
  first sync has not been started. (A database that was loaded another way - the historical import,
  the staged load - has positions, and is not held.)

A run that ended, whatever it ended as, holds nothing: a table that was not loaded reports that it
has no position, as it always has, and the rounds of the others go on.

The check asks the local database only. A question that cannot be answered is not a reason to stop:
the round goes ahead.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow_general_sync import RUN_RUNNING, ServiceNowGeneralSync
from app.models.sync import SyncState

logger = get_logger(__name__)

#: A run that has not written for this long is not running any more.
ABANDONED_AFTER = timedelta(hours=6)

#: The record tables: a position of any of them says the database was loaded.
MIRROR_TABLES = ("incident", "problem", "sc_req_item", "change_request")

REASON_RUNNING = "general_sync_running"
REASON_NOT_BEGUN = "general_sync_not_begun"


def reason_in(session: Session, instance: str, *, now: datetime | None = None) -> str | None:
    """:func:`waiting_reason` over a session the caller owns (it is neither committed nor
    closed)."""
    if not instance:
        return None
    moment = now or datetime.now(UTC)
    latest = session.execute(
        select(ServiceNowGeneralSync.status, ServiceNowGeneralSync.updated_at)
        .where(ServiceNowGeneralSync.source_instance == instance)
        .order_by(ServiceNowGeneralSync.id.desc())
        .limit(1)
    ).first()
    if latest is not None:
        status, updated_at = latest
        if status == RUN_RUNNING and moment - updated_at < ABANDONED_AFTER:
            return REASON_RUNNING
        return None
    positions = session.execute(
        select(func.count())
        .select_from(SyncState)
        .where(
            SyncState.source_name == SOURCE_SERVICENOW,
            SyncState.source_table.in_(MIRROR_TABLES),
            SyncState.last_successful_watermark.is_not(None),
        )
    ).scalar_one()
    return None if positions else REASON_NOT_BEGUN


def waiting_reason(
    session_factory: sessionmaker[Session], instance: str, *, now: datetime | None = None
) -> str | None:
    """Why the hourly rounds wait for the first sync, or None when they do not."""
    try:
        with session_factory() as session:
            reason = reason_in(session, instance, now=now)
            session.commit()
            return reason
    except SQLAlchemyError:
        logger.exception("servicenow_general_sync_gate_unanswered", extra={"component": "gate"})
        return None


__all__ = [
    "ABANDONED_AFTER",
    "MIRROR_TABLES",
    "REASON_NOT_BEGUN",
    "REASON_RUNNING",
    "reason_in",
    "waiting_reason",
]
