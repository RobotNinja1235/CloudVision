"""The words a question may use for a supported structured meaning.

One table per decision, and every entry maps to something the execution layer
can actually do. That is the whole contract this module exists to keep: the
planner may only produce a meaning it finds here, and anything it cannot find
becomes a clarification rather than the nearest available substitute.

The failure this prevents is specific and was real. A planner that answers
"ממוצע משך הביצוע" with the average *delay* returns a number that is correctly
computed, correctly sourced, correctly cited - and an answer to a different
question. Nothing downstream can detect it, because every part of it is valid
except the part nobody recorded.

So the rule is: **recognised, or refused.** There is no default average field,
no default grouping dimension and no default time axis anywhere in here.

Vocabularies are imported from where they are already defined - the Phase 07
change-type seed, the Phase 02 change-state constants - rather than restated.
Two lists that must agree are one list too many.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import cache, lru_cache

from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_LABELS,
    CHANGE_U_TYPE_LABELS,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.plans import AverageField, GroupDimension, Lifecycle, TimeAxis
from app.services.servicenow import registry as servicenow_registry
from app.services.servicenow import vocabulary as servicenow_vocabulary

# ---------------------------------------------------------------------------
# Averages
# ---------------------------------------------------------------------------

#: Phrases naming an averageable Phase 06 metric. Longest first at match time,
#: because "משך העיכוב" names the delay and contains the word for duration.
AVERAGE_PHRASES: tuple[tuple[str, AverageField], ...] = (
    ("משך העיכוב", AverageField.DURATION_DELAY),
    ("זמן העיכוב", AverageField.DURATION_DELAY),
    ("עיכוב", AverageField.DURATION_DELAY),
    ("איחור", AverageField.DURATION_DELAY),
    ("delay", AverageField.DURATION_DELAY),
    ("משך הביצוע", AverageField.DURATION_ACTUAL),
    ("זמן הביצוע", AverageField.DURATION_ACTUAL),
    ("משך בפועל", AverageField.DURATION_ACTUAL),
    ("משך", AverageField.DURATION_ACTUAL),
    ("duration", AverageField.DURATION_ACTUAL),
    ("אחוז החריגה", AverageField.EXCEEDED_PERCENT),
    ("חריגה", AverageField.EXCEEDED_PERCENT),
    ("חריגות", AverageField.EXCEEDED_PERCENT),
    ("exceeded", AverageField.EXCEEDED_PERCENT),
    ("overrun", AverageField.EXCEEDED_PERCENT),
    # Only phrases that mean *not used*. "ניצול" and "אחוז הניצול" mean
    # utilisation, which is the complement - and CloudVision computes no
    # utilisation metric. Mapping them here would answer a question about how
    # much of the window was used with the figure for how much was not, and
    # the reply would look entirely correct. Unrecognised is the right outcome:
    # the planner clarifies rather than substituting the opposite metric.
    ("אחוז הזמן שלא נוצל", AverageField.UNUSED_PERCENT),
    ("אחוז שלא נוצל", AverageField.UNUSED_PERCENT),
    ("זמן שלא נוצל", AverageField.UNUSED_PERCENT),
    ("לא נוצל", AverageField.UNUSED_PERCENT),
    ("unused", AverageField.UNUSED_PERCENT),
)

#: Words that say "an average is wanted". On their own they name no field.
AVERAGE_MARKERS: tuple[str, ...] = ("ממוצע", "בממוצע", "average", "mean")

# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------

#: What follows "לפי" / "by" / "per", mapped to a dimension the executor has a
#: real column for.
GROUP_PHRASES: tuple[tuple[str, GroupDimension], ...] = (
    # The owner's name for the category is "מהות הפעילות" - the ChangeForge
    # classification (maintenance, upgrade, ...), which is not ServiceNow's
    # "סוג פעילות" (`u_type`). The older "סוג" phrasings are still understood, and
    # the answer is labelled with the new name so the reader sees what was grouped.
    ("מהות הפעילות", GroupDimension.CHANGE_TYPE),
    ("מהות השינוי", GroupDimension.CHANGE_TYPE),
    ("מהות", GroupDimension.CHANGE_TYPE),
    ("סוג השינוי", GroupDimension.CHANGE_TYPE),
    ("סוג", GroupDimension.CHANGE_TYPE),
    ("change type", GroupDimension.CHANGE_TYPE),
    ("type", GroupDimension.CHANGE_TYPE),
    ("צוות", GroupDimension.TEAM),
    ("team", GroupDimension.TEAM),
    ("סטטוס", GroupDimension.STATE),
    ("מצב", GroupDimension.STATE),
    ("state", GroupDimension.STATE),
    ("status", GroupDimension.STATE),
    ("שירות", GroupDimension.SERVICE),
    ("service", GroupDimension.SERVICE),
    ("לקוח", GroupDimension.CUSTOMER),
    ("customer", GroupDimension.CUSTOMER),
    ("company", GroupDimension.CUSTOMER),
    ("עדיפות", GroupDimension.PRIORITY),
    ("priority", GroupDimension.PRIORITY),
)

#: "לפי X", "by X", "per X" - the marker plus whatever it introduces. The tail
#: is captured so an unrecognised dimension can be named back to the user
#: instead of silently becoming a different one.
#:
#: "לכל X" ("for each X") groups too, but only when X is a dimension word. "לכל" is mostly
#: the ordinary preposition ("תוכנית חזרה לכל הפעילויות"), and treating every use as a
#: grouping would turn that sentence into a refusal to group by "הפעילויות".
GROUP_MARKER = re.compile(
    r"(?:לפי|group(?:ed)?\s+by|by|per)\s+(?:ה)?([\w֐-׿][\w֐-׿\s'\"-]{0,40})"
    r"|(?:לכל|for\s+each|for\s+every)\s+(?:ה)?"
    r"((?:שירות|צוות|לקוח|סטטוס|מצב|עדיפות|סוג|מהות|service|team|customer|status|priority|type)"
    r"[\w֐-׿\s'\"-]{0,40})",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Time axes
# ---------------------------------------------------------------------------

#: Language that names *which timestamp* a window applies to.
#:
#: There is no default here on purpose. When a question carries a window but no
#: axis language, the caller supplies the axis it considers natural and records
#: that it did - see :func:`time_axis`, which returns ``None`` rather than
#: guessing.
TIME_AXIS_PHRASES: tuple[tuple[str, TimeAxis], ...] = (
    ("התחילו בפועל", TimeAxis.ACTUAL_START),
    ("החלו בפועל", TimeAxis.ACTUAL_START),
    ("התחילו", TimeAxis.ACTUAL_START),
    ("החלו", TimeAxis.ACTUAL_START),
    ("בוצעו", TimeAxis.ACTUAL_START),
    ("actually started", TimeAxis.ACTUAL_START),
    ("started", TimeAxis.ACTUAL_START),
    ("executed", TimeAxis.ACTUAL_START),
    ("מתוכננים", TimeAxis.PLANNED_START),
    ("מתוכננות", TimeAxis.PLANNED_START),
    ("אמורים להתחיל", TimeAxis.PLANNED_START),
    ("planned", TimeAxis.PLANNED_START),
    ("scheduled", TimeAxis.PLANNED_START),
    ("עודכנו", TimeAxis.UPDATED),
    ("עודכן", TimeAxis.UPDATED),
    ("updated", TimeAxis.UPDATED),
    # What was going on *during* the window, not what began in it. Said with a verb of being
    # ("היו פעילות"), because the bare "פעילות" is also the noun for an activity.
    ("היו פעילות", TimeAxis.OVERLAP),
    ("היו פעילים", TimeAxis.OVERLAP),
    ("היה פעיל", TimeAxis.OVERLAP),
    ("הייתה פעילה", TimeAxis.OVERLAP),
    ("היתה פעילה", TimeAxis.OVERLAP),
    ("חופפות", TimeAxis.OVERLAP),
    ("חופפים", TimeAxis.OVERLAP),
    ("חופף", TimeAxis.OVERLAP),
    ("חופפת", TimeAxis.OVERLAP),
    ("were active", TimeAxis.OVERLAP),
    ("was active", TimeAxis.OVERLAP),
    ("overlapping", TimeAxis.OVERLAP),
    ("נפתחו", TimeAxis.CREATED),
    ("נפתח", TimeAxis.CREATED),
    ("נוצרו", TimeAxis.CREATED),
    ("נוצר", TimeAxis.CREATED),
    ("opened", TimeAxis.CREATED),
    ("created", TimeAxis.CREATED),
)

# ---------------------------------------------------------------------------
# States and change types
# ---------------------------------------------------------------------------

#: Extra Hebrew phrasings for each ``u_state``, beside its own label.
#:
#: The canonical label already comes from ``CHANGE_U_STATE_LABELS``, which is
#: the instance's own six-value enumeration; these are the other ways a person
#: asks for the same state. Keyed by the raw **integer**, matching the
#: ``Integer`` column - a string key here does not fail, it silently returns
#: nothing, which would drop every synonym while leaving the labels working.
#:
#: Six entries, not eight. The built-in ServiceNow ladder had an Assess (-4)
#: and a Review (0) that ``u_state`` does not; keeping phrases for them would
#: map a question onto a code no Change can hold.
#:
#: ``נפתחו``/``opened`` are deliberately absent. They are time-axis language -
#: :data:`TIME_AXIS_PHRASES` reads them as ``CREATED`` - and listing them here
#: too made "כמה שינויים נפתחו החודש?" count only the changes still sitting in
#: New, while the caller believed it had counted everything opened that month.
_STATE_HEBREW: dict[int, tuple[str, ...]] = {
    -5: ("חדש", "חדשים", "חדשות"),
    -3: ("ממתין לביצוע", "ממתינים לביצוע", "בהמתנה לביצוע"),
    -2: ("ממתין לאישור", "ממתינים לאישור", "באישור", "בהמתנה לאישור"),
    -1: ("בביצוע", "מתבצע", "מתבצעים", "בעבודה"),
    # "סגור"/"סגורים" are lifecycle words and live in :data:`LIFECYCLE_PHRASES`.
    # Here they gave "כמה שינויים סגורים" a second, narrower meaning than the
    # same word had on every other table.
    3: ("הסתיים", "הסתיימו", "שהסתיימו"),
    4: ("בוטל", "בוטלו", "מבוטל", "מבוטלים"),
}

#: English words for the same codes.
#:
#: The instance labels ``u_state`` in Hebrew only, so these are synonyms rather
#: than labels - people ask in both languages and asking in English was a
#: capability before the realignment. Kept as a separate table to make the
#: distinction visible: nothing here is a value CloudVision compares against or
#: renders, only a phrase it recognises.
_STATE_ENGLISH: dict[int, tuple[str, ...]] = {
    -5: ("new",),
    -3: ("awaiting execution", "pending execution"),
    -2: ("awaiting approval", "pending approval"),
    -1: ("implement", "in progress", "executing"),
    3: ("finished", "completed", "done"),
    4: ("canceled", "cancelled"),
}

#: Phrase to raw ``u_state`` code, for ``change_request``.
STATE_PHRASES: tuple[tuple[str, int], ...] = tuple(
    sorted(
        (
            (phrase.lower(), code)
            for code, label in CHANGE_U_STATE_LABELS.items()
            for phrase in (
                label,
                *_STATE_HEBREW.get(code, ()),
                *_STATE_ENGLISH.get(code, ()),
            )
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

#: Extra phrasings for the built-in ``state`` ladders, beside their own labels.
#:
#: Incident and Problem each run their own enumeration - 1-8 and 101-107 - and
#: both were captured from the instance's own choice metadata by Phase 02
#: discovery, which is what makes them mappable at all. They are *not* reached
#: through a shared table: the same column name on the two tables answers
#: different questions, and one list would map a question onto a code the other
#: table cannot hold.
#: **The generic open/closed words are deliberately absent.**
#:
#: "סגור" is a *lifecycle* question, and the lifecycle has one authority per
#: table - ``active`` where the source provides it. Listing it here as well gave
#: the same question two answers: "כמה בעיות סגורות" counted state 107 and
#: returned seven, while ``active`` said nine, and both were defensible. One
#: meaning, decided once; a question that names a state from the ladder -
#: "הסתיימו", "נפתרו", "בהמתנה" - still gets that exact state.
_INCIDENT_EXTRA: dict[int, tuple[str, ...]] = {
    1: ("חדשה", "חדשות", "חדשים"),
    2: ("בטיפול", "מטופלות", "מטופלים", "in progress", "בעבודה"),
    3: ("בהמתנה", "ממתינות", "ממתינים", "on hold", "pending"),
    6: ("נפתרו", "נפתרה", "resolved"),
    8: ("בוטלו", "מבוטלות", "מבוטלים", "canceled", "cancelled"),
}

_PROBLEM_EXTRA: dict[int, tuple[str, ...]] = {
    101: ("חדשה", "חדשות", "חדשים"),
    102: ("בהערכה", "assess"),
    103: ("ניתוח שורש", "root cause", "בניתוח"),
    104: ("בתיקון", "fix in progress", "בתיקונים"),
    106: ("נפתרו", "נפתרה", "resolved"),
}

#: The request ladder the owner confirmed (1 Open ... 6 Awaiting Caller). "פתוחות" and "סגורות" are
#: lifecycle words and are not here; "נסגרו" is the lifecycle too, so Closed Complete is reached by
#: the words that say it was *completed*.
_REQUEST_EXTRA: dict[int, tuple[str, ...]] = {
    2: ("בטיפול", "בעבודה", "in progress", "work in progress"),
    3: ("הושלמו", "הושלמה", "הושלם", "completed", "נסגרו בהצלחה"),
    4: ("לא הושלמו", "נסגרו ללא השלמה", "incomplete"),
    5: ("בהמתנה", "on hold"),
    # "ממתין לפונה" is the word the Requests page says for the stage (and the table under an answer
    # repeats it), so a reader who copies it into a question is understood.
    6: ("ממתין לפונה", "ממתינות לפונה", "ממתינים לפונה", "בהמתנה לפונה", "awaiting caller"),
}

_EXTRA_BY_TABLE: dict[str, dict[int, tuple[str, ...]]] = {
    INCIDENT_TABLE: _INCIDENT_EXTRA,
    PROBLEM_TABLE: _PROBLEM_EXTRA,
    REQUEST_ITEM_TABLE: _REQUEST_EXTRA,
}

#: Ladder labels that are generic lifecycle words rather than state names.
#: Filtered out of the built tables for the reason above - the instance labels
#: incident 7 and problem 107 "Closed", and that label is the lifecycle question.
_LIFECYCLE_WORDS: frozenset[str] = frozenset({"closed", "open", "סגור", "פתוח"})


def _state_table(
    labels: dict[int, str], hebrew: dict[int, str], extra: dict[int, tuple[str, ...]]
) -> tuple[tuple[str, int], ...]:
    return tuple(
        sorted(
            {
                (phrase.lower(), code)
                for code in labels
                for phrase in (labels[code], hebrew[code], *extra.get(code, ()))
                if phrase.lower() not in _LIFECYCLE_WORDS
            },
            key=lambda item: len(item[0]),
            reverse=True,
        )
    )


def state_phrases(table: str) -> tuple[tuple[str, int], ...]:
    """The words a question may use for a state of this table, read against the live profile.

    The ladders come from the registry (``servicenow.vocabulary.state_ladder``) every time, so the
    company's Problem ladder - where 101 *Open* and 102 *Investigating* are both "בתחקור" - and
    the six request states the owner confirmed are what is understood, and a word shared by two
    states names both. A phrase maps to every code that carries it; nothing picks the first.

    A change keeps its own ``u_state`` ladder (a contract in code). A table with no ladder has no
    phrases, and a state word on it is refused rather than mapped onto a guess.
    """
    if table == CHANGE_TABLE:
        return STATE_PHRASES
    english = servicenow_vocabulary.state_ladder(table, hebrew=False)
    if not english:
        return ()
    hebrew = servicenow_vocabulary.state_ladder(table, hebrew=True)
    return _state_table(english, hebrew, _EXTRA_BY_TABLE.get(table, {}))


def hidden_states(table: str) -> tuple[int, ...]:
    """The states of this table that CloudVision reads and stores but shows nowhere.

    Only a request has any (the company's Closed Incomplete and On Hold). A question that names
    one is told so, not answered with a zero that reads as "there are none".
    """
    if table == REQUEST_ITEM_TABLE:
        return servicenow_vocabulary.hidden_request_states()
    return ()


#: Which tables have a state ladder to read a state word against.
STATE_TABLES: tuple[str, ...] = (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE)


def state_phrases_by_table() -> dict[str, tuple[tuple[str, int], ...]]:
    """Every table that has state phrases now, with them."""
    return {table: phrases for table in STATE_TABLES if (phrases := state_phrases(table))}


#: Words that ask for a lifecycle position rather than a particular state.
#:
#: This is the question every mirror can answer - "כמה תקלות פתוחות", "אילו
#: בקשות עדיין פתוחות" - and until it existed the assistant answered it with
#: "אני יודע לסנן לפי סטטוס על שינויים בלבד", which was true of the state codes
#: and false of the question.
#:
#: **Negation flips these rather than deleting them.** "כמה תקלות אינן סגורות"
#: used to lose the constraint outright and count all hundred - a question about
#: a subset answered with the population, which is the failure mode this whole
#: layer exists to prevent. The complement of open is closed and the complement
#: of closed is open, so the negated form has an answer and is given one.
LIFECYCLE_PHRASES: tuple[tuple[str, Lifecycle], ...] = tuple(
    sorted(
        (
            ("still open", Lifecycle.OPEN),
            ("עדיין פתוחות", Lifecycle.OPEN),
            ("עדיין פתוחים", Lifecycle.OPEN),
            ("פתוחות", Lifecycle.OPEN),
            ("פתוחים", Lifecycle.OPEN),
            ("פתוחה", Lifecycle.OPEN),
            ("פתוח", Lifecycle.OPEN),
            ("open", Lifecycle.OPEN),
            ("active", Lifecycle.OPEN),
            ("סגורות", Lifecycle.CLOSED),
            ("סגורים", Lifecycle.CLOSED),
            ("סגורה", Lifecycle.CLOSED),
            ("סגור", Lifecycle.CLOSED),
            ("שנסגרו", Lifecycle.CLOSED),
            ("נסגרו", Lifecycle.CLOSED),
            ("closed", Lifecycle.CLOSED),
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

#: The other side of each, for a negated phrase.
_OPPOSITE: dict[Lifecycle, Lifecycle] = {
    Lifecycle.OPEN: Lifecycle.CLOSED,
    Lifecycle.CLOSED: Lifecycle.OPEN,
}

#: Phrase to raw ``u_type`` code - the instance's operational activity type.
#:
#: Separate from the ``db_change_type`` vocabulary below on purpose. A question
#: about "פעילות מתפרצת" is asking about the source field; a question about
#: "תחזוקה" is asking about CloudVision's classification. Collapsing them would
#: answer one question with the other's data.
U_TYPE_PHRASES: tuple[tuple[str, int], ...] = tuple(
    sorted(
        ((label.lower(), code) for code, label in CHANGE_U_TYPE_LABELS.items()),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

#: Phrase to canonical ``db_change_type`` value. Built from the seed, so
#: the seven project-defined types are the only ones that exist here.
CHANGE_TYPE_PHRASES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        (
            (phrase.lower(), key)
            for key, english, hebrew, _ in CHANGE_TYPE_SEED
            # The English display name is still accepted as a *question* word -
            # someone may well type "migration" - even though it is no longer
            # the stored value. The key and the Hebrew label are now the same
            # string, so the set deduplicates naturally.
            for phrase in (english, hebrew, key)
        ),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

#: Plural and inflected Hebrew forms the seed labels do not carry.
#:
#: The values are the canonical ``db_change_type`` strings, which under
#: ChangeForge are themselves Hebrew. A user writing "מיגרציות" still needs
#: mapping - the plural is not the stored value - which is why this table did
#: not become redundant when the key and the label merged.
_CHANGE_TYPE_EXTRA: tuple[tuple[str, str], ...] = (
    ("מיגרציות", "מיגרציה"),
    ("שדרוגים", "שדרוג"),
    ("תחזוקות", "תחזוקה"),
    ("גיבויים", "גיבוי ושחזור"),
    ("גיבוי", "גיבוי ושחזור"),
    ("שחזור", "גיבוי ושחזור"),
    ("תעודות", "חידוש תעודות"),
    ("גריטות", "גריטה"),
)

ALL_CHANGE_TYPE_PHRASES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        {*CHANGE_TYPE_PHRASES, *_CHANGE_TYPE_EXTRA},
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

CHANGE_TYPE_KEYS: frozenset[str] = frozenset(key for key, _, _, _ in CHANGE_TYPE_SEED)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

#: Hebrew attaches its prepositions and article to the following word, and the
#: article is absorbed when a preposition precedes it - so a phrase has to be
#: recognised through whatever prefix it was written with. Same reasoning, and
#: the same construction, as the time parser's.
_CLITIC = r"(?:[בלכמשו]ה?|ה|מ)?"
_EDGE = r"(?:^|[^\w֐-׿])"

#: Hebrew also inflects by *suffix*, which is why the right edge matters as much
#: as the left: without it the state label "נפתח" matches inside "נפתחו", and
#: "כמה שינויים נפתחו החודש?" - a question about *when* - silently became a
#: question about the New state, counting nine changes instead of every change
#: opened that month.
_TAIL = r"(?![\w֐-׿])"

#: A negation directly in front of a phrase inverts it. "לא סגורות" is not a
#: question about the Closed state; reading it as one returns the exact
#: complement of what was asked, with a real number attached.
_NEGATION = re.compile(r"(?:לא|אינם|אינן|אינו|not)\s*$", re.IGNORECASE)


@lru_cache(maxsize=4096)
def _pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(f"{_EDGE}{_CLITIC}{re.escape(phrase)}{_TAIL}", re.IGNORECASE)


def _mentions_phrase(lowered: str, phrase: str) -> bool:
    """Whether the question says this phrase, as a word, and does not negate it.

    Every occurrence is considered: a question can name the same word twice and
    negate only one of them, and the un-negated occurrence is the one that
    decides.
    """
    for match in _pattern(phrase).finditer(lowered):
        if not _NEGATION.search(lowered[: match.start()]):
            return True
    return False


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------


def _first_phrase[T](question: str, table: tuple[tuple[str, T], ...]) -> T | None:
    """The longest matching phrase's meaning, or None.

    Sorted longest-first by the caller so a phrase that contains a shorter one
    cannot be decided by the shorter.
    """
    lowered = question.lower()
    for phrase, meaning in sorted(table, key=lambda item: len(item[0]), reverse=True):
        if _mentions_phrase(lowered, phrase.lower()):
            return meaning
    return None


def wants_average(question: str) -> bool:
    lowered = question.lower()
    return any(marker.lower() in lowered for marker in AVERAGE_MARKERS)


def average_field(question: str) -> AverageField | None:
    """Which metric the question wants averaged, or None if it named none.

    ``None`` alongside :func:`wants_average` being true is the interesting
    case: the user asked for an average of something this layer does not
    compute, and that is a clarification.
    """
    return _first_phrase(question, AVERAGE_PHRASES)


def group_dimension(question: str) -> tuple[GroupDimension | None, str]:
    """The requested grouping, and the raw term when it was not recognised.

    Returning the term matters. "לפי אזור" should be answered with "I cannot
    group by אזור", not with a grouping by team that nobody asked for.
    """
    match = GROUP_MARKER.search(question)
    if match is None:
        return None, ""
    tail = (match.group(1) or match.group(2) or "").strip()
    dimension = _first_phrase(tail, GROUP_PHRASES)
    return dimension, "" if dimension else tail


def time_axis(question: str) -> TimeAxis | None:
    """Which timestamp the question's window applies to, if it said."""
    return _first_phrase(question, TIME_AXIS_PHRASES)


#: "during": for a record that lasts, "במהלך השבוע הבא" reads as the whole interval.
DURING_PHRASES: tuple[str, ...] = ("במהלך", "during")


def says_during(question: str) -> bool:
    """Whether the question asks about the time *during* a window ("במהלך השבוע הבא").

    Not an axis on its own: for a ticket "במהלך השבוע" is just "this week", and only a record with
    an interval (a change, a problem) has a "during" that differs from "started in". The planner
    applies it to those.
    """
    lowered = question.lower()
    return any(_mentions_phrase(lowered, phrase) for phrase in DURING_PHRASES)


def states(question: str, table: str = CHANGE_TABLE) -> tuple[int, ...]:
    """Every state of *this table's* ladder the question named.

    The table is part of the question. "סגורות" is state 3 on a change, 7 on an
    incident and 107 on a problem, and reading one ladder for all three would
    filter on a code the table cannot hold - a query that runs, returns zero,
    and reports it as the answer.

    Empty for a table whose enumeration CloudVision has not verified. That is a
    refusal for the caller to act on, not a licence to answer unfiltered; see
    :data:`STATE_PHRASES_BY_TABLE`.
    """
    lowered = question.lower()
    found: list[int] = []
    for phrase, code in state_phrases(table):
        if code not in found and _mentions_phrase(lowered, phrase):
            found.append(code)
    return tuple(sorted(found))


def mentions_any(question: str, phrases: Sequence[str]) -> bool:
    """Whether the question says any of these, as words rather than substrings.

    Exposed because the planner needs the same matching this module uses. A
    plain ``in`` test is wrong in Hebrew far more often than it looks: "עוד"
    sits inside "עודכנו", so a bare substring check reads "how many changes were
    *updated* this month" as a request to show more of the previous list.
    """
    lowered = question.lower()
    return any(_mentions_phrase(lowered, phrase.lower()) for phrase in phrases)


def knows_states(table: str) -> bool:
    """Whether this table's state enumeration is one CloudVision verified."""
    return bool(state_phrases(table))


def _int_labels(labels: dict[str, str]) -> dict[int, str]:
    return {int(value): text for value, text in labels.items() if value.lstrip("-").isdigit()}


@cache
def _declared_state_words(profile: str) -> frozenset[str]:
    """Every state word the registry file declares for one profile, live or not.

    Read from the file, never by switching the live registry: a request must not change what every
    other thread sees.
    """
    declared = servicenow_registry.load_registry(profile=profile)
    words = {phrase for phrase, _ in STATE_PHRASES}
    for table, name in servicenow_vocabulary.STATE_CHOICES_BY_TABLE.items():
        choices = declared.choice_set(name)
        english = _int_labels(choices.labels(hebrew=False))
        hebrew = _int_labels(choices.labels(hebrew=True))
        extra = _EXTRA_BY_TABLE.get(table, {})
        words |= {phrase for phrase, _ in _state_table(english, hebrew, extra)}
    return frozenset(words)


def names_any_state(question: str) -> bool:
    """Whether the question names a state belonging to *any* known ladder.

    Used to tell "asked about no state" from "asked about a state this table cannot express". The
    second must be refused: counting every record instead of the ones in a state the table does not
    have would answer a broader question while looking like the answer to the narrower one.

    "Known" includes the words of *both* declared profiles. The company's "בתחקור" is not a state of
    the development instance; asked there, it is a state this table cannot express - and must not
    be dropped, which would count every problem as the answer about the investigated ones.
    """
    lowered = question.lower()
    live = {phrase for ladder in state_phrases_by_table().values() for phrase, _ in ladder}
    declared = _declared_state_words(servicenow_registry.PROFILE_COMPANY) | _declared_state_words(
        servicenow_registry.PROFILE_PDI
    )
    return any(_mentions_phrase(lowered, phrase) for phrase in live | declared)


def lifecycle(question: str) -> Lifecycle | None:
    """Open or closed, if the question asked in those terms.

    **A negated phrase resolves to its opposite**, rather than vanishing.
    "כמה תקלות אינן סגורות" used to lose the constraint entirely and count all
    hundred - a question about a subset answered with the whole population, and
    the answer looked exactly like a correct one.
    """
    lowered = question.lower()
    for phrase, meaning in sorted(LIFECYCLE_PHRASES, key=lambda item: len(item[0]), reverse=True):
        for match in _pattern(phrase.lower()).finditer(lowered):
            negated = _NEGATION.search(lowered[: match.start()]) is not None
            return _OPPOSITE[meaning] if negated else meaning
    return None


def negates_a_state(question: str) -> bool:
    """Whether the question negates a *named* state from some ladder.

    "אינן בטיפול" has no single complement - the other five codes are not one
    state - so the caller refuses rather than dropping the constraint. Open and
    closed are different: they are each other's complement, and
    :func:`lifecycle` resolves them.
    """
    lowered = question.lower()
    if lifecycle(question) is not None:
        return False
    for ladder in state_phrases_by_table().values():
        for phrase, _ in ladder:
            for match in _pattern(phrase).finditer(lowered):
                if _NEGATION.search(lowered[: match.start()]):
                    return True
    return False


def change_types(question: str) -> tuple[str, ...]:
    """Every canonical change-type key the question named."""
    lowered = question.lower()
    found: list[str] = []
    for phrase, key in ALL_CHANGE_TYPE_PHRASES:
        if key not in found and _mentions_phrase(lowered, phrase):
            found.append(key)
    return tuple(sorted(found))


__all__ = [
    "ALL_CHANGE_TYPE_PHRASES",
    "AVERAGE_MARKERS",
    "AVERAGE_PHRASES",
    "CHANGE_TYPE_KEYS",
    "GROUP_PHRASES",
    "LIFECYCLE_PHRASES",
    "STATE_PHRASES",
    "STATE_TABLES",
    "TIME_AXIS_PHRASES",
    "average_field",
    "change_types",
    "group_dimension",
    "knows_states",
    "lifecycle",
    "mentions_any",
    "names_any_state",
    "negates_a_state",
    "state_phrases",
    "state_phrases_by_table",
    "states",
    "time_axis",
    "wants_average",
]
