"""The False Urgent card on the Tickets dashboard, computed in PostgreSQL.

A ticket is a *false urgent* when **all three** of these hold - the definition of the report the
card reproduces, plus the environment condition the owner added (2026-10-16):

* it carries an SLA whose definition is named ``FALSE_URGENT_SLA_NAME``
  (``Priority Critical - Iron Swords``), however many SLA instances of that definition it
  carries - one ticket is counted once;
* its Impact is **not** Urgent. A ticket with no Impact at all is not Urgent either, so it is
  included - ServiceNow's own ``impact != <urgent>`` includes the empty ones, and so does this;
* **AND** its environment is a *known* one other than Production (code ``2`` in the company's
  profile). It is an AND on the existing condition, never an OR, and never replaces it.

The first two are the *base* (``existing_false_urgent``). The third is judged by the truth table in
:func:`verdict`: a base that holds with Production is **false**; with Non production, Pre
production or "I don't know / Not relevant" it is **true**; and with an environment that is empty,
not a code the profile lists or not readable at all (the development instance has no such field) it
is **unknown** - counted apart, never as a false positive. A ticket stays Urgent when it is Urgent;
this card is a separate dimension and hides nothing.

There is **no date condition**: the owner confirmed the definition has none, so no moment is
configured and none is assumed. Nothing about the ticket's current priority, SLA stage or breach
narrows it either. The one thing about its state that does: a **Canceled** ticket is not counted
(the owner restated the rule on 2026-11-20), and neither is an On Hold one - the registry's
``visible_records`` hides both from every figure of the dashboards, so the card agrees with the
page it sits on. Every other state is counted while the above hold.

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

from sqlalchemy import exists, false, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.record_facts import IncidentSla, IncidentSlaCheck, RecordFactStep, SlaDefinition
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    LADDER_TICKET,
    TICKET_STAGES,
    stage_key,
    stage_of,
    ticket_impact,
    ticket_impact_filter,
)
from app.services.record_facts.sla import required_sources
from app.services.servicenow import registry, vocabulary
from app.services.servicenow.visibility import visible_records
from app.services.sync import sla_response

#: Why the card cannot be computed. Machine-readable; the page words them.
REASON_SLAS_NOT_READ = "sla_data_not_read"
REASON_NO_DEFINITION = "sla_definition_not_found"
REASON_AMBIGUOUS = "sla_definition_ambiguous"
#: The last read of the SLA tables failed, and the definition is not held: the owner must be told
#: whether the instance could not be reached or the integration user may not read the table.
REASON_READ_FAILED = "sla_read_failed"
REASON_READ_FORBIDDEN = "sla_read_forbidden"
#: The owner cancelled pulling ``task_sla`` and the registry keeps the source off: the card has no
#: new SLA data and says so. This is the dependency that was found, reported rather than undone.
REASON_SOURCE_OFF = "sla_source_off"
#: The base holds for some tickets whose environment is empty or not a listed code, so they are
#: neither false urgent nor not: they are counted apart.
REASON_ENVIRONMENT_UNKNOWN = "environment_unknown"

_FAILURE_REASONS = {
    "servicenow_unavailable": REASON_READ_FAILED,
    "servicenow_forbidden": REASON_READ_FORBIDDEN,
    # The hourly feed that reads the SLA tables could not take its one answer: it filled the page
    # limit, or the instance counted more rows (nothing was written), or the table failed. The
    # tables were not read, which is what the card has to say.
    "feed_blocked_capacity": REASON_READ_FAILED,
    "feed_failed": REASON_READ_FAILED,
}

#: The steps whose last failure explains an unread SLA table: the feeds step reads the tables (once
#: an hour); the SLA step turns what it kept into the card's facts and reads nothing itself.
_READING_STEPS = ("feeds", "sla_matches")

#: The reasons for which names that resemble the wanted one are worth showing.
_DIAGNOSED = frozenset({REASON_NO_DEFINITION, REASON_AMBIGUOUS})

#: How many names that merely resemble the wanted one are offered for diagnosis.
SIMILAR_LIMIT = 5

STATUS_AVAILABLE = "available"
STATUS_PARTIAL = "partial"
STATUS_UNAVAILABLE = "unavailable"

#: The key a ticket with no assignment group is requested by, in the records route.
NO_GROUP = "none"

#: What the card tells the page about its own rule, so the page does not restate it.
RULE = {
    "base": "carries_the_configured_sla_and_impact_is_not_urgent",
    "and": "environment_is_known_and_is_not_production",
    "unknown_when": "environment_is_empty_or_not_a_listed_code",
}


def _not_urgent() -> list[Any]:
    urgent = vocabulary.urgent_impact_values()
    if not urgent:
        # The profile defines no Urgent, so nothing is Urgent and nothing is excluded.
        return []
    return [or_(Incident.impact.is_(None), Incident.impact.not_in(urgent))]


# --- the environment condition -----------------------------------------------------------------


def known_environment_codes() -> tuple[str, ...]:
    """Every environment code the live profile lists."""
    return tuple(vocabulary.choice_set("incident_environment").values)


def non_production_codes() -> tuple[str, ...]:
    """The listed codes that are not Production - "I don't know / Not relevant" among them."""
    production = set(vocabulary.production_environment_values())
    return tuple(code for code in known_environment_codes() if code not in production)


def environment_is(codes: tuple[str, ...]) -> Any:
    return Incident.u_environment.in_(codes) if codes else false()


def environment_unknown() -> Any:
    """Empty, or a code the profile does not list: the environment cannot be told."""
    return or_(Incident.u_environment.is_(None), ~environment_is(known_environment_codes()))


def unknown_environment_counts() -> bool:
    """Whether a ticket whose environment cannot be told is counted as a false urgent.

    The company's rule is that it is not (``apart``): an AND on a known environment. The
    demonstration's tickets carry no environment at all, so under that rule the card could never
    show one; there (``auto``) they are counted, and the card says how many of the bars are such
    tickets.
    """
    choice = get_settings().false_urgent_unknown_environment
    if choice == "auto":
        return registry.get_registry().is_demo()
    return choice == "count"


def judged_environment() -> Any:
    """The environments that make a base-satisfying ticket a false urgent under the live rule."""
    known = environment_is(non_production_codes())
    return or_(known, environment_unknown()) if unknown_environment_counts() else known


def verdict(base: bool | None, environment: object) -> str:
    """The card's truth table for one ticket: ``"true"``, ``"false"`` or ``"unknown"``.

    ``base`` is whether the existing condition holds (None = not known: the SLAs were not read).
    An unknown base is unknown whatever the environment; a base that does not hold is false
    whatever the environment (Non production alone is not enough - AND, not OR); a base that holds
    is judged by the environment, and only a *known* environment other than Production makes it
    true.
    """
    if base is None:
        return "unknown"
    if not base:
        return "false"
    key = vocabulary.environment_key(environment)
    if key is None:
        return "unknown"
    return "false" if key == vocabulary.PRODUCTION else "true"


def _sla_sources_off() -> bool:
    live = registry.get_registry()
    # With the Priority SLA definitions named, ``task_sla`` is read for the first answers and the
    # staged read this card stands on is not built (one owner per table): the card's source is off,
    # as it is for the company.
    return (sla_response.wanted(live) and not sla_response.combined(live)) or any(
        not live.source(table).enabled for table in required_sources()
    )


def _population(range_: TimeRange, team: str | None, impacts: tuple[str, ...]) -> list[Any]:
    return [
        *range_.applies_to(Incident.sys_created_on),
        *team_filter(Incident.assignment_group, team),
        *ticket_impact_filter(Incident.impact, impacts),
        # Read and stored, never shown: On Hold and Canceled (the registry says which).
        *visible_records(vocabulary.INCIDENT, Incident.state),
        *_not_urgent(),
    ]


def _definitions(session: Session) -> tuple[list[str], int]:
    """The ids of the configured SLA definition(s), and how many definitions were read at all.

    When ``FALSE_URGENT_SLA_SYS_ID`` is set the definition *is* that id - an id is unambiguous,
    where two definitions can share a name - and the name is only what the card calls it. Without
    it the name must match exactly, case and spaces included: a name that differs by a space or a
    suffix, such as ``Priority Critical - Iron Swords (old)``, is another definition.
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
    rows = session.execute(
        select(RecordFactStep).where(RecordFactStep.step.in_(_READING_STEPS))
    ).scalars()
    for row in sorted(rows, key=lambda step: _READING_STEPS.index(step.step)):
        if row.status == "failed" and (reason := _FAILURE_REASONS.get(row.reason or "")):
            return reason
    return None


