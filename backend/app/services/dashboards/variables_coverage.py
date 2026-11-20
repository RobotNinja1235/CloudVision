"""Can the form a request's dialog shows be believed as it is?

An empty "form fields" section means one of two very different things: the request's form has no
answers worth showing, or the form was never read. The hourly plan reads the catalogue variables
only from a **baseline** it was given (an operator says where its coverage starts), and only as far
as its last complete answer; a request older than the baseline, newer than what has been read, or
read while the instance's answer was blocked can have a form the dialog does not hold. Showing
nothing for all of them is the quiet way to be wrong.

This says which it is, from the database alone (the dialog never reaches ServiceNow):

``covered``
    The plan reads this request's time; what the dialog shows is what the plan holds. An empty
    form here really is empty.
``off``
    Not produced any more (the word stays in the response's vocabulary): with the plan off - the
    variables are asked for by name in the request's own read, since 2026-11-07 - the function
    answers ``None``. There is no second read to doubt, and no note is shown.
``no_baseline``
    The plan has no baseline yet, so it reads nothing (``servicenow_feed --bootstrap`` sets one).
``before_baseline``
    The request was opened before coverage starts: its early answers were never read, so the form
    shown may be missing fields (what changed since is there).
``not_read_yet``
    The request is newer than what the plan has read through; its form arrives in a later round.
``blocked``
    The plan's last attempt did not complete (its answer was cut off, or did not prove it was the
    whole window), so what is held may be behind the instance.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.sync import SyncRun
from app.services.record_facts.feed_source import coverage
from app.services.servicenow.registry import get_registry
from app.services.sync.variables_plan import RUN_TYPE, SOURCE_KEY

PLAN_TABLE = "sc_item_option_mtom"

STATE_COVERED = "covered"
STATE_OFF = "off"
STATE_NO_BASELINE = "no_baseline"
STATE_BEFORE_BASELINE = "before_baseline"
STATE_NOT_READ_YET = "not_read_yet"
STATE_BLOCKED = "blocked"

#: The states in which what the dialog shows is the whole truth about the form.
TRUSTED_STATES = frozenset({STATE_COVERED})


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def variables_coverage(session: Session, *, opened_at: datetime | None) -> dict[str, Any] | None:
    """The state of the variables plan's coverage for a request opened at ``opened_at``.

    ``None`` when the plan is not part of this deployment: since 2026-11-07 the variables
    CloudVision uses ride the request's own read (``variables.<name>`` in the ``sc_req_item``
    request), so there is no second read whose coverage could be doubted, and a note saying that
    "reading the catalogue variables is off" would be false. Nothing is said.
    """
    if not get_registry().source(SOURCE_KEY).enabled:
        return None
    plan = coverage(session, PLAN_TABLE)
    if plan is None:
        return {
            "state": STATE_NO_BASELINE,
            "baseline": None,
            "read_through": None,
            "blockage": None,
        }

    last = session.execute(
        select(SyncRun.status, SyncRun.extra)
        .where(SyncRun.run_type == RUN_TYPE, SyncRun.source_table == PLAN_TABLE)
        .order_by(SyncRun.id.desc())
        .limit(1)
    ).first()
    blockage = None
    if last is not None and last.status == "failed":
        blockage = (last.extra or {}).get("blockage") or "failed"

    if opened_at is not None and opened_at < plan.baseline:
        state = STATE_BEFORE_BASELINE
    elif opened_at is not None and opened_at > plan.read_through:
        state = STATE_NOT_READ_YET
    elif blockage is not None:
        state = STATE_BLOCKED
    else:
        state = STATE_COVERED
    return {
        "state": state,
        "baseline": _iso(plan.baseline),
        "read_through": _iso(plan.read_through),
        "blockage": blockage,
    }


__all__ = [
    "STATE_BEFORE_BASELINE",
    "STATE_BLOCKED",
    "STATE_COVERED",
    "STATE_NOT_READ_YET",
    "STATE_NO_BASELINE",
    "STATE_OFF",
    "TRUSTED_STATES",
    "variables_coverage",
]
