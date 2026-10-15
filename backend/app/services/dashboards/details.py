"""One record, in full, for the dialog a table row opens.

The dashboards' tables say who and when; this says everything the mirror holds about one ticket,
request or problem, from the same columns the charts read - so the dialog and the number it was
opened from cannot disagree. Read by ``sys_id`` (an identity, never a number or a name), in one
statement per record plus one small lookup for the service's name.

Nothing here is inferred. A time the instance did not record is ``None``; a resource the request
did not ask for is ``None`` and one it asked for with zero is ``0``; an urgent-production-issue
answer that is missing or unreadable is ``None`` (shown as *unknown*), never ``False``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.record_facts import RecordClassification, RequestItemVariables
from app.models.record_taxonomy import PROBLEM_NATURES, TASK_PROBLEM_NATURE
from app.models.servicenow import PROBLEM_TABLE, Incident, Problem, RequestItem
from app.services.analytics.common import team_resolution
from app.services.dashboards import common, first_response_sla, tickets
from app.services.dashboards.request_items import RESOURCES, URGENT
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    PROBLEM_STAGES,
    REQUEST_STAGES,
    TICKET_STAGES,
    request_impact,
    stage_of,
    ticket_impact,
)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _stage(stages: Any, value: str | None) -> dict[str, Any]:
    stage = stage_of(stages, value)
    return {
        "status_key": stage.key if stage else None,
        "status_label": stage.label if stage else None,
        "status_value": value,
    }


def incident(session: Session, sys_id: str) -> dict[str, Any] | None:
    found = session.execute(
        select(Incident, tickets.FIRST_RESPONSE.label("first_response"))
        .select_from(tickets.WITH_LEGACY_RESPONSE)
        .where(Incident.sys_id == sys_id)
    ).one_or_none()
    if found is None:
        return None
    row, first_response = found.Incident, found.first_response
    impact = ticket_impact(row.impact)
    minutes = None
    if first_response is not None and row.opened_at is not None:
        seconds = (first_response - row.opened_at).total_seconds()
        # Zero is a response; a negative interval is a fault in the source and is not a duration.
        minutes = seconds / 60 if seconds >= 0 else None
    services = common.service_names(session, [row.business_service])
    return {
        "kind": "incident",
        **common.team_fields(row.assignment_group, team_resolution(session)),
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "description": row.description,
        **_stage(TICKET_STAGES, row.u_new_status),
        "impact": impact,
        "impact_label": IMPACT_LABELS[impact] if impact else None,
        "service": services.get(row.business_service),
        "project": row.u_project_name,
        "project_id": row.u_project,
        "opened_at": _iso(row.opened_at),
        "closed_at": _iso(row.closed_at),
        "first_response_at": _iso(first_response),
        "first_response_state": first_response_sla.first_response_state(
            impact, row.opened_at, first_response
        ),
        "first_response_minutes": minutes,
        "created_at": _iso(row.sys_created_on),
        "updated_at": _iso(row.sys_updated_on),
    }


def request_item(session: Session, sys_id: str) -> dict[str, Any] | None:
    row = session.execute(
        select(
            RequestItem,
            URGENT.label("urgent"),
            *(expression.label(f"res_{key}") for key, (expression, _) in RESOURCES.items()),
        )
        .select_from(
            RequestItem.__table__.outerjoin(
                RequestItemVariables.__table__,
                RequestItemVariables.request_item_sys_id == RequestItem.sys_id,
            )
        )
        .where(RequestItem.sys_id == sys_id)
    ).one_or_none()
    if row is None:
        return None
    item, urgent = row.RequestItem, row.urgent
    impact = request_impact(urgent)
    return {
        "kind": "request",
        **common.team_fields(item.assignment_group, team_resolution(session)),
        "sys_id": item.sys_id,
        "number": item.number,
        "short_description": item.short_description,
        "description": item.description,
        **_stage(REQUEST_STAGES, item.u_new_status),
        "impact": impact,
        "impact_label": IMPACT_LABELS[impact],
        "urgent": urgent,
        "project": item.u_project_name,
        "project_id": item.u_project,
        "opened_at": _iso(item.opened_at),
        "resources": [
            {
                "key": key,
                "unit": unit,
                "value": None
                if getattr(row, f"res_{key}") is None
                else float(getattr(row, f"res_{key}")),
            }
            for key, (_, unit) in RESOURCES.items()
        ],
        "created_at": _iso(item.sys_created_on),
        "updated_at": _iso(item.sys_updated_on),
    }


def problem(session: Session, sys_id: str) -> dict[str, Any] | None:
    row = session.execute(select(Problem).where(Problem.sys_id == sys_id)).scalar_one_or_none()
    if row is None:
        return None
    services = common.service_names(session, [row.business_service])
    nature = session.execute(
        select(RecordClassification.label).where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.source_sys_id == row.sys_id,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
    ).scalar_one_or_none()
    natures = {value.key: value.label for value in PROBLEM_NATURES}
    return {
        "kind": "problem",
        "nature_label": natures.get(nature) if nature is not None else None,
        **common.team_fields(row.assignment_group, team_resolution(session)),
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "description": row.description,
        **_stage(PROBLEM_STAGES, row.u_new_status),
        "service": services.get(row.business_service),
        "opened_at": _iso(row.opened_at),
        # The resolution and the closing time are two moments. A resolved problem may have no
        # closing time, and none is made up from the last update.
        "resolved_at": _iso(row.resolved_at),
        "closed_at": _iso(row.closed_at),
        "created_at": _iso(row.sys_created_on),
        "updated_at": _iso(row.sys_updated_on),
    }


__all__ = ["incident", "problem", "request_item"]
