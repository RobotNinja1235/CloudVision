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

from app.models.servicenow import CHANGE_TABLE, SERVICE_TABLE, SERVICENOW_INDEXED_TABLES
from app.services.assistant import entities, identifiers, time_ranges, vocabulary
from app.services.assistant.domain import ENTITY_WORDS
from app.services.assistant.plans import (
    DEFAULT_RESULT_LIMIT,
    MAX_RESULT_LIMIT,
    ConversationContext,
    GroupDimension,
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
    StructuredRequest,
)
from app.services.assistant.structured_queries import (
    default_axis,
    supports_axis,
    supports_dimension,
    supports_lifecycle,
)

#: Phrases that make a question structured: it wants a number, not a story.
_COUNTING = ("כמה", "how many", "count", "מספר ה")

#: Phrases that ask *which records*, not how many and not a narrative.
#:
#: "אילו תקלות פתוחות כרגע?" is a database question with a list for an answer,
#: and until it had a route it fell through to semantic retrieval - which
#: returned the three chunks that read most like the question and presented them
#: as though they were the set. The records were real and the answer was not.
_LISTING = (
    "אילו",
    "איזה",
    "איזו",
    "אילו מהם",
    "תן לי רשימה",
    "רשימה של",
    "הצג",
    "הראה",
    "תראה לי",
    "which",
    "list the",
    "show me",
)

#: An explicit request for everything, which lifts the listing off its default
#: page size. Still bounded by ``MAX_RESULT_LIMIT``; "all" is a request, not a
#: promise, and the count travels with the page so a capped list says so.
_SHOW_ALL = ("את כולם", "את כולן", "כל הרשומות", "הכל", "show all", "all of them")

#: Phrases asking for the shape of a population rather than a fact about it.
#:
#: "מה המצב של התקלות?" is an analytical question, and it used to be answered by
#: retrieval - three chunks that read like the question, narrated as though they
#: were the picture. The honest answer is the real distribution, which
#: PostgreSQL can produce and a model cannot infer from a sample it was handed.
#:
#: The dimension is state, because that is the one every mirror carries and the
#: one an operator means by "how are we doing". A question that names a
#: dimension keeps it; this only fills in the silence.
_ANALYSIS = (
    "מה המצב",
    "מהו המצב",
    # Without the article, which is how the question is usually written when the
    # subject follows it: "מה מצב הבקשות?". The two spellings do not contain
    # each other, so both have to be here.
    "מה מצב",
    "מהו מצב",
    "תמונת מצב",
    "סקירה",
    "התפלגות",
    "breakdown",
    "overview",
    "what is the status",
)

#: Phrases that ask for narrative. A question can carry both, which is exactly
#: what hybrid is for.
_NARRATIVE = ("מה קרה", "מה השתנה", "what happened", "what changed", "ספר", "פרט", "העיקריות")

#: Words naming a dataset, so a question can be scoped without a model call.
#:
#: Read from the domain handbook rather than written here. They were two lists
#: - this one and the renderer's display nouns - which is how a question the
#: planner routed to `incident` came back announced as "טיקטים" while a count
#: over `problem` called itself "תקלות". One list cannot disagree with itself.
#:
#: **`תקלה`/`תקלות` belongs to incident**, by the product owner's explicit
#: ruling; `בעיה`/`בעיות` stays on problem. The reasoning is recorded beside the
#: entities in :mod:`app.services.assistant.domain`.
_TABLE_WORDS: dict[str, tuple[str, ...]] = ENTITY_WORDS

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

#: Words that are a reference and can never be an entity's name.
_REFERENCE_WORDS: frozenset[str] = frozenset(
    {"זה", "זו", "זאת", "אותו", "אותה", "אותם", "הוא", "היא", "הם", "הן", "שלו", "שלה", "שלהם"}
)

#: A question opening with one of these is continuing the previous one rather
#: than starting over. Hebrew marks continuation with a prefixed vav, which no
#: pronoun list can catch: "ומה מהשבוע האחרון?" refers back without referring to
#: anything by name.
#:
#: Inheritance is narrowing-only, so reading a genuinely new question as a
#: continuation costs a filter it would have set anyway - while missing one
#: costs the dataset and the team the conversation had established.
_CONTINUATIONS: frozenset[str] = frozenset(
    {"ומה", "וכמה", "ואילו", "ואיזה", "ואיזו", "ומי", "ומתי", "ולמה", "ובאילו", "ועוד"}
)

