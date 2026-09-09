"""Deciding what a question needs, deterministically or not at all.

The planner is not a model call with extra steps. Every signal it needs is
either in the text or in the database, and a planner model would add latency
and a failure mode without adding information. The gateway is reserved for the
answer, where language actually is the task.

Order matters:

1. exact identifiers, resolved against the mirror
2. entity terms, resolved only where CloudVision holds the mapping
3. structured meaning - metric, dimension, filters - from the shared vocabulary
4. a time axis and window, in the caller's timezone
5. inherited context, when the question refers back rather than restating
6. route, from what the question is shaped like

**The rule that governs all of it: recognised, or refused.** There is no
default average field, no default grouping dimension and no fallback for an
exact record that does not exist. Every one of those defaults is a way to
answer a question nobody asked with an answer that looks entirely correct -
right shape, real number, real citation, wrong question. A clarification is a
worse-feeling outcome and a far better one.

The routing rule worth stating plainly: **hybrid is not "a count plus prose".**
It is any question needing both authoritative structure and text. "מה השתנה
בשירות X?" has no number in it and is still hybrid, because deciding which
records belong to X is structured work and describing what happened is not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.servicenow import CHANGE_TABLE, SERVICENOW_INDEXED_TABLES
from app.services.assistant import entities, identifiers, time_ranges, vocabulary
from app.services.assistant.plans import (
    DEFAULT_RESULT_LIMIT,
    ConversationContext,
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
)
from app.services.assistant.structured_queries import supports_axis, supports_dimension

#: Phrases that make a question structured: it wants a number, not a story.
_COUNTING = ("כמה", "how many", "count", "מספר ה")

#: Phrases that ask for narrative. A question can carry both, which is exactly
#: what hybrid is for.
_NARRATIVE = ("מה קרה", "מה השתנה", "what happened", "what changed", "ספר", "פרט", "העיקריות")

#: Words naming a table, so a question can be scoped without a model call.
_TABLE_WORDS: dict[str, tuple[str, ...]] = {
    CHANGE_TABLE: ("שינוי", "שינויים", "פעילות", "פעילויות", "change", "changes"),
    # `incident` is a customer's ticket; `problem` is an internal fault of the
    # cloud company's own. These were the wrong way round: a question about
    # תקלות - the word an operator uses for a broken service - was routed to
    # the customer ticket table, and answered confidently from the wrong
    # dataset. The physical ServiceNow tables are unchanged; only the product
    # meaning is.
    "incident": ("טיקט", "טיקטים", "פנייה", "פניות", "ticket", "tickets", "incident", "incidents"),
    "problem": ("תקלה", "תקלות", "בעיה", "בעיות", "problem", "problems"),
    "sc_req_item": ("בקשה", "בקשות", "request", "requests"),
}

#: References that unambiguously point at an earlier turn. If one appears and
#: there is nothing to inherit, the question is unanswerable as asked -
#: answering "כמה מהם היו מיגרציות?" over every change in the database is a
#: different question with a plausible number attached.
_STRONG_REFERENCES = (
    "כמה מהם",
    "כמה מהן",
    "מהם",
    "מהן",
    "אותו שירות",
    "אותו צוות",
    "אותה תקופה",
    "אלה",
    "אלו",
    " הם ",
    " הן ",
    "how many of them",
    "of those",
    "of them",
)

#: References that carry a subject forward but are too ordinary to block a
#: first turn on. They inherit when there is context and are ignored when there
#: is none - "מה קרה בזה?" as an opening question is a bad question, not an
#: unanswerable one.
_WEAK_REFERENCES = ("זה", "זו", "אותו", "אותה", "הוא", "היא", "שלו", "שלה", "שלהם")

#: "שירות X" / "לקוח X" - terms CloudVision has no local catalogue for. Teams
#: are matched against the catalogue itself (see :func:`entities.team_mentions`)
#: rather than pulled out by pattern, which is what makes multi-word team names
#: work.
_TEAM_MARKER = re.compile(r"(?:צוות|team)\s+([\w֐-׿][\w֐-׿\s'\"-]{0,40})", re.IGNORECASE)
_SERVICE_TERM = re.compile(r"(?:שירות|service)\s+([\w֐-׿\-]+)", re.IGNORECASE)
_CUSTOMER_TERM = re.compile(r"(?:לקוח|customer)\s+([\w֐-׿\-]+)", re.IGNORECASE)


@dataclass(frozen=True)
class PlanningContext:
    """Everything planning needs that is not the question itself."""

    timezone: str
    now: datetime | None = None
    default_recent_days: int = 30
    #: What the conversation established so far, as typed data assembled by the
    #: application. Never the previous answer's text.
    inherited: ConversationContext = ConversationContext()


def _mentions(question: str, phrases: tuple[str, ...]) -> bool:
    lowered = question.lower()
    return any(phrase.lower() in lowered for phrase in phrases)


def _tables_named(question: str) -> tuple[str, ...]:
    named = [table for table, words in _TABLE_WORDS.items() if _mentions(question, words)]
    return tuple(named)


def _clarify(question: str, normalized: str, ask: str) -> QuestionPlan:
    return QuestionPlan(
        route=Route.CLARIFICATION,
        question=question,
        normalized_question=normalized,
        clarification_question=ask,
    )


def _references_earlier(question: str) -> tuple[bool, bool]:
    """``(refers_back, must_have_context)`` for this question."""
    padded = f" {question.lower()} "
    strong = any(marker.lower() in padded for marker in _STRONG_REFERENCES)
    weak = any(marker in padded for marker in _WEAK_REFERENCES)
    return strong or weak, strong


def _resolve_entities(session: Session, question: str) -> tuple[PlanFilters, str]:
    """Entity terms to authoritative identities, or a reason to ask.

    A term CloudVision cannot map does not quietly disappear. Dropping it would
    answer a broader question than the one asked, with no sign to the reader
    that the constraint was ignored.
    """
    teams: list[str] = []
    for resolution in entities.team_mentions(session, question):
        if resolution.needs_clarification:
            return PlanFilters(), resolution.clarification
        teams.extend(resolution.identities)

    # A question that says "צוות X" and matched no catalogue entry is naming a
    # team CloudVision does not know. That is a clarification, not a licence to
    # answer about every team.
    if not teams:
        marker = _TEAM_MARKER.search(question)
        if marker is not None:
            named = marker.group(1).strip()
            return PlanFilters(), entities.resolve_team(session, named).clarification

    for pattern, resolver in (
        (_SERVICE_TERM, entities.resolve_service),
        (_CUSTOMER_TERM, entities.resolve_customer),
    ):
        match = pattern.search(question)
        if match:
            resolution = resolver(session, match.group(1))
            if resolution.needs_clarification:
                return PlanFilters(), resolution.clarification

    return PlanFilters(teams=tuple(teams)), ""


def _structured_request(question: str, table: str) -> tuple[StructuredRequest | None, str]:
    """The bounded operation this question asks for, or why it cannot be one.

    Never substitutes. An average of something unrecognised is a clarification,
    not an average of whatever field happens to be first in the enum, and a
    grouping by something unrecognised is a clarification, not a grouping by
    team.
    """
    if vocabulary.wants_average(question):
        field = vocabulary.average_field(question)
        if field is None:
            return None, (
                "אני יודע לחשב ממוצע של משך ביצוע, עיכוב, אחוז חריגה "
                "או אחוז הזמן שלא נוצל. על איזה מהם התכוונת לשאול?"
            )
        if table != CHANGE_TABLE:
            return None, (
                "המדדים המחושבים האלה קיימים רק על שינויים. אפשר לשאול את אותה שאלה על שינויים?"
            )
        return (
            StructuredRequest(
                operation=StructuredOperation.AVERAGE_FIELD, table=table, average_field=field
            ),
            "",
        )

    dimension, unrecognised = vocabulary.group_dimension(question)
    if unrecognised:
        return None, (
            f"אינני יודע לפלח לפי '{unrecognised}'. "
            "אפשר לפלח לפי צוות, סוג שינוי, סטטוס, שירות, לקוח או עדיפות."
        )

    if _mentions(question, _COUNTING):
        if dimension is not None:
            if not supports_dimension(table, dimension):
                return None, (
                    f"הטבלה שנשאלה עליה אינה נושאת את הממד '{dimension}'. "
                    "אפשר לנסח את השאלה על שינויים?"
                )
            return (
                StructuredRequest(
                    operation=StructuredOperation.GROUP_COUNT, table=table, group_by=dimension
                ),
                "",
            )
        return StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table), ""

    return None, ""


def plan(session: Session, question: str, context: PlanningContext) -> QuestionPlan:
    """The validated decision about this turn.

    ``question`` is carried through untouched and ends up on the plan. Only
    ``normalized`` - the whitespace-collapsed copy - is used for the matching
    and routing decisions below, because those compare against fixed phrases
    and a question typed across two lines should route the same way as one
    typed on a single line.
    """
    normalized = " ".join(question.split())
    inherited = context.inherited
    refers_back, needs_context = _references_earlier(normalized)

    if needs_context and inherited.is_empty:
        return _clarify(
            question,
            normalized,
            "לא הצלחתי להבין למה ההתייחסות מכוונת. אפשר לנסח את השאלה במלואה?",
        )

    # -- 1. exact identifiers ------------------------------------------------
    found = identifiers.extract(normalized)
    exact = identifiers.resolve(session, found) if not found.is_empty else ()
    if not found.is_empty and not exact:
        # Spelled correctly, names nothing CloudVision holds. Keeping this as a
        # distinct state is the whole point: broadening into semantic search
        # would describe a *different* record with a perfectly good citation.
        named = tuple(number for _, number in found.numbers) or found.sys_ids
        return QuestionPlan(
            route=Route.SEMANTIC,
            question=question,
            normalized_question=normalized,
            unresolved_records=named,
        )

    # -- 2. entity terms -----------------------------------------------------
    filters, clarification = _resolve_entities(session, normalized)
    if clarification:
        return _clarify(question, normalized, clarification)

    # -- 3. table ------------------------------------------------------------
    named_tables = _tables_named(normalized)
    tables = named_tables or tuple(ref.table for ref in exact)
    if not tables and refers_back:
        tables = inherited.source_tables
    table = tables[0] if tables else CHANGE_TABLE
    if table not in SERVICENOW_INDEXED_TABLES:
        table = CHANGE_TABLE

    # -- 4. structured meaning ----------------------------------------------
    structured, clarification = _structured_request(normalized, table)
    if clarification:
        return _clarify(question, normalized, clarification)

    # -- 5. structured filters the question stated ---------------------------
    #
    # Applied only where the question is asking for an aggregate. A word like
    # "maintenance" is a *classification* in "כמה מהם היו תחזוקה?" and part of
    # the *search text* in "מה קרה עם network maintenance?" - and turning the
    # second into a filter answers a narrower question than the one asked,
    # silently, whenever a record's title contains a type name. On the semantic
    # path those words do their work as query text, which is where they belong.
    states: tuple[int, ...] = ()
    change_types: tuple[str, ...] = ()
    if structured is not None:
        states = vocabulary.states(normalized)
        change_types = vocabulary.change_types(normalized)
        if change_types and table != CHANGE_TABLE:
            return _clarify(
                question,
                normalized,
                "סיווג סוג הוא מאפיין של שינויים בלבד. אפשר לשאול את אותה שאלה על שינויים?",
            )
        if states and table != CHANGE_TABLE:
            # Only the change-state enumeration has been validated against the
            # instance. Mapping those words onto another table's codes by
            # analogy would be a guess wearing a number.
            return _clarify(
                question,
                normalized,
                "אני יודע לסנן לפי סטטוס על שינויים בלבד. אפשר לנסח את השאלה על שינויים?",
            )
    filters = replace(filters, states=states, change_types=change_types)
    if refers_back:
        filters = filters.inheriting(inherited.filters)

    # -- 6. time axis and window --------------------------------------------
    stated_axis = vocabulary.time_axis(normalized)
    axis = stated_axis or TimeAxis.CREATED
    if not supports_axis(table, axis):
        return _clarify(
            question,
            normalized,
            f"אין לטבלה הזו ציר זמן מסוג '{axis}', ולכן לא אענה עליה עם עמודה אחרת.",
        )
    window = time_ranges.resolve(
        normalized,
        timezone=context.timezone,
        axis=axis,
        now=context.now,
        default_recent_days=context.default_recent_days,
    )
    if window is None and refers_back and inherited.time_range is not None:
        # The follow-up said nothing about time, so the window in play stays in
        # play - on the axis it was established with.
        window = inherited.time_range
    elif (
        window is not None
        and stated_axis is None
        and refers_back
        and inherited.time_range is not None
    ):
        # A follow-up that names a new window but no axis stays on the axis the
        # conversation established, rather than silently reverting to created.
        window = replace(window, axis=inherited.time_range.axis)

    # -- 7. an exact record answers itself -----------------------------------
    inherited_exact = inherited.exact_records if (refers_back and not exact) else ()
    effective_exact = exact or inherited_exact
    if effective_exact and structured is None:
        return QuestionPlan(
            route=Route.SEMANTIC,
            question=question,
            normalized_question=normalized,
            source_tables=tuple({ref.table for ref in effective_exact}),
            exact_records=effective_exact,
            time_range=None,
            filters=filters,
        )

    wants_narrative = _mentions(normalized, _NARRATIVE)
    needs_preselection = bool(filters.teams or filters.services or filters.customers)

    if structured is not None and (wants_narrative or needs_preselection):
        route = Route.HYBRID
    elif structured is not None:
        route = Route.STRUCTURED
    elif needs_preselection:
        route = Route.HYBRID
        structured = StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table)
    else:
        route = Route.SEMANTIC

    if route is Route.HYBRID and structured is None:
        structured = StructuredRequest(
            operation=StructuredOperation.COUNT_RECORDS, table=table, limit=DEFAULT_RESULT_LIMIT
        )

    return QuestionPlan(
        route=route,
        question=question,
        normalized_question=normalized,
        source_tables=(table,) if route is not Route.STRUCTURED else (),
        exact_records=effective_exact,
        time_range=window,
        filters=filters,
        structured_request=structured,
    )


__all__ = ["PlanningContext", "plan"]
