"""How current the copy is, said honestly.

A record read from PostgreSQL is as old as the last synchronisation that wrote it,
and the page must not present it as "now". Three different moments are kept apart,
because they mean different things:

* **published** - when *this activity's* related data was last read whole and
  written (``activity_child_state.synced_at``);
* **checked** - when the last cycle completed, for the Change mirror and for the
  related data: the copy was compared with the source then, and nothing newer was
  there. A record is *fresh* when a cycle completed recently, even if the record
  itself did not change since;
* **reconciled** - when the nightly comparison last completed. Until it has run, a
  row ServiceNow *deleted* is not necessarily gone from the copy, and "checked a
  minute ago" does not say that it is.

``sys_updated_on`` is a fact about the source's row, never about the copy's age, and
is not used for any of these.

A failure is reported as what it is - the last run that did not succeed, after the
last that did - and the state becomes ``stale`` once no cycle has completed for the
configured time. ``unknown`` is "no cycle has ever completed": the copy was never
checked, which is not the same as being out of date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.common import SOURCE_SERVICENOW
from app.models.sync import SyncRun
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.sync import audit

FRESH = "fresh"
STALE = "stale"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Freshness:
    state: str
    mirror_checked_at: datetime | None
    children_checked_at: datetime | None
    reconciled_at: datetime | None
    stale_after_minutes: int
    #: The last run that failed after the last success of its kind, in a few words.
    last_error: str | None
    #: The streams that failed in the *latest* cycle, when it did not succeed: their
    #: data may be behind the others'. Empty after a clean cycle.
    failed_streams: tuple[str, ...] = ()


def _last_success(session: Session, *, source: str, run_type: str, whole: bool) -> datetime | None:
    statement = select(func.max(SyncRun.finished_at)).where(
        SyncRun.source_name == source,
        SyncRun.run_type == run_type,
        SyncRun.status == audit.STATUS_SUCCEEDED,
    )
    if whole:
        # A cycle's own row, not one table's.
        statement = statement.where(SyncRun.source_table.is_(None))
    return session.execute(statement).scalar_one()


def _last_problem(session: Session, since: datetime | None) -> str | None:
    statement = (
        select(SyncRun.error_summary)
        .where(
            SyncRun.source_name == SOURCE_NAME,
            SyncRun.status.in_([audit.STATUS_FAILED, audit.STATUS_PARTIAL]),
            SyncRun.error_summary.is_not(None),
        )
        .order_by(SyncRun.started_at.desc())
        .limit(1)
    )
    if since is not None:
        statement = statement.where(SyncRun.started_at > since)
    summary = session.execute(statement).scalar_one_or_none()
    return None if summary is None else summary[:300]


def _failed_streams(session: Session) -> tuple[str, ...]:
    latest = session.execute(
        select(SyncRun)
        .where(SyncRun.source_name == SOURCE_NAME, SyncRun.run_type == "activity_children_sync")
        .order_by(SyncRun.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None or latest.status == audit.STATUS_SUCCEEDED:
        return ()
    streams = (latest.extra or {}).get("streams") or []
    return tuple(s["stream"] for s in streams if s.get("status") == "failed")


def read_freshness(
    session: Session, settings: Settings, *, now: datetime | None = None
) -> Freshness:
    moment = now or datetime.now(UTC)
    mirror = _last_success(
        session, source=SOURCE_SERVICENOW, run_type="incremental_sync", whole=True
    )
    children = _last_success(
        session, source=SOURCE_NAME, run_type="activity_children_sync", whole=False
    )
    reconciled = _last_success(
        session, source=SOURCE_NAME, run_type="activity_children_reconcile", whole=False
    )
    limit = timedelta(minutes=settings.activity_children_stale_after_minutes)
    if children is None:
        state = UNKNOWN
    elif moment - children > limit:
        state = STALE
    else:
        state = FRESH
    return Freshness(
        state=state,
        mirror_checked_at=mirror,
        children_checked_at=children,
        reconciled_at=reconciled,
        stale_after_minutes=settings.activity_children_stale_after_minutes,
        last_error=_last_problem(session, children),
        failed_streams=_failed_streams(session),
    )


__all__ = ["FRESH", "STALE", "UNKNOWN", "Freshness", "read_freshness"]
