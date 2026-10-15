"""The Requests dashboard, computed in PostgreSQL.

The population is the request items **opened** in the selected range, narrowed by team and by
Impact; the rail and all four resource panels describe that one set.

**Status** is ``sc_req_item.u_new_status`` - see :mod:`app.services.dashboards.vocabulary`.

**Impact** is the catalogue variable ``is_an_urgent_production_issue``. The request read of the
synchronisation returns it as ``variables.is_an_urgent_production_issue`` and it is stored as the
text it arrived as (``urgent_production_issue_raw``); it is normalised here, never with a plain
truthiness test: ``true``/``1`` is Urgent, ``false``/``0`` is Normal, and anything else - or an
answer that never arrived - is *unknown*, never silently ``false``. A request the variable was not
read for falls back to the value the record-facts job read from its form. **Urgent** is the
requests whose answer is true; **Normal** is every request that is not Urgent, unknown ones
included.

A resource panel is two views of the same quantity: the projects that asked for the most of it
(a sum per project) and the single requests behind it. The four resources are the request item's
own columns - ``u_cpu`` and ``u_memory`` (GB), ``u_object`` and ``u_block`` (TB) - each
independent: a request that asked for CPU and block storage is one request in the population and
appears in the CPU panel and the block panel, and a total over resources is never computed.
Only a request with a positive quantity of the resource is in a panel, so an unrelated request is
never counted as an allocation of zero; a zero, a missing value and a value that did not parse
are three different things in the mirror and none is drawn as another. ``measured_count`` against
``population_count`` says how many of the period's requests asked.

Projects are grouped by the ``u_project`` identity and labelled with its display text; two
projects with one name are two bars, and a request with no project is one bar of its own. A request
the synchronisation has not read again since ``u_project`` was added is grouped by the project name
its form carried, marked ``form:`` (see ``PROJECT_KEY``), until its own identity arrives.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.record_facts import RequestItemVariables
from app.models.servicenow import RequestItem, SysUserGroup
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    KIND_CUSTOMERS,
    KIND_SUPPORTERS,
    REQUEST_STAGES,
    request_impact,
    request_impact_filter,
    stage_of,
)

#: Each resource: the quantity and the unit it is in. The request item's own column is the
#: authority; while it is NULL - a record not yet read again since the column was added - the value
#: the record-facts job read from the request's form stands in, so a card is not empty merely
#: because the synchronisation has not reached an old record. An explicit zero is not NULL and wins.
RESOURCES: dict[str, tuple[Any, str]] = {
    "object_storage": (
        func.coalesce(RequestItem.u_object, RequestItemVariables.object_storage_tb),
        "TB",
    ),
    "block_storage": (
        func.coalesce(RequestItem.u_block, RequestItemVariables.block_storage_tb),
        "TB",
    ),
    "memory": (func.coalesce(RequestItem.u_memory, RequestItemVariables.memory_gb), "GB"),
    "cpu": (func.coalesce(RequestItem.u_cpu, RequestItemVariables.cpu_gb), "GB"),
}

#: What a request is grouped by as a project: the identity of ``u_project`` - the authority - and,
#: while that is NULL (a record not yet read again since the column was added), the project name the
#: record-facts job read from the form, marked ``form:`` so it can never be mistaken for, or merged
#: with, a real identity. A request with neither has no project.
PROJECT_KEY = case(
    (RequestItem.u_project.isnot(None), RequestItem.u_project),
    (RequestItemVariables.project.isnot(None), func.concat("form:", RequestItemVariables.project)),
    else_=None,
)
PROJECT_NAME = func.coalesce(RequestItem.u_project_name, RequestItemVariables.project)

_RAW = func.lower(func.btrim(RequestItem.urgent_production_issue_raw))

#: Whether the request is an urgent production issue: true, false, or NULL for unknown. Read from
#: the variable as the request read returned it; a request it was not returned for falls back to
#: the answer the record-facts job read from the form. An explicit ``false`` is false.
URGENT = func.coalesce(
    case(
        (_RAW.in_(("true", "1", "yes")), True),
        (_RAW.in_(("false", "0", "no")), False),
        else_=None,
    ),
    RequestItemVariables.urgent_production_issue,
).cast(Boolean)

#: How many projects the chart draws.
TOP_PROJECTS = 5

#: Every query here reads the variables a request's form carried, so every query joins them.
SOURCE = RequestItem.__table__.outerjoin(
    RequestItemVariables.__table__,
    RequestItemVariables.request_item_sys_id == RequestItem.sys_id,
)


def requester_filter(kind: str) -> list[Any]:
    """Narrow to the requests of supporters or of customers, or not at all.

    A request is a *supporter's* when its assignment group sits directly under the support group
    (``SUPPORT_PARENT_GROUP_NAME``) and a *customer's* when its group sits anywhere else - under
    another group or under none. A request with no group, or with one the mirror does not know,
    is neither, and is in neither narrowing: it belongs to "all" and to nothing more specific.
    The support group is found by name, so several groups of that name all count.
    """
    if kind not in (KIND_SUPPORTERS, KIND_CUSTOMERS):
        return []
    support = select(SysUserGroup.sys_id).where(
        SysUserGroup.name == get_settings().support_parent_group_name
    )
    if kind == KIND_SUPPORTERS:
        groups = select(SysUserGroup.sys_id).where(SysUserGroup.parent.in_(support))
    else:
        groups = select(SysUserGroup.sys_id).where(
            or_(SysUserGroup.parent.is_(None), SysUserGroup.parent.not_in(support))
        )
    return [RequestItem.assignment_group.in_(groups)]


def _scope(
    range_: TimeRange, team: str | None, impacts: tuple[str, ...], requester: str = "all"
) -> list[Any]:
    return [
        *range_.applies_to(RequestItem.opened_at),
        *team_filter(RequestItem.assignment_group, team),
        *requester_filter(requester),
        *request_impact_filter(URGENT, impacts),
    ]


def board(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=SOURCE,
        status=RequestItem.u_new_status,
        where=_scope(range_, team, impacts, requester),
        stages=REQUEST_STAGES,
    )


def records(
    session: Session,
    range_: TimeRange,
    *,
    status: str,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The requests in one stage of the rail, newest first."""

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = request_impact(row.urgent)
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "project": row.project_name,
            "project_id": row.project_key,
        }

    return common.status_page(
        session,
        source=SOURCE,
        where=_scope(range_, team, impacts, requester),
        status_column=RequestItem.u_new_status,
        stages=REQUEST_STAGES,
        status_key=status,
        columns=[
            RequestItem.sys_id,
            RequestItem.number,
            RequestItem.short_description,
            RequestItem.assignment_group,
            RequestItem.opened_at,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            URGENT.label("urgent"),
        ],
        order_by=[RequestItem.opened_at.desc().nullslast(), RequestItem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )


def bar_records(
    session: Session,
    range_: TimeRange,
    *,
    kind: str,
    project: str | None,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The requests behind one project's bar of a resource chart - or behind every bar.

    Exactly the chart's own predicate: the page's scope, a positive quantity of the resource,
    and (for a bar) that project's identity, ``none`` being the requests that name no project.
    """
    quantity, unit = RESOURCES[kind]
    where = [*_scope(range_, team, impacts, requester), quantity > 0]
    if project == common.NO_GROUP:
        where.append(PROJECT_KEY.is_(None))
    elif project:
        where.append(project == PROJECT_KEY)

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = request_impact(row.urgent)
        return {
            **common.team_fields(row.assignment_group, resolution),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "project": row.project_name,
            "project_id": row.project_key,
            "quantity": float(row.quantity),
            "unit": unit,
        }

    page = common.records_page(
        session,
        source=SOURCE,
        where=where,
        columns=[
            RequestItem.sys_id,
            RequestItem.number,
            RequestItem.short_description,
            RequestItem.assignment_group,
            RequestItem.opened_at,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            URGENT.label("urgent"),
            quantity.label("quantity"),
        ],
        order_by=[quantity.desc(), RequestItem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
    )
    return {"status_key": kind, "status_label": kind, **page}


def resource(
    session: Session,
    range_: TimeRange,
    *,
    kind: str,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """The projects that asked for the most of one resource, and the biggest requests."""
    quantity, unit = RESOURCES[kind]
    where = _scope(range_, team, impacts, requester)
    asked = quantity > 0

    # Grouped by the project's identity. Two projects can share a name; a name can be edited.
    # ``max`` only picks the text of one row of a group whose rows all name the same project.
    projects = session.execute(
        select(
            PROJECT_KEY.label("project_key"),
            func.max(PROJECT_NAME).label("project_name"),
            func.sum(quantity).label("total"),
            func.count().label("requests"),
        )
        .select_from(SOURCE)
        .where(*where, asked)
        .group_by(PROJECT_KEY)
        .order_by(func.sum(quantity).desc(), PROJECT_KEY.asc().nullslast())
        .limit(TOP_PROJECTS)
    ).all()

    rows = session.execute(
        select(
            RequestItem.sys_id,
            RequestItem.number,
            RequestItem.short_description,
            RequestItem.assignment_group,
            RequestItem.u_new_status,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            URGENT.label("urgent"),
            RequestItem.opened_at,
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
        impact = request_impact(row.urgent)
        requests.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "impact": impact,
                "impact_label": IMPACT_LABELS[impact],
                "project_id": row.project_key,
                "project": row.project_name,
                "quantity": float(row.quantity),
                "opened_at": row.opened_at.isoformat() if row.opened_at is not None else None,
                "status_key": stage.key if stage else None,
                "status_label": stage.label if stage else None,
                "status_value": row.u_new_status,
            }
        )

    return {
        "unit": unit,
        "projects": [
            {
                "project_id": p.project_key,
                "project": p.project_name,
                "total": float(p.total),
                "request_count": int(p.requests),
            }
            for p in projects
        ],
        "requests": requests,
        "measured_count": common.measured_count(
            session, source=SOURCE, measured=quantity, where=[*where, asked]
        ),
        "population_count": common.population_count(session, source=SOURCE, where=where),
    }


__all__ = [
    "bar_records",
    "RESOURCES",
    "URGENT",
    "SOURCE",
    "TOP_PROJECTS",
    "board",
    "records",
    "requester_filter",
    "resource",
]
