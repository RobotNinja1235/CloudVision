"""Authoritative answers, and the eligible population for semantic ones.

Two jobs, and they are the same job seen from two sides.

**Structured facts.** Counts, groupings and averages come from PostgreSQL over
the mirror. A model asked to count retrieved chunks is counting the sample it
happened to be shown, not the population - and the answer it produces looks
exactly like a real number. So the number is computed here and the model is
told what it is.

**Retrieval eligibility.** Some constraints a question carries cannot be
expressed against the search index at all. Team, service and customer live on
the mirror as ServiceNow reference sys_ids, and Phase 10 does not put them in
the searchable document - correctly, because they are structured facts rather
than things anyone searches for in prose.

Rather than teach the index about them, this module answers *which records
qualify* and hands the **query** to retrieval:

    question -> entity resolution -> eligibility SELECT
             -> retrieval WHERE source_identity IN (that SELECT)
             -> vector ranking -> LIMIT k

The eligible set is never materialised in Python. A constraint matching forty
thousand records is forty thousand rows PostgreSQL never sends anywhere, and
the predicate still lands before the ranking - which is the property that
makes this correct rather than merely faster.

Nothing here executes generated SQL. Every operation is a named function over
an allow-listed table, and the plan chooses between them by enum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    CmdbCiService,
)
from app.services.assistant.plans import (
    FULL_LIST_THRESHOLD,
    MAX_RESULT_LIMIT,
    GroupDimension,
    Lifecycle,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.changeforge.classification import effective_change_type
from app.services.search.sources import SERVICENOW_MODELS

#: What a reader is told a structured number came from.
#:
#: ``Q1`` is a citation token - it exists so the model can point at this fact and
#: so the answer text can be checked against the package. It is not a name, and
#: shown on a source card it tells a reader nothing. The fact that PostgreSQL
#: computed the number over the mirror is precisely why it is authoritative, so
#: that is what the card says.
STRUCTURED_LABEL = "CloudVision · חישוב מהמסד"


class UnsupportedQueryError(ValueError):
    """The plan asked for something this layer deliberately cannot do.

    Raised rather than approximated. A time axis a table does not have, or a
    grouping dimension it does not carry, is a planning mistake - and answering
    it with the nearest available column would produce a number that looks
    right and means something else.
    """


#: Which column each time axis means, per table. Explicit rather than derived,
#: because the interesting cases are the ones where a table simply has no such
#: column: only ``change_request`` has planned and actual execution times, so
#: "activities that started last week" is meaningless for an incident.
_TIME_COLUMNS: dict[str, dict[TimeAxis, str]] = {
    CHANGE_TABLE: {
        TimeAxis.CREATED: "sys_created_on",
        TimeAxis.UPDATED: "sys_updated_on",
        TimeAxis.PLANNED_START: "start_date",
        TimeAxis.ACTUAL_START: "db_actual_start_date",
    },
    # **`opened_at`, not `sys_created_on`.** They are different columns and they
    # disagree: on this deployment 47 of 100 incidents carry a different value
    # in each. `sys_created_on` is when the row appeared in ServiceNow;
    # `opened_at` is when the incident was opened, which is what "נפתחו" asks
    # about and what an operator means by a recent ticket.
    INCIDENT_TABLE: {
        TimeAxis.CREATED: "opened_at",
        TimeAxis.UPDATED: "sys_updated_on",
    },
    PROBLEM_TABLE: {
        TimeAxis.CREATED: "opened_at",
        TimeAxis.UPDATED: "sys_updated_on",
    },
    REQUEST_ITEM_TABLE: {
        TimeAxis.CREATED: "opened_at",
        TimeAxis.UPDATED: "sys_updated_on",
    },
}

#: The axis a question means when it does not say, per table.
#:
#: "Recent activities" and "recent tickets" are not the same question about two
#: tables - they are questions about two different clocks. A change is placed in
#: time by when it ran; an incident, problem or request by when it was opened.
#: Defaulting everything to `created` answered "which changes were *entered into
#: ServiceNow* last week", which is a question nobody asks.
DEFAULT_AXES: dict[str, TimeAxis] = {
    CHANGE_TABLE: TimeAxis.ACTIVITY_START,
    INCIDENT_TABLE: TimeAxis.CREATED,
    PROBLEM_TABLE: TimeAxis.CREATED,
    REQUEST_ITEM_TABLE: TimeAxis.CREATED,
}


def default_axis(table: str) -> TimeAxis:
    """Which clock this table is read by when the question does not say."""
    return DEFAULT_AXES.get(table, TimeAxis.CREATED)


#: The ``u_state`` codes that mean a change is still in flight.
#:
#: Change is the one mirror with no ``active`` column - ChangeForge stopped
#: requesting it, because ``u_state`` is the instance's own six-value ladder and
#: is the authority for this table. Everything before Closed and Cancelled is
#: open; nothing else is.
_CHANGE_OPEN_STATES: tuple[int, ...] = (-5, -3, -2, -1)
_CHANGE_ENDED_STATES: tuple[int, ...] = (3, 4)


def _lifecycle_clause(table: str, lifecycle: Lifecycle) -> Any:
    """Open or closed, resolved against this table's authoritative column.

    ``active`` where the source provides it: the source contract documents it as
    "whether the record is open", and unlike a list of state codes it cannot go
    stale when the instance adds a choice. On this deployment the two already
    disagree - a problem sits at Root Cause Analysis with ``active`` false and
    another at Resolved with it true - and ``active`` is the column that answers
    the question that was asked.
    """
    if table == CHANGE_TABLE:
        codes = _CHANGE_OPEN_STATES if lifecycle is Lifecycle.OPEN else _CHANGE_ENDED_STATES
        return _column(table, "u_state").in_(list(codes))
    column = getattr(SERVICENOW_MODELS[table], "active", None)
    if column is None:
        raise UnsupportedQueryError(f"{table} has no lifecycle column")
    return column.is_(lifecycle is Lifecycle.OPEN)


def supports_lifecycle(table: str) -> bool:
    """Whether open/closed has an authoritative answer for this table."""
    if table == CHANGE_TABLE:
        return True
    return getattr(SERVICENOW_MODELS.get(table), "active", None) is not None


#: Which mirror column each grouping dimension means. ``TEAM``, ``SERVICE`` and
#: ``CUSTOMER`` are ServiceNow reference sys_ids - the values are identities,
#: not display names, which is exactly why resolving a user's words to one is a
#: separate deterministic step.
#:
#: Capability is per dataset, and a dimension listed here is not thereby
#: available everywhere. ``_column`` raises :class:`UnsupportedQueryError` for a
#: table that lacks the column, which routes the question to the established
#: clarification behaviour instead of a wrong answer:
#:
#: ===============  ================================================
#: customer/company
#: ===============  ================================================
#: change_request   unsupported - ChangeForge dropped ``company``
#: problem          unsupported - ``company`` was never mirrored
#: incident         supported
#: sc_req_item      supported
#: ===============  ================================================
#:
#: Two tables lacking a dimension is not a reason to degrade it globally: a
#: question about incident customers is still answerable, and answering it is
#: not made less correct by a Change question that is not.
#: Which physical column each dimension groups by.
#:
#: ``STATE`` resolves through :func:`_state_column`, not through this table:
#: Change keeps its lifecycle in ``u_state`` and the other three mirrors keep
#: theirs in the built-in ``state``, so one name here would be wrong for
#: somebody. ``_column`` raises when a table lacks the attribute, which is what
#: turns "this dataset does not support that" into a refusal rather than a
#: query against a column that means something else.
_DIMENSION_COLUMNS: dict[GroupDimension, str] = {
    GroupDimension.STATE: "state",
    GroupDimension.CHANGE_TYPE: "db_change_type",
    GroupDimension.TEAM: "assignment_group",
    GroupDimension.SERVICE: "business_service",
    GroupDimension.CUSTOMER: "company",
    GroupDimension.PRIORITY: "priority",
}


def _column(table: str, name: str) -> Any:
    """The column a dimension groups on.

    ``db_change_type`` is the one dimension that is not read as itself: it
    can be NULL, and the product has no "unclassified" category.
    `effective_change_type()` coalesces to `תחזוקה`, so a grouping here agrees
    with the dashboard and with the Change search document rather than
    inventing a bucket only this path would show.
    """
    if table == CHANGE_TABLE and name == "db_change_type":
        return effective_change_type()
    model = SERVICENOW_MODELS[table]
    column = getattr(model, name, None)
    if column is None:
        raise UnsupportedQueryError(f"{table} has no column {name}")
    return column


def _time_column(table: str, axis: TimeAxis) -> Any:
    if axis is TimeAxis.ACTIVITY_START:
        if table != CHANGE_TABLE:
            raise UnsupportedQueryError(
                f"{table} has no activity start; only a change has an execution window"
            )
        # A coalesce rather than a column, and that is the definition: an
        # activity is placed by when it ran, or by when it is due to run if it
        # has not. Both filtering and ordering go through here, so the two
        # cannot drift apart.
        return func.coalesce(_column(table, "db_actual_start_date"), _column(table, "start_date"))
    axes = _TIME_COLUMNS.get(table, {})
    if axis not in axes:
        raise UnsupportedQueryError(
            f"{table} has no {axis} time axis; asking it that question would need a "
            "different column and would mean something else"
        )
    return _column(table, axes[axis])


def _state_column_name(table: str) -> str:
    """The lifecycle column for this table.

    Change was realigned onto the instance's custom ``u_state``; Incident,
    Problem and Request Item continue to use ServiceNow's built-in ``state``.
    Resolved by table rather than assumed, because the two enumerations differ
    and a query built against the wrong one still runs.
    """
    return "u_state" if table == CHANGE_TABLE else "state"


def _dimension_column(table: str, dimension: GroupDimension) -> Any:
    if dimension is GroupDimension.STATE:
        return _column(table, _state_column_name(table))
    return _column(table, _DIMENSION_COLUMNS[dimension])


def supports_axis(table: str, axis: TimeAxis) -> bool:
    """Whether this table has a real column for that time axis.

    Exposed so the planner can refuse the question rather than letting it reach
    execution and raise. "Incidents that started last week" has no answer: the
    mirror has no execution-start column for incidents, and the nearest one
    would silently mean something else.
    """
    if axis is TimeAxis.ACTIVITY_START:
        return table == CHANGE_TABLE
    return axis in _TIME_COLUMNS.get(table, {})


def supports_dimension(table: str, dimension: GroupDimension) -> bool:
    """Whether this table carries the column that dimension groups by."""
    if dimension is GroupDimension.STATE:
        name: str | None = _state_column_name(table)
    else:
        name = _DIMENSION_COLUMNS.get(dimension)
    if name is None:
        return False
    return getattr(SERVICENOW_MODELS[table], name, None) is not None


def constraints(table: str, *, filters: PlanFilters, time_range: TimeRange | None) -> list[Any]:
    """Every WHERE clause the question implies, for this table.

    One definition, used by both jobs. The structured count and the retrieval
    eligibility subquery must agree about which records the question is
    about - if they can drift, a hybrid answer reports a number over one
    population and narrative over another, and nothing in the output would
    reveal it.
    """
    clauses: list[Any] = []
    if filters.teams:
        clauses.append(_column(table, "assignment_group").in_(list(filters.teams)))
    if filters.services:
        clauses.append(_column(table, "business_service").in_(list(filters.services)))
    if filters.customers:
        clauses.append(_column(table, "company").in_(list(filters.customers)))
    if filters.states:
        clauses.append(_column(table, _state_column_name(table)).in_(list(filters.states)))
    if filters.lifecycle is not None:
        clauses.append(_lifecycle_clause(table, filters.lifecycle))
    if filters.change_types:
        if table != CHANGE_TABLE:
            raise UnsupportedQueryError("only changes carry a classification")
        # The effective category, so a filter agrees with the chart and with
        # the search document. An activity nothing has classified counts as
        # `תחזוקה`, which is the answer the product gives everywhere else.
        clauses.append(effective_change_type().in_(list(filters.change_types)))
    if time_range is not None:
        column = _time_column(table, time_range.axis)
        clauses.append(column >= time_range.start)
        clauses.append(column < time_range.end)
    return clauses


def eligible_identities(
    table: str, *, filters: PlanFilters, time_range: TimeRange | None
) -> Select[tuple[str]]:
    """The identities semantic retrieval may rank, as a query.

    Deliberately returns the ``SELECT`` rather than its rows. Handed to
    :class:`app.services.search.filters.SearchFilters`, it becomes a subquery
    inside the retrieval statement, so PostgreSQL narrows the candidate set
    before the vector ordering - not Python afterwards, which would drop
    eligible records that ranked below an ineligible top-k.
    """
    model = SERVICENOW_MODELS[table]
    statement = select(model.sys_id)
    for clause in constraints(table, filters=filters, time_range=time_range):
        statement = statement.where(clause)
    return statement


@dataclass(frozen=True)
class StructuredFact:
    """One deterministic result, with the query that produced it.

    Provenance is the query itself - the operation, the table, the filters and
    the window. A count over two hundred records is not evidenced by three
    retrieved chunks, and presenting it that way would misattribute the number
    to sources that did not produce it.
    """

    evidence_id: str
    operation: StructuredOperation
    table: str
    value: Any
    unit: str | None = None
    time_range: TimeRange | None = None
    filters: PlanFilters = field(default_factory=PlanFilters)
    contributing_count: int = 0
    #: A few real records, when they help a reader check the number. Support,
    #: never the citation for the aggregate itself.
    representative: tuple[dict[str, Any], ...] = ()
    #: Where a listing's page started. Non-zero only on a continuation, and
    #: carried because the renderer cannot otherwise tell the first ten records
    #: from the second ten - "להלן 10 האחרונים" is a false statement about rows
    #: eleven to twenty.
    offset: int = 0
    #: When the newest record in this dataset was placed, on the dataset's own
    #: clock. Set **only when the result is empty**, because that is the only
    #: time it changes the answer.
    #:
    #: "No incidents opened in the last seven days" and "CloudVision has no
    #: information" are different statements, and a reader cannot tell them
    #: apart from a bare zero. On this deployment the newest incident is nine
    #: days old, so a perfectly correct zero looks exactly like a broken
    #: assistant. One extra query, on the one path where it is worth it.
    source_newest: datetime | None = None

    @property
    def display_label(self) -> str:
        """What a reader is told this number came from.

        Not the evidence id. "Q1" beside a count names nothing; the fact that
        PostgreSQL computed it over the mirror is the whole reason the number is
        authoritative, so that is what the card says.
        """
        return STRUCTURED_LABEL

    def as_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "evidence_type": "structured",
            "display_label": self.display_label,
            "operation": str(self.operation),
            "source_table": self.table,
            "value": self.value,
            "unit": self.unit,
            "time_range": self.time_range.as_dict() if self.time_range else None,
            "filters": self.filters.as_dict(),
            "contributing_count": self.contributing_count,
            "representative_records": list(self.representative),
            "offset": self.offset,
            "source_newest": self.source_newest.isoformat() if self.source_newest else None,
        }


def newest_record(session: Session, table: str) -> datetime | None:
    """When this dataset was last added to, on the clock it is read by.

    Unfiltered on purpose: the question is "how fresh is this source", not "how
    fresh is the slice you asked about". Read on the table's own default axis,
    so an incident answers with when the newest one was opened and a change with
    when the newest activity ran.
    """
    model = SERVICENOW_MODELS.get(table)
    if model is None:
        return None
    column = _time_column(table, default_axis(table))
    value = session.execute(select(func.max(column))).scalar_one_or_none()
    return value if isinstance(value, datetime) else None


def _service_lookup(
    session: Session,
    request: StructuredRequest,
    *,
    filters: PlanFilters,
    evidence_id: str,
) -> StructuredFact:
    """The catalogue rows the question resolved to, as themselves.

    The resolver has already done the hard part - "mongo", "Mongo DB" and
    "BSN0001058" all became the same pair of stored forms - so this reads the
    rows those identify and returns them. Both forms are matched because the
    mirror is asymmetric: a change stores the service's display name and an
    incident stores its sys_id, and the resolver hands over both.

    Only what the catalogue actually holds is returned. A sparse row comes back
    sparse; filling it in from what a model knows about MongoDB would describe
    the technology rather than this deployment, which is the one thing a service
    answer must not do.
    """
    wanted = list(filters.services)
    rows = (
        session.execute(
            select(CmdbCiService).where(
                or_(
                    CmdbCiService.sys_id.in_(wanted),
                    CmdbCiService.name.in_(wanted),
                    CmdbCiService.number.in_(wanted),
                )
            )
        )
        .scalars()
        .all()
        if wanted
        else []
    )
    services = tuple(
        {
            "sys_id": row.sys_id,
            "name": row.name,
            "number": row.number,
            "short_description": row.short_description,
            "operational_status": row.operational_status,
            "assignment_group": row.assignment_group,
        }
        for row in rows
    )
    return StructuredFact(
        evidence_id=evidence_id,
        operation=request.operation,
        table=request.table,
        value=list(services),
        unit="services",
        filters=filters,
        contributing_count=len(services),
        representative=services,
    )


def _record_summary(row: Any) -> dict[str, Any]:
    """The handful of fields a source card needs. Never the whole record.

    ``state`` here is the *concept* - the lifecycle value of whichever dataset
    the row came from - not a ServiceNow column name. Change keeps that value
    in ``u_state`` and the other three in the built-in ``state``, and the two
    are read in that order because a row has exactly one of them: the ORM split
    the attribute so that a Change cannot answer to ``state`` at all.
    """
    lifecycle = getattr(row, "u_state", None)
    if lifecycle is None:
        lifecycle = getattr(row, "state", None)
    return {
        "sys_id": row.sys_id,
        "number": getattr(row, "number", None),
        "short_description": getattr(row, "short_description", None),
        "state": lifecycle,
        "sys_updated_on": (
            row.sys_updated_on.isoformat() if getattr(row, "sys_updated_on", None) else None
        ),
    }


def execute(
    session: Session,
    request: StructuredRequest,
    *,
    filters: PlanFilters,
    time_range: TimeRange | None,
    evidence_id: str = "Q1",
    identities: tuple[str, ...] = (),
) -> StructuredFact:
    """Run one bounded operation and return it with its provenance."""
    table = request.table

    if request.operation is StructuredOperation.SERVICE_LOOKUP:
        return _service_lookup(session, request, filters=filters, evidence_id=evidence_id)

    model = SERVICENOW_MODELS[table]
    where = constraints(table, filters=filters, time_range=time_range)
    if identities:
        where.append(model.sys_id.in_(list(identities)))

    def _apply(statement: Select[Any]) -> Select[Any]:
        for clause in where:
            statement = statement.where(clause)
        return statement

    def _freshness(matched: int) -> datetime | None:
        """How fresh the source is, asked only when the answer is empty.

        A zero with no context reads as "CloudVision knows nothing". A zero
        beside "the newest record here is from the eighth" reads as what it is:
        a correct answer about a window the data does not reach into.
        """
        return newest_record(session, table) if matched == 0 else None

    if request.operation is StructuredOperation.COUNT_RECORDS:
        total = session.execute(
            _apply(select(func.count()).select_from(model.__table__))
        ).scalar_one()
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=table,
            value=int(total),
            unit="records",
            time_range=time_range,
            filters=filters,
            contributing_count=int(total),
            source_newest=_freshness(int(total)),
        )

    if request.operation is StructuredOperation.GROUP_COUNT:
        assert request.group_by is not None
        column = _dimension_column(table, request.group_by)
        rows = session.execute(
            _apply(select(column, func.count()).group_by(column).order_by(func.count().desc()))
        ).all()
        grouped = {str(key) if key is not None else "": int(count) for key, count in rows}
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=table,
            value=grouped,
            unit=str(request.group_by),
            time_range=time_range,
            filters=filters,
            contributing_count=sum(grouped.values()),
            source_newest=_freshness(sum(grouped.values())),
        )

    if request.operation is StructuredOperation.AVERAGE_FIELD:
        assert request.average_field is not None
        column = _column(table, str(request.average_field))
        average, contributing = session.execute(
            _apply(select(func.avg(column), func.count(column)))
        ).one()
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=table,
            value=_readable(average),
            unit=str(request.average_field),
            time_range=time_range,
            filters=filters,
            contributing_count=int(contributing or 0),
        )

    if request.operation is StructuredOperation.LIST_RECORDS:
        # **The total first, and it is not the length of the page.** A listing
        # answers "which ones", and a reader shown ten rows has no way to tell a
        # complete answer from a truncated one. The count decides how many rows
        # to fetch and travels with them either way, so the renderer can say
        # "eight" or "ten of sixty-five" rather than leaving it to be inferred.
        total = int(
            session.execute(_apply(select(func.count()).select_from(model.__table__))).scalar_one()
        )
        wanted = total if total <= FULL_LIST_THRESHOLD else request.limit
        page = min(max(wanted, 1), MAX_RESULT_LIMIT)
        # **Total order, or pagination is a lie.**
        #
        # Newest first on the clock this table is read by - but a timestamp is
        # not unique, and three incidents on this deployment share one. With
        # ties, PostgreSQL may return them in any order per query, so page two
        # can repeat a row page one showed and omit one it did not: the reader
        # is given a list that is neither complete nor free of duplicates, and
        # nothing about it looks wrong.
        #
        # ``sys_id`` breaks every tie, because it is the primary key. NULLs are
        # ordered last explicitly rather than by the engine's default, so a row
        # with no date never displaces a dated one from "the latest ten".
        ordering = (
            _time_column(table, default_axis(table)).desc().nullslast(),
            model.sys_id.asc(),
        )
        rows = (
            session.execute(
                _apply(select(model).order_by(*ordering).offset(request.offset).limit(page))
            )
            .scalars()
            .all()
        )
        summaries = tuple(_record_summary(row) for row in rows)
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=table,
            value=list(summaries),
            unit="records",
            time_range=time_range,
            filters=filters,
            contributing_count=total,
            representative=summaries,
            offset=request.offset,
            source_newest=_freshness(total),
        )

    if request.operation is StructuredOperation.RECORD_LOOKUP and not identities:
        # **A lookup of nothing is not a lookup of anything.** Without this the
        # generic branch below ran unconstrained, ordered by sys_id and limited
        # to one - returning an arbitrary record and presenting it as the one
        # that was asked for. PRB0000001 came back as PRB0000050.
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=table,
            value=[],
            unit="records",
            time_range=time_range,
            filters=filters,
            contributing_count=0,
        )

    ordering = (
        _time_column(table, TimeAxis.UPDATED).desc()
        if request.operation is StructuredOperation.LATEST_RECORDS
        else model.sys_id.asc()
    )
    rows = (
        session.execute(_apply(select(model).order_by(ordering).limit(request.limit)))
        .scalars()
        .all()
    )
    summaries = tuple(_record_summary(row) for row in rows)
    return StructuredFact(
        evidence_id=evidence_id,
        operation=request.operation,
        table=table,
        value=list(summaries),
        unit="records",
        time_range=time_range,
        filters=filters,
        contributing_count=len(summaries),
        representative=summaries,
    )


def _readable(value: Any) -> Any:
    """Averages as JSON-safe values, without losing what they mean.

    An ``INTERVAL`` average comes back as a ``timedelta``; seconds are the
    honest scalar for it. A ``NUMERIC`` average comes back as ``Decimal``,
    which does not survive JSON either.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "total_seconds"):
        return value.total_seconds()
    return float(value)


__all__ = [
    "STRUCTURED_LABEL",
    "StructuredFact",
    "UnsupportedQueryError",
    "constraints",
    "default_axis",
    "eligible_identities",
    "execute",
    "newest_record",
    "supports_axis",
    "supports_dimension",
    "supports_lifecycle",
]
