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
from app.services import textnorm
from app.services.assistant import (
    entities,
    field_filters,
    identifiers,
    name_search,
    query_compiler,
    query_ir,
    record_tables,
    technical_questions,
    time_ranges,
    vocabulary,
)
from app.services.assistant.domain import ENTITY_WORDS
from app.services.assistant.knowledge_registry import KnowledgeRegistry
from app.services.assistant.plans import (
    DEFAULT_RESULT_LIMIT,
    MAX_RESULT_LIMIT,
    ConversationContext,
    ExtraQuery,
    GroupDimension,
    NameMatch,
    PlanFilters,
    QuestionPlan,
    RecordRef,
    Route,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import (
    default_axis,
    supports_axis,
    supports_dimension,
    supports_lifecycle,
)

#: Phrases that make a question structured: it wants a number, not a story.
_COUNTING = ("כמה", "how many", "count", "מספר ה")

#: The catalogue's identifier of one service, asked for by its name: "the service's number
#: in the catalogue", or "the catalogue number of the service". Neither word is a plural, so
#: "מספר השירותים" (how many services) is not one of them.
_SERVICE_NUMBER = re.compile(
    r"מספר\s+(?:ה)?קטלוג(?![א-ת\w])|^(?=.*קטלוג).*מספר\s+(?:ה)?שירות(?![א-ת\w])",
    re.IGNORECASE | re.DOTALL,
)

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
    # "מי הם?" after a count: which records are they.
    "מי הם",
    "מי הן",
    "תן לי רשימה",
    "רשימה של",
    "הצג",
    "הראה",
    "תראה לי",
    # Asking to be *given* them, or to have them found: "תמצא לי את הפעילויות שמתחילות ב...".
    # "חפש" is also inside "תחפש", "מחפש" and "חפשי".
    "תמצא לי",
    "מצא לי",
    "תמצאי לי",
    "חפש",
    "תן לי",
    "תני לי",
    "הבא לי",
    "תביא לי",
    "which",
    "list the",
    "show me",
    "find me",
)

#: An explicit request for everything. Record tables are paged whatever is asked, so this only
#: tells the service catalogue ("הכל") that a listing is being asked for.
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
_NARRATIVE = (
    "מה קרה",
    "מה השתנה",
    "what happened",
    "what changed",
    "ספר לי",
    "תספר",
    "פרט",
    "העיקריות",
)

#: Words naming a dataset, so a question can be scoped without a model call.
#:
#: Read from the domain handbook rather than written here. They were two lists
#: - this one and the renderer's display nouns - which is how a question the
#: planner routed to `incident` came back announced as "טיקטים" while a count
#: over `problem` called itself "תקלות". One list cannot disagree with itself.
#:
#: Current dashboard terminology is `טיקט`/`טיקטים` for incident and
#: `תקלה`/`תקלות` (also `בעיה`/`בעיות`) for problem. The same domain mapping
#: drives both planning and rendering.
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
_WEAK_REFERENCES = (
    "זה", "זו", "אותו", "אותה", "אותם", "אותן", "הוא", "היא", "שלו", "שלה", "שלהם",
    # "מי הצוות האחראי עליה?", "מי מטפל בו?": a preposition and a pronoun. Bounded by spaces,
    # because "בו" is also the start of "בוצעה".
    " עליה ", " עליו ", " עליהם ", " עליהן ", " בו ", " בה ",
)  # fmt: skip

#: "מה סוג הפעילות?", "מה משך הפעילות?", "באיזה שירות הפעילות?": a field *of the record*, said with
#: the record's own noun and no number. After a question about one record it is that record.
_FIELD_OF_THE_RECORD = re.compile(
    r"(?:סוג|מהות|משך|סטטוס|מצב|שירות|תיאור|חלון|צוות|מועד|תאריך)\s+(?:של\s+)?"
    r"ה(?:פעילות|טיקט|תקלה|בקשה)(?![א-ת])"
)

#: "show them", "list them": the English pronouns that point at the answer on screen.
_WEAK_ENGLISH_REFERENCES = re.compile(r"(?:them|those|these|it)", re.IGNORECASE)

#: A question that opens with one of these and names no dataset of its own asks to *see* what the
#: last answer counted: "הצג", "תראה לי", "תפרט". Nothing in it points back, yet it can mean
#: only the population the conversation has just established.
_SHOW_OPENERS: frozenset[str] = frozenset(
    {
        "הצג", "תציג", "והצג", "ותציג", "הראה", "תראה", "והראה", "ותראה", "פרט", "תפרט", "ופרט",
        "ותפרט", "תן", "תני", "show", "list", "display", "details",
    }
)  # fmt: skip

#: At most this many words: a longer question that opens with "הצג" has said what to show.
_SHOW_BARE_WORDS = 4

#: Up to this many, when the question only narrows what is on screen ("תראה לי רק את הפתוחות").
_SHOW_NARROWING_WORDS = 8
_NARROWING_RE = re.compile(r"(?:רק|בלבד|only)|פתוח|סגור|פעיל|open|closed")

#: "והטיקטים?" / "ואילו בקשות?": a conjunction and a dataset, nothing else - the same question
#: asked of another dataset, in the same team and window.
_SWITCH_BARE_WORDS = 4

#: Words that are a reference and can never be an entity's name.
_REFERENCE_WORDS: frozenset[str] = frozenset(
    {
        "זה", "זו", "זאת", "אותו", "אותה", "אותם", "הוא", "היא", "הם", "הן", "שלו", "שלה", "שלהם",
        "עליה", "עליו", "עליהם", "עליהן",
    }
)  # fmt: skip

#: A question opening with one of these is continuing the previous one rather
#: than starting over. Hebrew marks continuation with a prefixed vav, which no
#: pronoun list can catch: "ומה מהשבוע האחרון?" refers back without referring to
#: anything by name.
#:
#: Inheritance is narrowing-only, so reading a genuinely new question as a
#: continuation costs a filter it would have set anyway - while missing one
#: costs the dataset and the team the conversation had established.
_CONTINUATIONS: frozenset[str] = frozenset(
    {
        "ומה",
        "וכמה",
        "ואילו",
        "ואיזה",
        "ואיזו",
        "ומי",
        "ומתי",
        "ולמה",
        "ובאילו",
        "ועוד",
        # "ועכשיו רק של צוות X": a condition added to the answer on screen.
        "ועכשיו",
        "ורק",
    }
)

#: "Show me more" - a request to continue the listing already on screen rather
#: than to run it again from the top.
_MORE = ("עוד", "הבאים", "הבאות", "next", "more")

#: Questions that ask what the records *say*: what customers asked for or reported, what
#: there is, whether there is any. A number is no answer to them - the records are - so they
#: are lists, with titles, and not counts.
_CONTENT_INTENT_RE = re.compile(
    r"(?:מה\s+(?:ה?לקוחות\s+|ה?משתמשים\s+)?(?:ביקשו|ביקש|דיווחו|דווח|כתבו|התלוננו|שלחו)|"
    r"מי\s+(?:ביקש|ביקשה|ביקשו|הגיש|הגישה|הגישו|דיווח|דיווחה|דיווחו)|"
    r"(?:ת)?ספר\s+לי\s+על|תן\s+לי\s+מידע\s+על|"
    r"האם\s+(?:יש|קיימים|קיימות|קיים|קיימת)|is\s+there|are\s+there)",
    re.IGNORECASE,
)

#: "Who asked for it / who reported it" - the one fact about the requester a listing cannot show.
_REQUESTER_RE = re.compile(r"מי\s+(?:ביקש|ביקשה|ביקשו|הגיש|הגישה|הגישו|דיווח|דיווחה|דיווחו)")