#: "Show me more" - a request to continue the listing already on screen rather
#: than to run it again from the top.
_MORE = ("עוד", "הבאים", "הבאות", "next", "more")

#: The answer shapes a silent follow-up keeps rather than replacing.
#:
#: A record lookup is about one named record and an average names its own
#: metric; neither is a population that "ומה בשבוע האחרון?" refines. A listing
#: and a breakdown are.
_PRESERVED_OPERATIONS: frozenset[str] = frozenset(
    {StructuredOperation.LIST_RECORDS, StructuredOperation.GROUP_COUNT}
)

#: "שירות X" / "לקוח X". Teams and services are matched against their
#: catalogues (see :func:`entities.team_mentions` and
#: :func:`entities.service_mentions`) rather than pulled out by pattern, which
#: is what makes multi-word names work; these patterns are the fallback that
#: catches a name no catalogue holds, so the question is asked rather than the
#: constraint dropped. Customers have no catalogue at all, so the pattern is all
#: there is.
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


def wants_narrative_for(question: str) -> bool:
    """Whether the question asks to be told about something, not just counted."""
    return _mentions(question, _NARRATIVE)


def _clarify(question: str, normalized: str, ask: str, *, proposal: str = "") -> QuestionPlan:
    return QuestionPlan(
        route=Route.CLARIFICATION,
        question=question,
        normalized_question=normalized,
        clarification_question=ask,
        clarification_proposal=proposal,
    )


#: Words that answer a clarification rather than asking something new.
_AFFIRMATIVE = ("כן", "בבקשה", "אוקיי", "אוקי", "בטח", "נכון", "yes", "ok", "sure", "please")
_NEGATIVE = ("לא", "לא תודה", "no", "nope")

#: How many words a reply may have and still be read as a reply.
#:
#: Short, because the test is "this cannot stand on its own as a question".
#: "Object Storage" and "על שינויים" are replies; "וכמה מהם היו בחודש שעבר?" is
#: a new question that happens to follow one, and treating it as a fragment
#: would staple it onto text the user had already moved past.
_MAX_REPLY_WORDS = 4


def _answering_clarification(normalized: str, inherited: ConversationContext) -> str:
    """This turn's text, completed from the clarification it answers.

    Three shapes, and each means something different:

    * **"כן"** accepts the alternative the clarification offered, so the
      question becomes that alternative. Without a stored proposal there is
      nothing for it to accept and the turn is left alone - which asks again,
      honestly, rather than guessing what was agreed to.
    * **"לא"** declines. The pending question is dropped and the turn stands on
      its own, because continuing to attach it would answer something that was
      just refused.
    * **anything else short** supplies the missing piece, and is appended to the
      question that was missing it.

    Returns the text to plan. The user's own words are never rewritten - only
    the planner's working copy - so what is stored and embedded is still what
    they typed.
    """
    pending = inherited.pending_question.strip()
    if not pending or not normalized:
        return normalized

    words = normalized.split()
    stripped = normalized.strip(" ?!.,״\"'")
    if len(words) > _MAX_REPLY_WORDS:
        return normalized
    # Short and still a question of its own. "כמה שינויים היו?" after a
    # clarification is a new subject, not the missing piece of the old one, and
    # stapling it onto text the user has moved past would ask the unanswerable
    # question a second time.
    if _mentions(normalized, _COUNTING + _LISTING + _NARRATIVE + _ANALYSIS):
        return normalized

    lowered = stripped.lower()
    if lowered in _NEGATIVE:
        return normalized
    if lowered in _AFFIRMATIVE:
        return inherited.pending_proposal.strip() or normalized
    return f"{pending} {normalized}"


