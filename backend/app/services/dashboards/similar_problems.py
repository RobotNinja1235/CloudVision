"""Were there similar problems lately? - answered when asked, never stored.

The question the coordination meeting asks of an activity (``activity_coordination.similar``), asked
of a fault: is this the first time this kind of thing has happened to this service, or the second
in a month? The answer is a question about the mirror, so it is asked of the mirror and nothing is
written - a stored flag would be a second copy of a fact the mirror already holds, and it would go
stale the moment a problem was edited or classified again.

**Similar** is deliberately narrow and easy to say aloud: another problem on the **same service**
(the form's Service, ``cmdb_ci``) with the **same nature** (``מהות התקלה`` - the model's
classification, never a ServiceNow field), whose start falls in the window below. A problem starts
when its fault began (``work_start``), or - where the instance has no such moment - when it was
opened: the same moment the dashboards draw it at.

**Lately** is the two calendar months that end where the problem begins (the same window an
activity gets, and from the same function, so "two months" has one meaning). For a problem that has
not started yet they end *now*, and a later problem is never a precedent.

**It cannot be answered** for a problem with no service, no nature yet or no start, and says so
rather than answering "no": *no similar problems* and *nothing to compare by* are different
statements.

One statement, at most :data:`MAX_SIMILAR` rows (the newest) and the exact count of all of them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.record_facts import RecordClassification
from app.models.record_taxonomy import TASK_PROBLEM_NATURE
from app.models.servicenow import PROBLEM_TABLE, Problem
from app.services.activity_coordination.similar import LOOKBACK_MONTHS, MAX_SIMILAR, window_for
from app.services.analytics.common import team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    LADDER_PROBLEM,
    PROBLEM_STAGES,
    stage_key,
    stage_of,
)
from app.services.servicenow import vocabulary
from app.services.servicenow.visibility import visible_records

STATE_FOUND = "found"
STATE_NONE = "none"
STATE_UNKNOWN = "unknown"

REASON_NO_SERVICE = "no_service"
REASON_NO_NATURE = "no_nature"
REASON_NO_START = "no_start"

#: When a problem began: its fault's start, else the day it was opened.
started_expression = func.coalesce(Problem.work_start, Problem.opened_at)


def reference_id(value: Any) -> str | None:
    """The identity a stored reference holds (``{"value": id, "label": name}`` or the bare id)."""
    if isinstance(value, dict):
        value = value.get("value")
    text = str(value).strip() if value is not None else ""
    return text or None


def service_id_of(row: Problem) -> str | None:
    """A problem's service by identity: the form's ``cmdb_ci``, else the legacy column."""
    held = (getattr(row, "attributes", None) or {}).get("service")
    return reference_id(held) or reference_id(row.business_service)


def service_id_expression() -> Any:
    """The same identity, as SQL, for every problem: what two problems are compared by.

    A stored reference is an object with a ``value`` (the identity) or, from an older read, the bare
    identity as text; anything else is nothing. A problem that holds none falls back to the column
    the older mapping filled.
    """
    stored = Problem.attributes["service"]
    kind = func.jsonb_typeof(stored)
    held = case(
        (kind == "object", stored["value"].astext),
        (kind == "string", stored.astext),
        else_=None,
    )
    return func.coalesce(func.nullif(func.btrim(held), ""), Problem.business_service)


def _unknown(reason: str) -> dict[str, Any]:
    return {
        "state": STATE_UNKNOWN,
        "reason": reason,
        "window_start": None,
        "window_end": None,
        "total": 0,
        "items": [],
    }


def read_similar(
    session: Session,
    *,
    problem_id: str,
    service_id: str | None,
    nature: str | None,
    started: datetime | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The similar problems of one problem: the newest first, and how many there are in all."""
    if service_id is None:
        return _unknown(REASON_NO_SERVICE)
    if nature is None:
        return _unknown(REASON_NO_NATURE)
    if started is None:
        return _unknown(REASON_NO_START)

    moment = (now or datetime.now(UTC)).astimezone(UTC)
    low, high = window_for(started, moment, ZoneInfo(get_settings().app_timezone))

    chosen = (
        select(RecordClassification.source_sys_id, RecordClassification.label)
        .where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
        .subquery("chosen")
    )
    rows = session.execute(
        select(
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.state,
            started_expression.label("started"),
            func.count().over().label("total"),
        )
        .join(chosen, chosen.c.source_sys_id == Problem.sys_id)
        .where(
            chosen.c.label == nature,
            service_id_expression() == service_id,
            Problem.sys_id != problem_id,
            started_expression >= low,
            started_expression < high,
            # A problem the page does not show is never offered as a precedent.
            *visible_records(vocabulary.PROBLEM, Problem.state),
        )
        .order_by(started_expression.desc(), Problem.sys_id)
        .limit(MAX_SIMILAR)
    ).all()

    resolution = team_resolution(session)
    items: list[dict[str, Any]] = []
    for row in rows:
        stage = stage_of(PROBLEM_STAGES, stage_key(LADDER_PROBLEM, row.state))
        items.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "started_at": row.started.isoformat() if row.started is not None else None,
                "status_key": stage.key if stage else None,
                "status_label": stage.label if stage else None,
            }
        )
    return {
        "state": STATE_FOUND if items else STATE_NONE,
        "reason": None,
        "window_start": low.isoformat(),
        "window_end": high.isoformat(),
        "total": int(rows[0].total) if rows else 0,
        "items": items,
    }


__all__ = [
    "LOOKBACK_MONTHS",
    "MAX_SIMILAR",
    "REASON_NO_NATURE",
    "REASON_NO_SERVICE",
    "REASON_NO_START",
    "STATE_FOUND",
    "STATE_NONE",
    "STATE_UNKNOWN",
    "read_similar",
    "reference_id",
    "service_id_expression",
    "service_id_of",
]