#: "How is it going with this service" - a request for the whole picture of one service
#: and not for a dataset, a count or a status code.
_OVERVIEW = (
    "מה קורה עם",
    "מה קורה ב",
    "מה המצב של",
    "מה המצב ב",
    "מה מצב ה",
    "סכם",
    "תסכם",
    "סיכום של",
    "סיכום על",
    "את הכול",
    "את הכל",
    "כל מה שקשור",
    "מה שקשור ל",
    "what is going on with",
    "summarize",
)

#: "And about Redis?" - the same question asked of another subject.
_SUBJECT_SWAP = re.compile(
    r"^\s*(?:ו)?(?:על|לגבי|ומה\s+לגבי|ומה\s+עם|ומה\s+על|ואצל)\s+(?P<name>.+?)\s*[?.!]*\s*$"
)

#: A question about "the state of" something that is not a dataset or a service of ours.
_LIVE_STATE = re.compile(
    r"(?:מצב|סטטוס|פועל|פועלת|זמין|זמינה|תקין|תקינה|למטה|\b(?:up|down)\b)", re.IGNORECASE
)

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
#: A word after "צוות" that says what the team does, not which team it is: "איזה צוות
#: מטפל בתקלה" asks for a name; it does not give one.
_ROLE_WORDS = frozenset(
    {
        "מטפל", "מטפלת", "מטפלים", "אחראי", "אחראית", "אחראים", "מנהל", "מנהלת", "מתפעל",
        "מתפעלת", "שמטפל", "שאחראי", "שמנהל", "שמתפעל", "המטפל", "האחראי", "המנהל", "המתפעל",
    }
)  # fmt: skip

#: "צוות X", and the same with the one-letter prefixes Hebrew glues on: "לצוות X", "בצוות X",
#: "מצוות X". Without them "כמה פעילויות היו לצוות Foo?" named no team at all and counted every
#: activity. Not "הצוות": the article is followed by a verb as often as by a name.
_TEAM_MARKER = re.compile(
    r"(?<![א-ת])[לבמוכש]?(?:צוות|team)\s+([\w֐-׿][\w֐-׿\s'\"-]{0,40})", re.IGNORECASE
)
_SERVICE_TERM = re.compile(r"(?:שירות|service)\s+([\w֐-׿\-]+)", re.IGNORECASE)
#: "באיזה שירות הפעילות?", "איזה שירות": a question *about* the service, not a service called by the
#: next word ("הפעילות").
_WHICH_SERVICE = re.compile(r"(?<![א-ת])ו?[במל]?(?:איזה|איזו)\s+ה?שירות(?:ים)?", re.IGNORECASE)
_CUSTOMER_TERM = re.compile(r"(?:לקוח|customer)\s+([\w֐-׿\-]+)", re.IGNORECASE)

# Explicit mention questions request a text population, not formal service
# ownership. Multi-word phrases must be quoted; unquoted single terms are safe
# to identify without guessing a semantic relation from nearby prose.
_TEXT_MENTION = re.compile(
    r"(?:מזכירים|מזכירות|מזכיר|כוללים|כוללות|כולל|מכילים|מכילות|מכיל|mentions?|contains?)"
    r"\s+(?:את\s+)?(?:\"([^\"]{2,80})\"|'([^']{2,80})'|([\w֐-׿.\-]{2,80}))",
    re.IGNORECASE,
)

# A topical relation is not a verified ServiceNow link. When no catalogue
# identity was resolved, constrain the structured population to literal text
# mentions and let rendering say so explicitly. Never turn "related to X" into
# an unrestricted list of every record in the table.
_TOPIC_MENTION = re.compile(
    r"(?:קשור(?:ים|ות|ה)?)\s+(?:אל|ל)[\-־]?\s*"
    r"(?:(?:מערכת|נושא|טכנולוגיה|מוצר)\s+)?"
    r"(?:\"([^\"]{2,80})\"|'([^']{2,80})'|([\w֐-׿.\-]{2,80}))",
    re.IGNORECASE,
)
_TOPIC_TIME_SUFFIX = re.compile(
    r"^\s+(?:היום|אתמול|השבוע|בשבוע|בחודש|מהחודש|בחודשיים|בין|ב-?\d+)\b",
    re.IGNORECASE,
)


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


def _tables_in_order(question: str) -> tuple[str, ...]:
    """The datasets a question names, in the order it names them."""
    lowered = question.lower()
    found: list[tuple[int, str]] = []
    for table, words in _TABLE_WORDS.items():
        positions = [lowered.find(word.lower()) for word in words if word.lower() in lowered]
        if positions:
            found.append((min(positions), table))
    return tuple(table for _, table in sorted(found))


def wants_narrative_for(question: str) -> bool:
    """Whether the question asks to be told about something, not just counted."""
    return vocabulary.mentions_any(question, _NARRATIVE)


def asks_for_content(question: str) -> bool:
    """Whether the question asks what the records *say* - so a listing shows their text."""
    return bool(_CONTENT_INTENT_RE.search(question))


def asks_for_requester(question: str) -> bool:
    """Whether the question asks who requested or reported something."""
    return bool(_REQUESTER_RE.search(question))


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
#: "Object Storage" and "על פעילויות" are replies; "וכמה מהם היו בחודש שעבר?" is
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
    # Short and still a question of its own. "כמה פעילויות היו?" after a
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


#: "per service" / "for every service": a grouping, not a service name.
_DISTRIBUTIVE_SERVICE = re.compile(
    r"(?:לכל|בכל|כל|לפי|per|each|every|by)\s+(?:ה)?(?:שירות|service)(?![\w֐-׿])",
    re.IGNORECASE,
)


def _is_time_word(term: str) -> bool:
    """Whether a captured word is a period ("בספטמבר", "השבוע") and so cannot name a service."""
    cleaned = term.strip().strip("?!.,:;\"'״ ")
    if not cleaned:
        return False
    return time_ranges.resolve_window(cleaned, timezone="UTC").window is not None


#: Words that carry a question's form but no subject.
_SUBJECTLESS_WORDS: frozenset[str] = frozenset(
    {
        "מה", "מי", "מתי", "איפה", "למה", "איך", "כמה", "האם", "סטטוס", "הסטטוס", "מצב", "המצב",
        "מצבו", "מצבה", "שלו", "שלה", "שלהם", "זה", "זו", "זאת", "הוא", "היא", "הם", "הן", "עכשיו",
        # "מי הצוות האחראי עליה?" carries the form of a question about an owner and nothing of a
        # subject: the pronoun is all it has to say what it is about.
        "הצוות", "צוות", "האחראי", "אחראי", "אחראית", "מטפל", "מטפלת", "המטפל", "עליה", "עליו",
        "עליהם", "עליהן", "בו", "בה",
    }
)  # fmt: skip


def _is_dangling_pronoun(normalized: str, registry: KnowledgeRegistry) -> bool:
    """Whether the question is nothing but question words and a pronoun."""
    words = [word.strip("?!.,:;\"'״") for word in normalized.split()]
    meaningful = [word for word in words if word and word not in _SUBJECTLESS_WORDS]
    return not meaningful and not registry.mentions(normalized)


def _is_reference(term: str) -> bool:
    """Whether a captured entity term is a pronoun rather than a name.

    "מי הצוות שלו?" captures "שלו" after the word צוות, and looking that up as
    a team name produced "לא מצאתי צוות בשם 'שלו'" - a confident refusal to
    answer a question whose subject the conversation had already established.
    A pronoun is a reference to inherit, never a name to resolve.
    """
    cleaned = term.strip().strip("?!.,:;\"'״ ").lower()
    return cleaned in _REFERENCE_WORDS


