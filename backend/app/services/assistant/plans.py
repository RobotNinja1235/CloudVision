"""What the assistant decided to do about one question, as a typed value.

The plan is data. It is produced partly by deterministic extraction and partly
by a model, validated either way, and then executed by code that never sees the
question's original text. That separation is the whole design: a planner may
say *which* records and *which* operation, and it may not say *how* to get
them.

There is deliberately no ``raw_sql`` field, and there never should be. A model
that can emit SQL can emit SQL nobody reviewed, against tables nobody scoped,
and the failure mode is silent - a plausible number from a query that asked the
wrong question. Every structured operation here maps to a named repository
method with an allow-listed table and bounded limits.

Four routes, and the difference between them is which subsystem is allowed to
be the authority:

``STRUCTURED``
    The answer is a count, an average, a grouping, an exact record or a
    time-bounded list. PostgreSQL computes it. The model may phrase it.

``SEMANTIC``
    The answer lives in the text of records. Phase 10 retrieval finds it,
    inside the one active generation.

``HYBRID``
    Both, and neither may stand in for the other: the number comes from SQL and
    the narrative from retrieval. "How many migrations, and which mattered?" is
    two questions wearing one sentence.

``CLARIFICATION``
    The question cannot be answered as asked. Saying so is a real outcome, not
    a failure to produce one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.search.builders import WHATSAPP_PROJECTION_TABLE

#: The only tables a plan may name. Anything else is a planner mistake, and a
#: mistake that is rejected rather than passed through to a query builder.
SUPPORTED_TABLES: frozenset[str] = frozenset(
    {
        CHANGE_TABLE,
        INCIDENT_TABLE,
        PROBLEM_TABLE,
        REQUEST_ITEM_TABLE,
        WHATSAPP_PROJECTION_TABLE,
    }
)

#: Tables a *structured* operation may aggregate over. WhatsApp is excluded on
#: purpose: its projection is conversations, not countable operational records,
#: and counting them would answer a question nobody asked.
STRUCTURED_TABLES: frozenset[str] = frozenset(
    {CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE}
)

#: Upper bound on any list a plan may request, whoever asked for it.
MAX_RESULT_LIMIT = 50
DEFAULT_RESULT_LIMIT = 10


class Route(StrEnum):
    STRUCTURED = "structured"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    CLARIFICATION = "clarification"


class StructuredOperation(StrEnum):
    """The bounded vocabulary of things SQL may be asked for.

    Each maps to one repository method. The list grows only when a real
    question needs it and the result can be asserted deterministically - not
    because an operation seems generally useful.
    """

    RECORD_LOOKUP = "record_lookup"
    LIST_RECORDS = "list_records"
    COUNT_RECORDS = "count_records"
    GROUP_COUNT = "group_count"
    AVERAGE_FIELD = "average_field"
    LATEST_RECORDS = "latest_records"


class GroupDimension(StrEnum):
    """What a ``group_count`` may group by.

    Every member is a real mirror column. ``TEAM``, ``SERVICE`` and
    ``CUSTOMER`` are ServiceNow reference sys_ids on the mirror - which is why
    they can be grouped and filtered here, and cannot be filtered in semantic
    retrieval: Phase 10 does not put them in the searchable document.
    """

    STATE = "state"
    CHANGE_TYPE = "change_type"
    TEAM = "team"
    SERVICE = "service"
    CUSTOMER = "customer"
    PRIORITY = "priority"


class AverageField(StrEnum):
    """Numeric and interval columns worth averaging.

    All of them are CloudVision-derived ``db_*`` fields on ``change_request``.
    Averaging a raw source column would usually be meaningless; these were
    computed to be compared.

    ``PLANNED_DURATION`` reads ``db_duration``, the ChangeForge
    planned-duration authority. It is deliberately not ``end_date -
    start_date``: that was the pre-amendment definition, and ``end_date`` now
    serves delay alone.
    """

    DURATION_ACTUAL = "db_actual_duration"
    UNUSED_PERCENT = "db_actual_unused_percents"
    EXCEEDED_PERCENT = "db_actual_percents_exceeded"
    DURATION_DELAY = "db_delay_duration"
    PLANNED_DURATION = "db_duration"


class TimeAxis(StrEnum):
    """Which timestamp a time range applies to.

    Named rather than implied, because "last month" means different columns for
    different questions and picking one silently is how a confident wrong answer
    gets made. "Opened last month" and "updated last month" are different sets.
    """

    CREATED = "created"
    UPDATED = "updated"
    PLANNED_START = "planned_start"
    ACTUAL_START = "actual_start"


@dataclass(frozen=True)
class TimeRange:
    """A resolved, timezone-aware window and the axis it applies to."""

    start: datetime
    end: datetime
    axis: TimeAxis = TimeAxis.CREATED
    #: How this was arrived at - "היום", an explicit range, a configured
    #: default. Surfaced in the answer so an assumed window is never silent.
    label: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "axis": str(self.axis),
            "label": self.label,
        }


@dataclass(frozen=True)
class RecordRef:
    """One ServiceNow record the question named outright."""

    table: str
    number: str | None = None
    sys_id: str | None = None

    def __post_init__(self) -> None:
        if self.table not in SUPPORTED_TABLES:
            raise ValueError(f"unsupported table: {self.table}")
        if not self.number and not self.sys_id:
            raise ValueError("a record reference needs a number or a sys_id")


@dataclass(frozen=True)
class PlanFilters:
    """Constraints the question carried, in application vocabulary.

    Not the same object as :class:`app.services.search.filters.SearchFilters`,
    and deliberately so. This is what the *question* said; that is what the
    *index* can enforce. Some of these - team, service, customer - can only be
    applied on the structured path, and pretending otherwise by passing them to
    retrieval would silently drop them.
    """

    teams: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    customers: tuple[str, ...] = ()
    states: tuple[int, ...] = ()
    change_types: tuple[str, ...] = ()

    @property
    def retrievable_only(self) -> bool:
        """Whether every filter here can be honoured by semantic retrieval."""
        return not (self.teams or self.services or self.customers)

    @property
    def is_empty(self) -> bool:
        return self == PlanFilters()

    def inheriting(self, earlier: PlanFilters) -> PlanFilters:
        """This turn's filters, with an earlier turn's kept where silent.

        Per dimension, and narrowing only. A follow-up that names a change type
        adds it to the team and window already in play; a follow-up that names
        a *different* team replaces the team rather than searching both, since
        "ומה עם צוות אחסון?" is a change of subject and not an addition to it.
        """
        return PlanFilters(
            teams=self.teams or earlier.teams,
            services=self.services or earlier.services,
            customers=self.customers or earlier.customers,
            states=self.states or earlier.states,
            change_types=self.change_types or earlier.change_types,
        )

    def as_dict(self) -> dict[str, list[str] | list[int]]:
        return {
            "teams": list(self.teams),
            "services": list(self.services),
            "customers": list(self.customers),
            "states": list(self.states),
            "change_types": list(self.change_types),
        }


@dataclass(frozen=True)
class StructuredRequest:
    """One bounded database question.

    Validated on construction rather than at execution: an invalid request
    should not reach a query builder at all, and the error should name the
    field that was wrong.
    """

    operation: StructuredOperation
    table: str
    group_by: GroupDimension | None = None
    average_field: AverageField | None = None
    limit: int = DEFAULT_RESULT_LIMIT

    def __post_init__(self) -> None:
        if self.table not in STRUCTURED_TABLES:
            raise ValueError(f"{self.table} is not a table structured queries may use")
        if self.operation is StructuredOperation.GROUP_COUNT and self.group_by is None:
            raise ValueError("group_count needs a dimension to group by")
        if self.operation is StructuredOperation.AVERAGE_FIELD:
            if self.average_field is None:
                raise ValueError("average_field needs a field to average")
            if self.table != CHANGE_TABLE:
                raise ValueError("the averageable fields are Phase 06 change metrics")
        if not 1 <= self.limit <= MAX_RESULT_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_RESULT_LIMIT}")


@dataclass(frozen=True)
class ConversationContext:
    """The population an earlier turn established, as typed data.

    This is what a follow-up inherits. It is assembled by the application from
    its own plan - never parsed back out of the assistant's prose, which is not
    an authority about anything and is stale the moment the source changes.

    It carries *intent*, not facts: which table, which team, which window,
    which record was being discussed. The records themselves are re-read from
    PostgreSQL on every turn, so inheriting this can never resurrect a stale
    number.
    """

    source_tables: tuple[str, ...] = ()
    exact_records: tuple[RecordRef, ...] = ()
    filters: PlanFilters = field(default_factory=PlanFilters)
    time_range: TimeRange | None = None

    @property
    def is_empty(self) -> bool:
        return not (
            self.source_tables
            or self.exact_records
            or self.time_range is not None
            or self.filters != PlanFilters()
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_tables": list(self.source_tables),
            "exact_records": [
                {"table": ref.table, "number": ref.number, "sys_id": ref.sys_id}
                for ref in self.exact_records
            ],
            "filters": self.filters.as_dict(),
            "time_range": self.time_range.as_dict() if self.time_range else None,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> ConversationContext:
        """Rebuild from what was stored, tolerating anything unexpected.

        A stored context that no longer parses is treated as absent rather than
        as an error: the turn should still be answerable, just without
        inheritance. Every value is re-validated on the way in, because what
        comes back out of JSON is not typed until it has been checked.
        """
        if not isinstance(payload, dict):
            return cls()
        try:
            tables = tuple(
                str(name) for name in payload.get("source_tables", []) if name in SUPPORTED_TABLES
            )
            records = tuple(
                RecordRef(
                    table=str(item["table"]),
                    number=item.get("number"),
                    sys_id=item.get("sys_id"),
                )
                for item in payload.get("exact_records", [])
                if isinstance(item, dict) and item.get("table") in SUPPORTED_TABLES
            )
            raw_filters = payload.get("filters") or {}
            filters = PlanFilters(
                teams=tuple(str(v) for v in raw_filters.get("teams", [])),
                services=tuple(str(v) for v in raw_filters.get("services", [])),
                customers=tuple(str(v) for v in raw_filters.get("customers", [])),
                states=tuple(int(v) for v in raw_filters.get("states", [])),
                change_types=tuple(str(v) for v in raw_filters.get("change_types", [])),
            )
            window = payload.get("time_range")
            time_range = (
                TimeRange(
                    start=datetime.fromisoformat(window["from"]),
                    end=datetime.fromisoformat(window["to"]),
                    axis=TimeAxis(window.get("axis", TimeAxis.CREATED)),
                    label=str(window.get("label", "")),
                )
                if isinstance(window, dict) and window.get("from") and window.get("to")
                else None
            )
        except (KeyError, TypeError, ValueError):
            return cls()
        return cls(
            source_tables=tables,
            exact_records=records,
            filters=filters,
            time_range=time_range,
        )


@dataclass(frozen=True)
class QuestionPlan:
    """The validated decision about one turn.

    Two forms of the question, deliberately not one field.

    ``question`` is exactly what the caller supplied - every space, every
    newline, every character. It is what gets embedded, what the model is
    asked about, and what is stored as the user's turn.

    ``normalized_question`` is that text with runs of whitespace collapsed,
    and it exists for deterministic planner work only: matching a team name,
    spotting a record number, deciding a route. Collapsing whitespace makes
    those comparisons stable, and it is the wrong thing to send anywhere else.

    One field served both until Phase 15.1's remediation, so a question typed
    across two lines reached the embedding model and the prompt reflowed. The
    text was still readable and the answer still plausible, which is exactly
    why nothing caught it: the retrieval query was no longer the question.
    """

    route: Route
    #: What the user typed. Never rewritten.
    question: str
    #: Whitespace-collapsed, for parsing and routing only.
    normalized_question: str
    #: A deliberately *different* query, when the plan has one. Empty means
    #: "search for the question itself", and the caller falls back to
    #: ``question`` - not to the normalized form.
    semantic_query: str = ""
    source_tables: tuple[str, ...] = ()
    exact_records: tuple[RecordRef, ...] = ()
    time_range: TimeRange | None = None
    filters: PlanFilters = field(default_factory=PlanFilters)
    structured_request: StructuredRequest | None = None
    clarification_question: str = ""
    #: References the question spelled correctly that name nothing CloudVision
    #: holds. Kept rather than dropped: forgetting that an exact record was
    #: asked for is what turns "CHG0099999 does not exist" into a broad
    #: semantic search that confidently describes some other change.
    unresolved_records: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        unsupported = set(self.source_tables) - SUPPORTED_TABLES
        if unsupported:
            raise ValueError(f"unsupported tables in plan: {sorted(unsupported)}")
        if self.route in (Route.STRUCTURED, Route.HYBRID) and self.structured_request is None:
            raise ValueError(f"a {self.route} plan needs a structured request")
        if self.route is Route.CLARIFICATION and not self.clarification_question:
            raise ValueError("a clarification plan needs something to ask")

    @property
    def needs_structured(self) -> bool:
        return self.route in (Route.STRUCTURED, Route.HYBRID)

    @property
    def needs_semantic(self) -> bool:
        """Whether this turn should search at all.

        An unresolved exact reference suppresses search outright. The user
        named one record; ranking the corpus for whatever reads most like it
        would answer about a different record, and the citation would look
        exactly as convincing.
        """
        if self.unresolved_records and not self.exact_records:
            return False
        return self.route in (Route.SEMANTIC, Route.HYBRID) or bool(self.exact_records)

    @property
    def context(self) -> ConversationContext:
        """What a follow-up may inherit from this turn.

        The table is taken from the structured request when ``source_tables``
        is empty, which is exactly the case for a pure ``STRUCTURED`` turn: it
        sets no semantic scope because it performs no search, but it very
        definitely established which table the conversation is about. Without
        this, "כמה שינויים היו?" followed by "וכמה מהם היו החודש?" leaves the
        second turn with nothing to refer to.
        """
        tables = self.source_tables
        if not tables and self.structured_request is not None:
            tables = (self.structured_request.table,)
        return ConversationContext(
            source_tables=tables,
            exact_records=self.exact_records,
            filters=self.filters,
            time_range=self.time_range,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "route": str(self.route),
            "source_tables": list(self.source_tables),
            "exact_records": [
                {"table": ref.table, "number": ref.number, "sys_id": ref.sys_id}
                for ref in self.exact_records
            ],
            "time_range": self.time_range.as_dict() if self.time_range else None,
            "filters": self.filters.as_dict(),
            "structured": (
                {
                    "operation": str(self.structured_request.operation),
                    "table": self.structured_request.table,
                    "group_by": (
                        str(self.structured_request.group_by)
                        if self.structured_request.group_by
                        else None
                    ),
                }
                if self.structured_request
                else None
            ),
        }


__all__ = [
    "DEFAULT_RESULT_LIMIT",
    "MAX_RESULT_LIMIT",
    "STRUCTURED_TABLES",
    "SUPPORTED_TABLES",
    "AverageField",
    "ConversationContext",
    "GroupDimension",
    "PlanFilters",
    "QuestionPlan",
    "RecordRef",
    "Route",
    "StructuredOperation",
    "StructuredRequest",
    "TimeAxis",
    "TimeRange",
]
