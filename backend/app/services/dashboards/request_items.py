"""The Requests dashboard, computed in PostgreSQL.

The population is the request items **opened** in the selected range, narrowed by team and by
Impact; the rail and all four resource panels describe that one set.

**Status** is ``sc_req_item.u_new_status`` - see :mod:`app.services.dashboards.vocabulary`.

**Impact** is the catalogue variable ``is_an_urgent_production_issue``, read into
``request_item_variables`` by the record-facts job: true is Urgent, false is Normal, and a form
without a recognisable answer is *unclassified* - in the population when nobody narrows it and in
no impact level when somebody does.

A resource panel is two views of the same quantity: the projects that asked for the most of it
(a sum per project) and the single requests behind it. Only a request that asked for the resource
- a positive quantity in ``request_item_variables`` - is in either, so an unrelated request is
never counted as an allocation of zero. ``measured_count`` against ``population_count`` says how
many of the period's requests that is, so a page of empty charts reads as "nobody asked" or as
"nobody has been read yet" depending on the numbers, not on faith.

Each resource has one canonical unit and the response states it: storage in TB, memory in GB,
processors in vCPU. Converting whatever a form carried into those units is the record-facts job's
work, done once when the form is read; unlike units are never added.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.record_facts import RequestItemVariables
from app.models.servicenow import RequestItem
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    REQUEST_STAGES,
    request_impact_filter,
    stage_of,
)

#: Each resource: the column that holds it and the unit that column is in.
RESOURCES: dict[str, tuple[Any, str]] = {
    "object_storage": (RequestItemVariables.object_storage_tb, "TB"),
    "block_storage": (RequestItemVariables.block_storage_tb, "TB"),
    "memory": (RequestItemVariables.memory_gb, "GB"),
    "cpu": (RequestItemVariables.cpu_vcpu, "vCPU"),
}

#: How many projects the chart draws.
TOP_PROJECTS = 5

#: Every query here reads the variables a request's form carried, so every query joins them.
SOURCE = RequestItem.__table__.outerjoin(
    RequestItemVariables.__table__,
    RequestItemVariables.request_item_sys_id == RequestItem.sys_id,
)


def _scope(range_: TimeRange, team: str | None, impacts: tuple[str, ...]) -> list[Any]:
    return [
        *range_.applies_to(RequestItem.opened_at),
        *team_filter(RequestItem.assignment_group, team),
        *request_impact_filter(RequestItemVariables.urgent_production_issue, impacts),
    ]


def board(
    session: Session, range_: TimeRange, *, team: str | None, impacts: tuple[str, ...]
) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=SOURCE,
        status=RequestItem.u_new_status,
        where=_scope(range_, team, impacts),
        stages=REQUEST_STAGES,
    )


def resource(
    session: Session,
    range_: TimeRange,
    *,
    kind: str,
    team: str | None,
    impacts: tuple[str, ...],
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """The projects that asked for the most of one resource, and the biggest requests."""
    quantity, unit = RESOURCES[kind]
    where = _scope(range_, team, impacts)
    asked = quantity > 0

    projects = session.execute(
        select(
            RequestItemVariables.project,
            func.sum(quantity).label("total"),
            func.count().label("requests"),
        )
        .select_from(SOURCE)
        .where(*where, asked)
        .group_by(RequestItemVariables.project)
        .order_by(func.sum(quantity).desc(), RequestItemVariables.project.asc().nullslast())
        .limit(TOP_PROJECTS)
    ).all()

    rows = session.execute(
        select(
            RequestItem.sys_id,
            RequestItem.number,
            RequestItem.short_description,
            RequestItem.assignment_group,
            RequestItem.u_new_status,
            RequestItemVariables.project,
            RequestItemVariables.planned_date,
            quantity.label("quantity"),
        )
        .select_from(SOURCE)
        .where(*where, asked)
        .order_by(quantity.desc(), RequestItem.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()

    resolution = team_resolution(session)
    requests: list[dict[str, Any]] = []
    for row in rows:
        stage = stage_of(REQUEST_STAGES, row.u_new_status)
        requests.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "project": row.project,
                "quantity": float(row.quantity),
                "planned_date": row.planned_date,
                "status_key": stage.key if stage else None,
                "status_label": stage.label if stage else None,
                "status_value": row.u_new_status,
            }
        )

    return {
        "unit": unit,
        "projects": [
            {"project": p.project, "total": float(p.total), "request_count": int(p.requests)}
            for p in projects
        ],
        "requests": requests,
        "measured_count": common.measured_count(
            session, source=SOURCE, measured=quantity, where=[*where, asked]
        ),
        "population_count": common.population_count(session, source=SOURCE, where=where),
    }


__all__ = ["RESOURCES", "SOURCE", "TOP_PROJECTS", "board", "resource"]
