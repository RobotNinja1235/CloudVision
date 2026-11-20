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

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
)
from app.services.assistant import query_ir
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

#: The page of every record table: the ten most recent, and the reader pages for the rest.
#:
#: Always ten, however few or many there are. Showing ten of sixty-five without saying so is
#: the failure this size comes with, so the total travels with every page and the table
#: says "11-20 of 65".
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
    #: One service from the catalogue, as itself.
    #:
    #: "מהו שירות MongoDB" is a lookup, not a search and not a count. Answering
    #: it with the number of changes that touched MongoDB is answering a
    #: different question with a real number, and answering it with the nearest
    #: retrieved paragraph describes the technology rather than this deployment.
    SERVICE_LOOKUP = "service_lookup"
    #: How many services the catalogue holds - "כמה שירותים יש בקטלוג?".
    #:
    #: Without it the question named no dataset and fell to the default, so it was
    #: answered with the number of *changes* in the mirror: a real count of a
    #: different thing, under the heading of the question that was asked.
    SERVICE_COUNT = "service_count"
    #: The catalogue's services themselves, optionally those one team owns.
    SERVICE_LIST = "service_list"


#: The operations that read the service catalogue, and nothing else does.
CATALOGUE_OPERATIONS: frozenset[StructuredOperation] = frozenset(
    {
        StructuredOperation.SERVICE_LOOKUP,
        StructuredOperation.SERVICE_COUNT,
        StructuredOperation.SERVICE_LIST,
    }
)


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


class Lifecycle(StrEnum):
    """Open or closed, as a question means it rather than as a code list.

    Kept apart from the raw state codes on purpose. "כמה תקלות פתוחות" is a
    question every mirror can answer, and answering it by naming state codes
    would need a different list for each table and would break the day the
    instance adds a choice. Each table resolves this against its own
    authoritative column - ``active`` where the source provides it, ``u_state``
    on Change, which ChangeForge dropped ``active`` from - so the meaning is
    one thing and only the column behind it differs.
    """

    OPEN = "open"
    CLOSED = "closed"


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
    #: When the activity actually began, falling back to when it was planned to.
    #:
    #: The canonical answer to "recent activities", which is not the same as
    #: either column alone: a change that has run has an actual start, one that
    #: is scheduled has only a planned start, and asking about "activities last
    #: week" means both. Kept as its own axis rather than silently coalescing
    #: inside ``ACTUAL_START`` so a question that really does mean "actually
    #: started" can still say so.
    ACTIVITY_START = "activity_start"
    #: Everything that was happening *during* the window, not only what began in it.
    #:
    #: An interval overlap: the record's own start is before the window's end and its own end is
    #: after the window's start. "מה היה פעיל מחר" includes the change that began last night and is
    #: still running, which every start-based axis drops. Only a record that has an interval has
    #: this axis (a change's execution window, a problem's ``work_start``/``work_end``).
    OVERLAP = "overlap"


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

    @classmethod
    def from_dict(cls, payload: Any) -> TimeRange | None:
        """The window :meth:`as_dict` wrote, or ``None`` when there was none.

        Raises ``ValueError`` or ``KeyError`` for a window that was written and no longer
        parses, so a caller that must not guess can tell that from "no window".
        """
        if not isinstance(payload, dict) or not payload.get("from") or not payload.get("to"):
            return None
        return cls(
            start=datetime.fromisoformat(payload["from"]),
            end=datetime.fromisoformat(payload["to"]),
            axis=TimeAxis(payload.get("axis", TimeAxis.CREATED)),
            label=str(payload.get("label", "")),
        )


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


class NameMode(StrEnum):
    """How a question compares a record's name with the words it gave."""

    STARTS = "starts"
    ENDS = "ends"
    CONTAINS = "contains"
    EQUALS = "equals"


