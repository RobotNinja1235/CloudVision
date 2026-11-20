"""The Tickets dashboard, computed in PostgreSQL.

One population for every panel: the tickets **opened** in the selected range, narrowed by team
and by Impact. The rail and both duration panels are views of that same set, so two numbers on
the page can always be compared. Each duration says which of those tickets it is about and how
many of them it could measure.

**Status** is ``incident.state`` - see :mod:`app.services.dashboards.vocabulary`. It is a
*current* state, not a count of transitions: a ticket that went from new to waiting for the caller
and back to in progress is one ticket, in one place, now.

**Time to first response** is ``u_first_response_at - opened_at`` over the tickets in the
population, where ``u_first_response_at`` is the time the instance itself records for the first
answer (the owner's field, read by the ordinary incident synchronisation). Where the instance has
no such field (the company's) the end of the ticket's first SLA cycle stands in
(``incident_sla_responses``); and while both are NULL, the time the record-facts job found in the
journal (see ``FIRST_RESPONSE``); the instance's own time always wins. Only a valid,
non-negative pair counts - zero minutes is a response, a missing time is *no data* and a negative
interval is a fault, and neither of those is counted as zero. The average is per assignment group
identity. Both times are stored as UTC instants and moved to the viewer's zone once, in the
browser. Nothing is inferred from the journal beyond the one source the registry names: for an
Urgent ticket with no recorded answer, the result of reading its journal once per round (see
``first_response_basis``); every other unanswered ticket is simply not measured.

**Handling time** is ``closed_at - opened_at`` over the tickets whose status is *closed*: the
completed work. A ticket that is still open has an age, not a handling time, and is not in this
panel; a closed ticket the instance recorded no closing time for is in the population and out of
the average, and the response says how many of each there are.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, case, func, not_, select
from sqlalchemy.orm import Session

from app.models.record_facts import (
    SLA_FIRST_CYCLE_MAX_LAG,
    IncidentFirstResponse,
    IncidentSlaResponse,
)
from app.models.servicenow import Incident
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common, first_response_sla
from app.services.dashboards import search_filters as filters
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    LADDER_TICKET,
    TICKET_CLOSED,
    TICKET_IMPACTS,
    TICKET_STAGES,
    stage_clause,
    ticket_impact,
    ticket_impact_filter,
    ticket_impact_rank,
    ticket_impact_sla_order,
    ticket_impact_values,
)
from app.services.record_facts.first_response_evidence import (
    HISTORY_STATES,
    history_state,
)
from app.services.record_facts.first_response_evidence import trusted as trusted_journal_result
from app.services.servicenow import registry, vocabulary
from app.services.servicenow.visibility import visible_records

#: What the journal found, counted only when it can be: the result carries the evidence level and
#: the rule it was made under and the coverage the read had, and all three are the plan's current
#: ones. A stored result without them - written before they were kept, under another rule, or from
#: a read that did not see the whole journal - is a candidate, not a first answer; the hourly round
#: reads that ticket again, and until it has, the ticket is *not measured* (never a zero).
JOURNAL_RESPONSE = case(
    (trusted_journal_result(), IncidentFirstResponse.first_response_at), else_=None
)
#: The end of the ticket's first SLA cycle (the company's source: the Priority SLA the ticket was
#: given stops when the support team moves it on), counted only when the cycle that was kept is the
#: first one: it began within a day of the ticket's opening. A cycle that began later is a later
#: cycle - the first was never read (a ticket opened before the first sync's window and woken
#: since) - and the ticket is *not measured* rather than answered by a guess.
SLA_RESPONSE = case(
    (
        and_(
            IncidentSlaResponse.incident_sys_id.is_not(None),
            Incident.opened_at.is_not(None),
            IncidentSlaResponse.cycle_started_at <= Incident.opened_at + SLA_FIRST_CYCLE_MAX_LAG,
        ),
        IncidentSlaResponse.first_response_at,
    ),
    else_=None,
)
#: The ticket's first answer: the instance's own ``u_first_response_at`` - the authority - then
#: the end of its first SLA cycle (``SLA_RESPONSE``) and, last, the time the record-facts job found
#: in the journal *and can stand behind* (``JOURNAL_RESPONSE``), so the card is not empty merely
#: because the synchronisation has not reached an old ticket. The instance's own time always wins.
FIRST_RESPONSE = func.coalesce(Incident.u_first_response_at, SLA_RESPONSE, JOURNAL_RESPONSE)
#: Which of the four statements the stored facts of a ticket can make about its first answer
#: (see :mod:`app.services.record_facts.first_response_evidence`): known, unanswered with the whole
#: journal read, the earliest answer seen, or nothing known.
HISTORY_STATE = history_state(Incident.u_first_response_at, sla_known=SLA_RESPONSE.is_not(None))
WITH_LEGACY_RESPONSE = Incident.__table__.outerjoin(
    IncidentFirstResponse.__table__,
    IncidentFirstResponse.incident_sys_id == Incident.sys_id,
).outerjoin(
    IncidentSlaResponse.__table__,
    IncidentSlaResponse.incident_sys_id == Incident.sys_id,
)


def _scope(range_: TimeRange, team: str | None, impacts: tuple[str, ...]) -> list[Any]:
    return [
        *range_.applies_to(Incident.opened_at),
        *team_filter(Incident.assignment_group, team),
        *ticket_impact_filter(Incident.impact, impacts),
        # Read and stored, never shown: On Hold and Canceled (the registry says which).
        *visible_records(vocabulary.INCIDENT, Incident.state),
    ]


def board(
    session: Session, range_: TimeRange, *, team: str | None, impacts: tuple[str, ...]
) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=Incident.__table__,
        status=Incident.state,
        ladder=LADDER_TICKET,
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
            **common.state_fields(
                stages=TICKET_STAGES, ladder=LADDER_TICKET, table="incident", state=row.state
            ),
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
        status_column=Incident.state,
        ladder=LADDER_TICKET,
        stages=TICKET_STAGES,
        status_key=status,
        columns=[
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.state,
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


def _impact_options(word: str) -> list[Any]:
    """The tickets whose SLA column says this word (``Urgent``, ``High``...)."""
    return [
        Incident.impact == stored
        for stored, key in ticket_impact_values().items()
        if word.casefold() in IMPACT_LABELS[key].casefold()
    ]


def search_fields() -> tuple[filters.Field, ...]:
    """What the tickets list can be filtered and ordered by, in the words of the Tickets page."""
    levels = ticket_impact_values()

    def impact_chosen(keys: list[str]) -> Any:
        stored = [value for value, key in levels.items() if key in keys]
        return Incident.impact.in_(stored) if stored else filters.never()

    return (
        filters.Field("number", "מספר", filters.TEXT, Incident.number),
        filters.Field("name", "שם טיקט", filters.TEXT, Incident.short_description),
        filters.Field(
            "status",
            "סטטוס",
            filters.CHOICE,
            Incident.state,
            options=lambda session: filters.stage_options(TICKET_STAGES),
            chosen=filters.stage_chosen(Incident.state, LADDER_TICKET),
            sort=filters.stage_order(Incident.state, LADDER_TICKET, TICKET_STAGES),
            text_valued=False,
        ),
        filters.Field(
            "team",
            "צוות",
            filters.CHOICE,
            Incident.assignment_group,
            options=lambda session: filters.group_options(session, Incident.assignment_group),
            sort=filters.group_name(Incident.assignment_group),
        ),
        filters.Field(
            "service",
            "שירות",
            filters.CHOICE,
            Incident.business_service,
            options=lambda session: filters.service_options(session, Incident.business_service),
            sort=filters.service_name(Incident.business_service),
        ),
        filters.Field("project", "פרויקט", filters.TEXT, Incident.u_project_name),
        filters.Field(
            "impact",
            "SLA",
            filters.CHOICE,
            Incident.impact,
            options=lambda session: [
                filters.Option(key, IMPACT_LABELS[key])
                for key in TICKET_IMPACTS
                if key in set(levels.values())
            ],
            chosen=impact_chosen,
            sort=case(
                *[(Incident.impact == value, ticket_impact_rank(value) or 99) for value in levels],
                else_=99,
            ),
            text_valued=False,
        ),
        filters.Field("opened", "נפתח בתאריך", filters.DATE, Incident.opened_at),
        filters.Field("resolved", "נפתר בתאריך", filters.DATE, Incident.resolved_at),
        filters.Field("description", "תיאור", filters.TEXT, Incident.description),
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
    """Every ticket the page can show, newest first, narrowed by the words typed.

    No range and no team: this is the page's whole list, found by what a reader remembers of a
    ticket - its number, its title, its project, its service, its team or its status - and, for
    whoever knows what they are after, the conditions of ``search_fields`` and a column's order.
    """
    fields = search_fields()

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = ticket_impact(row.impact)
        return {
            **common.team_fields(row.assignment_group, resolution),
            **common.state_fields(
                stages=TICKET_STAGES, ladder=LADDER_TICKET, table="incident", state=row.state
            ),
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

    return common.records_page(
        session,
        source=Incident.__table__,
        where=[
            *visible_records(vocabulary.INCIDENT, Incident.state),
            *common.search_clauses(
                common.search_words(query),
                text_columns=[Incident.number, Incident.short_description, Incident.u_project_name],
                service_column=Incident.business_service,
                group_column=Incident.assignment_group,
                state_column=Incident.state,
                ladder=LADDER_TICKET,
                stages=TICKET_STAGES,
                extra=_impact_options,
            ),
            *filters.build(fields, conditions, match=match),
        ],
        columns=[
            Incident.sys_id,
            Incident.number,
            Incident.short_description,
            Incident.assignment_group,
            Incident.impact,
            Incident.state,
            Incident.opened_at,
            Incident.business_service,
            Incident.u_project,
            Incident.u_project_name,
        ],
        order_by=filters.order_clauses(fields, sort, [Incident.sys_id.asc()])
        or [Incident.opened_at.desc().nullslast(), Incident.sys_id.asc()],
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
        where.append(stage_clause(Incident.state, LADDER_TICKET, TICKET_CLOSED))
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
            **common.state_fields(
                stages=TICKET_STAGES, ladder=LADDER_TICKET, table="incident", state=row.state
            ),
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
            Incident.state,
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


def _sla_rank(measured: Any) -> Any:
    """Red first, yellow second, green last, then a ticket with no rule to read it against.

    The same reading as :func:`first_response_sla.first_response_state`, made in SQL so the page of
    the tickets that waited longest is chosen by colour and then by time, not by time alone (a Low
    ticket that waited a day is green; an Urgent one that waited an hour is red).
    """
    whens: list[tuple[Any, int]] = []
    for stored, key in ticket_impact_values().items():
        thresholds = first_response_sla.THRESHOLDS.get(key)
        if thresholds is None:
            continue
        yellow, red = thresholds
        whens.append((and_(Incident.impact == stored, measured > red), 0))
        whens.append((and_(Incident.impact == stored, measured > yellow), 1))
        whens.append((Incident.impact == stored, 2))
    return case(*whens, else_=3)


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
        .order_by(*([_sla_rank(measured)] if sla else []), measured.desc(), Incident.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()
    # The tickets that waited longest are chosen above; the table lays them out by its SLA column
    # first - Urgent, High, Normal, Low - and by the time within each level (2026-11-20).
    rows = sorted(
        rows,
        key=lambda row: (ticket_impact_sla_order(row.impact), -float(row.duration), row.sys_id),
    )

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


def first_response_basis(session: Session, where: list[Any]) -> dict[str, Any]:
    """Where each ticket's first answer came from, and how many have none - never a guess.

    The instance's own ``u_first_response_at`` is the authority and covers every ticket that has
    it. Next comes the end of the ticket's first SLA cycle (``sla_recorded``: the company's source,
    for every priority). Last, for an **Urgent** ticket that has neither, the hourly round may read
    the ticket's journal once and keep the result (the demonstration's source, Urgent only). So a
    ticket with none of them is *not measured*: it is counted as that, not as a zero and not as a
    ticket nobody answered. An Urgent ticket the journal was read for and found no answer on is
    *awaiting*: NULL, and out of every average. A ticket the SLA answered is neither.

    An answer recorded before the ticket opened is a fault in the source: counted apart
    (``negative_interval``), never clipped to zero.
    """
    instance = Incident.u_first_response_at
    sla = SLA_RESPONSE
    journal = JOURNAL_RESPONSE
    stored = IncidentFirstResponse.first_response_at
    interval = common.non_negative_seconds(FIRST_RESPONSE, Incident.opened_at)
    row = session.execute(
        select(
            func.count().label("population"),
            func.count()
            .filter(instance.is_not(None), interval.is_not(None))
            .label("instance_recorded"),
            func.count()
            .filter(instance.is_(None), sla.is_not(None), interval.is_not(None))
            .label("sla_recorded"),
            func.count()
            .filter(instance.is_(None), sla.is_(None), journal.is_not(None), interval.is_not(None))
            .label("journal_urgent"),
            func.count()
            .filter(FIRST_RESPONSE.is_not(None), interval.is_(None))
            .label("negative_interval"),
            # Unanswered, and the journal was read whole under the current rule: only then is
            # "nobody has answered" a fact. A result that cannot be vouched for is not one.
            func.count()
            .filter(
                instance.is_(None),
                sla.is_(None),
                IncidentFirstResponse.incident_sys_id.is_not(None),
                trusted_journal_result(),
                stored.is_(None),
            )
            .label("awaiting_urgent"),
            # A journal result that exists and cannot be counted (see JOURNAL_RESPONSE), with a
            # time or without one: said, and part of "not measured" - the hourly round reads these
            # tickets again.
            func.count()
            .filter(
                instance.is_(None),
                sla.is_(None),
                IncidentFirstResponse.incident_sys_id.is_not(None),
                not_(trusted_journal_result()),
            )
            .label("unverified_journal"),
            *(
                func.count().filter(state == HISTORY_STATE).label(f"history_{state}")
                for state in HISTORY_STATES
            ),
        )
        .select_from(WITH_LEGACY_RESPONSE)
        .where(*where)
    ).one()
    measured = int(row.instance_recorded) + int(row.sla_recorded) + int(row.journal_urgent)
    source = registry.get_registry().source("first_response")
    return {
        "instance_recorded": int(row.instance_recorded),
        "sla_recorded": int(row.sla_recorded),
        "journal_urgent": int(row.journal_urgent),
        "awaiting_urgent": int(row.awaiting_urgent),
        "negative_interval": int(row.negative_interval),
        "unverified_journal": int(row.unverified_journal),
        # What the stored facts can say about each ticket's first answer, in four statements that
        # are not interchangeable (known / unanswered with the whole journal read / the earliest
        # answer seen / nothing known).
        "history": {state: int(getattr(row, f"history_{state}")) for state in HISTORY_STATES},
        "not_measured": int(row.population)
        - measured
        - int(row.awaiting_urgent)
        - int(row.negative_interval),
        # Whether the journal read exists at all in this deployment, and for whom.
        "journal_cohort": source.plan("cohort") if source.enabled else None,
        "rule_version": source.plan("rule_version") if source.enabled else None,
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
    where = _scope(range_, team, impacts)
    panel = _duration_panel(
        session,
        source=WITH_LEGACY_RESPONSE,
        where=where,
        measured=common.non_negative_seconds(FIRST_RESPONSE, Incident.opened_at),
        ended=FIRST_RESPONSE,
        limit=limit,
        sla=True,
    )
    return {**panel, "basis": first_response_basis(session, where)}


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
        where=[
            *_scope(range_, team, impacts),
            stage_clause(Incident.state, LADDER_TICKET, TICKET_CLOSED),
        ],
        measured=common.non_negative_seconds(Incident.closed_at, Incident.opened_at),
        ended=Incident.closed_at,
        limit=limit,
    )


__all__ = ["bar_records", "board", "first_response", "handling_duration", "records"]
