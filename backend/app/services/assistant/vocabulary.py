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

from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.servicenow import CHANGE_STATE_LABELS
from app.services.assistant.plans import AverageField, GroupDimension, TimeAxis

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
GROUP_MARKER = re.compile(
    r"(?:לפי|group(?:ed)?\s+by|by|per)\s+(?:ה)?([\w֐-׿][\w֐-׿\s'\"-]{0,40})",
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

#: Hebrew for each change state, beside the English label already defined for
#: it. The codes come from ``CHANGE_STATE_LABELS`` so this cannot drift from
#: the enumeration discovered on the instance.
#: Keyed by the raw **integer**, matching ``CHANGE_STATE_LABELS`` and the
#: ``Integer`` state column. It was keyed by strings until ChangeForge made the
#: constants integers - and a string key here against an integer lookup does
#: not fail, it silently returns nothing, which would drop every Hebrew state
#: word from the vocabulary while leaving the English ones working.
_STATE_HEBREW: dict[int, tuple[str, ...]] = {
    -5: ("חדש", "חדשים", "חדשות"),
    -4: ("בהערכה", "הערכה"),
    -3: ("באישור", "ממתין לאישור", "אישור"),
    -2: ("מתוזמן", "מתוזמנים", "מתוזמנות"),
    -1: ("בביצוע", "מתבצע", "מתבצעים"),
    0: ("בבדיקה", "בסקירה"),
    3: ("סגור", "סגורים", "סגורות", "שנסגרו"),
    4: ("מבוטל", "מבוטלים", "מבוטלות", "בוטלו"),
}

#: Phrase to raw state code, for ``change_request`` only. Other mirrors use
#: different enumerations, and CloudVision has not validated theirs - so a
#: state word on an incident question is refused rather than mapped by
#: analogy.
STATE_PHRASES: tuple[tuple[str, int], ...] = tuple(
    sorted(
        (
            (phrase.lower(), code)
            for code, label in CHANGE_STATE_LABELS.items()
            for phrase in (label, *_STATE_HEBREW.get(code, ()))
        ),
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
# Lookups
# ---------------------------------------------------------------------------


def _first_phrase[T](question: str, table: tuple[tuple[str, T], ...]) -> T | None:
    """The longest matching phrase's meaning, or None.

    Sorted longest-first by the caller so a phrase that contains a shorter one
    cannot be decided by the shorter.
    """
    lowered = question.lower()
    for phrase, meaning in sorted(table, key=lambda item: len(item[0]), reverse=True):
        if phrase.lower() in lowered:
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
    tail = match.group(1).strip()
    dimension = _first_phrase(tail, GROUP_PHRASES)
    return dimension, "" if dimension else tail


def time_axis(question: str) -> TimeAxis | None:
    """Which timestamp the question's window applies to, if it said."""
    return _first_phrase(question, TIME_AXIS_PHRASES)


def states(question: str) -> tuple[int, ...]:
    """Every change state the question named, in a stable order."""
    lowered = question.lower()
    found: list[int] = []
    for phrase, code in STATE_PHRASES:
        if phrase in lowered and code not in found:
            found.append(code)
    return tuple(sorted(found))


def change_types(question: str) -> tuple[str, ...]:
    """Every canonical change-type key the question named."""
    lowered = question.lower()
    found: list[str] = []
    for phrase, key in ALL_CHANGE_TYPE_PHRASES:
        if phrase in lowered and key not in found:
            found.append(key)
    return tuple(sorted(found))


__all__ = [
    "ALL_CHANGE_TYPE_PHRASES",
    "AVERAGE_MARKERS",
    "AVERAGE_PHRASES",
    "CHANGE_TYPE_KEYS",
    "GROUP_PHRASES",
    "STATE_PHRASES",
    "TIME_AXIS_PHRASES",
    "average_field",
    "change_types",
    "group_dimension",
    "states",
    "time_axis",
    "wants_average",
]
