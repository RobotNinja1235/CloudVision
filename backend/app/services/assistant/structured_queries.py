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

import html
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_CANCELED,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    CmdbCiService,
    SysUserGroup,
)
from app.services.assistant.plans import (
    CATALOGUE_OPERATIONS,
    MAX_RESULT_LIMIT,
    GroupDimension,
    Lifecycle,
    NameMatch,
    NameMode,
    PlanFilters,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.query_compiler import compile_node
from app.services.assistant.record_tables import (
    column_payload,
    shows_cluster,
    shows_project,
    status_groups,
    status_of,
)
from app.services.changeforge.classification import effective_change_type
from app.services.dashboards.problems import OPENED as PROBLEM_OPENED
from app.services.dashboards.vocabulary import IMPACT_LABELS, ticket_impact
from app.services.search.sources import SERVICENOW_MODELS
from app.services.servicenow import vocabulary as servicenow_vocabulary
from app.services.servicenow.request_names import request_name
from app.services.servicenow.visibility import visible_requests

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
    # A problem is *opened* when its fault began - ``work_start``, and the record's own
    # ``opened_at`` for one that has none (the owner, 2026-10-20) - which is the date the Problems
    # page counts and lists it by, so "נפתחו" here and the page say the same day (see
    # ``_time_column``).
    PROBLEM_TABLE: {
        TimeAxis.CREATED: "opened_at",
        TimeAxis.UPDATED: "sys_updated_on",
        TimeAxis.ACTUAL_START: "work_start",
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


#: The tables whose records last for a while, so that "what was active during" has an answer.
_INTERVAL_TABLES: tuple[str, ...] = (CHANGE_TABLE, PROBLEM_TABLE)


def _interval(table: str) -> tuple[Any, Any, Any]:
    """When the record began, when it ended, and whether it is still going on.

    A change that ran is placed by when it ran; one that has not is placed by when it is planned
    to. The two are never mixed: a running change with a planned end in the past is late, not
    finished, and borrowing its planned end would end it while it is still running. A problem is
    placed by ``work_start`` and ``work_end``. With no end, a record is going on only while it is
    open; a closed one with no end is a moment at its start, because inventing a duration for it
    would put it in windows it never touched.
    """
    if table == CHANGE_TABLE:
        actual_start = _column(table, "db_actual_start_date")
        start = func.coalesce(actual_start, _column(table, "start_date"))
        end = case(
            (actual_start.is_not(None), _column(table, "db_actual_end_date")),
            else_=_column(table, "end_date"),
        )
        running = and_(actual_start.is_not(None), _lifecycle_clause(table, Lifecycle.OPEN))
        return start, end, running.is_(True)
    if table == PROBLEM_TABLE:
        return (
            _column(table, "work_start"),
            _column(table, "work_end"),
            _lifecycle_clause(table, Lifecycle.OPEN).is_(True),
        )
    raise UnsupportedQueryError(f"{table} has no start and end to overlap a window with")


def _overlap_clause(table: str, window: TimeRange) -> Any:
    """Records whose interval touches the half-open window ``[start, end)``.

    ``event_start < window_end`` and ``event_end > window_start``: a record that ends exactly when
    the window begins, or begins exactly when it ends, is not in it. A moment (no end, or an end
    that is not after the start) belongs to the window when it falls inside ``[start, end)``.
    A record with no start cannot be placed in time and is left out.
    """
    start, end, running = _interval(table)
    lasting = and_(end.is_not(None), end > start)
    open_ended = and_(end.is_(None), running)
    return and_(
        start.is_not(None),
        start < window.end,
        or_(
            and_(lasting, end > window.start),
            open_ended,
            and_(~lasting, start >= window.start),
        ),
    )


def _time_column(table: str, axis: TimeAxis) -> Any:
    if axis is TimeAxis.OVERLAP:
        raise UnsupportedQueryError(
            "an overlap is an interval, not a column; it is applied by _overlap_clause"
        )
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
    if table == PROBLEM_TABLE and axis is TimeAxis.CREATED:
        # The Problems page's own "opened" (``dashboards.problems.OPENED``): when the fault began,
        # else when the record was opened. One definition, so a question about the problems opened
        # last week finds the ones that page counts for that week. Filtering and ordering both come
        # through here.
        return PROBLEM_OPENED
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
    if axis is TimeAxis.OVERLAP:
        return table in _INTERVAL_TABLES
    return axis in _TIME_COLUMNS.get(table, {})


def supports_dimension(table: str, dimension: GroupDimension) -> bool:
    """Whether this table carries the column that dimension groups by."""
    if dimension is GroupDimension.STATE:
        name: str | None = _state_column_name(table)
    else:
        name = _DIMENSION_COLUMNS.get(dimension)
    if name is None:
        return False
    if table == REQUEST_ITEM_TABLE and dimension is GroupDimension.SERVICE:
        # A request's service is *shown* (the Requests tables and its dialog) but not yet *asked
        # about*: the column was added on 2026-10-22 and holds NULL for every request not read again
        # since, so a question filtered by it would answer "none" for requests that do have one. The
        # assistant keeps treating a service named in a request question as a mention in its text.
        return False
    return getattr(SERVICENOW_MODELS[table], name, None) is not None


# Search authored/meaningful text, not opaque sys_ids, state codes or timestamps.
# Those remain authoritative typed filters. At this scale PostgreSQL can first
# constrain table, service, team and time; only then evaluate these text fields.
_SEARCH_TEXT_FIELDS = {
    CHANGE_TABLE: ("number", "short_description", "description", "business_service"),
    INCIDENT_TABLE: ("number", "short_description", "description", "comments", "work_notes"),
    PROBLEM_TABLE: ("number", "short_description", "description", "cause_notes"),
    REQUEST_ITEM_TABLE: ("number", "short_description", "description"),
}


def search_text_fields(table: str) -> tuple[str, ...]:
    """The columns a text term is looked for in, for this table in the live profile.

    A problem's ``description`` is whichever column the profile binds (the company's is
    ``u_internal_info``): the standard column is not searched there, so a word that only the
    standard field holds does not make a problem match.
    """
    fields = _SEARCH_TEXT_FIELDS[table]
    if table == PROBLEM_TABLE:
        bound = servicenow_vocabulary.problem_description_column()
        return tuple(bound if field == "description" else field for field in fields)
    return fields


def _name_clause(table: str, match: NameMatch) -> Any:
    """Whether a record's name starts with, ends with, contains or is the words a question gave.

    The name is the short description: the line the table shows (or, when the question said
    "שמספרן", the number). Case-insensitive, and the words are matched as written: a ``%`` or
    ``_`` in them is a character, not a wildcard. A negated match keeps a record with no name at
    all, which is certainly one that does not contain the words.
    """
    column = getattr(SERVICENOW_MODELS[table], match.field)
    term = match.term
    if match.mode is NameMode.STARTS:
        found = column.istartswith(term, autoescape=True)
    elif match.mode is NameMode.ENDS:
        found = column.iendswith(term, autoescape=True)
    elif match.mode is NameMode.CONTAINS:
        found = column.icontains(term, autoescape=True)
    else:
        found = func.lower(func.btrim(column)) == term.strip().casefold()
    return or_(column.is_(None), ~found) if match.negate else found


def _name_clauses(table: str, names: tuple[NameMatch, ...]) -> list[Any]:
    """The name conditions, with "או" honoured: matches joined by it hold if either does.

    A run of matches linked by ``or_previous`` is one group of alternatives; the groups are
    required together. Without a link, two matches are both required.
    """
    groups: list[list[Any]] = []
    for match in names:
        clause = _name_clause(table, match)
        if match.or_previous and groups:
            groups[-1].append(clause)
        else:
            groups.append([clause])
    return [or_(*group) if len(group) > 1 else group[0] for group in groups]


#: Request states the assistant never shows (the owner, 2026-11-09): -5 and 7. Applied in
#: :func:`constraints`, so a count, a breakdown, a list and what retrieval may rank agree.
ASSISTANT_HIDDEN_REQUEST_STATES: tuple[int, ...] = (-5, 7)


def constraints(table: str, *, filters: PlanFilters, time_range: TimeRange | None) -> list[Any]:
    """Every WHERE clause the question implies, for this table.

    One definition, used by both jobs. The structured count and the retrieval
    eligibility subquery must agree about which records the question is
    about - if they can drift, a hybrid answer reports a number over one
    population and narrative over another, and nothing in the output would
    reveal it.
    """
    clauses: list[Any] = []
    if table == REQUEST_ITEM_TABLE:
        # A request in Closed Incomplete or On Hold is read and stored but is shown nowhere - not
        # in a count, a list or what retrieval may rank. Whatever the plan says, this holds.
        clauses.extend(visible_requests(_column(table, "state")))
        state = _column(table, "state")
        clauses.append(or_(state.is_(None), state.not_in(ASSISTANT_HIDDEN_REQUEST_STATES)))
    if table == CHANGE_TABLE:
        # The assistant lists no activity that has no status or was cancelled (the owner,
        # 2026-11-09): neither is a record anyone asks it about.
        u_state = _column(table, "u_state")
        clauses.append(u_state.is_not(None))
        clauses.append(u_state != CHANGE_U_STATE_CANCELED)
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
    if filters.text_terms:
        model = SERVICENOW_MODELS[table]
        mentions = [
            getattr(model, field).icontains(term, autoescape=True)
            for term in filters.text_terms
            for field in search_text_fields(table)
            if getattr(model, field, None) is not None
        ]
        if mentions:
            clauses.append(or_(*mentions))
    clauses.extend(_name_clauses(table, filters.names))
    for node in filters.where:
        clauses.append(compile_node(table, node))
    if time_range is not None and time_range.axis is TimeAxis.OVERLAP:
        clauses.append(_overlap_clause(table, time_range))
    elif time_range is not None:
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
    #: The optional columns a person asked a listing's table to carry (``record_tables``).
    extra_columns: tuple[str, ...] = ()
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
        payload: dict[str, Any] = {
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
        if self.operation is StructuredOperation.LIST_RECORDS:
            # What the table of this listing is made of, so the page draws exactly these columns
            # and keeps no list of its own (``record_tables.RECORD_TABLE_COLUMNS``).
            payload["columns"] = column_payload(self.table, self.extra_columns)
        elif (
            self.operation is StructuredOperation.GROUP_COUNT
            and self.unit == str(GroupDimension.STATE)
            and isinstance(self.value, dict)
        ):
            # The chips under the table: one group per status word, with the colour key and the
            # stored states a click narrows the records to (``record_tables.status_groups``).
            payload["groups"] = status_groups(self.table, self.value)
        return payload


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
    services = _service_summaries(session, list(rows))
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


_HEX_ID = re.compile(r"[0-9a-f]{32}")


def _service_summaries(session: Session, rows: list[Any]) -> tuple[dict[str, Any], ...]:
    """The catalogue fields an answer and a source card need, with the owning team as a name.

    The mirror stores the owner as the team's *name* on this table, and a reference sys_id
    on others; the answer is never allowed to print the second form, so a stored sys_id is
    looked up and anything else is shown as it is.
    """
    ids = {
        row.assignment_group
        for row in rows
        if row.assignment_group and _HEX_ID.fullmatch(str(row.assignment_group))
    }
    names: dict[str, str] = {}
    if ids:
        names = {
            sys_id: name
            for sys_id, name in session.execute(
                select(SysUserGroup.sys_id, SysUserGroup.name).where(SysUserGroup.sys_id.in_(ids))
            ).all()
            if name
        }
    return tuple(
        {
            "sys_id": row.sys_id,
            "name": row.name,
            "number": row.number,
            "short_description": row.short_description,
            "operational_status": row.operational_status,
            "assignment_group": names.get(row.assignment_group, row.assignment_group),
        }
        for row in rows
    )


def _owner_names(session: Session, teams: tuple[str, ...]) -> tuple[str, ...]:
    """Every form of the named teams the catalogue could store them in.

    The catalogue keeps the owner's *name*; the resolver hands over the group's sys_id as well
    as, when some change was assigned to the team, its name. A team that owns services and has
    no changes would arrive as a sys_id alone and match nothing, so the name is looked up here.
    """
    if not teams:
        return ()
    wanted = set(teams)
    ids = {team for team in teams if _HEX_ID.fullmatch(team)}
    if ids:
        wanted.update(
            name
            for (name,) in session.execute(
                select(SysUserGroup.name).where(SysUserGroup.sys_id.in_(ids))
            ).all()
            if name
        )
    return tuple(sorted(wanted))


def _service_catalogue(
    session: Session,
    request: StructuredRequest,
    *,
    filters: PlanFilters,
    evidence_id: str,
) -> StructuredFact:
    """The catalogue as a population: how many services there are, or which ones.

    Optionally narrowed to the services one team owns - the catalogue's only dimension, and
    the one such a question asks by. There is no window and no state: a service is not an
    event, so "how many services" has one answer at a time, and it is this table's row count.

    The team identities the planner resolved carry both stored forms (the name and the
    sys_id), because the mirror is asymmetric between tables; ``IN`` matches whichever this
    table holds.
    """
    conditions = []
    owners = _owner_names(session, filters.teams)
    if owners:
        conditions.append(CmdbCiService.assignment_group.in_(list(owners)))
        # The fact carries the names too, so the answer can say whose services these are.
        filters = replace(filters, teams=owners)
    total = int(
        session.execute(
            select(func.count()).select_from(CmdbCiService).where(*conditions)
        ).scalar_one()
    )
    if request.operation is StructuredOperation.SERVICE_COUNT:
        return StructuredFact(
            evidence_id=evidence_id,
            operation=request.operation,
            table=request.table,
            value=total,
            unit="services",
            filters=filters,
            contributing_count=total,
        )
    rows = (
        session.execute(
            select(CmdbCiService)
            .where(*conditions)
            .order_by(CmdbCiService.name.asc(), CmdbCiService.sys_id.asc())
            .limit(min(max(request.limit, 1), MAX_RESULT_LIMIT))
        )
        .scalars()
        .all()
    )
    services = _service_summaries(session, list(rows))
    return StructuredFact(
        evidence_id=evidence_id,
        operation=request.operation,
        table=request.table,
        value=list(services),
        unit="services",
        filters=filters,
        contributing_count=total,
        representative=services,
    )


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _description_of(row: Any) -> Any:
    """A record's description: for a problem the bound column, for the rest the standard one."""
    if getattr(type(row), "__tablename__", "") == PROBLEM_TABLE:
        return getattr(row, servicenow_vocabulary.problem_description_column(), None)
    return getattr(row, "description", None)


def _record_summary(
    row: Any,
    *,
    service_names: dict[str, str] | None = None,
    team_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The fields a source card and a deterministic answer need. Never the whole record.

    ``state`` here is the *concept* - the lifecycle value of whichever dataset
    the row came from - not a ServiceNow column name. Change keeps that value
    in ``u_state`` and the other three in the built-in ``state``, and the two
    are read in that order because a row has exactly one of them: the ORM split
    the attribute so that a Change cannot answer to ``state`` at all.

    The dates are carried with the kind of clock they are. A Change has a *planned*
    window and, once it has started, an *actual* start and end; an answer that says
    "when" without saying which one is the source of the commonest confusion about a
    planned activity, and the summary keeps them apart so nothing downstream has to
    guess. The actual start and end are **what the mirror holds**, also for an activity
    that has not started (the planner's start is the operational start, so ChangeForge may
    have copied the plan into ``db_actual_start_date``): the answer about one record needs
    that value to say the data is inconsistent. Whether the table *shows* it is the
    column's rule (``record_tables.RECORD_TABLE_COLUMNS``: the start in fact is drawn only
    for an activity that has started), and so is the sentence under the table
    (``record_tables.has_started``).

    The cells of the table are the row's own keys, listed with the table's columns: the
    status word, the service and the team as names, the project of a ticket or a request,
    and a request's name - the catalogue item's.
    """
    table = getattr(type(row), "__tablename__", "")
    lifecycle = getattr(row, "u_state", None)
    if lifecycle is None:
        lifecycle = getattr(row, "state", None)
    status = status_of(table, lifecycle)
    summary: dict[str, Any] = {
        "sys_id": row.sys_id,
        "number": getattr(row, "number", None),
        # A request is called by its catalogue item, also for a request mirrored before the
        # catalogue name was kept; the title column is only the fallback (``request_name``).
        "short_description": (
            request_name(row)
            if table == REQUEST_ITEM_TABLE
            else getattr(row, "short_description", None)
        ),
        "state": lifecycle,
        # The word the Cloud Statistics page of this table says for it, and the stage that page
        # colours it by (a ticket, a request or a problem; an activity is coloured by ``state``),
        # from the same ladder everywhere. None for a state the profile does not list: it is shown
        # as the number it is, never guessed into a word.
        "state_label": status.word,
        "state_key": status.key,
        "sys_updated_on": _iso(getattr(row, "sys_updated_on", None)),
    }
    if hasattr(row, "u_state"):
        summary.update(
            description=_plain_text(getattr(row, "description", None), limit=220),
            planned_start=_iso(getattr(row, "start_date", None)),
            planned_end=_iso(getattr(row, "end_date", None)),
            actual_start=_iso(getattr(row, "db_actual_start_date", None)),
            actual_end=_iso(getattr(row, "db_actual_end_date", None)),
            service=getattr(row, "business_service", None),
            team=getattr(row, "assignment_group", None),
            change_type=getattr(row, "db_change_type", None),
        )
    else:
        service = getattr(row, "business_service", None)
        group = getattr(row, "assignment_group", None)
        summary.update(
            # A problem says the day its page says (``dashboards.problems.OPENED``: the fault's
            # start, else the record's opening); the other tables have the one column.
            opened_at=_iso(
                (getattr(row, "work_start", None) or getattr(row, "opened_at", None))
                if table == PROBLEM_TABLE
                else getattr(row, "opened_at", None)
            ),
            resolved_at=_iso(getattr(row, "resolved_at", None)),
            active=getattr(row, "active", None),
            service=(service_names or {}).get(service) if service else None,
            # The group is stored as a sys_id on these three tables; the name is a lookup.
            team=(team_names or {}).get(group) if group else None,
            # What somebody wrote, for the questions that ask what was reported or requested.
            description=_plain_text(_description_of(row), limit=220),
        )
        if hasattr(row, "u_project_name") and shows_project(table):
            # The project, by its display text (it arrives in the same response as the id). Only
            # where the registry shows it: a field it stops showing is no longer exposed.
            summary["project"] = getattr(row, "u_project_name", None) or None
        if hasattr(row, "cluster") and shows_cluster(table):
            # A request's cluster (its catalogue variable): the listing's column of that name.
            summary["cluster"] = getattr(row, "cluster", None) or None
        if table == INCIDENT_TABLE:
            # The ticket's SLA level, as the Tickets page says it (Low / Normal / High / Urgent):
            # the list a status chip opens shows it, as that page's own lists do. A request's is
            # read from its form's variables, which this row does not carry, so it has none here.
            impact = ticket_impact(getattr(row, "impact", None))
            summary["impact"] = impact
            summary["impact_label"] = IMPACT_LABELS[impact] if impact else None
        if hasattr(row, "cause_notes"):
            # The Problem's root-cause field. Empty on most records, and a question about the
            # cause is answered from this field or not at all - never from the title.
            summary["cause"] = _plain_text(getattr(row, "cause_notes", None), limit=400)
    return summary


def _named_groups(
    session: Session, table: str, dimension: GroupDimension | None, grouped: dict[str, int]
) -> dict[str, int]:
    """Group keys as names, where the mirror stored a reference to one.

    A change stores the service's and the team's *names*; the other three store sys_ids.
    A breakdown that printed those would be a column of hexadecimal ids - a correct count
    next to a label nobody can read - so the names are looked up in the local catalogue and
    teams table. A key with no name stays as it is, and keys that turn out to be one name
    are added together.
    """
    if table == CHANGE_TABLE or dimension not in (GroupDimension.SERVICE, GroupDimension.TEAM):
        return grouped
    ids = {key for key in grouped if _HEX_ID.fullmatch(key)}
    if not ids:
        return grouped
    if dimension is GroupDimension.SERVICE:
        found = session.execute(
            select(CmdbCiService.sys_id, CmdbCiService.name).where(CmdbCiService.sys_id.in_(ids))
        ).all()
    else:
        found = session.execute(
            select(SysUserGroup.sys_id, SysUserGroup.name).where(SysUserGroup.sys_id.in_(ids))
        ).all()
    names = {sys_id: name for sys_id, name in found if name}
    renamed: dict[str, int] = {}
    for key, count in grouped.items():
        label = names.get(key, key)
        renamed[label] = renamed.get(label, 0) + count
    return renamed


_TAGS = re.compile(r"<[^>]+>")


def _plain_text(value: Any, *, limit: int) -> str:
    """Text a person typed into ServiceNow, without its markup, on one line, bounded."""
    if not value:
        return ""
    text = html.unescape(_TAGS.sub(" ", str(value)))
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return cut[: cut.rfind(" ")].rstrip(" ,;:") + " …" if " " in cut else cut


def _service_names(session: Session, rows: list[Any]) -> dict[str, str]:
    """Display names for the service sys_ids a page of rows refers to.

    One query for the page. Incident and Problem keep the referenced sys_id, which is
    unreadable in an answer; the catalogue is a local table, so the name is a lookup
    and not a request.
    """
    wanted = {
        row.business_service
        for row in rows
        if not hasattr(row, "u_state") and getattr(row, "business_service", None)
    }
    if not wanted:
        return {}
    found = session.execute(
        select(CmdbCiService.sys_id, CmdbCiService.name).where(CmdbCiService.sys_id.in_(wanted))
    ).all()
    return {sys_id: name for sys_id, name in found if name}


def _team_names(session: Session, rows: list[Any]) -> dict[str, str]:
    """Display names for the group sys_ids a page of rows is assigned to.

    The same lookup as for services, for the same reason: an incident, a problem and a
    request keep the referenced group's sys_id, which a reader cannot use, and
    ``sys_user_group`` is a local table.
    """
    wanted = {
        row.assignment_group
        for row in rows
        if not hasattr(row, "u_state") and getattr(row, "assignment_group", None)
    }
    if not wanted:
        return {}
    found = session.execute(
        select(SysUserGroup.sys_id, SysUserGroup.name).where(SysUserGroup.sys_id.in_(wanted))
    ).all()
    return {sys_id: name for sys_id, name in found if name}


record_summary = _record_summary
service_names = _service_names
team_names = _team_names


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
    if request.operation in CATALOGUE_OPERATIONS:
        return _service_catalogue(session, request, filters=filters, evidence_id=evidence_id)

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
        grouped = _named_groups(
            session,
            table,
            request.group_by,
            {str(key) if key is not None else "": int(count) for key, count in rows},
        )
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
        # complete answer from a truncated one. The count travels with the rows
        # either way, so the renderer can say "eight" or "ten of sixty-five"
        # rather than leaving it to be inferred.
        total = int(
            session.execute(_apply(select(func.count()).select_from(model.__table__))).scalar_one()
        )
        # One page, always the size that was asked for: the reader pages through the rest.
        page = min(max(request.limit, 1), MAX_RESULT_LIMIT)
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
        names = _service_names(session, list(rows))
        groups = _team_names(session, list(rows))
        summaries = tuple(
            _record_summary(row, service_names=names, team_names=groups) for row in rows
        )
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
            extra_columns=request.extra_columns,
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
    names = _service_names(session, list(rows))
    groups = _team_names(session, list(rows))
    summaries = tuple(_record_summary(row, service_names=names, team_names=groups) for row in rows)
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
    "record_summary",
    "service_names",
    "supports_axis",
    "supports_dimension",
    "supports_lifecycle",
]