#: "מהם הרכיבים של Kubernetes?" and "מה הן הפעילויות?": "what are ...", which opens a question and
#: refers to nothing. The same word later in a question is a pronoun ("כמה מהם היו מיגרציות?").
_WHAT_ARE = re.compile(r"^\s*ו?(?:מה\s+(?:הם|הן)|מהם|מהן)\s+(?=\S)")


def _references_earlier(question: str) -> tuple[bool, bool]:
    """``(refers_back, must_have_context)`` for this question."""
    # Punctuation is a space, so "מי הם?" carries the same " הם " as "מי הם".
    padded = f" {re.sub(r'[?!.,:;]', ' ', _WHAT_ARE.sub('', question).lower())} "
    strong = any(marker.lower() in padded for marker in _STRONG_REFERENCES)
    weak = any(marker in padded for marker in _WEAK_REFERENCES)
    # A question opening with a conjunction is continuing the last one. "ומה
    # מהשבוע האחרון?" carries no pronoun at all, so nothing marked it as a
    # follow-up and it was planned as a fresh question - losing the dataset and
    # the team the conversation had just established, and answering about
    # everything instead.
    first = question.strip().split(" ", 1)[0].strip("?!.,:;\"'״").lower()
    continuing = first in _CONTINUATIONS
    # "תראה לי אותם" / "show them": the pronoun may be English or the verb may stand alone.
    weak = weak or _WEAK_ENGLISH_REFERENCES.search(padded) is not None
    weak = weak or _FIELD_OF_THE_RECORD.search(padded) is not None
    words = len(question.split())
    lowered = question.lower()
    bare_show = (
        first in _SHOW_OPENERS
        and not _tables_named(lowered)
        and (
            words <= _SHOW_BARE_WORDS
            or (words <= _SHOW_NARROWING_WORDS and _NARROWING_RE.search(lowered) is not None)
        )
    )
    switching = (
        first.startswith("ו") and words <= _SWITCH_BARE_WORDS and bool(_tables_named(lowered))
    )
    return strong or weak or continuing or bare_show or switching, strong


def _resolve_entities(
    session: Session, question: str, registry: KnowledgeRegistry | None = None
) -> tuple[PlanFilters, str]:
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
        if (
            marker is not None
            and not _is_reference(marker.group(1))
            and marker.group(1).split()[0] not in _ROLE_WORDS
        ):
            named = marker.group(1).strip()
            return PlanFilters(), entities.resolve_team(session, named).clarification

    # Services resolve against the catalogue and become a filter. Until the
    # catalogue existed this loop could only ever discard what it found, because
    # the resolver had nothing to return; keeping that shape would have left
    # "פעילויות בשירות MongoDB" answering about every service while looking
    # exactly like a filtered answer.
    services: list[str] = []
    for resolution in service_found:
        if resolution.needs_clarification:
            return PlanFilters(), resolution.clarification
        services.extend(resolution.identities)

    # The reference library's own aliases name catalogue services too: "רדיס" is Redis,
    # and Redis is a service. Exact name equality only - a technology that merely
    # resembles a service name is not that service.
    # Not when the question already named a team: "בבעלות צוות Observability" is the team, and
    # the library's name for the same word is not a service the question asked about.
    if not services and not teams and registry is not None:
        for mention in registry.mentions(question):
            carried = entities.exact_service(session, mention.technology)
            if carried.resolved:
                services.extend(carried.identities)
                break

    # A question that says "שירות X" and matched no catalogue entry is naming a
    # service CloudVision does not know, exactly as with teams above.
    #
    # "לכל שירות בספטמבר" is a grouping followed by a period, not a service called
    # "בספטמבר": the distributive phrase is taken out before looking for a name, and a word
    # that reads as a time expression is never a name.
    if not services:
        match = _SERVICE_TERM.search(
            _WHICH_SERVICE.sub(" ", _DISTRIBUTIVE_SERVICE.sub(" ", question))
        )
        if match and not _is_reference(match.group(1)) and not _is_time_word(match.group(1)):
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


_STATUS_WORDS = re.compile(
    r"(?:סטטוס|מצב|פועל|פועלת|זמין|זמינה|תקין|תקינה|למטה|נפל|נפלה|עובד\s+כרגע|up|down|available|running)",
    re.IGNORECASE,
)


def _service_names(identities: tuple[str, ...]) -> tuple[str, ...]:
    """The readable names among resolved service identities (a sys_id is not one)."""
    return tuple(
        value for value in identities if value and not re.fullmatch(r"[0-9a-f]{32}", value)
    )


def _looks_operational(
    session: Session, normalized: str, context: PlanningContext, registry: KnowledgeRegistry
) -> bool:
    """Whether the question asks about *this company's records* rather than about a technology.

    The reference library is consulted only for questions that are not this. A table
    word alone does not decide it - "מה ההבדל בין טיקט לתקלה?" and "אילו שלבים צריכה
    לכלול פעילות מתוכננת?" are about concepts - but a count, a time window, or a
    dataset together with a service, a team or a listing is a question for PostgreSQL.
    """
    if vocabulary.wants_average(normalized):
        return True
    has_table = bool(_tables_named(normalized))
    counting = _mentions(normalized, _COUNTING)
    listing = _mentions(normalized, _LISTING + _ANALYSIS)
    concept = technical_questions.has_concept_cue(normalized)
    window = time_ranges.resolve_window(
        normalized,
        timezone=context.timezone,
        now=context.now,
        default_recent_days=context.default_recent_days,
    )
    has_window = window.window is not None or window.is_unresolved

    teams, services = entities.mentions(session, normalized)
    has_entity = any(r.identities or r.needs_clarification for r in (*teams, *services))
    if not has_entity:
        has_entity = any(
            entities.exact_service(session, mention.technology).resolved
            for mention in registry.mentions(normalized)
        )

    if counting and has_table:
        return True
    # "אילו שירותים בבעלות צוות Observability?" counts or lists the catalogue. The team's name
    # is also a technology the library explains, and the question is not about the technology.
    if (counting or listing) and _CATALOGUE_SUBJECT.search(normalized):
        return True
    if counting and has_entity:
        # "כמה hash slots יש ב-Redis Cluster?" counts a thing in the technology, not the
        # company's records about it: a counted *term* of the library is no dataset.
        names_a_term = any(
            not mention.names_technology for mention in registry.mentions(normalized)
        )
        if not names_a_term:
            return True
    if has_window and (has_table or has_entity or listing):
        return True
    if has_table and listing and not concept:
        return True
    if has_table and has_entity:
        return True
    return bool(has_entity and _STATUS_WORDS.search(normalized) and not concept)


def _other_record_lookups(refs: tuple[RecordRef, ...], first_table: str) -> tuple[ExtraQuery, ...]:
    """One lookup for every other dataset the question named a record of."""
    tables = [table for table in dict.fromkeys(ref.table for ref in refs) if table != first_table]
    return tuple(
        ExtraQuery(
            request=StructuredRequest(
                operation=StructuredOperation.RECORD_LOOKUP,
                table=table,
                limit=min(max(sum(1 for ref in refs if ref.table == table), 1), MAX_RESULT_LIMIT),
            ),
            filters=PlanFilters(),
        )
        for table in tables
    )


