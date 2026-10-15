"""The Tickets dashboard, computed in PostgreSQL.

One population for every panel: the tickets **opened** in the selected range, narrowed by team
and by Impact. The rail and both duration panels are views of that same set, so two numbers on
the page can always be compared. Each duration says which of those tickets it is about and how
many of them it could measure.

**Status** is ``incident.u_new_status`` - see :mod:`app.services.dashboards.vocabulary`. It is a
*current* state, not a count of transitions: a ticket that went from new to waiting for the caller
and back to in progress is one ticket, in one place, now.

**Time to first response** is ``u_first_response_at - opened_at`` over the tickets in the
population, where ``u_first_response_at`` is the time the instance itself records for the first
answer (the owner's field, read by the ordinary incident synchronisation). While that is NULL on a
ticket not yet read again since the column was added, the time the record-facts job found in the
journal stands in (see ``FIRST_RESPONSE``); the instance's own time always wins. Only a valid,
non-negative pair counts - zero minutes is a response, a missing time is *no data* and a negative
interval is a fault, and neither of those is counted as zero. The average is per assignment group
identity. Both times are stored as UTC instants and moved to the viewer's zone once, in the
browser. Nothing is inferred from the journal any more (the journal fact is still read by the
record-facts job, and no panel draws it).

**Handling time** is ``closed_at - opened_at`` over the tickets whose status is *closed*: the
completed work. A ticket that is still open has an age, not a handling time, and is not in this
panel; a closed ticket the instance recorded no closing time for is in the population and out of
the average, and the response says how many of each there are.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.record_facts import IncidentFirstResponse
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common, first_response_sla
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    TICKET_CLOSED,
    TICKET_STAGES,
    ticket_impact,
    ticket_impact_filter,
)

#: The ticket's first answer: the instance's own ``u_first_response_at`` - the authority - and,
#: while that is NULL (a record not yet read again since the column was added), the time the
#: record-facts job found in the journal, so the card is not empty merely because the
#: synchronisation has not reached an old ticket. The instance's own time always wins.
FIRST_RESPONSE = func.coalesce(
    Incident.u_first_response_at, IncidentFirstResponse.first_response_at
)
WITH_LEGACY_RESPONSE = Incident.__table__.outerjoin(
    IncidentFirstResponse.__table__,
    IncidentFirstResponse.incident_sys_id == Incident.sys_id,
)


def _scope(range_: TimeRange, team: str | None, impacts: tuple[str, ...]) -> list[Any]:
    return [
        *range_.applies_to(Incident.opened_at),
        *team_filter(Incident.assignment_group, team),
        *ticket_impact_filter(Incident.impact, impacts),
    ]


def board(
    session: Session, range_: TimeRange, *, team: str | None, impacts: tuple[str, ...]
) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=Incident.__table__,
        status=Incident.u_new_status,
        where=_scope(range_, team, impacts),
        stages=TICKET_STAGES,
    )


def records(
    session: Session,
    range_: TimeRange,
    *,
    status: str,
    team: str | None,
    impacts: tuple[str, ...],
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The tickets in one stage of the rail, newest first."""

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = ticket_impact(row.impact)
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "service": services.get(row.business_service),
            "project": row.u_project_name,
            "project_id": row.u_project,
        }

    return common.status_page(
        session,
        source=Incident.__table__,
        where=_scope(range_, team, impacts),
        status_column=Incident.u_new_status,
        stages=TICKET_STAGES,
        status_key=status,
        columns=[
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.opened_at,
            Incident.business_service,
            Incident.u_project,
            Incident.u_project_name,
        ],
        order_by=[Incident.opened_at.desc().nullslast(), Incident.sys_id.asc()],
        to_record=to_record,
        prepare=prepare,
        offset=offset,
        limit=limit,
    )


PANEL_FIRST_RESPONSE = "first_response"
PANEL_HANDLING = "handling"
PANEL_LABELS = {PANEL_FIRST_RESPONSE: "First response", PANEL_HANDLING: "Handling time"}