def _carries(definition_ids: list[str]) -> Any:
    return exists().where(
        IncidentSla.incident_sys_id == Incident.sys_id,
        IncidentSla.sla_sys_id.in_(definition_ids),
    )


def _was_read() -> Any:
    return exists().where(IncidentSlaCheck.incident_sys_id == Incident.sys_id)


def _unread_reason(session: Session) -> str:
    """Why the SLA tables hold nothing: the last read failed, the source is off, or never ran."""
    if failure := _read_failure(session):
        return failure
    return REASON_SOURCE_OFF if _sla_sources_off() else REASON_SLAS_NOT_READ


def _state(session: Session) -> tuple[str | None, str | None, list[str]]:
    """``(status, reason, definition ids)`` - a status of None means "go and count"."""
    if sla_response.wanted() and not sla_response.combined():
        # What the tables still hold was read before the switch and is not kept up: no figure.
        return STATUS_UNAVAILABLE, REASON_SOURCE_OFF, []
    ids, everything = _definitions(session)
    if everything == 0:
        return STATUS_UNAVAILABLE, _unread_reason(session), []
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
        "environment_unknown_count": 0,
        "unknown_counted": False,
        "production_excluded_count": 0,
        "rule": RULE,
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
    carrying = [*where, _carries(ids)]
    rows = session.execute(
        select(Incident.assignment_group, func.count().label("count"))
        .where(*carrying, judged_environment())
        .group_by(Incident.assignment_group)
        .order_by(func.count().desc(), Incident.assignment_group.asc().nullslast())
    ).all()
    # The base held, and the environment said Production: not a false urgent, and counted so that
    # the figure can be explained. The base held with an environment nobody can read: unknown.
    in_production = _count(
        session, *carrying, environment_is(vocabulary.production_environment_values())
    )
    unknown = _count(session, *carrying, environment_unknown())
    resolution = team_resolution(session)
    teams = [{**common.team_fields(row[0], resolution), "count": int(row.count)} for row in rows]
    complete = checked == population
    reason = None
    if not complete:
        reason = REASON_SOURCE_OFF if _sla_sources_off() else "sla_data_incomplete"
    elif unknown and not unknown_environment_counts():
        reason = REASON_ENVIRONMENT_UNKNOWN
    return {
        **base,
        "status": STATUS_AVAILABLE if reason is None else STATUS_PARTIAL,
        "reason": reason,
        "teams": teams,
        "total": sum(team["count"] for team in teams),
        "population_count": population,
        "checked_count": checked,
        "environment_unknown_count": unknown,
        "unknown_counted": unknown_environment_counts(),
        "production_excluded_count": in_production,
    }


