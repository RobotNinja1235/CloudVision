"""The Problems dashboard, computed in PostgreSQL.

The population is the problems **opened** in the selected range, narrowed by team. A problem is
either being investigated or resolved - the two stages on the rail, read from
``problem.u_new_status`` - and each duration panel is about one of them. There is no Impact
filter: nothing on a problem says one.

**Time to resolution** is ``resolved_at - opened_at`` over the problems whose status is
*resolved*: completed work, measured between two recorded moments. A resolved problem the
instance recorded no resolution time for is in the population and out of the average.

**Age in investigation** is how long the problems still being investigated have been open: the
time since ``opened_at``, read from the database clock in the same statement as everything else.
It is a running age, not a completed duration, and the panel's words say so. The instance records
no moment an investigation began, so the age is of the *problem*, from when it was opened.

**The nature of a problem** reads a model's choice from ``record_classifications``. A problem no
model has classified is counted in ``unclassified_count`` and drawn in no bar; it is never filed
under ``אחר``, which is a category the model chooses, not a place to put what has not been read.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, null, select
from sqlalchemy.orm import Session

from app.models.record_facts import RecordClassification
from app.models.record_taxonomy import PROBLEM_NATURES, TASK_PROBLEM_NATURE
from app.models.servicenow import PROBLEM_TABLE, Problem
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    PROBLEM_INVESTIGATING,
    PROBLEM_RESOLVED,
    PROBLEM_STAGES,
)


def _scope(range_: TimeRange, team: str | None) -> list[Any]:
    return [
        *range_.applies_to(Problem.opened_at),
        *team_filter(Problem.assignment_group, team),
    ]


def records(
    session: Session,
    range_: TimeRange,
    *,
    status: str,
    team: str | None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The problems in one stage of the rail, newest first."""

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": None,
            "impact_label": None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
        }

    return common.status_page(
        session,
        source=Problem.__table__,
        where=_scope(range_, team),
        status_column=Problem.u_new_status,
        stages=PROBLEM_STAGES,
        status_key=status,
        columns=[
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.opened_at,
        ],
        order_by=[Problem.opened_at.desc().nullslast(), Problem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )


def board(session: Session, range_: TimeRange, *, team: str | None) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=Problem.__table__,
        status=Problem.u_new_status,
        where=_scope(range_, team),
        stages=PROBLEM_STAGES,
    )


