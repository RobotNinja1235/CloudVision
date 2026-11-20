"""What every read plan shares: the cut-off check, the run record, and the outcome of one table.

A *plan* is one table's request in one round - the hourly feeds, the request-variables read, the
Urgent journal read. They differ in what they ask and where the answer goes; they agree on the
rules that make "one request" honest:

* the answer is judged for completeness **before** anything is written (``refuse_incomplete``): it
  must be *shown* to be the whole window - a count equal to the rows, fewer rows than the limit,
  no next page. A short answer is not proof (a limit can be applied before access rules remove
  rows) and neither is an answer without a count;
* the request is claimed in the slot's durable budget before it is sent;
* the run is recorded on ``sync_runs`` (window, requests made, position before and after, why it
  did not advance), so a blocked table is visible and a successful one is provable;
* a failure is not repeated in the round, and the table keeps its position.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.sync import SyncRun
from app.services.servicenow import completeness
from app.services.servicenow.client import RecordsPage
from app.services.sync import audit
from app.services.sync.quiet import QUIET_DEPENDENT
from app.services.sync.results import (
    BLOCKED_CAPACITY,
    INCOMPLETE_RESPONSE,
    STATUS_FAILED,
    STATUS_SUCCEEDED,
)

#: Why a table was not read or not written this round, when it is not a failure of the source.
BASELINE_MISSING = "baseline_missing"
#: The answer did not have the shape the plan asked for (a dot-walked field the account cannot read,
#: a field the instance does not have). Nothing was written and the position did not move.
CAPABILITY_MISSING = "capability_missing"
#: The slot's budget for this table was already claimed by an earlier request.
SLOT_CLAIMED = "slot_claimed"
#: The plan is switched off in the registry.
DISABLED = "disabled"
#: A table the owner asked to be read less often than every round (``kb_category``, weekly) whose
#: turn has not come: not asked, its position stays, and it is not a failure.
NOT_DUE = "not_due"

STATUS_SKIPPED = "skipped"

REASON_UNAVAILABLE = "servicenow_unavailable"
REASON_FORBIDDEN = "servicenow_forbidden"
REASON_FAILED = "feed_failed"


class CutOff(RuntimeError):
    """The one answer is not shown to hold the whole window; nothing was written.

    ``reason`` is why (one of :mod:`app.services.servicenow.completeness`'s ``REASON_*``) and
    ``blockage`` the label the run carries: ``blocked_capacity`` when the window holds more than
    the answer did (a limit to raise), ``incomplete_response`` when the instance's own evidence is
    missing or contradicts the rows (something to look at on the instance).
    """

    def __init__(self, message: str, *, reason: str = completeness.REASON_AT_LIMIT) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def blockage(self) -> str:
        return blockage_for(self.reason)


def blockage_for(reason: str) -> str:
    """The blockage label of an incomplete answer: capacity, or an answer that proves nothing."""
    if reason in (
        completeness.REASON_AT_LIMIT,
        completeness.REASON_COUNT_EXCEEDS_ROWS,
        completeness.REASON_NEXT_LINK,
    ):
        return BLOCKED_CAPACITY
    return INCOMPLETE_RESPONSE


class CapabilityMissing(RuntimeError):
    """The answer is not the shape the plan asked for; nothing was written.

    A dot-walked path the account cannot read, a field the instance does not have, a condition it
    quietly ignored: each shows up as a row without the key that was asked for. The plan refuses
    such an answer whole rather than store the part that happens to be there.
    """


@dataclass
class PlanTableResult:
    """The outcome of one table in one round, in the same words for every plan."""

    table: str
    status: str = STATUS_SUCCEEDED
    #: ``blocked_capacity`` / ``incomplete_response`` / ``baseline_missing`` /
    #: ``capability_missing`` / ``slot_claimed`` / ``disabled`` when that is why nothing was
    #: written.
    blockage: str | None = None
    requests: int = 0
    received: int = 0
    written: int = 0
    window_from: datetime | None = None
    window_to: datetime | None = None
    position_before: Any = None
    position_after: Any = None
    run_id: int | None = None
    error_summary: str | None = None
    #: ``servicenow_unavailable`` / ``servicenow_forbidden`` / ``feed_failed`` for a failure.
    reason: str | None = None
    #: Counters a plan wants to report (rows inserted, cleared, ignored ...).
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.status == STATUS_SUCCEEDED

    @property
    def waiting(self) -> bool:
        """Not a failure: the plan did not run because it has nothing to run on yet - or because
        its parent gave it no reason to (``quiet_dependent``: it waits, its position stays) - or
        because its own turn has not come (``not_due``: a weekly read between two weeks)."""
        return self.blockage in (
            BASELINE_MISSING,
            SLOT_CLAIMED,
            DISABLED,
            QUIET_DEPENDENT,
            NOT_DUE,
        )


def refuse_incomplete(
    table: str, page: RecordsPage, limit: int | None, *, require_total: bool = True
) -> completeness.Verdict:
    """Raise :class:`CutOff` unless the one answer is shown to hold the whole window.

    The proof is :func:`app.services.servicenow.completeness.judge`'s, the same for every reader:
    a count equal to the rows, fewer rows than the limit, no next page. An answer that merely
    looks short is not enough - a limit can be applied before access rules remove rows, and an
    instance that sends no count says nothing about what it left out. Returns the verdict of an
    answer that passed (it may carry a caveat when the deployment accepts a missing count).
    """
    verdict = completeness.judge(page, limit=limit, require_total=require_total)
    if verdict.complete:
        return verdict
    assert verdict.reason is not None
    remedy = (
        "narrow the window (the request names no limit: the instance's own page of 10,000 rows "
        "applies)"
        if blockage_for(verdict.reason) == BLOCKED_CAPACITY
        else "look at what the instance sends (X-Total-Count, Link), or decide with "
        "SERVICENOW_SYNC_REQUIRE_TOTAL_COUNT"
    )
    raise CutOff(
        f"{table}: the one answer is not shown to be the whole window - {verdict.detail}. "
        f"Nothing was written and the position did not move; {remedy}.",
        reason=verdict.reason,
    )


def open_run(
    session_factory: sessionmaker[Session],
    *,
    run_type: str,
    table: str,
    window_from: datetime | None,
    window_to: datetime | None,
    metadata: Mapping[str, Any],
) -> int:
    with session_factory() as session:
        run = audit.start_run(
            session,
            run_type=run_type,
            source_table=table,
            watermark_from=window_from,
            watermark_to=window_to,
            metadata=dict(metadata),
        )
        session.commit()
        return run.id


def close_run(
    session_factory: sessionmaker[Session],
    run_id: int,
    status: str,
    *,
    extra: Mapping[str, Any],
    error_summary: str | None = None,
    seen: int = 0,
    inserted: int = 0,
    updated: int = 0,
) -> None:
    """Close a run on its own transaction (the failure paths; success closes inside its commit)."""
    with session_factory() as session:
        run = session.execute(select(SyncRun).where(SyncRun.id == run_id)).scalar_one()
        finish_in_session(
            run,
            status,
            extra=extra,
            error_summary=error_summary,
            seen=seen,
            inserted=inserted,
            updated=updated,
        )
        session.commit()


def finish_in_session(
    run: SyncRun,
    status: str,
    *,
    extra: Mapping[str, Any],
    error_summary: str | None = None,
    seen: int = 0,
    inserted: int = 0,
    updated: int = 0,
) -> None:
    run.extra = {**(run.extra or {}), **extra}
    audit.update_run_counts(run, seen=seen, inserted=inserted, updated=updated)
    audit.finish_run(run, status, error_summary=error_summary)


__all__ = [
    "BASELINE_MISSING",
    "BLOCKED_CAPACITY",
    "CAPABILITY_MISSING",
    "DISABLED",
    "NOT_DUE",
    "REASON_FAILED",
    "REASON_FORBIDDEN",
    "REASON_UNAVAILABLE",
    "SLOT_CLAIMED",
    "STATUS_FAILED",
    "STATUS_SKIPPED",
    "STATUS_SUCCEEDED",
    "CapabilityMissing",
    "CutOff",
    "INCOMPLETE_RESPONSE",
    "PlanTableResult",
    "blockage_for",
    "close_run",
    "finish_in_session",
    "open_run",
    "refuse_incomplete",
]
