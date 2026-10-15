"""The False Urgent card on the Tickets dashboard, computed in PostgreSQL.

A ticket is a *false urgent* when **both** of these hold - the definition of the report the card
reproduces, and nothing else:

* it carries an SLA whose definition is named ``FALSE_URGENT_SLA_NAME`` (``Priority Critical``),
  however many SLA instances of that definition it carries - one ticket is counted once;
* its Impact is **not** Urgent. A ticket with no Impact at all is not Urgent either, so it is
  included - ServiceNow's own ``impact != <urgent>`` includes the empty ones, and so does this.

There is **no date condition**: the owner confirmed the definition has none, so no moment is
configured and none is assumed. Nothing about the ticket's state, current priority, SLA stage or
breach narrows it either, so every state is counted while the two above hold.

The page's own filters narrow it further, as they narrow every card on the page: the range (here
on the ticket's *creation* time, which is the column the definition is stated in), the team and
the Impact selection. Teams are grouped by the group's identity, so two teams with one name stay
two bars, and a ticket with no group is its own bar.

**Honesty about what is known.** The card cannot be computed without the SLA definition (not
read yet, not found, or ambiguous - two definitions of one name cannot be told apart by a name, and
a figure that might be about the wrong one is not shown as verified), and says so. When some of
the tickets have not yet had their SLAs read, the figure covers the ones that have and says how
many of how many; it is never presented as complete. Zero is shown only when every ticket was
read and none matched.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.record_facts import IncidentSla, IncidentSlaCheck, RecordFactStep, SlaDefinition
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    ticket_impact,
    ticket_impact_filter,
)

#: Why the card cannot be computed. Machine-readable; the page words them.
REASON_SLAS_NOT_READ = "sla_data_not_read"
REASON_NO_DEFINITION = "sla_definition_not_found"
REASON_AMBIGUOUS = "sla_definition_ambiguous"
#: The last read of the SLA tables failed, and the definition is not held: the owner must be told
#: whether the instance could not be reached or the integration user may not read the table.
REASON_READ_FAILED = "sla_read_failed"
REASON_READ_FORBIDDEN = "sla_read_forbidden"

_FAILURE_REASONS = {
    "servicenow_unavailable": REASON_READ_FAILED,
    "servicenow_forbidden": REASON_READ_FORBIDDEN,
}

#: The reasons for which names that resemble the wanted one are worth showing.
_DIAGNOSED = frozenset({REASON_NO_DEFINITION, REASON_AMBIGUOUS})

#: How many names that merely resemble the wanted one are offered for diagnosis.
SIMILAR_LIMIT = 5

STATUS_AVAILABLE = "available"
STATUS_PARTIAL = "partial"
STATUS_UNAVAILABLE = "unavailable"

#: The key a ticket with no assignment group is requested by, in the records route.
NO_GROUP = "none"


def _not_urgent() -> list[Any]:
    urgent = get_settings().incident_impact_urgent_value
    if urgent is None:
        # The instance defines no Urgent, so nothing is Urgent and nothing is excluded.
        return []
    return [or_(Incident.impact.is_(None), Incident.impact != urgent)]


def _population(range_: TimeRange, team: str | None, impacts: tuple[str, ...]) -> list[Any]:
    return [
        *range_.applies_to(Incident.sys_created_on),
        *team_filter(Incident.assignment_group, team),
        *ticket_impact_filter(Incident.impact, impacts),
        *_not_urgent(),
    ]


def _definitions(session: Session) -> tuple[list[str], int]:
    """The ids of the configured SLA definition(s), and how many definitions were read at all.

    When ``FALSE_URGENT_SLA_SYS_ID`` is set the definition *is* that id - an id is unambiguous,
    where two definitions can share a name - and the name is only what the card calls it. Without
    it the name must match exactly, case and spaces included: ``Priority Critical`` is not
    ``priority critical`` and is not ``Priority Critical (old)``.
    """
    settings = get_settings()
    everything = int(session.execute(select(func.count()).select_from(SlaDefinition)).scalar_one())
    if settings.false_urgent_sla_sys_id:
        query = select(SlaDefinition.sys_id).where(
            SlaDefinition.sys_id == settings.false_urgent_sla_sys_id
        )
    else:
        query = select(SlaDefinition.sys_id).where(
            SlaDefinition.name == settings.false_urgent_sla_name
        )
    return list(session.execute(query).scalars()), everything


def similar_definitions(session: Session) -> list[dict[str, Any]]:
    """Definitions whose names merely *resemble* the wanted one, for diagnosis only.

    They share a word of four letters or more with it. They are shown so that a name that differs
    by a space, a case or a suffix can be seen - and never chosen: the owner decides which, by
    setting ``FALSE_URGENT_SLA_SYS_ID``.
    """
    name = get_settings().false_urgent_sla_name
    words = [word for word in re.split(r"\W+", name.lower()) if len(word) >= 4]
    if not words:
        return []
    rows = session.execute(
        select(SlaDefinition.sys_id, SlaDefinition.name)
        .where(or_(*(func.lower(SlaDefinition.name).contains(word) for word in words)))
        .where(SlaDefinition.name != name)
        .order_by(SlaDefinition.name)
        .limit(SIMILAR_LIMIT)
    ).all()
    return [{"sys_id": row.sys_id, "name": row.name} for row in rows]


def _read_failure(session: Session) -> str | None:
    """The reason the last read of the SLA tables failed, when it did."""
    row = session.execute(
        select(RecordFactStep).where(RecordFactStep.step == "sla_matches")
    ).scalar_one_or_none()
    if row is None or row.status != "failed":
        return None
    return _FAILURE_REASONS.get(row.reason or "")


def _carries(definition_ids: list[str]) -> Any:
    return exists().where(
        IncidentSla.incident_sys_id == Incident.sys_id,
        IncidentSla.sla_sys_id.in_(definition_ids),
    )


def _was_read() -> Any:
    return exists().where(IncidentSlaCheck.incident_sys_id == Incident.sys_id)


def _state(session: Session) -> tuple[str | None, str | None, list[str]]:
    """``(status, reason, definition ids)`` - a status of None means "go and count"."""
    ids, everything = _definitions(session)
    if everything == 0:
        return STATUS_UNAVAILABLE, _read_failure(session) or REASON_SLAS_NOT_READ, []
    if not ids:
        # Not there - or not there *because the last read failed*, which is a different thing to
        # fix: say which, rather than "not found" over a read that never completed.
        return STATUS_UNAVAILABLE, _read_failure(session) or REASON_NO_DEFINITION, []
    if len(ids) > 1:
        return STATUS_UNAVAILABLE, REASON_AMBIGUOUS, ids
    return None, None, ids


def summary(
    session: Session, range_: TimeRange, *, team: str | None, impacts: tuple[str, ...]
) -> dict[str, Any]:
    """The false urgents by team, most first, and how complete the figure is."""
    settings = get_settings()
    status, reason, ids = _state(session)
    base: dict[str, Any] = {
        "sla_name": settings.false_urgent_sla_name,
        "sla_sys_id": settings.false_urgent_sla_sys_id,
        "definition_count": len(ids),
        "similar_definitions": [],
        "teams": [],
        "total": 0,
        "population_count": 0,
        "checked_count": 0,
    }
    if status is not None:
        similar = similar_definitions(session) if reason in _DIAGNOSED else []
        return {**base, "status": status, "reason": reason, "similar_definitions": similar}

    where = _population(range_, team, impacts)
    population = int(
        session.execute(select(func.count()).select_from(Incident).where(*where)).scalar_one()
    )
    checked = int(
        session.execute(
            select(func.count()).select_from(Incident).where(*where, _was_read())
        ).scalar_one()
    )
    rows = session.execute(
        select(Incident.assignment_group, func.count().label("count"))
        .where(*where, _carries(ids))
        .group_by(Incident.assignment_group)
        .order_by(func.count().desc(), Incident.assignment_group.asc().nullslast())
    ).all()
    resolution = team_resolution(session)
    teams = [{**common.team_fields(row[0], resolution), "count": int(row.count)} for row in rows]
    complete = checked == population
    return {
        **base,
        "status": STATUS_AVAILABLE if complete else STATUS_PARTIAL,
        "reason": None if complete else "sla_data_incomplete",
        "teams": teams,
        "total": sum(team["count"] for team in teams),
        "population_count": population,
        "checked_count": checked,
    }


def records(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    impacts: tuple[str, ...],
    group: str | None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The tickets behind a bar - or behind all of them - by exactly the card's own predicate."""
    status, reason, ids = _state(session)
    empty: dict[str, Any] = {
        "status_key": "false_urgent",
        "status_label": "False Urgent",
        "total": 0,
        "offset": max(0, offset),
        "limit": common.bounded(limit),
        "records": [],
    }
    if status is not None:
        return {**empty, "status": status, "reason": reason}

    where = [*_population(range_, team, impacts), _carries(ids)]
    if group == NO_GROUP:
        where.append(Incident.assignment_group.is_(None))
    elif group:
        where.append(Incident.assignment_group == group)

    total = int(
        session.execute(select(func.count()).select_from(Incident).where(*where)).scalar_one()
    )
    rows = session.execute(
        select(
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.sys_created_on,
        )
        .where(*where)
        .order_by(Incident.sys_created_on.desc().nullslast(), Incident.sys_id.asc())
        .offset(max(0, offset))
        .limit(common.bounded(limit))
    ).all()
    resolution = team_resolution(session)
    page: list[dict[str, Any]] = []
    for row in rows:
        impact = ticket_impact(row.impact)
        page.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "impact": impact,
                "impact_label": IMPACT_LABELS[impact] if impact else None,
                "date": row.sys_created_on.isoformat() if row.sys_created_on else None,
            }
        )
    return {**empty, "status": STATUS_AVAILABLE, "reason": None, "total": total, "records": page}


__all__ = ["NO_GROUP", "records", "summary"]