def _records(
    session: Session, *, where: list[Any], measured: Any, ended: Any, limit: int
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.opened_at,
            ended.label("ended_at"),
            measured.label("duration"),
        )
        .where(*where, measured.isnot(None))
        .order_by(measured.desc(), Problem.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()

    resolution = team_resolution(session)
    return [
        {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": None,
            "impact_label": None,
            "opened_at": row.opened_at.isoformat(),
            "ended_at": row.ended_at.isoformat() if row.ended_at is not None else None,
            "duration_seconds": float(row.duration),
        }
        for row in rows
    ]


def _duration_panel(
    session: Session, *, where: list[Any], measured: Any, ended: Any, limit: int
) -> dict[str, Any]:
    source = Problem.__table__
    return {
        "teams": common.team_averages(
            session, source=source, group=Problem.assignment_group, measured=measured, where=where
        ),
        "records": _records(session, where=where, measured=measured, ended=ended, limit=limit),
        "measured_count": common.measured_count(
            session, source=source, measured=measured, where=where
        ),
        "population_count": common.population_count(session, source=source, where=where),
    }


def resolution_duration(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """Opening to resolution, by team, over the problems that are resolved."""
    return _duration_panel(
        session,
        where=[*_scope(range_, team), Problem.u_new_status == PROBLEM_RESOLVED],
        measured=common.non_negative_seconds(Problem.resolved_at, Problem.opened_at),
        ended=Problem.resolved_at,
        limit=limit,
    )


def investigation_age(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """How long the problems still under investigation have been open, by team."""
    return _duration_panel(
        session,
        where=[*_scope(range_, team), Problem.u_new_status == PROBLEM_INVESTIGATING],
        measured=common.non_negative_seconds(func.statement_timestamp(), Problem.opened_at),
        ended=null(),
        limit=limit,
    )


PANEL_RESOLUTION = "resolution"
PANEL_INVESTIGATION = "investigation"
PANEL_NATURE = "nature"
PANEL_LABELS = {
    PANEL_RESOLUTION: "Resolution time",
    PANEL_INVESTIGATION: "Age in investigation",
    PANEL_NATURE: "Nature",
}


def _chosen_nature() -> Any:
    return (
        select(RecordClassification.source_sys_id, RecordClassification.label)
        .where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
        .subquery("chosen")
    )


def bar_records(
    session: Session,
    range_: TimeRange,
    *,
    panel: str,
    group: str | None,
    nature_key: str | None,
    team: str | None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The problems behind one team's bar - or one nature segment of it - on a Problems chart.

    The chart's own predicate each time. A duration chart takes its stage and a measurable
    duration; the nature chart takes the classified problems, narrowed by the segment's nature
    when one was clicked. The total is the bar's (or segment's) own number.
    """
    where = _scope(range_, team)
    source: Any = Problem.__table__
    chosen = None
    if panel == PANEL_RESOLUTION:
        where.append(Problem.u_new_status == PROBLEM_RESOLVED)
        measured = common.non_negative_seconds(Problem.resolved_at, Problem.opened_at)
        where.append(measured.isnot(None))
    elif panel == PANEL_INVESTIGATION:
        where.append(Problem.u_new_status == PROBLEM_INVESTIGATING)
        measured = common.non_negative_seconds(func.statement_timestamp(), Problem.opened_at)
        where.append(measured.isnot(None))
    elif panel == PANEL_NATURE:
        measured = null()
        chosen = _chosen_nature()
        source = Problem.__table__.outerjoin(chosen, chosen.c.source_sys_id == Problem.sys_id)
        where.append(chosen.c.label.isnot(None))
        if nature_key:
            where.append(chosen.c.label == nature_key)
    else:
        raise ValueError(f"unknown panel {panel!r}")
    where.extend(common.group_clause(Problem.assignment_group, group))

    labels = {value.key: value.label for value in PROBLEM_NATURES}

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "duration_seconds": float(row.duration) if row.duration is not None else None,
            "nature_label": labels.get(row.nature) if row.nature is not None else None,
        }

    page = common.records_page(
        session,
        source=source,
        where=where,
        columns=[
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.opened_at,
            measured.label("duration"),
            (chosen.c.label if chosen is not None else null()).label("nature"),
        ],
        order_by=[
            (measured.desc() if panel != PANEL_NATURE else Problem.opened_at.desc().nullslast()),
            Problem.sys_id.asc(),
        ],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )
    return {"status_key": panel, "status_label": PANEL_LABELS[panel], **page}


def nature(session: Session, range_: TimeRange, *, team: str | None) -> dict[str, Any]:
    """What kind of fault the period's problems were, by team."""
    chosen = (
        select(RecordClassification.source_sys_id, RecordClassification.label)
        .where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
        .subquery("chosen")
    )
    source = Problem.__table__.outerjoin(chosen, chosen.c.source_sys_id == Problem.sys_id)
    rows = session.execute(
        select(Problem.assignment_group, chosen.c.label, func.count().label("count"))
        .select_from(source)
        .where(*_scope(range_, team))
        .group_by(Problem.assignment_group, chosen.c.label)
    ).all()

    resolution = team_resolution(session)
    by_team: dict[str | None, dict[str, int]] = {}
    unclassified = 0
    for group, label, count in rows:
        if label is None:
            unclassified += int(count)
            continue
        by_team.setdefault(group, {})[label] = int(count)

    labels = {value.key: value.label for value in PROBLEM_NATURES}
    order = [value.key for value in PROBLEM_NATURES]
    totals = {key: sum(counts.get(key, 0) for counts in by_team.values()) for key in order}

    teams = [
        {
            **common.team_fields(group, resolution),
            "total": sum(counts.values()),
            "natures": [
                {"key": key, "label": labels[key], "count": counts[key]}
                for key in order
                if counts.get(key)
            ],
        }
        for group, counts in by_team.items()
    ]
    teams.sort(key=lambda t: (-t["total"], t["team_id"] or ""))
    return {
        "natures": [
            {"key": key, "label": labels[key], "count": totals[key]} for key in order if totals[key]
        ],
        "teams": teams,
        "classified_count": sum(totals.values()),
        "unclassified_count": unclassified,
    }


__all__ = [
    "bar_records",
    "board",
    "investigation_age",
    "nature",
    "records",
    "resolution_duration",
]