#: The answer shapes a change of subject carries over: a count, a listing, a breakdown.
_SWAPPABLE_OPERATIONS: frozenset[str] = frozenset(
    {
        StructuredOperation.COUNT_RECORDS,
        StructuredOperation.LIST_RECORDS,
        StructuredOperation.GROUP_COUNT,
        StructuredOperation.SERVICE_COUNT,
        StructuredOperation.SERVICE_LIST,
    }
)


def _structured_swap(
    session: Session,
    swap: re.Match[str] | None,
    inherited: ConversationContext,
    registry: KnowledgeRegistry,
    *,
    exact: bool,
    timezone: str,
) -> tuple[bool, str]:
    """``(is_swap, clarification)`` for a turn that may only change the subject of the last one.

    "ועל Kafka?", "ומה לגבי צוות Network?" - after a count, a listing or a breakdown, and
    naming something the catalogue holds. Three things are *not* a swap: a period ("ומה לגבי
    החודש הקודם?"), a technology that only the library knows ("ומה לגבי GraphQL?", a new
    subject for the library), and a Hebrew refinement word ("ומה לגבי הפתוחות?").

    A name in Latin letters that neither the catalogue nor the library knows is neither a
    subject to carry over nor one to answer about, and quietly keeping the earlier service
    would answer about Redis under the name of Zorblax: that is a question back.
    """
    if (
        exact
        or swap is None
        or inherited.company_clause
        # The catalogue is not one of the stored tables, so a count of services leaves none.
        or (
            not inherited.source_tables
            and inherited.operation
            not in (StructuredOperation.SERVICE_COUNT, StructuredOperation.SERVICE_LIST)
        )
        or inherited.operation not in _SWAPPABLE_OPERATIONS
    ):
        return False, ""
    name = swap.group("name").strip()
    if time_ranges.resolve_window(name, timezone=timezone).window is not None:
        return False, ""
    teams, services = entities.mentions(session, name)
    for resolution in (*teams, *services):
        if resolution.needs_clarification:
            return False, resolution.clarification
    if any(resolution.identities for resolution in (*teams, *services)):
        return True, ""
    known = registry.resolve(name)
    if known is not None:
        return entities.exact_service(session, known.technology).resolved, ""
    if re.search(r"[A-Za-z]", name):
        return False, (
            f"לא נמצא שירות או צוות בשם '{name}' בקטלוג של CloudVision, "
            "וגם לא נושא בספריית הידע. על מה התכוונת?"
        )
    return False, ""


#: A question about the catalogue itself rather than about one service of it: the plural
#: noun, the construct form ("שירותי אחסון"), or the catalogue by name.
_CATALOGUE_SUBJECT = re.compile(
    r"(?<![א-ת\w])[בלמו]?ה?שירותים(?![א-ת\w])|(?<![א-ת\w])שירותי\s+[\w֐-׿]+|"
    r"קטלוג\s+ה?שירותים|\bservices\b|service\s+catalog(?:ue)?",
    re.IGNORECASE,
)
#: "Which / what are the services" - a listing that does not use one of the listing verbs.
_CATALOGUE_LISTING = re.compile(
    r"(?:אילו|איזה|איזו|רשימת|רשימה\s+של|מהם|מה\s+הם|הצג|הראה|תראה\s+לי|מה)\s+(?:ה)?שירותים|"
    r"which\s+services|list\s+(?:the\s+)?services",
    re.IGNORECASE,
)


def _catalogue_plan(
    question: str,
    normalized: str,
    filters: PlanFilters,
    context: PlanningContext,
    *,
    exact: bool,
) -> QuestionPlan | None:
    """The plan for a count or a listing of the service catalogue, or None when it is not one.

    Only when the question names no dataset and no particular service: "כמה תקלות היו
    בשירותים של Data?" is about problems, and "מה השירותים הקשורים ל-Redis?" is about one
    service. A time phrase is refused rather than dropped - a service has no time axis, and
    answering "which services were added last month" with the whole catalogue would report a
    broader population under a narrower question.
    """
    if exact or filters.services or _tables_named(normalized):
        return None
    if not _CATALOGUE_SUBJECT.search(normalized):
        return None
    counting = _mentions(normalized, _COUNTING)
    listing = (
        _mentions(normalized, _LISTING)
        or bool(_CATALOGUE_LISTING.search(normalized))
        or vocabulary.mentions_any(normalized, _SHOW_ALL)
    )
    if not (counting or listing):
        return None
    window = time_ranges.resolve_window(
        normalized,
        timezone=context.timezone,
        now=context.now,
        default_recent_days=context.default_recent_days,
    )
    if window.window is not None or window.is_unresolved:
        return _clarify(
            question,
            normalized,
            "קטלוג השירותים מציג את השירותים כפי שהם כרגע ואין לו ציר זמן, ולכן אי אפשר לסנן "
            "אותו לפי תקופה. אפשר לשאול על השירותים בלי תקופה, "
            "או על פעילויות, טיקטים ותקלות בתקופה?",
        )
    request = StructuredRequest(
        operation=StructuredOperation.SERVICE_COUNT
        if counting
        else StructuredOperation.SERVICE_LIST,
        table=SERVICE_TABLE,
        limit=MAX_RESULT_LIMIT,
    )
    return QuestionPlan(
        route=Route.STRUCTURED,
        question=question,
        normalized_question=normalized,
        filters=PlanFilters(teams=filters.teams),
        structured_request=request,
    )


def _technical_plan(
    question: str,
    normalized: str,
    technical: technical_questions.TechnicalQuestion,
    *,
    services: tuple[str, ...] = (),
) -> QuestionPlan:
    """The plan for a question about a technology, from names and never from similarity."""
    return QuestionPlan(
        route=Route.SEMANTIC,
        question=question,
        normalized_question=normalized,
        filters=PlanFilters(services=services) if services else PlanFilters(),
        # The question itself, general half only. The old synthetic "מהו X? שימושים
        # ומגבלות" threw away what was actually asked and retrieved the same passages
        # for every question about the same product.
        semantic_query=technical.focus or normalized,
        # A bare definition is answered from one article, so only that article has to
        # be current in the index; a deeper question searches every article that bears on it.
        knowledge_keys=(
            (technical.primary_key,)
            if technical.kind == technical_questions.Kind.DEFINITION and technical.primary_key
            else technical.keys
        ),
        technology_subject=technical.subject,
        company_part=technical.company_part,
        technical_kind=str(technical.kind),
        technologies=technical.technologies,
        unknown_subjects=technical.unknown,
        suggestions=technical.suggestions,
        ambiguous_subjects=technical.ambiguous,
        primary_key=technical.primary_key,
        service_framed=technical.service_framed,
        focus=technical.focus,
        company_clause=technical.company_clause,
        operational_clause=technical.operational_clause,
        open_concept=technical.open_concept,
    )