def _is_reference(term: str) -> bool:
    """Whether a captured entity term is a pronoun rather than a name.

    "מי הצוות שלו?" captures "שלו" after the word צוות, and looking that up as
    a team name produced "לא מצאתי צוות בשם 'שלו'" - a confident refusal to
    answer a question whose subject the conversation had already established.
    A pronoun is a reference to inherit, never a name to resolve.
    """
    cleaned = term.strip().strip("?!.,:;\"'״ ").lower()
    return cleaned in _REFERENCE_WORDS


def _references_earlier(question: str) -> tuple[bool, bool]:
    """``(refers_back, must_have_context)`` for this question."""
    padded = f" {question.lower()} "
    strong = any(marker.lower() in padded for marker in _STRONG_REFERENCES)
    weak = any(marker in padded for marker in _WEAK_REFERENCES)
    # A question opening with a conjunction is continuing the last one. "ומה
    # מהשבוע האחרון?" carries no pronoun at all, so nothing marked it as a
    # follow-up and it was planned as a fresh question - losing the dataset and
    # the team the conversation had just established, and answering about
    # everything instead.
    first = question.strip().split(" ", 1)[0].strip("?!.,:;\"'״").lower()
    continuing = first in _CONTINUATIONS
    return strong or weak or continuing, strong


def _resolve_entities(session: Session, question: str) -> tuple[PlanFilters, str]:
    """Entity terms to authoritative identities, or a reason to ask.

    A term CloudVision cannot map does not quietly disappear. Dropping it would
    answer a broader question than the one asked, with no sign to the reader
    that the constraint was ignored.
    """
    # Both catalogues over one span budget. Read separately, "Object Storage"
    # resolved the service and *also* matched the Storage team, so a question
    # that named one constraint was answered with two.
    team_found, service_found = entities.mentions(session, question)

    teams: list[str] = []
    for resolution in team_found:
        if resolution.needs_clarification:
            return PlanFilters(), resolution.clarification
        teams.extend(resolution.identities)

    # A question that says "צוות X" and matched no catalogue entry is naming a
    # team CloudVision does not know. That is a clarification, not a licence to
    # answer about every team.
    if not teams:
        marker = _TEAM_MARKER.search(question)
        if marker is not None and not _is_reference(marker.group(1)):
            named = marker.group(1).strip()
            return PlanFilters(), entities.resolve_team(session, named).clarification

    # Services resolve against the catalogue and become a filter. Until the
    # catalogue existed this loop could only ever discard what it found, because
    # the resolver had nothing to return; keeping that shape would have left
    # "שינויים בשירות MongoDB" answering about every service while looking
    # exactly like a filtered answer.
    services: list[str] = []
    for resolution in service_found:
        if resolution.needs_clarification:
            return PlanFilters(), resolution.clarification
        services.extend(resolution.identities)

    # A question that says "שירות X" and matched no catalogue entry is naming a
    # service CloudVision does not know, exactly as with teams above.
    if not services:
        match = _SERVICE_TERM.search(question)
        if match and not _is_reference(match.group(1)):
            resolution = entities.resolve_service(session, match.group(1))
            if resolution.needs_clarification:
                return PlanFilters(), resolution.clarification
            services.extend(resolution.identities)

    match = _CUSTOMER_TERM.search(question)
    if match and not _is_reference(match.group(1)):
        resolution = entities.resolve_customer(session, match.group(1))
        if resolution.needs_clarification:
            return PlanFilters(), resolution.clarification

    return PlanFilters(teams=tuple(teams), services=tuple(services)), ""


def _as_changes(question: str) -> str:
    """The same question, aimed at ``change_request``.

    Every table word in it becomes "שינויים". This is planner working text and
    is never shown or embedded - it exists so that "כן" in answer to "אפשר
    לשאול את אותה שאלה על שינויים?" has something exact to mean. Agreement is
    not always perfect and does not need to be: nothing reads this but the
    matchers, and they match words rather than parse grammar.
    """
    restated = question
    for table, words in _TABLE_WORDS.items():
        if table == CHANGE_TABLE:
            continue
        for word in sorted(words, key=len, reverse=True):
            restated = re.sub(word, "שינויים", restated, flags=re.IGNORECASE)
    return restated