def _count(session: Session, *where: Any) -> int:
    return int(
        session.execute(select(func.count()).select_from(Incident).where(*where)).scalar_one()
    )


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

    where = [
        *_population(range_, team, impacts),
        _carries(ids),
        judged_environment(),
    ]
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
            Incident.state,
            Incident.business_service,
            Incident.u_project,
            Incident.u_project_name,
            Incident.u_environment,
            Incident.sys_created_on,
        )
        .where(*where)
        .order_by(Incident.sys_created_on.desc().nullslast(), Incident.sys_id.asc())
        .offset(max(0, offset))
        .limit(common.bounded(limit))
    ).all()
    resolution = team_resolution(session)
    services = common.service_names(session, (row.business_service for row in rows))
    page: list[dict[str, Any]] = []
    for row in rows:
        impact = ticket_impact(row.impact)
        stage = stage_of(TICKET_STAGES, stage_key(LADDER_TICKET, row.state))
        page.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "impact": impact,
                "impact_label": IMPACT_LABELS[impact] if impact else None,
                # The ticket's own state, in the words of the instance's ladder; a state it
                # does not list is shown as its number, never guessed.
                "state_key": stage.key if stage else None,
                "state_label": stage.label
                if stage
                else (
                    vocabulary.state_label("incident", row.state)
                    or (None if row.state is None else str(row.state))
                ),
                "service": services.get(row.business_service),
                "project": row.u_project_name,
                "project_id": row.u_project,
                "environment": vocabulary.environment_key(row.u_environment),
                "environment_label": vocabulary.environment_label(row.u_environment),
                "date": row.sys_created_on.isoformat() if row.sys_created_on else None,
            }
        )
    return {**empty, "status": STATUS_AVAILABLE, "reason": None, "total": total, "records": page}


__all__ = [
    "NO_GROUP",
    "REASON_ENVIRONMENT_UNKNOWN",
    "REASON_SOURCE_OFF",
    "RULE",
    "known_environment_codes",
    "non_production_codes",
    "records",
    "summary",
    "verdict",
]