def _as_changes(question: str) -> str:
    """The same question, aimed at ``change_request``.

    Every table word in it becomes "פעילויות". This is planner working text and
    is never shown or embedded - it exists so that "כן" in answer to "אפשר
    לשאול את אותה שאלה על פעילויות?" has something exact to mean. Agreement is
    not always perfect and does not need to be: nothing reads this but the
    matchers, and they match words rather than parse grammar.
    """
    restated = question
    for table, words in _TABLE_WORDS.items():
        if table == CHANGE_TABLE:
            continue
        for word in sorted(words, key=len, reverse=True):
            restated = re.sub(word, "פעילויות", restated, flags=re.IGNORECASE)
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
                    "אפשר לחשב ממוצע של משך ביצוע, עיכוב, אחוז חריגה "
                    "או אחוז הזמן שלא נוצל. על איזה מהם התכוונת לשאול?"
                ),
                "",
            )
        if table != CHANGE_TABLE:
            return (
                None,
                (
                    "המדדים המחושבים האלה קיימים רק על פעילויות. "
                    "אפשר לשאול את אותה שאלה על פעילויות?"
                ),
                _as_changes(question),
            )
        return (
            StructuredRequest(
                operation=StructuredOperation.AVERAGE_FIELD, table=table, average_field=field
            ),
            "",
            "",
        )

    # "מספר השירות Redis בקטלוג" and "מה מספר הקטלוג של השירות Redis?" ask for the catalogue
    # identifier, not for a COUNT - "מספר ה" is also how "the number of" starts. Keep this
    # distinct from "כמה שירותים" and operational aggregates, which must retain their
    # structured counting semantics.
    if _SERVICE_NUMBER.search(question):
        return (
            StructuredRequest(operation=StructuredOperation.SERVICE_LOOKUP, table=SERVICE_TABLE),
            "",
            "",
        )

    dimension, unrecognised = vocabulary.group_dimension(question)
    if unrecognised:
        return (
            None,
            (
                f"אי אפשר להציג לפי '{unrecognised}'. "
                "אפשר להציג לפי צוות, מהות הפעילות, סטטוס, שירות, לקוח או עדיפות."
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
                        "אפשר לנסח את השאלה על פעילויות?"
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
        # One page, always the same size: "show me all of them" is the table's arrows, and the
        # total travels with the page so ten of sixty-five is never shown as the whole.
        return (
            StructuredRequest(
                operation=StructuredOperation.LIST_RECORDS,
                table=table,
                limit=DEFAULT_RESULT_LIMIT,
            ),
            "",
            "",
        )

    if _CONTENT_INTENT_RE.search(question):
        return (
            StructuredRequest(
                operation=StructuredOperation.LIST_RECORDS,
                table=table,
                limit=DEFAULT_RESULT_LIMIT,
            ),
            "",
            "",
        )

    if _mentions(question, _ANALYSIS):
        # The real distribution, not a narrated sample. A dimension the question
        # named would have been caught above; this is the silence, and state is
        # what an operator means by "how are we doing". The records themselves are
        # listed beside it (see ``plan``): only a "כמה" answers with numbers alone.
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


#: A time axis in a person's words, for the sentence that says a dataset has none.
_AXIS_NAMES: dict[TimeAxis, str] = {
    TimeAxis.PLANNED_START: "התחלה מתוכננת",
    TimeAxis.ACTUAL_START: "התחלה בפועל",
    TimeAxis.ACTIVITY_START: "מועד ביצוע",
    TimeAxis.CREATED: "מועד פתיחה",
    TimeAxis.UPDATED: "מועד עדכון",
}


def _missing_axis_message(table: str, axis: TimeAxis) -> str:
    """Why this question cannot be answered on that clock, and what can be asked instead."""
    if axis is TimeAxis.OVERLAP:
        return (
            "לסוג הרשומות הזה אין זמן התחלה וזמן סיום, ולכן אי אפשר לשאול מה היה פעיל בטווח. "
            "אפשר לשאול מה נפתח או מה עודכן בטווח."
        )
    return (
        f"לסוג הרשומות הזה אין {_AXIS_NAMES.get(axis, str(axis))}, "
        "ולכן אי אפשר לענות עליו לפי עמודה אחרת."
    )


def _extra_queries(
    normalized: str,
    tables: tuple[str, ...],
    table: str,
    structured: StructuredRequest | None,
    original_services: tuple[str, ...],
    *,
    context: PlanningContext,
    stated_axis: TimeAxis | None,
    inherited_window: TimeRange | None,
    base_filters: PlanFilters,
) -> tuple[ExtraQuery, ...] | QuestionPlan:
    """The other datasets a question named, each with the request and clock that fit it.

    "אילו טיקטים ותקלות יש לשירות Kafka?" asks about two datasets. Answering the first and
    saying nothing of the second is an answer to half the question that reads as the whole.
    Only counts and listings extend to several datasets: a breakdown or an average belongs
    to one table's columns, and for those the question is asked back.
    """
    others = [other for other in tables if other != table and other in SERVICENOW_INDEXED_TABLES]
    if structured is None or not others:
        return ()
    if structured.operation not in (
        StructuredOperation.COUNT_RECORDS,
        StructuredOperation.LIST_RECORDS,
    ):
        return _clarify(
            normalized,
            normalized,
            "אפשר להציג לפי סטטוס או לחשב ממוצע על סוג רשומות אחד בכל פעם. על איזה מהם התכוונת?",
        )
    queries: list[ExtraQuery] = []
    for other in others:
        filters = base_filters
        if original_services:
            filters = replace(filters, services=original_services, text_terms=())
            if not supports_dimension(other, GroupDimension.SERVICE):
                mentioned = _service_names(original_services)
                filters = replace(
                    filters, services=(), text_terms=mentioned[:1] if mentioned else ()
                )
        filters, unanswerable = _settle_conditions(other, filters, asked=filters.where)
        if unanswerable:
            return _clarify(
                normalized,
                normalized,
                f"{unanswerable} אפשר לשאול על כל סוג רשומות בנפרד?",
            )
        states = vocabulary.states(normalized, other)
        life = None if states else vocabulary.lifecycle(normalized)
        filters = replace(
            filters,
            states=states,
            lifecycle=life if life is not None and supports_lifecycle(other) else None,
            change_types=filters.change_types if other == CHANGE_TABLE else (),
        )
        axis = (
            stated_axis
            if stated_axis and supports_axis(other, stated_axis)
            else default_axis(other)
        )
        resolution = time_ranges.resolve_window(
            normalized,
            timezone=context.timezone,
            axis=axis,
            now=context.now,
            default_recent_days=context.default_recent_days,
        )
        window = resolution.window
        if window is None and inherited_window is not None:
            window = replace(inherited_window, axis=axis)
        queries.append(
            ExtraQuery(request=replace(structured, table=other), filters=filters, time_range=window)
        )
    return tuple(queries)


#: Every word that names a kind of record, for the one search phrase that needs to know ("בשם").
_RECORD_NOUNS: tuple[str, ...] = tuple(word for words in _TABLE_WORDS.values() for word in words)


def _name_search(normalized: str, inherited: ConversationContext) -> name_search.Found:
    """What the question says about names, only when it is about a kind of record.

    "מה מכיל קובץ ה-YAML של Pod?" has the verb and is a question about technology; a verb alone must
    never make a search of it. So the question has to name a kind of record, or continue a
    conversation that was about one ("ואילו מהן מתחילות ב-X?").
    """
    refers_back, _ = _references_earlier(normalized)
    if _tables_named(normalized) or (refers_back and inherited.source_tables):
        return name_search.extract(normalized, record_nouns=_RECORD_NOUNS)
    return name_search.Found(matches=(), remaining=normalized)


def _field_conditions(normalized: str, inherited: ConversationContext) -> field_filters.Found:
    """The conditions on impact, environment and category - for the one kind of record asked about.

    Read only when the question is about a single kind of record (named, or the one a follow-up
    continues). With none or several there is no field to attach "Urgent" to, and the words stay.
    """
    named = _tables_named(normalized)
    refers_back, _ = _references_earlier(normalized)
    table: str | None = None
    if len(named) == 1:
        table = named[0]
    elif not named and refers_back and len(inherited.source_tables) == 1:
        table = inherited.source_tables[0]
    return field_filters.extract(normalized, table)


def _settle_conditions(
    table: str, filters: PlanFilters, *, asked: tuple[query_ir.Node, ...]
) -> tuple[PlanFilters, str]:
    """The conditions this dataset can answer, or the reason one of this turn's cannot be.

    A condition the question stated and the dataset cannot express is a clarification ("Urgent" in
    an instance with no such level). One that only came with an earlier turn is dropped when the
    subject changed: "ומה עם בקשות?" after tickets does not carry the ticket's impact along.
    """
    kept: list[query_ir.Node] = []
    for node in filters.where:
        try:
            query_compiler.validate(table, node)
        except query_ir.QueryError as error:
            if node in asked:
                return filters, error.reason
            continue
        kept.append(node)
    return replace(filters, where=tuple(kept)), ""


def plan(session: Session, question: str, context: PlanningContext) -> QuestionPlan:
    """The validated decision about this turn.

    ``question`` is carried through untouched and ends up on the plan. Only
    ``normalized`` - the whitespace-collapsed copy - is used for the matching
    and routing decisions below, because those compare against fixed phrases
    and a question typed across two lines should route the same way as one
    typed on a single line.
    """
    normalized = textnorm.normalize_question(question)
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

    # -- 0b. a search by name ----------------------------------------------------
    #
    # "שמתחילות בהחלפת צומת" is read out of the question first, and the rest is planned: its words
    # are a name, and must not be read as a service, a team or a period. What the plan keeps as the
    # question is still the whole of it, so a clarification can be answered with the search intact.
    searched = _name_search(completed, inherited)

    # -- 0c. conditions on the other fields -------------------------------------------
    #
    # "רק Urgent", "בפרודקשן", "בקטגוריה Bug" narrow the records, and are read out of the question
    # the same way - so "Production" is not taken for the name of a service, and so a word that
    # is not a value of the field says so instead of counting everything.
    conditions = _field_conditions(searched.remaining, inherited)
    if conditions.problem:
        return _clarify(question, completed, conditions.problem)
    planned = _plan_text(
        session,
        question,
        conditions.remaining,
        semantic_query,
        context,
        searched.matches,
        conditions.where,
    )
    if searched.matches or conditions.where:
        return replace(planned, normalized_question=completed)
    return planned


def _plan_text(
    session: Session,
    question: str,
    normalized: str,
    semantic_query: str,
    context: PlanningContext,
    names: tuple[NameMatch, ...],
    where: tuple[query_ir.Node, ...] = (),
) -> QuestionPlan:
    """The plan for a question whose clarification reply and name search are already read.

    ``normalized`` is the working copy with the name search taken out; ``names`` is what it said.
    """
    inherited = context.inherited
    refers_back, needs_context = _references_earlier(normalized)

    if needs_context and inherited.is_empty:
        return _clarify(
            question,
            normalized,
            "לא ברור למה ההתייחסות מכוונת. אפשר לנסח את השאלה במלואה?",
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

    registry = KnowledgeRegistry.load(session)

    company_subject = technical_questions.direct_company_subject(normalized)
    if not exact and company_subject:
        known = registry.resolve(company_subject)
        subject = known.technology if known is not None else company_subject
        carried = entities.exact_service(session, subject)
        return QuestionPlan(
            route=Route.SEMANTIC,
            question=question,
            normalized_question=normalized,
            technology_subject=subject,
            company_part=True,
            company_only=True,
            company_clause=normalized,
            # The records half of "who owns it and what are its problems".
            operational_clause=technical_questions.operational_clause_of(normalized),
            # The service the question is about, so a follow-up ("ומה הפעילויות שלו?")
            # inherits it as a filter and not as a word.
            filters=PlanFilters(services=carried.identities) if carried.resolved else PlanFilters(),
        )

    # A company-only pronoun follow-up to an established technology does not
    # need to re-explain the product or guess which catalogue row it denotes.
    if (
        not exact
        and inherited.technology_subject
        # "איזה צוות אחראי עליו?" asks for one team; "איזה" there is not a request for a list.
        and not _mentions(
            re.sub(r"(?:ו?איזה|ו?איזו)\s+צוות", "צוות", normalized),
            _COUNTING + _LISTING + _ANALYSIS,
        )
        and not _tables_named(normalized)
        and technical_questions.is_company_followup(normalized)
    ):
        return QuestionPlan(
            route=Route.SEMANTIC,
            question=question,
            normalized_question=normalized,
            technology_subject=inherited.technology_subject,
            company_part=True,
            company_only=True,
            company_clause=normalized,
        )

    # "ועל Redis?" after a question about who owns Kafka: the same company question, asked
    # of another service. Only when the name is one the catalogue or the library knows -
    # "ומה לגבי החודש הקודם?" is a window, not a subject.
    swap = _SUBJECT_SWAP.match(normalized)
    if not exact and swap is not None and inherited.company_clause:
        name = swap.group("name").strip()
        known = registry.resolve(name)
        subject = known.technology if known is not None else name
        carried = entities.exact_service(session, subject)
        if known is not None or carried.resolved:
            return QuestionPlan(
                route=Route.SEMANTIC,
                question=question,
                normalized_question=normalized,
                technology_subject=subject,
                company_part=True,
                company_only=True,
                company_clause=inherited.company_clause,
                filters=PlanFilters(services=carried.identities)
                if carried.resolved
                else PlanFilters(),
            )

    # "ומה לגבי Kafka?" after a count of Redis's activities is the same count asked of Kafka.
    # The name is a technology the library knows, so without this the turn was read as a
    # fresh "what is Kafka" and answered with an article - no number, and the question the
    # conversation had been asking quietly dropped.
    followup_swap, swap_clarification = _structured_swap(
        session, swap, inherited, registry, exact=bool(exact), timezone=context.timezone
    )
    if swap_clarification:
        return _clarify(question, normalized, swap_clarification)
    refers_back = refers_back or followup_swap

    # A definition is about a technology, even when it says "service". Decide
    # this before a failed company-catalogue resolution can terminate the turn.
    # An operational count/list never enters this branch: it names a dataset
    # and continues through the authoritative filter/SQL path below.
    if not exact:
        operational = followup_swap or _looks_operational(session, normalized, context, registry)
        technical = technical_questions.classify(
            session,
            normalized,
            inherited_subject=inherited.technology_subject,
            operational=operational,
            registry=registry,
            # A follow-up's subject is in the turn before it, not in its own words, so the
            # library is not searched by the words alone. With nothing earlier to refer to
            # a "follow-up" marker ("זה" in "מה זה snapshot?") refers to nothing.
            allow_open=not refers_back or inherited.is_empty,
        )
        if technical is not None:
            # The service the question is about, as a filter and not only as a word: the
            # plan then says which catalogue row it resolved, and a follow-up inherits it.
            carried = (
                entities.exact_service(session, technical.subject)
                if technical.subject and (technical.service_framed or technical.company_part)
                else None
            )
            return _technical_plan(
                question,
                normalized,
                technical,
                services=carried.identities if carried is not None and carried.resolved else (),
            )

    # -- 2. entity terms -----------------------------------------------------
    filters, clarification = _resolve_entities(session, normalized, registry)
    if clarification:
        return _clarify(question, normalized, clarification)
    if names:
        filters = replace(filters, names=names)
    if where:
        filters = replace(filters, where=where)
    if refers_back and not filters.services and inherited.technology_subject:
        # "ומה הפעילויות שלו?" after "מה זה Redis?": the technology the conversation
        # established is the service the pronoun means, when the catalogue has one.
        carried = entities.exact_service(session, inherited.technology_subject)
        if carried.resolved:
            filters = replace(filters, services=carried.identities)

    # "ועל צוות Network?" after "כמה שירותים בבעלות צוות Data?": the same catalogue question
    # about another team. The catalogue is not a dataset of the four, so the dataset path
    # below would have counted that team's activities - a real number under another question.
    if (
        not exact
        and followup_swap
        and filters.teams
        and inherited.operation
        in (StructuredOperation.SERVICE_COUNT, StructuredOperation.SERVICE_LIST)
    ):
        return QuestionPlan(
            route=Route.STRUCTURED,
            question=question,
            normalized_question=normalized,
            filters=PlanFilters(teams=filters.teams),
            structured_request=StructuredRequest(
                operation=StructuredOperation(inherited.operation),
                table=SERVICE_TABLE,
                limit=MAX_RESULT_LIMIT,
            ),
        )

    # A question that is only a pronoun and a question word ("מה הסטטוס שלו?") with nothing
    # earlier to refer to has no subject. Searching for it returned whichever records read
    # most like three common words, and the model was asked to describe them.
    if (
        not exact
        and refers_back
        and inherited.is_empty
        and not filters.services
        and not filters.teams
        and not _tables_named(normalized)
        and _is_dangling_pronoun(normalized, registry)
    ):
        return _clarify(
            question,
            normalized,
            "לא ברור על מה השאלה - אין בה שירות, רשומה או נושא, ואין שאלה קודמת שאפשר להמשיך. "
            "אפשר לנסח אותה במלואה?",
        )

    # -- 2b. one service, all of it --------------------------------------------
    #
    # "מה קורה עם Redis לאחרונה?" names a service and no dataset. The honest answer is
    # the service's whole picture - the catalogue row and what was done around it, by
    # dataset, in the window asked - and neither a catalogue card nor a count of whatever
    # dataset the planner happens to default to.
    if (
        not exact
        and filters.services
        and not _tables_named(normalized)
        and _mentions(normalized, _OVERVIEW)
    ):
        names = _service_names(filters.services)
        resolution = time_ranges.resolve_window(
            normalized,
            timezone=context.timezone,
            now=context.now,
            default_recent_days=context.default_recent_days,
        )
        if names and not resolution.is_unresolved:
            return QuestionPlan(
                route=Route.SEMANTIC,
                question=question,
                normalized_question=normalized,
                technology_subject=names[0],
                company_part=True,
                company_only=True,
                company_clause=normalized,
                filters=PlanFilters(services=filters.services),
                time_range=resolution.window,
                overview=True,
            )

    # A question about "the state of" something that is neither a dataset nor a service of
    # this company ("מה מצב הרשת עכשיו?") has no records to read. CloudVision holds a mirror
    # of ServiceNow and a catalogue; it has no live view of any network, and an answer built
    # from the nearest dataset would be a confident description of something else.
    if (
        not exact
        and not refers_back
        and not _tables_named(normalized)
        and not filters.services
        and not filters.teams
        and _LIVE_STATE.search(normalized)
        and not _mentions(normalized, _COUNTING + _LISTING)
    ):
        return _clarify(
            question,
            normalized,
            "אין ל-CloudVision נתוני ניטור חיים, ולכן אי אפשר לקבוע מה המצב של זה כרגע. "
            "אפשר לשאול על שירות מהקטלוג (הסטטוס שלו בקטלוג), או על פעילויות, טיקטים, "
            "תקלות ובקשות.",
        )

    # -- 2d. the catalogue itself --------------------------------------------------
    #
    # "כמה שירותים יש בקטלוג?" and "אילו שירותים בבעלות צוות Data?" are about the
    # catalogue as a population. They name no dataset of the four, so they used to fall to
    # the default below and were answered with the number of *changes* - a real count
    # under the wrong question, which is the one failure this module exists to prevent.
    catalogue = _catalogue_plan(question, normalized, filters, context, exact=bool(exact))
    if catalogue is not None:
        return catalogue

    # -- 3. table ------------------------------------------------------------
    named_tables = _tables_in_order(normalized)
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

    # **Only "כמה" is answered with a number.** A question that names a dataset and asks
    # nothing else - "תן לי את הטיקטים של השבוע האחרון", "פעילויות של צוות Software" - wants to
    # see the records. A follow-up is left alone: it keeps the shape of the answer on screen.
    if (
        structured is None
        and named_tables
        and not exact
        and not refers_back
        and not wants_narrative_for(normalized)
    ):
        structured = StructuredRequest(
            operation=StructuredOperation.LIST_RECORDS, table=table, limit=DEFAULT_RESULT_LIMIT
        )

    # "תראה לי עוד" continues the listing already on screen. Answering it by
    # running the same query again returns the same ten rows and reads as a
    # product that ignored the request; answering it by searching for the word
    # "עוד" is worse.
    # Word-aware, not substring: "עוד" sits inside "עודכנו", and a plain
    # containment test turned "כמה פעילויות עודכנו החודש?" into a request to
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
        if set(states) & set(vocabulary.hidden_states(table)):
            return _clarify(
                question,
                normalized,
                "בקשות במצב הזה לא מוצגות ב-CloudVision, ולכן אי אפשר לספור או להציג אותן. "
                "אפשר לשאול על מצב אחר, או על בקשות פתוחות או סגורות?",
            )
        change_types = vocabulary.change_types(normalized)
        if change_types and table != CHANGE_TABLE:
            return _clarify(
                question,
                normalized,
                "מהות הפעילות היא מאפיין של פעילויות בלבד. אפשר לשאול את אותה שאלה על פעילויות?",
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
            "אין לטבלה הזו עמודה שמגדירה פתוח או סגור, ולכן אי אפשר לענות על זה בקירוב.",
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
            "המצב שציינת לא קיים בסולם המצבים של הטבלה הזו, ואי אפשר לתרגם אותו לקוד אחר. "
            "אפשר לשאול על רשומות פתוחות או סגורות, או לנסח את המצב כמו שהוא מופיע ב-ServiceNow?",
        )

    # A *negated* named state. "אינן בטיפול" has no single complement - the
    # other codes are not one state - so it is refused rather than dropped.
    # Dropping it counted every record and reported the population as the
    # answer to a question about a subset.
    if life is None and vocabulary.negates_a_state(normalized):
        return _clarify(
            question,
            normalized,
            "אי אפשר לשלול מצב מסוים - היפוך של מצב אחד אינו מצב אחד אחר. "
            "אפשר לשאול על רשומות פתוחות או סגורות, או לציין את המצב שכן מעניין אותך?",
        )

    filters = replace(filters, states=states, lifecycle=life, change_types=change_types)
    said = filters  # what this turn itself stated, before anything is inherited
    if refers_back:
        filters = filters.inheriting(
            inherited.filters,
            same_dataset=not inherited.source_tables or table in inherited.source_tables,
        )
    filters, unanswerable = _settle_conditions(table, filters, asked=where)
    if unanswerable:
        return _clarify(question, normalized, unanswerable)

    # A follow-up that refines a count is a count. "ומה לגבי החודש הקודם?" is the same count in
    # another window; "ועכשיו רק בפרודקשן" the same count with one more condition; "ומה עם בקשות?"
    # the same count over another kind of record. Without this the only thing left in the question
    # is a service or a word, and the catalogue card below answers a question nobody asked.
    #
    # Only when the turn says something: a follow-up that adds no condition, names no kind of
    # record and no window ("מי הצוות?") refines nothing and is read as the question it is.
    names_a_window = (
        time_ranges.resolve_window(
            normalized,
            timezone=context.timezone,
            now=context.now,
            default_recent_days=context.default_recent_days,
        ).window
        is not None
    )
    if (
        structured is None
        and refers_back
        and inherited.operation == StructuredOperation.COUNT_RECORDS
        and (names_a_window or bool(named_tables) or not said.is_empty)
    ):
        structured = StructuredRequest(operation=StructuredOperation.COUNT_RECORDS, table=table)

    # The follow-up that only changes the subject keeps the shape of the answer on screen:
    # the same count, listing or breakdown, over the same window, for the new service.
    if structured is None and followup_swap:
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
        and not wants_narrative_for(normalized)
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

    mention = _TEXT_MENTION.search(normalized) if structured is not None else None
    if mention is not None:
        term = next((part.strip() for part in mention.groups() if part), "")
        if term:
            # "tickets mentioning Redis" is not "tickets assigned to Redis".
            # A separate formal service filter remains when the text term is
            # different, e.g. "Redis tickets mentioning timeout".
            named_services = {name.casefold() for name in _service_names(filters.services)}
            services = () if term.casefold() in named_services else filters.services
            filters = replace(filters, services=services, text_terms=(term,))

    if mention is None and not filters.services and not filters.teams:
        topical = _TOPIC_MENTION.search(normalized) if structured is not None else None
        if topical is not None:
            term = next((part.strip() for part in topical.groups() if part), "")
            if term:
                suffix = normalized[topical.end() :]
                if re.match(r"^\s+[\w֐-׿]", suffix) and not _TOPIC_TIME_SUFFIX.match(suffix):
                    return _clarify(
                        question,
                        normalized,
                        "כדי לחפש אזכור של ביטוי בן כמה מילים, אפשר לכתוב אותו במירכאות?",
                    )
                filters = replace(filters, text_terms=(term,))

    original_services = filters.services

    # A resolved service is only a filter where the table carries the column.
    # ``sc_req_item`` does not, and letting the constraint through would raise
    # at execution; dropping it would answer about every service and look like
    # an answer about the one named.
    if filters.services and not supports_dimension(table, GroupDimension.SERVICE):
        # A dataset with no service column cannot be filtered by service, and pretending
        # otherwise - or dropping the service - would answer about every service under
        # the name of one. What *can* be said is which records mention the service by
        # name; that is a different population, so it is stated as one in the answer.
        mentioned = _service_names(filters.services)
        if not mentioned:
            return _clarify(
                question,
                normalized,
                "הטבלה הזו לא מחזיקה שיוך לשירות, ולכן אי אפשר לסנן אותה לפי שירות. "
                "אפשר לשאול את אותה שאלה על פעילויות, טיקטים או תקלות?",
            )
        filters = replace(filters, services=(), text_terms=mentioned[:1])

    # -- 6. time axis and window --------------------------------------------
    stated_axis = vocabulary.time_axis(normalized)
    if (
        stated_axis is None
        and vocabulary.says_during(normalized)
        and supports_axis(table, TimeAxis.OVERLAP)
    ):
        # "פעילויות במהלך השבוע הבא": for a record that lasts, "during" is the whole interval,
        # not the moment it began. A ticket has no interval, so for it this stays "this week".
        stated_axis = TimeAxis.OVERLAP
    # Per table, because "recent" is a different clock for each: an activity is
    # placed by when it ran, a ticket by when it was opened.
    axis = stated_axis or default_axis(table)
    if not supports_axis(table, axis):
        return _clarify(question, normalized, _missing_axis_message(table, axis))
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
            f"לא ברור איזה טווח זמן מתכוונים ב-'{resolution.unresolved}'. "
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
            limit=min(
                max(sum(1 for ref in effective_exact if ref.table == subject), 1),
                MAX_RESULT_LIMIT,
            ),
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
            # A record of another dataset the question also named is looked up too.
            # "האם הפעילות CHG… קשורה לתקלה PRB…?" used to show the change and say nothing of
            # the problem: a named record silently dropped from the answer.
            extra_queries=_other_record_lookups(effective_exact, subject),
        )

    wants_narrative = wants_narrative_for(normalized)
    if (
        structured is not None
        and structured.operation is StructuredOperation.LIST_RECORDS
        and _CONTENT_INTENT_RE.search(normalized)
    ):
        # "What did customers report?" is answered by the records themselves, with their
        # titles. A narrative written over them adds a place for a detail to go wrong.
        wants_narrative = False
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
        # "סכם את הפעילויות של צוות X" is answered with the records, not a bare number.
        # Only "כמה" is a count; every other question about records shows the records.
        structured = StructuredRequest(
            operation=StructuredOperation.LIST_RECORDS,
            table=table,
            limit=DEFAULT_RESULT_LIMIT,
        )
    else:
        # Narrative with nothing structured to compute. Retrieval is the whole
        # answer, and synthesising a count nobody asked for would put a number
        # at the top of a question that has none.
        route = Route.SEMANTIC

    if route is Route.HYBRID and structured is None:
        structured = StructuredRequest(
            operation=StructuredOperation.COUNT_RECORDS, table=table, limit=DEFAULT_RESULT_LIMIT
        )

    # **A listing carries the columns the person asked for** ("עם עמודה של מהות"), from a closed
    # catalogue and within a limit (``record_tables``). A turn that asked for none keeps the columns
    # its listing already had when it continues that listing ("תראה לי עוד").
    if structured is not None and structured.operation is StructuredOperation.LIST_RECORDS:
        asked_columns = record_tables.ask_columns(structured.table, question)
        kept = (
            inherited.listed_columns
            if not asked_columns.asked
            and refers_back
            and structured.table in inherited.source_tables
            else ()
        )
        if asked_columns.keys or kept:
            structured = replace(structured, extra_columns=asked_columns.keys or kept)

    # A service lookup scopes retrieval to nothing on purpose. The catalogue row
    # is the authoritative half; the descriptive half lives in the company's own
    # service profile, which is a knowledge document rather than a mirror row.
    # Scoping to `change_request` - the table this question defaulted to because
    # it named no dataset - would hide the one corpus that can answer "what is
    # this service".
    looking_up_a_service = (
        structured is not None and structured.operation is StructuredOperation.SERVICE_LOOKUP
    )
    extras = _extra_queries(
        normalized,
        named_tables,
        table,
        structured,
        original_services,
        context=context,
        stated_axis=stated_axis,
        inherited_window=window if refers_back else None,
        base_filters=filters,
    )
    if isinstance(extras, QuestionPlan):
        return extras

    # **A page of records and how all of them divide by status are one answer.** The table shows
    # ten; the lines around it say what they are and how the rest are spread. A breakdown nobody
    # asked to *count* ("מה מצב הטיקטים?") brings the records it was made of, and a listing brings
    # the breakdown of its whole population - the same two queries, in the order they were asked.
    if structured is not None and not extras:
        partner: StructuredRequest | None = None
        if structured.operation is StructuredOperation.GROUP_COUNT and not _mentions(
            normalized, _COUNTING
        ):
            partner = StructuredRequest(
                operation=StructuredOperation.LIST_RECORDS,
                table=structured.table,
                limit=DEFAULT_RESULT_LIMIT,
            )
        elif (
            structured.operation is StructuredOperation.LIST_RECORDS
            and structured.offset == 0
            and supports_dimension(structured.table, GroupDimension.STATE)
        ):
            partner = StructuredRequest(
                operation=StructuredOperation.GROUP_COUNT,
                table=structured.table,
                group_by=GroupDimension.STATE,
            )
        if partner is not None:
            extras = (ExtraQuery(request=partner, filters=filters, time_range=window),)

    scope: tuple[str, ...] = ()
    if route is not Route.STRUCTURED and not looking_up_a_service:
        scope = (table, *(query.request.table for query in extras))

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
        extra_queries=extras,
    )


__all__ = ["PlanningContext", "plan"]
