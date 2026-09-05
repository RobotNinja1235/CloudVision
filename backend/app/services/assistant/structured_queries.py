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

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.plans import (
    GroupDimension,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.changeforge.classification import model_change_type
from app.services.search.sources import SERVICENOW_MODELS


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
    INCIDENT_TABLE: {
        TimeAxis.CREATED: "sys_created_on",
        TimeAxis.UPDATED: "sys_updated_on",
    },
    PROBLEM_TABLE: {
        TimeAxis.CREATED: "sys_created_on",
        TimeAxis.UPDATED: "sys_updated_on",
    },
    REQUEST_ITEM_TABLE: {
        TimeAxis.CREATED: "sys_created_on",
        TimeAxis.UPDATED: "sys_updated_on",
    },
}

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

    ``db_change_type`` is the one dimension that is not read as itself. A
    `pending_default` row carries `תחזוקה` before any model has run, so
    grouping on the raw column would report the unclassified backlog as a
    category. `model_change_type()` is NULL for those, and every caller
    already renders NULL as unclassified.
    """
    if table == CHANGE_TABLE and name == "db_change_type":
        return model_change_type()
    model = SERVICENOW_MODELS[table]
    column = getattr(model, name, None)
    if column is None:
        raise UnsupportedQueryError(f"{table} has no column {name}")
    return column


def _time_column(table: str, axis: TimeAxis) -> Any:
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
    if filters.change_types:
        if table != CHANGE_TABLE:
            raise UnsupportedQueryError("only changes carry a classification")
        # `model_change_type()`, not the column: a `pending_default` holds
        # `תחזוקה` before any model has run, and counting those as maintenance
        # would answer "how many maintenance changes" with the size of the
        # unclassified backlog.
        clauses.append(model_change_type().in_(list(filters.change_types)))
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

    def as_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "evidence_type": "structured",
            "operation": str(self.operation),
            "source_table": self.table,
            "value": self.value,
            "unit": self.unit,
            "time_range": self.time_range.as_dict() if self.time_range else None,
            "filters": self.filters.as_dict(),
            "contributing_count": self.contributing_count,
            "representative_records": list(self.representative),
        }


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
    model = SERVICENOW_MODELS[table]
    where = constraints(table, filters=filters, time_range=time_range)
    if identities:
        where.append(model.sys_id.in_(list(identities)))

    def _apply(statement: Select[Any]) -> Select[Any]:
        for clause in where:
            statement = statement.where(clause)
        return statement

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
    "StructuredFact",
    "UnsupportedQueryError",
    "constraints",
    "eligible_identities",
    "execute",
]