def _structured_request(question: str, table: str) -> tuple[StructuredRequest | None, str, str]:
    """The bounded operation this question asks for, or why it cannot be one.

    Never substitutes. An average of something unrecognised is a clarification,
    not an average of whatever field happens to be first in the enum, and a
    grouping by something unrecognised is a clarification, not a grouping by
    team.

    Returns ``(request, clarification, proposal)``. The proposal is the question
    CloudVision offered instead, in full, whenever the clarification offered
    one - so a reply of "כן" is answerable rather than another round of asking.
    """
    if vocabulary.wants_average(question):
        field = vocabulary.average_field(question)
        if field is None:
            return (
                None,
                (
                    "אני יודע לחשב ממוצע של משך ביצוע, עיכוב, אחוז חריגה "
                    "או אחוז הזמן שלא נוצל. על איזה מהם התכוונת לשאול?"
                ),
                "",
            )
        if table != CHANGE_TABLE:
            return (
                None,
                ("המדדים המחושבים האלה קיימים רק על שינויים. אפשר לשאול את אותה שאלה על שינויים?"),
                _as_changes(question),
            )
        return (
            StructuredRequest(
                operation=StructuredOperation.AVERAGE_FIELD, table=table, average_field=field
            ),
            "",
            "",
        )

    dimension, unrecognised = vocabulary.group_dimension(question)
    if unrecognised:
        return (
            None,
            (
                f"אינני יודע לפלח לפי '{unrecognised}'. "
                "אפשר לפלח לפי צוות, סוג שינוי, סטטוס, שירות, לקוח או עדיפות."
            ),
            "",
        )

    if _mentions(question, _COUNTING):
        if dimension is not None:
            if not supports_dimension(table, dimension):
                return (
                    None,
                    (
                        f"הטבלה שנשאלה עליה אינה נושאת את הממד '{dimension}'. "
                        "אפשר לנסח את השאלה על שינויים?"
                    ),
                    _as_changes(question) if supports_dimension(CHANGE_TABLE, dimension) else "",
                )
            return (
                StructuredRequest(
                    operation=StructuredOperation.GROUP_COUNT, table=table, group_by=dimension
                ),
                "",
                "",
            )
        return StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table), "", ""

    if _mentions(question, _LISTING):
        # The page size only. How many rows actually come back is decided
        # against the real total at execution, because the planner cannot know
        # it and guessing would show ten of sixty-five without saying so.
        limit = MAX_RESULT_LIMIT if _mentions(question, _SHOW_ALL) else DEFAULT_RESULT_LIMIT
        return (
            StructuredRequest(operation=StructuredOperation.LIST_RECORDS, table=table, limit=limit),
            "",
            "",
        )

    if _mentions(question, _ANALYSIS):
        # The real distribution, not a narrated sample. A dimension the question
        # named would have been caught above; this is the silence, and state is
        # what an operator means by "how are we doing".
        analytical = dimension or GroupDimension.STATE
        if supports_dimension(table, analytical):
            return (
                StructuredRequest(
                    operation=StructuredOperation.GROUP_COUNT, table=table, group_by=analytical
                ),
                "",
                "",
            )

    return None, "", ""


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

    # -- 0. a reply to a clarification --------------------------------------
    #
    # Before anything else, because what the words mean depends on it. "Object
    # Storage" is two words and no question at all; as the answer to "על איזה
    # שירות התכוונת?" it is the whole missing piece. Planned as a new question
    # it went to semantic search and came back describing an unrelated record.
    completed = _answering_clarification(normalized, inherited)
    # What retrieval searches for. A reply is not a query - embedding "Object
    # Storage" on its own ranks by two words the user typed to finish a sentence
    # - so the completed text becomes the search text too, while what is stored
    # and shown stays exactly what they wrote.
    semantic_query = completed if completed != normalized else ""
    normalized = completed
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
    structured, clarification, proposal = _structured_request(normalized, table)
    if clarification:
        return _clarify(question, normalized, clarification, proposal=proposal)

    # "תראה לי עוד" continues the listing already on screen. Answering it by
    # running the same query again returns the same ten rows and reads as a
    # product that ignored the request; answering it by searching for the word
    # "עוד" is worse.
    # Word-aware, not substring: "עוד" sits inside "עודכנו", and a plain
    # containment test turned "כמה שינויים עודכנו החודש?" into a request to
    # continue whatever list was last on screen.
    if vocabulary.mentions_any(normalized, _MORE) and inherited.listed_table:
        if not inherited.next_offset:
            return _clarify(
                question,
                normalized,
                "זו הייתה הרשימה המלאה - אין רשומות נוספות בטווח הזה. "
                "אפשר להרחיב את טווח הזמן או להסיר סינון?",
            )
        table = inherited.listed_table
        structured = StructuredRequest(
            operation=StructuredOperation.LIST_RECORDS,
            table=table,
            limit=DEFAULT_RESULT_LIMIT,
            offset=inherited.next_offset,
        )
        # Continuing a list means continuing *that* list. Without this the
        # second page came back unfiltered - sixty-five open incidents became a
        # hundred of every state, presented as though it were more of the same.
        refers_back = True

    # -- 5. structured filters the question stated ---------------------------
    #
    # Classification and state codes are applied only where the question is
    # asking for an aggregate. A word like "maintenance" is a *classification*
    # in "כמה מהם היו תחזוקה?" and part of the *search text* in "מה קרה עם
    # network maintenance?" - and turning the second into a filter answers a
    # narrower question than the one asked, silently, whenever a record's title
    # contains a type name. On the semantic path those words do their work as
    # query text, which is where they belong.
    states: tuple[int, ...] = ()
    change_types: tuple[str, ...] = ()
    if structured is not None:
        # Per table. "סגורות" is 3 on a change, 7 on an incident and 107 on a
        # problem, and one ladder read for all three filters on a code the table
        # cannot hold: a query that runs, returns zero, and reports it.
        states = vocabulary.states(normalized, table)
        change_types = vocabulary.change_types(normalized)
        if change_types and table != CHANGE_TABLE:
            return _clarify(
                question,
                normalized,
                "סיווג סוג הוא מאפיין של שינויים בלבד. אפשר לשאול את אותה שאלה על שינויים?",
                proposal=_as_changes(normalized),
            )

    # Open and closed, unlike a particular state, is asked of every mirror and
    # answerable on every one - so it is not gated on the question being an
    # aggregate. It is also never search text: nobody searches for the word
    # "פתוחות" in a record's title the way they might search for "maintenance".
    #
    # Skipped when a specific state was recognised, because that is the narrower
    # and more exact reading of the same words. Applying both would intersect
    # them, and on this deployment they genuinely disagree - a problem at
    # Resolved with `active` still true would be counted by one and not the
    # other.
    life = None if states else vocabulary.lifecycle(normalized)
    if life is not None and not supports_lifecycle(table):
        return _clarify(
            question,
            normalized,
            "אין לטבלה הזו עמודה שמגדירה פתוח או סגור, ולכן לא אענה על זה בקירוב.",
        )

    # A state word this table cannot express. Refused rather than dropped: the
    # question named a constraint, and answering without it reports a broader
    # population as the answer to the narrower question.
    #
    # Only for aggregates, for the same reason the state filter itself is. On
    # the semantic path the words are query text, and refusing there would turn
    # an answerable narrative question into a clarification.
    if (
        structured is not None
        and not states
        and life is None
        and vocabulary.names_any_state(normalized)
    ):
        return _clarify(
            question,
            normalized,
            "המצב שציינת לא קיים בסולם המצבים של הטבלה הזו, ולא אתרגם אותו לקוד אחר. "
            "אפשר לשאול על רשומות פתוחות או סגורות, או לנסח את המצב כפי שהוא מופיע במערכת?",
        )

    # A *negated* named state. "אינן בטיפול" has no single complement - the
    # other codes are not one state - so it is refused rather than dropped.
    # Dropping it counted every record and reported the population as the
    # answer to a question about a subset.
    if life is None and vocabulary.negates_a_state(normalized):
        return _clarify(
            question,
            normalized,
            "אני לא יודע לשלול מצב מסוים - היפוך של מצב אחד אינו מצב אחד אחר. "
            "אפשר לשאול על רשומות פתוחות או סגורות, או לציין את המצב שכן מעניין אותך?",
        )

    filters = replace(filters, states=states, lifecycle=life, change_types=change_types)
    if refers_back:
        filters = filters.inheriting(inherited.filters)

    # A question that names a service and asks nothing else is a catalogue
    # lookup. Answering "מהו שירות MongoDB" with a count of the changes that
    # touched MongoDB answers a different question with a real number, and
    # answering it from retrieval describes the technology rather than this
    # deployment.
    #
    # **After inheritance**, because the follow-up is the case that needs it
    # most: "מי הצוות שלו?" names no service of its own and is entirely about
    # the one the previous turn established. Deciding before inheritance saw an
    # empty filter and fell back to counting changes.
    #
    # Only when no dataset was named and no aggregate was asked for - "כמה
    # תקלות בשירות MongoDB" is a count that happens to carry a service - and
    # only when the question is not asking to be *told* something. "מה קרה
    # בשירות MongoDB?" wants the records, and answering it with the catalogue
    # row would leave retrieval scoped to nothing at all.
    if (
        structured is None
        and filters.services
        and not named_tables
        and not _mentions(normalized, _NARRATIVE)
    ):
        structured = StructuredRequest(
            operation=StructuredOperation.SERVICE_LOOKUP, table=SERVICE_TABLE
        )

    # **A refinement refines the answer that is on screen.** A follow-up that
    # names no operation of its own used to fall through to the aggregate
    # default, so "תראה לי את התקלות של Data" followed by "ומה בשבוע האחרון?"
    # replied with a count to somebody who had asked to see records.
    #
    # Only the shapes a refinement can meaningfully keep. A record lookup is
    # about one named record and an average names its own metric; neither is a
    # population a time filter refines.
    if structured is None and refers_back and inherited.operation in _PRESERVED_OPERATIONS:
        preserved = StructuredOperation(inherited.operation)
        dimension = GroupDimension(inherited.group_by) if inherited.group_by else None
        if preserved is not StructuredOperation.GROUP_COUNT or (
            dimension is not None and supports_dimension(table, dimension)
        ):
            structured = StructuredRequest(
                operation=preserved,
                table=table,
                group_by=dimension if preserved is StructuredOperation.GROUP_COUNT else None,
                limit=DEFAULT_RESULT_LIMIT,
            )

    # A resolved service is only a filter where the table carries the column.
    # ``sc_req_item`` does not, and letting the constraint through would raise
    # at execution; dropping it would answer about every service and look like
    # an answer about the one named.
    if filters.services and not supports_dimension(table, GroupDimension.SERVICE):
        return _clarify(
            question,
            normalized,
            "הטבלה הזו לא מחזיקה שיוך לשירות, ולכן לא אוכל לסנן אותה לפי שירות. "
            "אפשר לשאול את אותה שאלה על שינויים, תקלות או בעיות?",
        )

    # -- 6. time axis and window --------------------------------------------
    stated_axis = vocabulary.time_axis(normalized)
    # Per table, because "recent" is a different clock for each: an activity is
    # placed by when it ran, a ticket by when it was opened.
    axis = stated_axis or default_axis(table)
    if not supports_axis(table, axis):
        return _clarify(
            question,
            normalized,
            f"אין לטבלה הזו ציר זמן מסוג '{axis}', ולכן לא אענה עליה עם עמודה אחרת.",
        )
    resolution = time_ranges.resolve_window(
        normalized,
        timezone=context.timezone,
        axis=axis,
        now=context.now,
        default_recent_days=context.default_recent_days,
    )
    if resolution.is_unresolved:
        # **Never widen silently.** The question asked about a period and this
        # build cannot read it; running the query without the filter would
        # answer a broader question and present the result as the answer to the
        # narrower one. An independent review reproduced exactly that - "צוות
        # Software בשבוע האחרון" counted every Software change ever recorded and
        # reported the total as last week's.
        return _clarify(
            question,
            normalized,
            f"לא הצלחתי לפרש את טווח הזמן '{resolution.unresolved}'. "
            "אפשר לנסח אותו אחרת - למשל 'בשבוע האחרון', '30 הימים האחרונים', "
            "'בחודש אוגוסט' או 'בין 1/9 ל-10/9'?",
        )
    window = resolution.window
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
    #
    # **A named record is the subject, and SQL is what answers it.** Both halves
    # of that were broken. "הצג את INC0000001" matched the listing words, so the
    # plan carried the resolved record *and* a `list_records` over the whole
    # hundred-row dataset - and reported the hundred. "מה קרה ב-INC0000001?"
    # took the other branch and produced no structured request at all, which
    # made the record's own state and dates depend on whether the vector index
    # happened to be up.
    #
    # So a resolved identity always becomes a record lookup. Retrieval may still
    # run - that is what a narrative question wants - but it enriches a record
    # that has already been established rather than being the only thing that
    # establishes it.
    inherited_exact = inherited.exact_records if (refers_back and not exact) else ()
    effective_exact = exact or inherited_exact
    if effective_exact:
        # One structured request, so one table. The first record named wins when
        # a question spans datasets: the order is the user's, it is stable, and
        # every named record still reaches retrieval through `source_tables`.
        subject = effective_exact[0].table
        structured = StructuredRequest(
            operation=StructuredOperation.RECORD_LOOKUP,
            table=subject,
            limit=min(max(len(effective_exact), 1), MAX_RESULT_LIMIT),
        )
        return QuestionPlan(
            route=Route.HYBRID if wants_narrative_for(normalized) else Route.STRUCTURED,
            question=question,
            normalized_question=normalized,
            semantic_query=semantic_query,
            source_tables=tuple({ref.table for ref in effective_exact}),
            exact_records=effective_exact,
            # A window describes which records to consider, not which named
            # record to believe in.
            time_range=None,
            filters=filters,
            structured_request=structured,
        )

    wants_narrative = _mentions(normalized, _NARRATIVE)
    # One definition, read from the filters themselves. Listing the dimensions
    # again here is how `lifecycle` came to be honoured on the structured path
    # and silently dropped on the semantic one: "מה קרה עם התקלות הפתוחות?"
    # would have described closed ones too, with nothing in the answer to show
    # the constraint had been ignored.
    needs_preselection = not filters.retrievable_only

    # **A structured operation that fully answers the question stays
    # structured.** A team or service filter used to force every count onto the
    # hybrid path, so "כמה תקלות פתוחות" needed the vector index to be up in
    # order to return a number PostgreSQL had already computed - and reported
    # itself as *partial* when the index was not. Retrieval is for narrative;
    # a filter is about which rows, not about whether prose is wanted.
    if structured is not None:
        route = Route.HYBRID if wants_narrative else Route.STRUCTURED
    elif needs_preselection:
        # A constraint the index cannot enforce, and no structured operation to
        # carry it. The count exists so the population is decided in SQL before
        # ranking; without it retrieval would rank the whole corpus.
        route = Route.HYBRID
        structured = StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table)
    else:
        # Narrative with nothing structured to compute. Retrieval is the whole
        # answer, and synthesising a count nobody asked for would put a number
        # at the top of a question that has none.
        route = Route.SEMANTIC

    if route is Route.HYBRID and structured is None:
        structured = StructuredRequest(
            operation=StructuredOperation.COUNT_RECORDS, table=table, limit=DEFAULT_RESULT_LIMIT
        )

    # A service lookup scopes retrieval to nothing on purpose. The catalogue row
    # is the authoritative half; the descriptive half lives in the company's own
    # service profile, which is a knowledge document rather than a mirror row.
    # Scoping to `change_request` - the table this question defaulted to because
    # it named no dataset - would hide the one corpus that can answer "what is
    # this service".
    looking_up_a_service = (
        structured is not None and structured.operation is StructuredOperation.SERVICE_LOOKUP
    )
    scope: tuple[str, ...] = ()
    if route is not Route.STRUCTURED and not looking_up_a_service:
        scope = (table,)

    return QuestionPlan(
        route=route,
        question=question,
        normalized_question=normalized,
        semantic_query=semantic_query,
        source_tables=scope,
        exact_records=effective_exact,
        time_range=window,
        filters=filters,
        structured_request=structured,
    )


__all__ = ["PlanningContext", "plan"]
