"""Is what CloudVision shows in step with ServiceNow - said once, for the whole page (2026-11-07).

The owner asked that a system which stopped for a while and came back says so: a notice, on every
page, that it is **not synchronised**, until the first round after the gap has been read. This is
the verdict behind that notice. It reads what is already stored and asks nobody, so the API can say
it when the instance, or the scheduler, is exactly what is down.

**What it looks at.** The mirror's tables (:mod:`app.services.sync.status`: when each last finished
a run successfully, against the delayed and stale limits of the deployment) and the activity cycle
(:mod:`app.services.activity_children.freshness`: when it last completed). A dependent read that
waited on purpose (:mod:`app.services.sync.quiet`) is not a fault: its cycle still completes every
hour, and the cycle is what is judged.

**What the notice says.** That the data may be behind; since when it is surely current (the
*oldest* last success: one source behind is enough); how many rounds were missed; when the next
round runs; and from where it will read - the oldest stored position, never "an hour back from
now". That is the whole of the catch-up and it needs no button: every read is a window from a
stored position to the round's moment, the schedule fires once on its grid after a gap
(``coalesce``) and a table is asked once per slot, so nothing is asked twice and nothing between
the position and now is missed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.activity_children import freshness as children_freshness
from app.services.servicenow.models import LogicalDataset
from app.services.sync import freshness as limits
from app.services.sync import status as mirror_status

STATE_OK = "ok"
STATE_DELAYED = "delayed"
STATE_OUT_OF_SYNC = "out_of_sync"
STATE_NEVER = "never_synced"
STATE_NOT_CONFIGURED = "not_configured"

#: Where a problem comes from, besides a mirrored table's own name.
SOURCE_ACTIVITY_CYCLE = "activity_children"

#: A round that is a few minutes late is not a missed round.
ROUND_GRACE = timedelta(minutes=10)


@dataclass(frozen=True)
class Problem:
    """One source that is behind: a table of the mirror, or the activity cycle."""

    source: str
    #: ``delayed``, ``stale`` or ``never_synced`` (the words of :mod:`.freshness`).
    freshness: str
    last_success_at: datetime | None
    #: How the latest run ended (``failed``, ``partial`` ...), when it did not succeed.
    last_status: str | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class SyncHealth:
    state: str
    generated_at: datetime
    interval_minutes: int
    #: The moment up to which everything is surely current: the *oldest* last success of any source.
    last_success_at: datetime | None = None
    behind_minutes: int | None = None
    #: How many rounds should have completed since and did not.
    missed_rounds: int = 0
    next_round_at: datetime | None = None
    #: Where the next read of the sources that are behind starts (the oldest stored position).
    resumes_from: datetime | None = None
    problems: list[Problem] = field(default_factory=list)


def _worst(words: list[str]) -> str:
    """The most serious of the freshness words, as the state of the whole."""
    if limits.NEVER_SYNCED in words:
        return STATE_NEVER
    if limits.STALE in words:
        return STATE_OUT_OF_SYNC
    if limits.DELAYED in words:
        return STATE_DELAYED
    return STATE_OK


def missed_rounds(last_success_at: datetime | None, now: datetime, interval_minutes: int) -> int:
    """How many whole rounds have fallen due since ``last_success_at`` without one completing.

    A round that is a few minutes late (``ROUND_GRACE``) has not been missed: the first one is
    counted once an interval and the grace have passed since the last success.
    """
    if last_success_at is None or interval_minutes < 1:
        return 0
    behind = now - last_success_at - ROUND_GRACE
    if behind <= timedelta(0):
        return 0
    return int(behind / timedelta(minutes=interval_minutes))


def build_sync_health(
    session: Session,
    settings: Settings,
    *,
    now: datetime,
    source_tables: dict[LogicalDataset, str],
    next_round_at: datetime | None,
) -> SyncHealth:
    """The verdict, from what is stored. ``source_tables`` is the mapped table of each dataset."""
    interval = settings.servicenow_sync_interval_minutes
    thresholds = limits.FreshnessThresholds(
        delayed_after_minutes=settings.servicenow_sync_delayed_after_minutes,
        stale_after_minutes=settings.servicenow_sync_stale_after_minutes,
    )
    report = mirror_status.build_servicenow_sync_status(
        session,
        now=now,
        source_tables=source_tables,
        interval_minutes=interval,
        overlap_seconds=settings.servicenow_sync_overlap_seconds,
        thresholds=thresholds,
    )

    problems: list[Problem] = []
    words: list[str] = []
    successes: list[datetime] = []
    positions: list[datetime] = []
    for table in report.tables:
        words.append(table.freshness)
        if table.last_successful_sync_at is not None:
            successes.append(table.last_successful_sync_at)
        if table.freshness == limits.FRESH:
            continue
        if table.last_successful_watermark is not None:
            positions.append(table.last_successful_watermark)
        run = table.last_run
        failed = run is not None and run.status != "succeeded"
        problems.append(
            Problem(
                source=table.source_table,
                freshness=table.freshness,
                last_success_at=table.last_successful_sync_at,
                last_status=run.status if failed and run else None,
                last_error=run.error_summary if failed and run else None,
            )
        )

    if settings.activity_children_sync_enabled:
        cycle = children_freshness.read_freshness(session, settings, now=now)
        if cycle.children_checked_at is not None:
            word = limits.classify_freshness(cycle.children_checked_at, now, thresholds)
            words.append(word)
            successes.append(cycle.children_checked_at)
            if word != limits.FRESH:
                problems.append(
                    Problem(
                        source=SOURCE_ACTIVITY_CYCLE,
                        freshness=word,
                        last_success_at=cycle.children_checked_at,
                        last_status="failed" if cycle.last_error else None,
                        last_error=cycle.last_error,
                    )
                )

    if not words:
        # Nothing has ever been mapped or read: a deployment without a source, not a sync fault.
        return SyncHealth(
            state=STATE_NOT_CONFIGURED,
            generated_at=now,
            interval_minutes=interval,
            next_round_at=next_round_at,
        )

    state = _worst(words)
    last_success = min(successes) if successes else None
    behind = (
        None if last_success is None else max(0, int((now - last_success).total_seconds() // 60))
    )
    return SyncHealth(
        state=state,
        generated_at=now,
        interval_minutes=interval,
        last_success_at=last_success,
        behind_minutes=behind,
        missed_rounds=missed_rounds(last_success, now, interval) if state != STATE_OK else 0,
        next_round_at=next_round_at,
        resumes_from=min(positions) if positions else None,
        problems=problems,
    )


__all__ = [
    "ROUND_GRACE",
    "SOURCE_ACTIVITY_CYCLE",
    "STATE_DELAYED",
    "STATE_NEVER",
    "STATE_NOT_CONFIGURED",
    "STATE_OK",
    "STATE_OUT_OF_SYNC",
    "Problem",
    "SyncHealth",
    "build_sync_health",
    "missed_rounds",
]
