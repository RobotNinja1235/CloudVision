"""The Problems dashboard, computed in PostgreSQL.

The population is the problems **opened** in the selected range, narrowed by team. A problem is
either being investigated or resolved - the two stages on the rail, read from
``problem.state`` - and each duration panel is about one of them. There is no Impact
filter: nothing on a problem says one.

**Time to resolution** is the end minus the opening (``work_end - work_start``, else
``resolved_at - opened_at``) over the problems whose status is *resolved*: completed work,
measured between two recorded moments. A resolved problem the instance recorded no resolution
time for is in the population and out of the average.

**Age in investigation** is how long the problems still being investigated have been open: the
time since ``work_start``, read from the database clock in the same statement as everything else.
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
from app.services.dashboards import search_filters as filters
from app.services.dashboards.vocabulary import (
    LADDER_PROBLEM,
    PROBLEM_INVESTIGATING,
    PROBLEM_RESOLVED,
    PROBLEM_STAGES,
    stage_clause,
    stage_key,
    stage_of,
)
from app.services.servicenow import vocabulary
from app.services.servicenow.visibility import visible_records

#: A problem is opened when its fault began and closed when its work ended: ``work_start`` and
#: ``work_end`` (the owner, 2026-10-20). A problem the instance holds no such date for is dated by
#: the record's own ``opened_at`` / ``resolved_at`` instead - the development instance's standard
#: problems have none, and a page that dropped them would show a fraction of its problems and of
#: its teams. Where the instance has the date, it is always the one used.
OPENED = func.coalesce(Problem.work_start, Problem.opened_at)
ENDED = func.coalesce(Problem.work_end, Problem.resolved_at)


def _stage_of(state: object) -> Any:
    return stage_of(PROBLEM_STAGES, stage_key(LADDER_PROBLEM, state))


def _state_words(state: object) -> str | None:
    """A state with no stage on this page, in the instance's words (or its number)."""
    if state is None:
        return None
    return vocabulary.state_label("problem", state) or str(state)


