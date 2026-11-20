"""The Requests dashboard, computed in PostgreSQL.

The population is the request items **opened** in the selected range, narrowed by team and by
Impact. The rail describes that set - every request, by the stage it is in now - and the four
resource panels describe the **closed** ones of it (the owner, 2026-10-27): what was asked for and
delivered, not what is still being asked for. Their bars, tables, totals and the lists behind the
bars all rest on the same closed requests.

**Status** is ``sc_req_item.state`` - see :mod:`app.services.dashboards.vocabulary`.

**Impact** is the catalogue variable ``is_an_urgent_production_issue``. The request read of the
synchronisation returns it as ``variables.is_an_urgent_production_issue`` and it is stored as the
text it arrived as (``urgent_production_issue_raw``); it is normalised here, never with a plain
truthiness test: ``true``/``1`` is Urgent, ``false``/``0`` is Normal, and anything else - or an
answer that never arrived - is *unknown*, never silently ``false``. A request the variable was not
read for falls back to the value the record-facts job read from its form. **Urgent** is the
requests whose answer is true; **Normal** is every request that is not Urgent, unknown ones
included.

A resource panel is two views of the same quantity: the projects that asked for the most of it
(a sum per project) and the single requests behind it. The four resources are the answers on the
request's form (CPU and memory in GB, object and block storage in TB; the retired ``u_cpu``,
``u_memory``, ``u_object`` and ``u_block`` columns are only a fallback) - each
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
from app.models.servicenow import RequestItem
from app.schemas.time_range import TimeRange
from app.services.analytics.common import team_filter, team_resolution
from app.services.dashboards import common
from app.services.dashboards import search_filters as filters
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    KIND_CUSTOMERS,
    KIND_SUPPORTERS,
    LADDER_REQUEST,
    REQUEST_CLOSED,
    REQUEST_IMPACTS,
    REQUEST_STAGES,
    request_impact,
    request_impact_filter,
    request_impact_sla_order,
    stage_clause,
    stage_key,
    stage_of,
)
from app.services.servicenow.request_names import request_name_expression
from app.services.servicenow.visibility import visible_requests

#: Each resource: the quantity and the unit it is in. The request's answer on its form (the
#: record-facts job's variable fact) is the authority; the retired ``sc_req_item`` column is read
#: only while that is NULL - a record whose form was never read - so a value that is no longer
#: refreshed can never outrank a fresh answer. An explicit zero is not NULL and wins.
RESOURCES: dict[str, tuple[Any, str]] = {
    "object_storage": (
        func.coalesce(RequestItemVariables.object_storage_tb, RequestItem.u_object),
        "TB",
    ),
    "block_storage": (
        func.coalesce(RequestItemVariables.block_storage_tb, RequestItem.u_block),
        "TB",
    ),
    "memory": (func.coalesce(RequestItemVariables.memory_gb, RequestItem.u_memory), "GB"),
    "cpu": (func.coalesce(RequestItemVariables.cpu_gb, RequestItem.u_cpu), "GB"),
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


#: The key under ``request_item.attributes`` that holds the parent of the request's assignment
#: group (``assignment_group.parent``, read in the request's own GET): ``{"value", "label"}``.
GROUP_PARENT_KEY = "group_parent"


def requester_filter(kind: str) -> list[Any]:
    """Narrow to the requests of supporters or of customers, or not at all.

    A request is a *supporter's* when its assignment group sits directly under the support group
    (``SUPPORT_PARENT_GROUP_NAME``) and a *customer's* when its group sits anywhere else - under
    another group or under none. The group's parent is read with the request itself
    (``assignment_group.parent``), so no mirror of the group table is asked and no group can be
    "unknown". A request with no group, or one not read since the parent was added to the read
    (no ``group_parent`` key yet), is neither, and is in neither narrowing: it belongs to "all" and
    to nothing more specific. The support group is found by name, so several groups of that name
    all count.
    """
    if kind not in (KIND_SUPPORTERS, KIND_CUSTOMERS):
        return []
    parent_name = RequestItem.attributes[GROUP_PARENT_KEY]["label"].astext
    support_name = get_settings().support_parent_group_name
    if kind == KIND_SUPPORTERS:
        return [parent_name == support_name]
    return [
        RequestItem.assignment_group.is_not(None),
        # Read, with a parent that is not the support group, or with none (a JSON null).
        RequestItem.attributes.has_key(GROUP_PARENT_KEY),
        or_(parent_name.is_(None), parent_name != support_name),
    ]


def cluster_filter(cluster: str | None) -> list[Any]:
    """Narrow to the requests of one cluster (its catalogue variable ``cluster``), or not at all.

    The cluster is the text the mirror keeps (the variable's display text), compared as it was
    written: a page offers the clusters the mirror holds (:func:`cluster_options`), so what it sends
    is one of them. A request with no cluster is in no cluster's narrowing and in "all".
    """
    wanted = (cluster or "").strip()
    return [RequestItem.cluster == wanted] if wanted else []


def cluster_options(session: Session) -> list[dict[str, Any]]:
    """The clusters the requests the page can show carry, by name, with how many requests each."""
    rows = session.execute(
        select(RequestItem.cluster, func.count())
        .where(
            RequestItem.cluster.is_not(None),
            func.btrim(RequestItem.cluster) != "",
            *visible_requests(RequestItem.state),
        )
        .group_by(RequestItem.cluster)
    ).all()
    named = sorted(((str(name), int(count)) for name, count in rows), key=lambda r: r[0].casefold())
    return [{"value": name, "label": name, "count": count} for name, count in named]


def _scope(
    range_: TimeRange,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    cluster: str | None = None,
) -> list[Any]:
    return [
        *range_.applies_to(RequestItem.opened_at),
        *team_filter(RequestItem.assignment_group, team),
        *requester_filter(requester),
        *cluster_filter(cluster),
        *request_impact_filter(URGENT, impacts),
        # Read and stored, never shown: Closed Incomplete and On Hold (the registry says which).
        *visible_requests(RequestItem.state),
    ]


def _closed_scope(
    range_: TimeRange,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    cluster: str | None = None,
) -> list[Any]:
    """The page's scope narrowed to the closed requests: what the resource panels draw.

    The stage is the registry's (``request_state``: its ``closed`` key is Closed Complete), so a
    deployment that words or numbers it differently changes nothing here.
    """
    return [
        *_scope(range_, team, impacts, requester, cluster),
        stage_clause(RequestItem.state, LADDER_REQUEST, REQUEST_CLOSED),
    ]


def board(
    session: Session,
    range_: TimeRange,
    *,
    team: str | None,
    impacts: tuple[str, ...],
    requester: str = "all",
    cluster: str | None = None,
) -> dict[str, Any]:
    return common.stage_counts(
        session,
        source=SOURCE,
        status=RequestItem.state,
        ladder=LADDER_REQUEST,
        where=_scope(range_, team, impacts, requester, cluster),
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
    cluster: str | None = None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The requests in one stage of the rail, newest first."""

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = request_impact(row.urgent)
        return {
            **common.team_fields(row.assignment_group, resolution),
            **common.state_fields(
                stages=REQUEST_STAGES, ladder=LADDER_REQUEST, table="sc_req_item", state=row.state
            ),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "service": services.get(row.business_service),
            "project": row.project_name,
            "project_id": row.project_key,
            "cluster": row.cluster,
        }

    return common.status_page(
        session,
        source=SOURCE,
        where=_scope(range_, team, impacts, requester, cluster),
        status_column=RequestItem.state,
        ladder=LADDER_REQUEST,
        stages=REQUEST_STAGES,
        status_key=status,
        columns=[
            RequestItem.sys_id,
            RequestItem.number,
            request_name_expression().label("short_description"),
            RequestItem.assignment_group,
            RequestItem.state,
            RequestItem.opened_at,
            RequestItem.business_service,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            RequestItem.cluster,
            URGENT.label("urgent"),
        ],
        order_by=[RequestItem.opened_at.desc().nullslast(), RequestItem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
        prepare=prepare,
    )


def _impact_options(word: str) -> list[Any]:
    """The requests whose SLA column says this word (``Urgent`` or ``Normal``)."""
    options: list[Any] = []
    for key in REQUEST_IMPACTS:
        if word.casefold() in IMPACT_LABELS[key].casefold():
            options.extend(request_impact_filter(URGENT, (key,)))
    return options


def search_fields() -> tuple[filters.Field, ...]:
    """What the requests list can be filtered and ordered by, in the words of the Requests page."""

    def impact_chosen(keys: list[str]) -> Any:
        # Urgent is a request whose answer is yes; Normal is every one that is not - an answer of
        # no and an answer nobody read alike - as the page's own filter reads them.
        clauses = []
        if "urgent" in keys:
            clauses.append(URGENT.is_(True))
        if "normal" in keys:
            clauses.append(URGENT.is_distinct_from(True))
        return or_(*clauses) if clauses else filters.never()

    return (
        filters.Field("number", "מספר", filters.TEXT, RequestItem.number),
        filters.Field("name", "שם", filters.TEXT, request_name_expression()),
        filters.Field(
            "status",
            "סטטוס",
            filters.CHOICE,
            RequestItem.state,
            options=lambda session: filters.stage_options(REQUEST_STAGES),
            chosen=filters.stage_chosen(RequestItem.state, LADDER_REQUEST),
            sort=filters.stage_order(RequestItem.state, LADDER_REQUEST, REQUEST_STAGES),
            text_valued=False,
        ),
        filters.Field(
            "team",
            "צוות",
            filters.CHOICE,
            RequestItem.assignment_group,
            options=lambda session: filters.group_options(session, RequestItem.assignment_group),
            sort=filters.group_name(RequestItem.assignment_group),
        ),
        filters.Field(
            "service",
            "שירות",
            filters.CHOICE,
            RequestItem.business_service,
            options=lambda session: filters.service_options(session, RequestItem.business_service),
            sort=filters.service_name(RequestItem.business_service),
        ),
        filters.Field("project", "פרויקט", filters.TEXT, PROJECT_NAME),
        filters.Field(
            "cluster",
            "קלאסטר",
            filters.CHOICE,
            RequestItem.cluster,
            options=lambda session: filters.named_options(session, RequestItem.cluster),
            sort=RequestItem.cluster,
        ),
        filters.Field(
            "impact",
            "SLA",
            filters.CHOICE,
            URGENT,
            options=lambda session: [
                filters.Option(key, IMPACT_LABELS[key]) for key in REQUEST_IMPACTS
            ],
            chosen=impact_chosen,
            sort=case((URGENT.is_(True), 0), else_=1),
            text_valued=False,
        ),
        filters.Field("opened", "נפתח בתאריך", filters.DATE, RequestItem.opened_at),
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
    """Every request the page can show, newest first, narrowed by the words typed, by the
    conditions of ``search_fields`` and ordered by a column when the reader pressed one."""
    fields = search_fields()

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = request_impact(row.urgent)
        return {
            **common.team_fields(row.assignment_group, resolution),
            **common.state_fields(
                stages=REQUEST_STAGES, ladder=LADDER_REQUEST, table="sc_req_item", state=row.state
            ),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "service": services.get(row.business_service),
            "project": row.project_name,
            "project_id": row.project_key,
            "cluster": row.cluster,
        }

    return common.records_page(
        session,
        source=SOURCE,
        where=[
            *visible_requests(RequestItem.state),
            *common.search_clauses(
                common.search_words(query),
                text_columns=[
                    RequestItem.number,
                    request_name_expression(),
                    PROJECT_NAME,
                    RequestItem.cluster,
                ],
                service_column=RequestItem.business_service,
                group_column=RequestItem.assignment_group,
                state_column=RequestItem.state,
                ladder=LADDER_REQUEST,
                stages=REQUEST_STAGES,
                extra=_impact_options,
            ),
            *filters.build(fields, conditions, match=match),
        ],
        columns=[
            RequestItem.sys_id,
            RequestItem.number,
            request_name_expression().label("short_description"),
            RequestItem.assignment_group,
            RequestItem.state,
            RequestItem.opened_at,
            RequestItem.business_service,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            RequestItem.cluster,
            URGENT.label("urgent"),
        ],
        order_by=filters.order_clauses(fields, sort, [RequestItem.sys_id.asc()])
        or [RequestItem.opened_at.desc().nullslast(), RequestItem.sys_id.asc()],
        to_record=to_record,
        prepare=prepare,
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
    cluster: str | None = None,
    offset: int = 0,
    limit: int = 10,
) -> dict[str, Any]:
    """The requests behind one project's bar of a resource chart - or behind every bar.

    Exactly the chart's own predicate: the page's scope narrowed to the closed requests, a positive
    quantity of the resource, and (for a bar) that project's identity, ``none`` being the requests
    that name no project.
    """
    quantity, unit = RESOURCES[kind]
    where = [*_closed_scope(range_, team, impacts, requester, cluster), quantity > 0]
    if project == common.NO_GROUP:
        where.append(PROJECT_KEY.is_(None))
    elif project:
        where.append(project == PROJECT_KEY)

    services: dict[str, str | None] = {}

    def prepare(rows: list[Any]) -> None:
        services.update(common.service_names(session, (row.business_service for row in rows)))

    def to_record(row: Any, resolution: dict[str, Any]) -> dict[str, Any]:
        impact = request_impact(row.urgent)
        return {
            **common.team_fields(row.assignment_group, resolution),
            **common.state_fields(
                stages=REQUEST_STAGES, ladder=LADDER_REQUEST, table="sc_req_item", state=row.state
            ),
            "sys_id": row.sys_id,
            "number": row.number,
            "short_description": row.short_description,
            "impact": impact,
            "impact_label": IMPACT_LABELS[impact] if impact else None,
            "date": row.opened_at.isoformat() if row.opened_at is not None else None,
            "service": services.get(row.business_service),
            "project": row.project_name,
            "project_id": row.project_key,
            "cluster": row.cluster,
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
            request_name_expression().label("short_description"),
            RequestItem.assignment_group,
            RequestItem.state,
            RequestItem.opened_at,
            RequestItem.business_service,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            RequestItem.cluster,
            URGENT.label("urgent"),
            quantity.label("quantity"),
        ],
        order_by=[quantity.desc(), RequestItem.sys_id.asc()],
        to_record=to_record,
        offset=offset,
        limit=limit,
        prepare=prepare,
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
    cluster: str | None = None,
    limit: int = common.DEFAULT_RECORDS,
) -> dict[str, Any]:
    """The projects that asked for the most of one resource, and the biggest requests.

    Only closed requests are in it: the panel says what was asked for and delivered. The rail above
    it still counts every request by the stage it is in.
    """
    quantity, unit = RESOURCES[kind]
    where = _closed_scope(range_, team, impacts, requester, cluster)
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
            request_name_expression().label("short_description"),
            RequestItem.assignment_group,
            RequestItem.state,
            RequestItem.business_service,
            PROJECT_KEY.label("project_key"),
            PROJECT_NAME.label("project_name"),
            RequestItem.cluster,
            URGENT.label("urgent"),
            RequestItem.opened_at,
            quantity.label("quantity"),
        )
        .select_from(SOURCE)
        .where(*where, asked)
        .order_by(quantity.desc(), RequestItem.sys_id.asc())
        .limit(common.bounded(limit))
    ).all()
    # The biggest requests are chosen above; the table lays them out by its SLA column first -
    # Urgent, then Normal - and by the quantity within each level (2026-11-20).
    rows = sorted(
        rows,
        key=lambda row: (request_impact_sla_order(row.urgent), -float(row.quantity), row.sys_id),
    )

    resolution = team_resolution(session)
    services = common.service_names(session, (row.business_service for row in rows))
    requests: list[dict[str, Any]] = []
    for row in rows:
        stage = stage_of(REQUEST_STAGES, stage_key(LADDER_REQUEST, row.state))
        impact = request_impact(row.urgent)
        requests.append(
            {
                **common.team_fields(row.assignment_group, resolution),
                "sys_id": row.sys_id,
                "number": row.number,
                "short_description": row.short_description,
                "impact": impact,
                "impact_label": IMPACT_LABELS[impact],
                "service": services.get(row.business_service),
                "project_id": row.project_key,
                "project": row.project_name,
                "cluster": row.cluster,
                "quantity": float(row.quantity),
                "opened_at": row.opened_at.isoformat() if row.opened_at is not None else None,
                "status_key": stage.key if stage else None,
                "status_label": stage.label if stage else None,
                "status_value": None if row.state is None else str(row.state),
            }
        )

    # Every request that asked, not only the projects drawn: the figure at the foot of the chart.
    total_quantity = session.execute(
        select(func.coalesce(func.sum(quantity), 0)).select_from(SOURCE).where(*where, asked)
    ).scalar_one()

    return {
        "unit": unit,
        "status_key": REQUEST_CLOSED,
        "total_quantity": float(total_quantity),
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
    "cluster_filter",
    "cluster_options",
    "records",
    "requester_filter",
    "resource",
]
