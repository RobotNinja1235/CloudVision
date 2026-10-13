"""The Tickets dashboard, computed in PostgreSQL.

One population for every panel: the tickets **opened** in the selected range, narrowed by team
and by Impact. The rail and both duration panels are views of that same set, so two numbers on
the page can always be compared. Each duration says which of those tickets it is about and how
many of them it could measure.

**Status** is ``incident.u_new_status`` - see :mod:`app.services.dashboards.vocabulary`. It is a
*current* state, not a count of transitions: a ticket that went from new to waiting for the caller
and back to in progress is one ticket, in one place, now.

**Time to first response** is ``first_response_at - opened_at`` over the tickets in the
population, where the first response is the earliest customer-visible journal entry by someone
other than the caller (see :mod:`app.jobs.domains.record_facts_job`). A ticket nobody has answered,
or that nobody has looked into yet, has no first response and is not in the average; it is never
counted as zero and its creation time is never read as a response.

**Handling time** is ``closed_at - opened_at`` over the tickets whose status is *closed*: the
completed work. A ticket that is still open has an age, not a handling time, and is not in this
panel; a closed ticket the instance recorded no closing time for is in the population and out of
the average, and the response says how many of each there are.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.record_facts import IncidentFirstResponse
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    TICKET_CLOSED,
    TICKET_STAGES,
    ticket_impact,
    ticket_impact_filter,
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


def _records(
    session: Session,
    *,
    source: Any,
    where: list[Any],
    measured: Any,
    ended: Any,
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.opened_at,
            ended.label("ended_at"),
            measured.label("duration"),
        )
        .select_from(source)
        .where(*where, measured.isnot(None))
        .order_by(measured.desc(), Incident.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()

    resolution = team_resolution(session)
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
                "ended_at": row.ended_at.isoformat() if row.ended_at is not None else None,
                "duration_seconds": float(row.duration),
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
) -> dict[str, Any]:
    return {
        "teams": common.team_averages(
            session, source=source, group=Incident.assignment_group, measured=measured, where=where
        ),
        "records": _records(
            session, source=source, where=where, measured=measured, ended=ended, limit=limit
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
    source = Incident.__table__.outerjoin(
        IncidentFirstResponse.__table__,
        IncidentFirstResponse.incident_sys_id == Incident.sys_id,
    )
    return _duration_panel(
        session,
        source=source,
        where=_scope(range_, team, impacts),
        measured=common.non_negative_seconds(
            IncidentFirstResponse.first_response_at, Incident.opened_at
        ),
        ended=IncidentFirstResponse.first_response_at,
        limit=limit,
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


__all__ = ["board", "first_response", "handling_duration"]