#: The two columns a name search reads: the short description a table shows as the record's
#: name, and its number ("שמספרן מתחיל ב-RITM"). Nothing else is searchable this way.
NAME_FIELD = "short_description"
NUMBER_FIELD = "number"
NAME_FIELDS: tuple[str, ...] = (NAME_FIELD, NUMBER_FIELD)


@dataclass(frozen=True)
class NameMatch:
    """What a question said about a record's *name*: it starts with, ends with, contains or is
    these words.

    "הפעילויות שמתחילות בהחלפת צומת" constrains the name - the short description, which is what
    the table shows - and nothing else. That is a different thing from a mention
    (``PlanFilters.text_terms``), which looks in the description as well and says so.
    """

    mode: NameMode
    term: str
    #: "שלא מכילות", "שאינן מתחילות ב": every record whose name does *not* match.
    negate: bool = False
    #: "או" between this match and the one before it: either may hold. Without it both are
    #: required. Matches joined by "או" are one group, and the groups are required together:
    #: [A, B or, C] reads "(A או B) וגם C".
    or_previous: bool = False
    #: What the words are compared with: the name (the short description) or the number.
    field: str = NAME_FIELD

    def __post_init__(self) -> None:
        if self.field not in NAME_FIELDS:
            raise ValueError(f"a name search reads {NAME_FIELDS}, not {self.field!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": str(self.mode),
            "term": self.term,
            "negate": self.negate,
            "or_previous": self.or_previous,
            "field": self.field,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> NameMatch:
        """The match :meth:`as_dict` wrote. Raises for one that no longer parses."""
        if not isinstance(payload, dict):
            raise TypeError("a name match is a mapping")
        term = str(payload["term"]).strip()
        if not term:
            raise ValueError("a name match needs words")
        return cls(
            mode=NameMode(payload["mode"]),
            term=term,
            negate=bool(payload.get("negate", False)),
            or_previous=bool(payload.get("or_previous", False)),
            field=str(payload.get("field", NAME_FIELD)),
        )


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
    #: Open or closed, resolved per table against whichever column the source
    #: makes authoritative. Separate from ``states`` because it is the one
    #: lifecycle question every mirror can answer - see :class:`Lifecycle`.
    lifecycle: Lifecycle | None = None
    change_types: tuple[str, ...] = ()
    #: Words the title or description must contain. Used where a dataset has no
    #: structured link to the thing asked about - a request has no service column,
    #: so "what was requested about Redis?" can only be answered by the mention - and
    #: always stated as such in the answer, because a mention is not a membership.
    text_terms: tuple[str, ...] = ()
    #: What the question said about the record's name: starts with, ends with, contains.
    names: tuple[NameMatch, ...] = ()
    #: Conditions on the record's other fields, in the closed query language (``query_ir``):
    #: "רק Urgent", "בפרודקשן", "שמספרן מתחיל ב-RITM". All of them are required together. A field
    #: is a registry key, so what each means for the live profile is the registry's to say.
    where: tuple[query_ir.Node, ...] = ()

    @property
    def retrievable_only(self) -> bool:
        """Whether every filter here can be honoured by semantic retrieval."""
        return not (
            self.teams
            or self.services
            or self.customers
            or self.lifecycle
            or self.text_terms
            or self.names
            or self.where
        )

    @property
    def is_empty(self) -> bool:
        return self == PlanFilters()

    @classmethod
    def from_dict(cls, payload: Any) -> PlanFilters:
        """The filters :meth:`as_dict` wrote, re-validated on the way in.

        Raises ``TypeError`` or ``ValueError`` for a value that no longer parses.
        """
        raw = payload if isinstance(payload, dict) else {}
        return cls(
            teams=tuple(str(v) for v in raw.get("teams", [])),
            services=tuple(str(v) for v in raw.get("services", [])),
            customers=tuple(str(v) for v in raw.get("customers", [])),
            states=tuple(int(v) for v in raw.get("states", [])),
            lifecycle=Lifecycle(raw["lifecycle"]) if raw.get("lifecycle") else None,
            change_types=tuple(str(v) for v in raw.get("change_types", [])),
            text_terms=tuple(str(v) for v in raw.get("text_terms", [])),
            names=tuple(NameMatch.from_dict(item) for item in raw.get("names", [])),
            where=tuple(query_ir.from_dict(item) for item in raw.get("where", [])),
        )

    def inheriting(self, earlier: PlanFilters, *, same_dataset: bool = True) -> PlanFilters:
        """This turn's filters, with an earlier turn's kept where silent.

        ``same_dataset`` is false when this turn asks about another kind of record than the one
        before it ("ומה עם בקשות?" after a question about problems). A state code, a change type
        belong to one dataset's ladder, and carried to another they name a state it cannot hold: the
        query runs, finds nothing, and reports it. Only what means the same everywhere - team,
        service, customer, open or closed, the words of a name - travels.

        Per dimension, and narrowing only. A follow-up that names a change type
        adds it to the team and window already in play; a follow-up that names
        a *different* team replaces the team rather than searching both, since
        "ומה עם צוות אחסון?" is a change of subject and not an addition to it.

        **Some dimensions replace each other**, and treating them as independent
        was a reproducible defect. ``states`` and ``lifecycle`` are two spellings
        of one question - which part of the lifecycle - so a turn that names
        either must clear both. Left per-field, "כמה תקלות פתוחות" followed by
        "וכמה סגורות?" produced *closed* AND *active*: an impossible
        intersection, answered with a confident zero, having been asked twice
        about two populations that each really exist.
        """
        if not same_dataset:
            earlier = replace(earlier, states=(), change_types=())
        # One group, replaced whole. Silence on both keeps what was in play.
        if self.states or self.lifecycle is not None:
            states, lifecycle = self.states, self.lifecycle
        else:
            states, lifecycle = earlier.states, earlier.lifecycle

        return PlanFilters(
            teams=self.teams or earlier.teams,
            services=self.services or earlier.services,
            customers=self.customers or earlier.customers,
            states=states,
            lifecycle=lifecycle,
            change_types=self.change_types or earlier.change_types,
            text_terms=self.text_terms or earlier.text_terms,
            names=self.names or earlier.names,
            where=_kept_conditions(self.where, earlier.where),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "teams": list(self.teams),
            "services": list(self.services),
            "customers": list(self.customers),
            "states": list(self.states),
            # Carried into the fact's provenance like every other filter. A
            # constraint that narrowed the population and does not appear beside
            # the number is a silent assumption, which is the one thing this
            # dictionary exists to prevent.
            "lifecycle": str(self.lifecycle) if self.lifecycle else None,
            "change_types": list(self.change_types),
            "text_terms": list(self.text_terms),
            "names": [match.as_dict() for match in self.names],
            "where": [node.as_dict() for node in self.where],
        }


def _kept_conditions(
    asked: tuple[query_ir.Node, ...], earlier: tuple[query_ir.Node, ...]
) -> tuple[query_ir.Node, ...]:
    """This turn's conditions, with an earlier turn's kept for every field this one is silent on.

    "ועכשיו רק Low" replaces "רק Urgent" - they are two answers to one question, which level - while
    "ועכשיו בפרודקשן" adds to it. Per field, then: a condition on a field the new turn also
    constrains is replaced, any other stays.
    """
    touched = (
        frozenset().union(*(query_ir.fields_of(node) for node in asked)) if asked else frozenset()
    )
    kept = tuple(node for node in earlier if not (query_ir.fields_of(node) & touched))
    return kept + asked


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
    #: Where a listing resumes. Non-zero only when the user asked to continue
    #: one already on screen - "תראה לי עוד" is a request for the *next* ten,
    #: and answering it with the same ten is answering nothing.
    offset: int = 0
    #: The optional columns a person asked the listing's table to carry ("עם עמודה של מהות"):
    #: keys of ``record_tables.OPTIONAL_COLUMNS``, which is the one that checks them.
    extra_columns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # The catalogue is queryable for three operations only: a lookup of the
        # services a question named, a count, and a listing, each narrowed at most
        # by the owning team. It carries no state and no time window, so letting a
        # grouping or an average name it would offer aggregates over a lookup table
        # that mean nothing - which is why this is an operation-scoped exception
        # rather than a fifth member of ``STRUCTURED_TABLES``.
        if self.operation in CATALOGUE_OPERATIONS:
            if self.table != SERVICE_TABLE:
                raise ValueError("a catalogue operation reads the service catalogue")
        elif self.table not in STRUCTURED_TABLES:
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
        if self.offset < 0:
            raise ValueError("offset cannot be negative")
        if self.offset and self.operation is not StructuredOperation.LIST_RECORDS:
            raise ValueError("only a listing can resume from an offset")
        if self.extra_columns and self.operation is not StructuredOperation.LIST_RECORDS:
            raise ValueError("only a listing has columns to add")


@dataclass(frozen=True)
class ExtraQuery:
    """One more dataset the same question asks about ("אילו טיקטים ותקלות יש ל-Kafka?").

    The planner used to read the first dataset a question named and drop the rest without
    a word, which answered half of it and looked like the whole. Each dataset gets its own
    request, its own filters (a table without a service column filters by mention) and its
    own clock, and each is answered.
    """

    request: StructuredRequest
    filters: PlanFilters
    time_range: TimeRange | None = None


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
    #: The question that ended in a clarification, kept so the reply to it can
    #: be understood.
    #:
    #: A clarification turn used to establish nothing, so "יש כמה שירותים
    #: שמתאימים... על איזה התכוונת?" followed by "Object Storage" was planned as
    #: a brand-new question - two words, no table, no window - and answered by
    #: semantic search over an unrelated record. Asking a question and then
    #: ignoring the answer is worse than not asking.
    pending_question: str = ""
    #: The question CloudVision offered to answer instead, when the
    #: clarification proposed one. This is what "כן" means.
    pending_proposal: str = ""
    #: Where the listing on screen stopped, when there is more of it. Zero when
    #: the last turn showed everything, or was not a listing at all - which is
    #: what lets "תראה לי עוד" answer "that was all of them" rather than
    #: silently starting the same list again.
    next_offset: int = 0
    #: The dataset that listing was over, so a continuation resumes the same
    #: one rather than the table a bare "עוד" would default to.
    listed_table: str = ""
    #: The shape of answer the conversation is giving, so a refinement refines
    #: it instead of replacing it.
    #:
    #: "תראה לי את התקלות של Data" followed by "ומה בשבוע האחרון?" used to come
    #: back as a *count*: the follow-up named no operation of its own, so the
    #: planner fell through to its aggregate default and the user who had asked
    #: to see records was shown a number instead.
    operation: str = ""
    #: The dimension a preserved grouping grouped by. Carried beside the
    #: operation because ``group_count`` without one is not a request.
    group_by: str = ""
    #: Subject of a general technical explanation, for a pronoun follow-up.
    #: This is an identity to resolve again, never inherited reference text.
    technology_subject: str = ""
    #: The company question the last turn answered about one service ("מי הצוות האחראי"),
    #: so "ועל Redis?" asks the same of another. The question, never its answer.
    company_clause: str = ""
    #: The optional columns the listing on screen was drawn with, so "תראה לי עוד" keeps them.
    listed_columns: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        """Whether this establishes a *population* a follow-up could refer to.

        A pending clarification is deliberately not part of it. "כמה מהם היו
        מיגרציות?" needs a set to refer to, and a question that was asked back
        rather than answered established none - so that follow-up must still
        clarify rather than inherit a question mark.
        """
        return not (
            self.source_tables
            or self.exact_records
            or self.time_range is not None
            or self.listed_table
            or self.filters != PlanFilters()
            or self.technology_subject
        )

    @property
    def has_pending(self) -> bool:
        return bool(self.pending_question)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_tables": list(self.source_tables),
            "exact_records": [
                {"table": ref.table, "number": ref.number, "sys_id": ref.sys_id}
                for ref in self.exact_records
            ],
            "filters": self.filters.as_dict(),
            "time_range": self.time_range.as_dict() if self.time_range else None,
            "pending_question": self.pending_question,
            "pending_proposal": self.pending_proposal,
            "next_offset": self.next_offset,
            "listed_table": self.listed_table,
            "operation": self.operation,
            "group_by": self.group_by,
            "technology_subject": self.technology_subject,
            "company_clause": self.company_clause,
            "listed_columns": list(self.listed_columns),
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
            filters = PlanFilters.from_dict(payload.get("filters"))
            time_range = TimeRange.from_dict(payload.get("time_range"))
        except (KeyError, TypeError, ValueError):
            return cls()
        return cls(
            source_tables=tables,
            exact_records=records,
            filters=filters,
            time_range=time_range,
            pending_question=str(payload.get("pending_question") or ""),
            pending_proposal=str(payload.get("pending_proposal") or ""),
            next_offset=max(int(payload.get("next_offset") or 0), 0),
            listed_table=(
                str(payload.get("listed_table"))
                if payload.get("listed_table") in SUPPORTED_TABLES
                else ""
            ),
            # Re-validated against the enums rather than trusted: what comes
            # back out of JSON is not typed until it has been checked.
            operation=(
                str(payload["operation"])
                if payload.get("operation") in set(StructuredOperation)
                else ""
            ),
            group_by=(
                str(payload["group_by"]) if payload.get("group_by") in set(GroupDimension) else ""
            ),
            technology_subject=str(payload.get("technology_subject") or "")[:128],
            company_clause=str(payload.get("company_clause") or "")[:300],
            listed_columns=tuple(
                str(key)[:32]
                for key in (payload.get("listed_columns") or [])[:8]
                if isinstance(key, str)
            ),
        )


@dataclass(frozen=True)
class QuestionPlan:
    """The validated decision about one turn.

    Two forms of the question, deliberately not one field.

    ``question`` is exactly what the caller supplied - every space, every
    newline, every character. It is what gets embedded, what the model is
    asked about, and what is stored as the user's turn.

    ``normalized_question`` is the planner's working copy, and it exists for
    deterministic planner work only: matching a team name, spotting a record
    number, deciding a route. Usually it is ``question`` with runs of whitespace
    collapsed, which makes those comparisons stable.

    **It is not always the same text.** A turn that answers a clarification is
    completed from the question it answers - "Object Storage" is planned as
    "כמה פעילויות היו בשירות storage? Object Storage" - because those two words
    are the missing piece of a sentence rather than a question of their own.
    That completion never reaches the user or the record: ``question`` is still
    what they typed, and ``semantic_query`` carries the completed text to
    retrieval explicitly rather than by accident.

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
    #: The question CloudVision offered to answer instead, in full, when the
    #: clarification proposed one. Stored so a bare "כן" has something to mean;
    #: never shown, because the clarification text already says it in Hebrew.
    clarification_proposal: str = ""
    #: References the question spelled correctly that name nothing CloudVision
    #: holds. Kept rather than dropped: forgetting that an exact record was
    #: asked for is what turns "CHG0099999 does not exist" into a broad
    #: semantic search that confidently describes some other change.
    unresolved_records: tuple[str, ...] = ()
    #: Exact current offline-reference identities. Never a vector-guessed topic.
    knowledge_keys: tuple[str, ...] = ()
    technology_subject: str = ""
    #: A separate company-scope question, never answered by general evidence.
    company_part: bool = False
    #: A company-only follow-up to a previously established technology subject.
    company_only: bool = False
    #: "definition" for a bare "what is X?", "explanation" for anything deeper. Decides
    #: whether the editor's short answer may stand in for a model.
    technical_kind: str = ""
    #: Every technology the question named, canonical, in the order it named them.
    technologies: tuple[str, ...] = ()
    #: Names the question used that the reference library knows nothing about, and the
    #: known names closest to them (offered as a question, never substituted).
    unknown_subjects: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()
    #: Names more than one technology claims.
    ambiguous_subjects: tuple[str, ...] = ()
    #: The one document a bare definition is answered from.
    primary_key: str = ""
    #: The question named the company's *service* ("מהו שירות Redis?").
    service_framed: bool = False
    #: The general part of the question, with any company clause cut off.
    focus: str = ""
    #: The clause that asked about this company, kept verbatim for the company half.
    company_clause: str = ""
    #: A clause that asked for operational records alongside the definition.
    operational_clause: str = ""
    #: The other datasets the question named, each answered on its own.
    extra_queries: tuple[ExtraQuery, ...] = ()
    #: The question asked for the whole picture of one service ("מה קורה עם Redis?").
    overview: bool = False
    #: A conceptual question that names no technology the library knows ("למה הגדלת
    #: max_connections לא תמיד פותרת את הבעיה?"). Answered from the library's own sentences,
    #: found by meaning among the general-knowledge articles only - never from ServiceNow
    #: records, and never as a claim about this company.
    open_concept: bool = False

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
        if self.company_only:
            return False
        return self.route in (Route.SEMANTIC, Route.HYBRID) or bool(self.exact_records)

    @property
    def context(self) -> ConversationContext:
        """What a follow-up may inherit from this turn.

        The table is taken from the structured request when ``source_tables``
        is empty, which is exactly the case for a pure ``STRUCTURED`` turn: it
        sets no semantic scope because it performs no search, but it very
        definitely established which table the conversation is about. Without
        this, "כמה פעילויות היו?" followed by "וכמה מהם היו החודש?" leaves the
        second turn with nothing to refer to.
        """
        tables = self.source_tables
        if not tables and self.structured_request is not None:
            tables = (self.structured_request.table,)
        tables = tuple(
            dict.fromkeys((*tables, *(query.request.table for query in self.extra_queries)))
        )
        # A clarification carries the question it could not answer, so the reply
        # to it is planned as a reply rather than as a new question. Any other
        # route clears it: the conversation moved on, and a stale pending
        # question would attach itself to something unrelated later.
        clarifying = self.route is Route.CLARIFICATION
        request = self.structured_request
        return ConversationContext(
            source_tables=tables,
            exact_records=self.exact_records,
            filters=self.filters,
            time_range=self.time_range,
            pending_question=self.normalized_question if clarifying else "",
            pending_proposal=self.clarification_proposal if clarifying else "",
            operation=str(request.operation) if request is not None else "",
            group_by=str(request.group_by) if request and request.group_by else "",
            technology_subject=self.technology_subject,
            company_clause=self.company_clause if self.company_only else "",
            listed_columns=request.extra_columns if request is not None else (),
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "route": str(self.route),
            "technology_subject": self.technology_subject,
            "open_concept": self.open_concept,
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
    "CATALOGUE_OPERATIONS",
    "DEFAULT_RESULT_LIMIT",
    "MAX_RESULT_LIMIT",
    "STRUCTURED_TABLES",
    "SUPPORTED_TABLES",
    "AverageField",
    "ConversationContext",
    "ExtraQuery",
    "GroupDimension",
    "Lifecycle",
    "NameMatch",
    "NameMode",
    "PlanFilters",
    "QuestionPlan",
    "RecordRef",
    "Route",
    "StructuredOperation",
    "StructuredRequest",
    "TimeAxis",
    "TimeRange",
]
