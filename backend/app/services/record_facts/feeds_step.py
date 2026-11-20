"""The step that reads ServiceNow for the record-facts job: the round, once.

It is the only step of the job that reaches ServiceNow. It runs first, so the steps after it find
what the round read; they never ask the instance for anything themselves. The round runs the plans
the registry has on (:mod:`app.services.sync.source_round`): the request variables, the Urgent
tickets' journal, and - only if the owner switches them on - the staged SLA feeds.

How it ends is what the cards say about *why* a figure is missing:

* ``ok`` - every plan ran, or had nothing owed;
* ``disabled`` - nothing could run yet: no plan has a baseline
  (``python -m app.jobs.servicenow_feed --bootstrap``) or each is switched off;
* ``failed`` - ``servicenow_unavailable`` (the instance could not be reached or answered with a
  server error), ``servicenow_forbidden`` (the integration user may not read a table),
  ``feed_blocked_capacity`` (a table's one answer was not shown to be the whole window - it may
  have been cut off, or the instance sent no count to prove it was not; nothing was written for
  it and its position did not move), ``capability_missing`` (the answer was not the shape the plan
  asked for, so none of it was kept) or ``feed_failed``.

A plan that did not run because its slot was already claimed (a start-up right after a round) is not
a failure: its window is covered by the round that holds the claim.
"""

from __future__ import annotations

from collections.abc import Callable

from app.services.record_facts.results import STEP_DISABLED, STEP_FAILED, StepResult
from app.services.servicenow import access
from app.services.sync.feeds import (
    BASELINE_MISSING,
    REASON_FEED_FAILED,
    FeedRunResult,
    FeedSyncService,
    FeedTableResult,
)
from app.services.sync.plan_support import CAPABILITY_MISSING
from app.services.sync.results import ANSWER_BLOCKAGES

STEP = "feeds"

#: The table's one answer was not shown to be the whole window (too large, or no proof it is not).
REASON_FEED_BLOCKED = "feed_blocked_capacity"
REASON_CAPABILITY_MISSING = "capability_missing"


def _reason_of(table: FeedTableResult) -> str:
    if table.blockage in ANSWER_BLOCKAGES:
        return REASON_FEED_BLOCKED
    if table.blockage == CAPABILITY_MISSING:
        return REASON_CAPABILITY_MISSING
    return table.reason or REASON_FEED_FAILED


def as_step_result(run: FeedRunResult) -> StepResult:
    result = StepResult(step=STEP)
    result.considered = run.planned
    result.written = sum(table.written for table in run.tables)
    result.detail.update(
        {
            "round_status": run.status,
            "tables_fetched": run.fetched,
            "http_requests": run.requests,
            "duplicate_request_prevented": run.duplicate_request_prevented,
            "plans": {
                table.table: {
                    "status": table.status,
                    "blockage": table.blockage,
                    "requests": table.requests,
                    "received": table.received,
                    "written": table.written,
                    **table.detail,
                }
                for table in run.tables
            },
        }
    )
    waiting = [t.table for t in run.tables if t.blockage == BASELINE_MISSING]
    broken = [t for t in run.tables if not t.succeeded and not t.waiting]
    if waiting:
        result.detail["baseline_missing"] = waiting
    if broken:
        result.status = STEP_FAILED
        result.reason = _reason_of(broken[0])
        result.detail["not_advanced"] = [f"{t.table}:{t.blockage or t.status}" for t in broken]
    elif run.planned and not any(t.succeeded for t in run.tables):
        # Every plan was waiting (no baseline, a slot already claimed, switched off).
        if waiting and len(waiting) == run.planned:
            result.status = STEP_DISABLED
            result.reason = "feed_baseline_missing"
    return result


def build_step(service: FeedSyncService) -> Callable[[], StepResult]:
    def run() -> StepResult:
        with access.purpose(access.PURPOSE_FEEDS):
            return as_step_result(service.run_round())

    return run


__all__ = [
    "REASON_CAPABILITY_MISSING",
    "REASON_FEED_BLOCKED",
    "STEP",
    "as_step_result",
    "build_step",
]