def bar_records(
    session: Session,
    range_: TimeRange,
    *,
    panel: str,
    group: str | None,
    team: str | None,
    impacts: tuple[str, ...],
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The tickets behind one team's bar of a duration chart - or behind every bar.

    Exactly the chart's own predicate: the page's scope, the panel's own narrowing (closed, for
    handling) and a duration that could be measured, so the total is the bar's ``count``.
    """
    where = _scope(range_, team, impacts)
    source: Any = Incident.__table__
    if panel == PANEL_FIRST_RESPONSE:
        source = WITH_LEGACY_RESPONSE
        measured = common.non_negative_seconds(FIRST_RESPONSE, Incident.opened_at)
    elif panel == PANEL_HANDLING:
        where.append(Incident.u_new_status == TICKET_CLOSED)
        measured = common.non_negative_seconds(Incident.closed_at, Incident.opened_at)
    else:
        raise ValueError(f"unknown panel {panel!r}")
    where = [*where, measured.isnot(None), *common.group_clause(Incident.assignment_group, group)]

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = ticket_impact(row.impact)
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "service": services.get(row.business_service),
            "project": row.u_project_name,
            "project_id": row.u_project,
            "duration_seconds": float(row.duration),
        }

    page = common.records_page(
        session,
        source=source,
        where=where,
        columns=[
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.opened_at,
            Incident.business_service,
            Incident.u_project,
            Incident.u_project_name,
            measured.label("duration"),
        ],
        order_by=[measured.desc(), Incident.sys_id.asc()],
        to_record=to_record,
        prepare=prepare,
        offset=offset,
        limit=limit,
    )
    return {"status_key": panel, "status_label": PANEL_LABELS[panel], **page}


def _records(
    session: Session,
    *,
    source: Any,
    where: list[Any],
    measured: Any,
    ended: Any,
    limit: int,
    sla: bool = False,
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.opened_at,
            Incident.business_service,
            Incident.u_project,
            Incident.u_project_name,
            ended.label("ended_at"),
            measured.label("duration"),
        )
        .select_from(source)
        .where(*where, measured.isnot(None))
        .order_by(measured.desc(), Incident.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()

    resolution = team_resolution(session)
    services = common.service_names(session, (row.business_service for row in rows))
    records: list[dict[str, Any]] = []
    for row in rows:
        impact = ticket_impact(row.impact)
        records.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "impact": impact,
                "impact_label": IMPACT_LABELS[impact] if impact else None,
                "opened_at": row.opened_at.isoformat(),
                "service": services.get(row.business_service),
                "project": row.u_project_name,
                "project_id": row.u_project,
                "ended_at": row.ended_at.isoformat() if row.ended_at is not None else None,
                "duration_seconds": float(row.duration),
                "sla_state": (
                    first_response_sla.first_response_state(impact, row.opened_at, row.ended_at)
                    if sla
                    else None
                ),
            }
        )
    return records


def _duration_panel(
    session: Session,
    *,
    source: Any,
    where: list[Any],
    measured: Any,
    ended: Any,
    limit: int,
    sla: bool = False,
) -> dict[str, Any]:
    return {
        "teams": common.team_averages(
            session, source=source, group=Incident.assignment_group, measured=measured, where=where
        ),
        "records": _records(
            session,
            source=source,
            where=where,
            measured=measured,
            ended=ended,
            limit=limit,
            sla=sla,
        ),
        "measured_count": common.measured_count(
            session, source=source, measured=measured, where=where
        ),
        "population_count": common.population_count(session, source=source, where=where),
    }


def first_response(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    impacts: tuple[str, ...],
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """Time to the first answer, by team, and the tickets that waited longest."""
    return _duration_panel(
        session,
        source=WITH_LEGACY_RESPONSE,
        where=_scope(range_, team, impacts),
        measured=common.non_negative_seconds(FIRST_RESPONSE, Incident.opened_at),
        ended=FIRST_RESPONSE,
        limit=limit,
        sla=True,
    )


def handling_duration(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    impacts: tuple[str, ...],
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """Opening to closure, by team, over the tickets that are closed."""
    return _duration_panel(
        session,
        source=Incident.__table__,
        where=[*_scope(range_, team, impacts), Incident.u_new_status == TICKET_CLOSED],
        measured=common.non_negative_seconds(Incident.closed_at, Incident.opened_at),
        ended=Incident.closed_at,
        limit=limit,
    )


__all__ = ["bar_records", "board", "first_response", "handling_duration", "records"]
