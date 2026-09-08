"""Saying a structured fact out loud, without asking a model to.

PostgreSQL is the authority for counts, averages and groupings. The gateway is
phrasing - useful phrasing, but optional, and losing an authoritative answer
because optional phrasing was unavailable is a product defect rather than a
degraded experience. A count of 17 is still 17 when the model is down.

So this module renders a :class:`StructuredFact` deterministically. It formats;
it never computes. Every number here was produced by
:mod:`app.services.assistant.structured_queries` and arrives already correct,
which is why nothing in this file touches a session, re-derives a value or
knows what a query looks like.

The wording is deliberately plain. Correctness matters and fluency does not:
this text appears when the model could not phrase the answer, and a reader
needs the number and its units far more than they need a well-turned sentence.

Labels come from the definitions that already exist - the Phase 07 change-type
seed, the Phase 02 change-state constants - so a rendered grouping cannot
disagree with the vocabulary the planner accepted.
"""

from __future__ import annotations

from typing import Any

from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_LABELS,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.plans import AverageField, GroupDimension, StructuredOperation
from app.services.assistant.structured_queries import StructuredFact

TABLE_NOUNS: dict[str, str] = {
    CHANGE_TABLE: "שינויים",
    INCIDENT_TABLE: "טיקטים",
    PROBLEM_TABLE: "תקלות",
    REQUEST_ITEM_TABLE: "בקשות",
}

#: What each metric is called, in the words that match what it measures.
#:
#: ``UNUSED_PERCENT`` is the one worth spelling out.
#: ``db_actual_unused_percents`` is ``(planned - actual) / planned * 100`` - the
#: share of the planned window that was **not** used. Calling that "אחוז
#: הניצול" (the utilisation percentage) inverts it: 20% unused is a change that
#: used 80% of its window, and a reader told "utilisation: 20%" would conclude
#: the opposite of what happened. The number is never transformed to fix the
#: wording - the stored value is authoritative and is displayed as it stands.
AVERAGE_NOUNS: dict[str, str] = {
    AverageField.DURATION_ACTUAL: "משך הביצוע",
    AverageField.DURATION_DELAY: "העיכוב",
    AverageField.EXCEEDED_PERCENT: "אחוז החריגה",
    AverageField.UNUSED_PERCENT: "אחוז הזמן שלא נוצל",
    AverageField.PLANNED_DURATION: "משך הזמן המתוכנן",
}

#: Which averages are intervals. The executor hands intervals over as seconds,
#: and seconds are not how anyone reads a duration.
_DURATION_FIELDS = frozenset(
    {
        AverageField.DURATION_ACTUAL,
        AverageField.DURATION_DELAY,
        AverageField.PLANNED_DURATION,
    }
)

DIMENSION_NOUNS: dict[str, str] = {
    GroupDimension.TEAM: "צוות",
    GroupDimension.CHANGE_TYPE: "סוג שינוי",
    GroupDimension.STATE: "סטטוס",
    GroupDimension.SERVICE: "שירות",
    GroupDimension.CUSTOMER: "לקוח",
    GroupDimension.PRIORITY: "עדיפות",
}

#: Change-type key to the Hebrew label. Under ChangeForge the key *is* the
#: Hebrew value, so this is an identity map - kept rather than deleted because
#: it is still the one place a stored value becomes display text, and a value
#: the seed does not know is shown as itself rather than dropped.
_CHANGE_TYPE_HEBREW: dict[str, str] = {key: hebrew for key, _, hebrew, _ in CHANGE_TYPE_SEED}

#: How many groups a rendered breakdown shows before it stops. A grouping over
#: a high-cardinality dimension is a report, not a chat answer.
MAX_GROUP_ROWS = 15


def _table_noun(table: str) -> str:
    return TABLE_NOUNS.get(table, table)


def _duration(seconds: float) -> str:
    """Seconds as something a person reads.

    Rounded to the minute deliberately: an average duration reported to the
    second implies a precision the underlying timestamps do not have.
    """
    total = int(round(abs(seconds)))
    sign = "מינוס " if seconds < 0 else ""
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days} ימים")
    if hours:
        parts.append(f"{hours} שעות")
    if minutes or not parts:
        parts.append(f"{minutes} דקות")
    return sign + " ו-".join(parts)


