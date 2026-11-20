"""What a record does and does not say about itself.

A question about one record - "האם הפעילות CHG0030071 בוצעה בהצלחה?", "מי ביצע אותה?",
"מתי הסתיימה?" - asks for something the record may not hold. A Change **plans**: it
carries a window, a state and, when someone fills them in, actual dates. Nothing in
the mirror says whether an execution succeeded. Answering "yes" from a state of "הסתיים"
is reading a result into a label, and answering "yes" from the planned window is reading
a fact into a plan.

So these questions are answered here, deterministically, from the fields that exist:

* what the state says happened, in the product's words;
* what the dates say, kept apart - planned, actual start, actual end - never merged;
* what the record cannot say (an outcome, an executor), said plainly;
* where the fields disagree with each other, said instead of smoothed over.

Every sentence is derived from a field of the row it cites. Nothing is inferred from
the title or the description, and nothing is added from general knowledge.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.activity_children import ActivityChildRow
from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE
from app.services.assistant.evidence import EXACT_RECORD, RecordEvidence
from app.services.assistant.rendering import (
    DEFAULT_DISPLAY_TIMEZONE,
    format_moment,
    state_label,
)

#: "Did it work?" - success, failure, completion.
OUTCOME_QUESTION = re.compile(
    # "הצליחה" and "בהצלחה" are different spellings of one root, and a question uses either:
    # the first form was missing, so "האם הפעילות הצליחה?" was answered with the record card
    # and no word about whether success is recorded at all.
    #
    # Not after a "ל": "מתי היא אמורה להתחיל ולהסתיים?" asks for the plan, and "להסתיים" is no
    # report that something ended - it was read as one, and answered "אי אפשר לקבוע שהפעילות
    # בוצעה בהצלחה".
    r"(?:(?<!ל)(?:הצלח|הצליח|נכשל|כשל|בוצע|בוצעה|הושלם|הושלמה|הסתיים|הסתיימה|עבר\s+בשלום|"
    r"עברה\s+בשלום|התאושש|נפתר|נפתרה|נסגר|נסגרה)|completed|succeed(?:ed|s)?|fail(?:ed|s)?|"
    r"successful|executed|resolved)",
    re.IGNORECASE,
)
#: "What was the cause?" - asked of one named record.
CAUSE_QUESTION = re.compile(
    r"(?:מה\s+(?:ה)?סיבה|מהי\s+(?:ה)?סיבה|סיבת\s+(?:ה)?שורש|סיבת\s+(?:ה)?תקלה|מה\s+גרם|"
    r"מדוע\s+(?:קרה|נגרם|נפתחה)|הגורם\s+ל|root\s+cause|\bcause\b)",
    re.IGNORECASE,
)
#: "Is X related to Y / does a change address problem Z?" - asked of named records.
#:
#: The mirror carries no column that links one kind of record to another, so a question
#: like this has a fixed honest answer; it is detected so the answer can say it.
RELATION_QUESTION = re.compile(
    r"(?:קשר\s+בין|קשור(?:ה|ים|ות)?\s+ל|מקושר(?:ת|ים|ות)?|גר[מם](?:ה|ו)?\s+ל|נגר[מם](?:ה|ו)?\s+מ|"
    r"שמטפלת?\s+ב(?:תקלה|טיקט|בעיה)|מטפלת\s+ב(?:תקלה|טיקט|בעיה)|פותר(?:ת)?\s+את|"
    r"related\s+to|linked\s+to|caused\s+by|addresses|fixes)",
    re.IGNORECASE,
)
#: "Who did it?"
WHO_QUESTION = re.compile(
    r"(?:מי\s+(?:ביצע|ביצעה|עשה|עשתה|ביצעו)|מי\s+המבצע|מי\s+אחראי\s+על\s+הביצוע)"
)
#: "Which team handles it?" - asked of one named record.
TEAM_QUESTION = re.compile(
    r"(?:איזה\s+צוות|לאיזה\s+צוות|של\s+איזה\s+צוות|איזו\s+קבוצה|מי\s+הצוות|מי\s+מטפל|"
    r"מי\s+אחראי\s+על\s+(?!הביצוע))"
)
#: "When did it end / start?"
WHEN_QUESTION = re.compile(r"(?:מתי\s+(?:הסתיים|הסתיימה|התחיל|התחילה|בוצע|בוצעה|נסגר|נסגרה|נפתר))")

#: A question that wants the plan's content, which lives in the related tables.
DETAIL_SECTIONS: dict[str, tuple[str, re.Pattern[str]]] = {
    "rollback": (
        "חזרה לאחור",
        re.compile(r"(?:חזרה\s+לאחור|רולבק|rollback|ביטול\s+הפעילות)", re.I),
    ),
    "risk": ("סיכונים", re.compile(r"(?:סיכון|סיכונים|risk)", re.I)),
    "preparations": ("הכנות", re.compile(r"(?:הכנות|הכנה\s+לפני|prerequisite|preparation)", re.I)),
    "execution": (
        "שלבי ביצוע",
        re.compile(r"(?:שלבי\s+ביצוע|תכנית\s+הביצוע|תוכנית\s+הביצוע|execution\s+plan|שלבים)", re.I),
    ),
    "participants": (
        "משתתפים",
        re.compile(r"(?:משתתפים|אנשי\s+קשר|מי\s+משתתף|participants)", re.I),
    ),
}

_BEFORE_EXECUTION = {-5, -2, -3}
_EXECUTING = -1
_FINISHED = 3
_CANCELLED = 4

OUTCOME_FIELD_NOTE = (
    "אין תיעוד של תוצאת הביצוע: במראה של CloudVision אין שדה שמציין אם ביצוע הצליח או נכשל, "
    "ולכן אי אפשר לקבוע זאת מהנתונים."
)


@dataclass(frozen=True)
class RecordAnswer:
    """A direct answer line, and the sentences that support it."""

    direct: str
    notes: tuple[str, ...] = ()

    def lines(self) -> list[str]:
        return [self.direct, *self.notes] if self.direct else list(self.notes)


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def asks_about_outcome(question: str) -> bool:
    return bool(OUTCOME_QUESTION.search(question) or WHO_QUESTION.search(question))


def asks_when(question: str) -> bool:
    return bool(WHEN_QUESTION.search(question))


def asks_cause(question: str) -> bool:
    return bool(CAUSE_QUESTION.search(question))


def asks_relation(question: str) -> bool:
    return bool(RELATION_QUESTION.search(question))


def asks_about_record(question: str) -> bool:
    """Whether the question wants more of a record than its card: an outcome, a time, a cause."""
    return asks_about_outcome(question) or asks_when(question) or asks_cause(question)


def asks_team(question: str) -> bool:
    return bool(TEAM_QUESTION.search(question))


_RECORD_NOUN = {
    CHANGE_TABLE: "הפעילות",
    INCIDENT_TABLE: "הטיקט",
    PROBLEM_TABLE: "התקלה",
}


def team_line(row: dict[str, Any], table: str) -> str:
    """The team a record is assigned to, or the plain statement that none is."""
    number = row.get("number") or ""
    noun = _RECORD_NOUN.get(table, "הבקשה")
    team = row.get("team")
    if team:
        return f"הצוות המשויך ל{noun} {number} הוא {team}."
    return f"ברשומה של {noun[1:]} {number} לא משויך צוות."


def wanted_sections(question: str) -> list[str]:
    return [key for key, (_, pattern) in DETAIL_SECTIONS.items() if pattern.search(question)]


def assess(
    row: dict[str, Any],
    table: str,
    question: str,
    *,
    now: datetime | None = None,
    timezone: str = DEFAULT_DISPLAY_TIMEZONE,
) -> RecordAnswer:
    """What the fields of ``row`` allow to be said about the question asked of it."""
    if CAUSE_QUESTION.search(question) and not OUTCOME_QUESTION.search(question):
        return _assess_cause(row, table)
    if table == CHANGE_TABLE:
        return _assess_change(row, question, now=now, timezone=timezone)
    if table in (INCIDENT_TABLE, PROBLEM_TABLE):
        return _assess_ticket(row, table, question, timezone=timezone)
    return RecordAnswer("")


def _assess_change(
    row: dict[str, Any], question: str, *, now: datetime | None, timezone: str
) -> RecordAnswer:
    number = row.get("number") or ""
    code = row.get("state")
    label = state_label(CHANGE_TABLE, code)
    quoted = f"'{label}'" if label else "שלא ידוע"
    start = _moment(row.get("actual_start"))
    end = _moment(row.get("actual_end"))
    planned_end = _moment(row.get("planned_end"))
    notes: list[str] = []

    if code in _BEFORE_EXECUTION:
        status_line = f"הסטטוס של הפעילות הוא {quoted}" + (
            ", כלומר היא אושרה ועדיין לא התחילה" if code == -3 else ", כלומר היא עדיין לא בוצעה"
        )
    elif code == _EXECUTING:
        status_line = f"הסטטוס של הפעילות הוא {quoted}: היא בביצוע כעת ואין עדיין תוצאה"
    elif code == _FINISHED:
        status_line = f"הסטטוס של הפעילות הוא {quoted}"
    elif code == _CANCELLED:
        status_line = f"הסטטוס של הפעילות הוא {quoted}: היא בוטלה ולא בוצעה"
    else:
        status_line = f"הסטטוס של הפעילות הוא {quoted}"

    if code in _BEFORE_EXECUTION and start is not None:
        started = format_moment(start, timezone)
        notes.append(
            f"שימו לב: מתועדת התחלה בפועל ב-{started} אף שהסטטוס הוא {quoted}. "
            "הנתונים אינם עקביים, ולכן אינם מוכיחים שהפעילות בוצעה."
        )
    if start is not None and end is not None and end < start:
        notes.append(
            f"שימו לב: הסיום בפועל ({format_moment(end, timezone)}) מוקדם מההתחלה בפועל "
            f"({format_moment(start, timezone)}). הנתונים אינם עקביים."
        )
    if code == _FINISHED and end is None:
        notes.append("לא תועד סיום בפועל.")
    if (
        code in _BEFORE_EXECUTION
        and start is None
        and planned_end is not None
        and now is not None
        and planned_end < now
    ):
        notes.append(
            f"החלון המתוכנן הסתיים ב-{format_moment(planned_end, timezone)} ולא תועדה התחלה בפועל."
        )

    if WHEN_QUESTION.search(question) and not OUTCOME_QUESTION.search(question.replace("מתי", "")):
        if end is not None:
            direct = f"סיום בפועל שתועד לפעילות {number}: {format_moment(end, timezone)}."
        else:
            direct = f"לא תועד סיום בפועל לפעילות {number}. {status_line}."
        return RecordAnswer(direct, tuple(notes))

    if WHO_QUESTION.search(question):
        team = row.get("team")
        direct = (
            f"בנתונים אין תיעוד של מי ביצע בפועל את הפעילות {number}"
            + (f"; הצוות המשויך אליה הוא {team}" if team else "")
            + f". {status_line}."
        )
        return RecordAnswer(direct, tuple(notes))

    if code == _FINISHED:
        direct = (
            f"אי אפשר לקבוע מהנתונים אם הפעילות {number} הצליחה: {status_line}, "
            "אבל תוצאת הביצוע אינה מתועדת. " + OUTCOME_FIELD_NOTE
        )
    elif code == _CANCELLED:
        direct = f"הפעילות {number} לא בוצעה. {status_line}."
    else:
        direct = (
            f"אי אפשר לקבוע שהפעילות {number} בוצעה בהצלחה: {status_line}. " + OUTCOME_FIELD_NOTE
        )
    return RecordAnswer(direct, tuple(notes))


def _assess_cause(row: dict[str, Any], table: str) -> RecordAnswer:
    """What the record says caused it - from the field that holds a cause, or the plain absence.

    Only a Problem has such a field in the mirror (``cause_notes``). It is empty on most
    records, and an empty field is an answer: the cause was not written down, which is not
    the same as there being none, and the title is never read as one.
    """
    number = row.get("number") or ""
    noun = _RECORD_NOUN.get(table, "הרשומה")
    if table != PROBLEM_TABLE:
        return RecordAnswer(
            f"במראה של CloudVision אין שדה שמתעד סיבה ל{noun[1:]} {number}, "
            "ולכן אי אפשר לקבוע זאת מהנתונים."
        )
    cause = str(row.get("cause") or "").strip()
    if cause:
        return RecordAnswer(f"הסיבה שנרשמה בשדה הסיבה של {noun} {number}: {cause}")
    return RecordAnswer(
        f"בשדה הסיבה של {noun} {number} לא תועדה סיבה, ולכן אי אפשר לקבוע מהנתונים מה גרם לה."
    )


def relation_note(rows: list[dict[str, Any]]) -> str:
    """What can honestly be said about a link between the named records.

    The mirror holds no column that joins a change to a problem, a ticket to a problem or
    either to the other, so no record can be said to be related to another by the data. What
    the records do share - the service - is said as exactly that, and as no proof.
    """
    note = (
        "לא נמצא קשר מפורש בין הרשומות: במראה של CloudVision אין שדה או רשומה שמקשרים בין "
        "פעילויות, טיקטים ותקלות, ולכן אי אפשר לאמת מהנתונים קשר ישיר ביניהן."
    )
    services = list(dict.fromkeys(str(row["service"]) for row in rows if row.get("service")))
    if len(rows) >= 2 and len(services) == 1:
        note += (
            f" שתי הרשומות משויכות לאותו שירות ({services[0]}), אבל זו התאמה בשירות בלבד "
            "ואינה מוכיחה קשר."
        )
    elif len(services) > 1:
        note += f" הרשומות משויכות לשירותים שונים: {', '.join(services)}."
    return note


def _assess_ticket(
    row: dict[str, Any], table: str, question: str, *, timezone: str
) -> RecordAnswer:
    number = row.get("number") or ""
    label = state_label(table, row.get("state"))
    resolved = format_moment(row.get("resolved_at"), timezone)
    noun, solved, still_open = (
        ("הטיקט", "נפתר", "פתוח") if table == INCIDENT_TABLE else ("התקלה", "נפתרה", "פתוחה")
    )
    if resolved:
        direct = f"{noun} {number} {solved}: הסטטוס הוא '{label}' ונרשם מועד פתרון {resolved}."
    elif row.get("active") is False:
        direct = f"{noun} {number} סגור לפי הסטטוס '{label}', אך לא נרשם מועד פתרון."
    else:
        direct = f"{noun} {number} עדיין {still_open} לפי הסטטוס '{label}', ולא נרשם מועד פתרון."
    return RecordAnswer(direct)


# -- one field of the record ----------------------------------------------------------------------
#
# "מתי היא אמורה להתחיל?", "באיזה שירות?", "מה המהות?": a question about one field of the record in
# focus is answered *with that field* - the line first, the card after it - and not with the card
# alone, in which the reader has to find the answer. Every line is read from a field of the row, in
# the product's words; a field the record does not hold is said not to be there.

_TIME_ASK = re.compile(r"(?:מתי|באיזה\s+(?:תאריך|שעה|יום)|חלון|מועד|תאריך|שעה)")
#: What says the question is about the *plan* (a window the activity is meant to run in), not about
#: what happened: "אמורה", "מתוכננת", "צפויה", "להתחיל", "להסתיים", "חלון".
_PLANNED_CUE = re.compile(
    r"(?:אמור(?:ה|ים|ות)?|מתוכנ(?:ן|נת|נים|נות)|צפוי(?:ה|ים|ות)?|מתוזמנ(?:ת|ן)|תוכנ(?:ן|נה)|"
    r"מתחיל(?:ה|ים)?|מסתיימ(?:ת|ים)|מסתיים|להתחיל|להסתיים|לסיים|להתבצע|חלון)"
)
_START_WORDS = re.compile(r"(?:להתחיל|מתחיל(?:ה|ים)?|התחלה|תחילה|פתיחה)")
_END_WORDS = re.compile(r"(?:להסתיים|לסיים|מסתיימ(?:ת|ים)|מסתיים|סיום|סגירה)")
_ACTUAL_CUE = re.compile(r"בפועל")
_LENGTH_ASK = re.compile(r"(?:כמה\s+(?:זמן|שעות|ימים|דקות)|משך)")
_SERVICE_ASK = re.compile(
    r"(?:(?:באיזה|איזה|לאיזה|מה)\s+ה?שירות|שירות\s+ה?(?:פעילות|טיקט|תקלה|בקשה))"
)
_KIND_ASK = re.compile(r"(?:(?:מה|איזה|איזו)\s+ה?(?:סוג|מהות)|ה?מהות|סוג\s+ה?פעילות)")
_STATUS_ASK = re.compile(r"(?:מה|באיזה|איזה)\s+ה?(?:סטטוס|מצב|שלב)")
_UPDATED_ASK = re.compile(r"(?:מתי\s+עודכנ|עדכון\s+אחרון|עודכנ[הו]\s+לאחרונה|ה?עדכון\s+האחרון)")
_DESCRIPTION_ASK = re.compile(
    r"(?:(?:מה|תן\s+לי\s+את|הצג\s+את)\s+ה?(?:תיאור|פירוט)|תאר\s+(?:לי\s+)?את)"
)


def _length_text(start: datetime, end: datetime) -> str:
    """How long a window is, in the words a person says it: "יום ו-4 שעות", "שעתיים"."""
    minutes = int((end - start).total_seconds() // 60)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    parts: list[str] = []
    if days:
        parts.append("יום" if days == 1 else f"{days} ימים")
    if hours:
        parts.append("שעה" if hours == 1 else "שעתיים" if hours == 2 else f"{hours} שעות")
    if mins and not days:
        parts.append("דקה" if mins == 1 else f"{mins} דקות")
    return " ו-".join(parts) if parts else "פחות מדקה"


def _planned_line(row: dict[str, Any], question: str, timezone: str) -> str:
    """The window an activity is planned to run in, or the plain statement that none was set."""
    number = row.get("number") or ""
    start = format_moment(row.get("planned_start"), timezone)
    end = format_moment(row.get("planned_end"), timezone)
    wants_start = bool(_START_WORDS.search(question))
    wants_end = bool(_END_WORDS.search(question))
    if wants_start == wants_end:
        wants_start = wants_end = True
    if wants_start and wants_end:
        if start and end:
            return f"הפעילות {number} מתוכננת להתחיל ב-{start} ולהסתיים ב-{end}."
        if start:
            return f"הפעילות {number} מתוכננת להתחיל ב-{start}; לא נקבע לה מועד סיום מתוכנן."
        if end:
            return f"הפעילות {number} מתוכננת להסתיים ב-{end}; לא נקבע לה מועד התחלה מתוכנן."
        return f"לפעילות {number} לא נקבע חלון מתוכנן."
    if wants_start:
        return (
            f"הפעילות {number} מתוכננת להתחיל ב-{start}."
            if start
            else f"לפעילות {number} לא נקבע מועד התחלה מתוכנן."
        )
    return (
        f"הפעילות {number} מתוכננת להסתיים ב-{end}."
        if end
        else f"לפעילות {number} לא נקבע מועד סיום מתוכנן."
    )


def field_lines(row: dict[str, Any], table: str, question: str, *, timezone: str) -> list[str]:
    """The lines that answer a question about one field of the record, each from its own field.

    The planned window and its length (an activity), the service, the nature (an activity), the
    status, when the record was last updated and its description. A question that asks for none of
    them gets none, and the card says the rest.
    """
    number = row.get("number") or ""
    noun = _RECORD_NOUN.get(table, "הבקשה")
    lines: list[str] = []

    if (
        table == CHANGE_TABLE
        and _TIME_ASK.search(question)
        and _PLANNED_CUE.search(question)
        and not _ACTUAL_CUE.search(question)
    ):
        lines.append(_planned_line(row, question, timezone))
    if table == CHANGE_TABLE and _LENGTH_ASK.search(question):
        start, end = _moment(row.get("planned_start")), _moment(row.get("planned_end"))
        if start is not None and end is not None and end >= start:
            lines.append(
                f"החלון המתוכנן של הפעילות {number} נמשך {_length_text(start, end)}: "
                f"מ-{format_moment(start, timezone)} עד {format_moment(end, timezone)}."
            )
        else:
            lines.append(f"לפעילות {number} לא נקבע חלון מתוכנן, ולכן אין לה משך מתוכנן.")
    if _SERVICE_ASK.search(question):
        service = str(row.get("service") or "").strip()
        lines.append(
            f"השירות של {noun} {number} הוא {service}."
            if service
            else f"ברשומה של {noun[1:]} {number} לא משויך שירות."
        )
    if table == CHANGE_TABLE and _KIND_ASK.search(question):
        nature = str(row.get("change_type") or "").strip()
        lines.append(
            f"המהות (סוג הפעילות) של {number} היא '{nature}'."
            if nature
            else f"ברשומה של פעילות {number} לא מתועדת מהות."
        )
    if _STATUS_ASK.search(question):
        word = row.get("state_label") or state_label(table, row.get("state"))
        code = row.get("state")
        if word:
            lines.append(f"הסטטוס של {noun} {number} הוא '{word}'.")
        elif code not in (None, ""):
            lines.append(
                f"הסטטוס של {noun} {number} הוא {code}, ואין לו מילה מוכרת בסולם הסטטוסים."
            )
        else:
            lines.append(f"ברשומה של {noun[1:]} {number} לא מתועד סטטוס.")
    if _UPDATED_ASK.search(question):
        updated = format_moment(row.get("sys_updated_on"), timezone)
        verb = "עודכן" if table == INCIDENT_TABLE else "עודכנה"
        lines.append(
            f"{noun} {number} {verb} לאחרונה ב-ServiceNow ב-{updated}."
            if updated
            else f"ברשומה של {noun[1:]} {number} לא מתועד מועד עדכון."
        )
    if _DESCRIPTION_ASK.search(question):
        description = str(row.get("description") or "").strip()
        lines.append(
            f"התיאור של {noun} {number}: {description}"
            if description
            else f"ל{noun[1:]} {number} לא נכתב תיאור."
        )
    return lines


# -- the related tables ---------------------------------------------------------------------


def _display(values: dict[str, Any], key: str) -> str:
    cell = values.get(key)
    if isinstance(cell, dict):
        cell = cell.get("display_value") or cell.get("value")
    return " ".join(str(cell).split()) if cell not in (None, "") else ""


def _order(values: dict[str, Any]) -> int:
    try:
        return int(_display(values, "u_order") or 0)
    except ValueError:
        return 0


def child_rows(
    session: Session, activity_sys_id: str, sections: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """The still-present rows of the requested sections of one activity, in step order."""
    rows = session.execute(
        select(ActivityChildRow.section_key, ActivityChildRow.values).where(
            ActivityChildRow.activity_sys_id == activity_sys_id,
            ActivityChildRow.section_key.in_(sections),
            ActivityChildRow.missing_at.is_(None),
        )
    ).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for section, values in rows:
        grouped.setdefault(section, []).append(values or {})
    for items in grouped.values():
        items.sort(key=_order)
    return grouped


def render_sections(grouped: dict[str, list[dict[str, Any]]], number: str) -> list[str]:
    """The requested related rows of a plan, as plain lines."""
    lines: list[str] = []
    for key, (title, _) in DETAIL_SECTIONS.items():
        items = grouped.get(key)
        if not items:
            continue
        lines.append(f"{title} ({number}):")
        for index, values in enumerate(items, start=1):
            if key in ("execution", "rollback"):
                subject = _display(values, "u_subject")
                duration = _display(values, "u_duration")
                action = _display(values, "u_action_perform")
                owner = _display(values, "u_operating_factor")
                head = f"{index}. {subject}" + (f" ({duration})" if duration else "")
                tail = " · ".join(
                    part for part in (f"אחראי: {owner}" if owner else "", action) if part
                )
                lines.append(head + (f" - {tail}" if tail else ""))
            elif key == "preparations":
                action = _display(values, "u_change_action")
                comment = _display(values, "u_comments") or _display(values, "u_coments")
                owner = _display(values, "u_operating_factor")
                lines.append(
                    f"{index}. {action}"
                    + (f" · אחראי: {owner}" if owner else "")
                    + (f" - {comment}" if comment else "")
                )
            elif key == "risk":
                risk = _display(values, "u_risk")
                level = _display(values, "u_level_risk")
                response = _display(values, "u_cases_responses")
                mitigation = _display(values, "u_reduced_reasonability")
                lines.append(
                    f"{index}. {risk}"
                    + (f" (רמת סיכון {level})" if level else "")
                    + (f" - תגובה: {response}" if response else "")
                    + (f" - הפחתה: {mitigation}" if mitigation else "")
                )
            else:
                role = _display(values, "u_role")
                # A participant is named by the text `u_name` (the owner, 2026-11-07); a row read
                # before the table dropped its `u_user` reference still carries that display name.
                person = _display(values, "u_name") or _display(values, "u_user")
                lines.append(f"{index}. {role}: {person}".rstrip(": "))
    total = grouped.get("rollback_total")
    if total:
        duration = _display(total[0], "u_duration_roll_back")
        if duration:
            lines.append(f"סך זמן החזרה לאחור המתוכנן: {duration}.")
    return lines


def details_evidence(
    session: Session, row: dict[str, Any], question: str, *, start: int
) -> tuple[RecordEvidence | None, list[str]]:
    """The related-table rows the question asks about, and the evidence that carries them."""
    sections = wanted_sections(question)
    if not sections or not row.get("sys_id"):
        return None, []
    grouped = child_rows(session, row["sys_id"], [*sections, "rollback_total"])
    lines = render_sections(grouped, row.get("number") or "")
    if not lines:
        return None, [
            "בטבלאות הקשורות של הפעילות לא נמצאו שורות לחלק שביקשת - "
            "ייתכן שלא הוזנו, או שעדיין לא נאספו."
        ]
    evidence = RecordEvidence(
        evidence_id=f"S{start}",
        evidence_type=EXACT_RECORD,
        source_kind="servicenow",
        source_table="activity_child_rows",
        source_identity=row["sys_id"],
        source_reference=row.get("number"),
        title=row.get("short_description"),
        metadata={"sections": sections},
        excerpts=["\n".join(lines)],
    )
    return evidence, lines


__all__ = [
    "CAUSE_QUESTION",
    "DETAIL_SECTIONS",
    "OUTCOME_FIELD_NOTE",
    "OUTCOME_QUESTION",
    "RELATION_QUESTION",
    "RecordAnswer",
    "asks_about_outcome",
    "asks_about_record",
    "asks_cause",
    "asks_relation",
    "asks_when",
    "assess",
    "details_evidence",
    "relation_note",
    "render_sections",
    "wanted_sections",
]