def _scope(range_: TimeRange, team: str | None) -> list[Any]:
    return [
        *range_.applies_to(OPENED),
        *team_filter(Problem.assignment_group, team),
        *visible_records(vocabulary.PROBLEM, Problem.state),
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
            **common.state_fields(
                stages=PROBLEM_STAGES, ladder=LADDER_PROBLEM, table="problem", state=row.state
            ),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": None,
            "impact_label": None,
            "date": row.work_start.isoformat() if row.work_start is not None else None,
        }

    return common.status_page(
        session,
        source=Problem.__table__,
        where=_scope(range_, team),
        status_column=Problem.state,
        ladder=LADDER_PROBLEM,
        stages=PROBLEM_STAGES,
        status_key=status,
        columns=[
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.state,
            OPENED.label("work_start"),
        ],
        order_by=[OPENED.desc().nullslast(), Problem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )


def _nature_column() -> Any:
    """The nature a model chose for each problem - only an answer it was sure of - or NULL."""
    return (
        select(RecordClassification.label)
        .where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.source_sys_id == Problem.sys_id,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
        .scalar_subquery()
    )


def search_fields() -> tuple[filters.Field, ...]:
    """What the problems list can be filtered and ordered by, in the words of the Problems page."""
    description = getattr(Problem, vocabulary.problem_description_column())
    return (
        filters.Field("number", "מספר", filters.TEXT, Problem.number),
        filters.Field("name", "שם", filters.TEXT, Problem.short_description),
        filters.Field(
            "status",
            "סטטוס",
            filters.CHOICE,
            Problem.state,
            options=lambda session: filters.stage_options(PROBLEM_STAGES),
            chosen=filters.stage_chosen(Problem.state, LADDER_PROBLEM),
            sort=filters.stage_order(Problem.state, LADDER_PROBLEM, PROBLEM_STAGES),
            text_valued=False,
        ),
        filters.Field(
            "team",
            "צוות",
            filters.CHOICE,
            Problem.assignment_group,
            options=lambda session: filters.group_options(session, Problem.assignment_group),
            sort=filters.group_name(Problem.assignment_group),
        ),
        filters.Field(
            "service",
            "שירות",
            filters.CHOICE,
            Problem.business_service,
            options=lambda session: filters.service_options(session, Problem.business_service),
            sort=filters.service_name(Problem.business_service),
        ),
        filters.Field(
            "nature",
            "מהות התקלה",
            filters.CHOICE,
            _nature_column(),
            options=lambda session: [
                filters.Option(label.key, label.label) for label in PROBLEM_NATURES
            ],
            text_valued=False,
        ),
        filters.Field("opened", "נפתח בתאריך", filters.DATE, OPENED),
        filters.Field("ended", "הסתיים בתאריך", filters.DATE, ENDED),
        filters.Field("description", "תיאור", filters.TEXT, description),
    )


def search(
    session: Session,
    query: str | None,
    *,
    offset: int = 0,
    limit: int = 10,
    conditions: tuple[filters.Condition, ...] = (),
    match: str = "all",
    sort: filters.Sort | None = None,
) -> dict[str, Any]:
    """Every problem the page can show, newest first, narrowed by the words typed, by the
    conditions of ``search_fields`` and ordered by a column when the reader pressed one."""
    fields = search_fields()

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        return {
            **common.team_fields(row.assignment_group, resolution),
            **common.state_fields(
                stages=PROBLEM_STAGES, ladder=LADDER_PROBLEM, table="problem", state=row.state
            ),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": None,
            "impact_label": None,
            "date": row.work_start.isoformat() if row.work_start is not None else None,
        }

    return common.records_page(
        session,
        source=Problem.__table__,
        where=[
            *visible_records(vocabulary.PROBLEM, Problem.state),
            *common.search_clauses(
                common.search_words(query),
                text_columns=[Problem.number, Problem.short_description],
                service_column=None,
                group_column=Problem.assignment_group,
                state_column=Problem.state,
                ladder=LADDER_PROBLEM,
                stages=PROBLEM_STAGES,
            ),
            *filters.build(fields, conditions, match=match),
        ],
        columns=[
            Problem.sys_id,
            Problem.number,
            Problem.short_description,
            Problem.assignment_group,
            Problem.state,
            OPENED.label("work_start"),
        ],
        order_by=filters.order_clauses(fields, sort, [Problem.sys_id.asc()])
        or [OPENED.desc().nullslast(), Problem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )


def board(session: Session, range_: TimeRange, *, team: str | None) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=Problem.__table__,
        status=Problem.state,
        ladder=LADDER_PROBLEM,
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
            OPENED.label("work_start"),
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
            "opened_at": row.work_start.isoformat(),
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
        where=[
            *_scope(range_, team),
            stage_clause(Problem.state, LADDER_PROBLEM, PROBLEM_RESOLVED),
        ],
        measured=common.non_negative_seconds(ENDED, OPENED),
        ended=ENDED,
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
        where=[
            *_scope(range_, team),
            stage_clause(Problem.state, LADDER_PROBLEM, PROBLEM_INVESTIGATING),
        ],
        measured=common.non_negative_seconds(func.statement_timestamp(), OPENED),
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
        where.append(stage_clause(Problem.state, LADDER_PROBLEM, PROBLEM_RESOLVED))
        measured = common.non_negative_seconds(ENDED, OPENED)
        where.append(measured.isnot(None))
    elif panel == PANEL_INVESTIGATION:
        where.append(stage_clause(Problem.state, LADDER_PROBLEM, PROBLEM_INVESTIGATING))
        measured = common.non_negative_seconds(func.statement_timestamp(), OPENED)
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
            "date": row.work_start.isoformat() if row.work_start is not None else None,
            "state_key": stage.key if (stage := _stage_of(row.state)) else None,
            "state_label": stage.label if stage else _state_words(row.state),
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
            Problem.state,
            OPENED.label("work_start"),
            measured.label("duration"),
            (chosen.c.label if chosen is not None else null()).label("nature"),
        ],
        order_by=[
            (measured.desc() if panel != PANEL_NATURE else OPENED.desc().nullslast()),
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