def _group_key(dimension: GroupDimension | None, key: str) -> str:
    """A grouping key as a label where one exists, and untouched where none does.

    ``TEAM``, ``SERVICE`` and ``CUSTOMER`` group by ServiceNow reference
    sys_ids. There is no local catalogue that turns those back into names -
    which is the same limitation that makes a service *term* unresolvable - so
    the identity is shown as itself rather than guessed at.
    """
    if not key:
        return "(ללא ערך)"
    if dimension is GroupDimension.STATE:
        # The grouping key arrives as text; the state codes are integers,
        # because `change_request.u_state` is an Integer column. A non-numeric
        # value is shown as itself rather than dropped - a state the instance
        # added later is still a real answer.
        try:
            return CHANGE_U_STATE_LABELS.get(int(key), key)
        except ValueError:
            return key
    if dimension is GroupDimension.CHANGE_TYPE:
        return _CHANGE_TYPE_HEBREW.get(key, key)
    return key


def _dimension_of(fact: StructuredFact) -> GroupDimension | None:
    """The dimension a grouping used, recovered from the fact's own unit.

    ``unit`` carries ``str(GroupDimension)`` for a grouping. Reading it back is
    a lookup in a closed enum, not an interpretation of prose.
    """
    try:
        return GroupDimension(fact.unit) if fact.unit else None
    except ValueError:
        return None


def _average_field_of(fact: StructuredFact) -> AverageField | None:
    try:
        return AverageField(fact.unit) if fact.unit else None
    except ValueError:
        return None


def render_fact(fact: StructuredFact) -> str:
    """One structured fact as a sentence. Formatting only."""
    noun = _table_noun(fact.table)

    if fact.operation is StructuredOperation.COUNT_RECORDS:
        return f"כמות ה{noun}: {int(fact.value)}"

    if fact.operation is StructuredOperation.AVERAGE_FIELD:
        field = _average_field_of(fact)
        metric = AVERAGE_NOUNS.get(field, fact.unit or "")  # type: ignore[arg-type]
        if fact.value is None:
            return (
                f"אין מספיק נתונים כדי לחשב ממוצע של {metric} "
                f"({fact.contributing_count} רשומות תרמו)."
            )
        if field in _DURATION_FIELDS:
            value = _duration(float(fact.value))
        else:
            value = f"{float(fact.value):.2f}%"
        return f"ממוצע {metric}: {value} (מתוך {fact.contributing_count} {noun})"

    if fact.operation is StructuredOperation.GROUP_COUNT:
        dimension = _dimension_of(fact)
        label = DIMENSION_NOUNS.get(dimension, str(fact.unit or ""))  # type: ignore[arg-type]
        groups: dict[str, Any] = dict(fact.value or {})
        if not groups:
            return f"אין {noun} שתואמים את השאלה."
        ordered = sorted(groups.items(), key=lambda item: (-int(item[1]), str(item[0])))
        lines = [f'פילוח {noun} לפי {label} (סה"כ {fact.contributing_count}):']
        for key, count in ordered[:MAX_GROUP_ROWS]:
            lines.append(f"- {_group_key(dimension, str(key))}: {int(count)}")
        remaining = len(ordered) - MAX_GROUP_ROWS
        if remaining > 0:
            lines.append(f"- ועוד {remaining} ערכים נוספים")
        return "\n".join(lines)

    # Record lists. The summaries were built by the structured layer; this only
    # lays them out.
    rows = list(fact.value or [])
    if not rows:
        return f"אין {noun} שתואמים את השאלה."
    lines = [f"{noun} שנמצאו ({len(rows)}):"]
    for row in rows[:MAX_GROUP_ROWS]:
        number = row.get("number") or row.get("sys_id") or ""
        description = row.get("short_description") or ""
        lines.append(f"- {number}: {description}".rstrip(": "))
    return "\n".join(lines)


def render_facts(facts: list[StructuredFact], *, window_label: str = "") -> str:
    """Every fact this turn computed, as a deterministic answer.

    The applied window is stated when there was one, for the same reason the
    prompt states it: a range the user did not ask for must never be silent.
    """
    if not facts:
        return ""
    body = "\n\n".join(render_fact(fact) for fact in facts)
    if window_label:
        return f"{body}\n\n(טווח זמן שהוחל: {window_label})"
    return body


__all__ = [
    "AVERAGE_NOUNS",
    "DIMENSION_NOUNS",
    "MAX_GROUP_ROWS",
    "TABLE_NOUNS",
    "render_fact",
    "render_facts",
]
