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

**For a question that asks for records, this *is* the answer.** A model asked to
rephrase a count added nothing the sentence below does not say, and on a measured
set of questions it sometimes contradicted the number it was handed, printed a
state code, or drifted into another script. The renderer therefore states what was
counted, over which population, in which window and on which clock - the things a
reader needs in order to trust a number - and the model is reserved for narrative.

Labels come from the definitions that already exist - the Phase 07 change-type
seed, the Phase 02 change-state constants - so a rendered grouping cannot
disagree with the vocabulary the planner accepted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant import query_compiler, query_ir, record_tables
from app.services.assistant.domain import ENTITY_NOUNS, ENTITY_SINGULARS
from app.services.assistant.plans import (
    NAME_FIELD,
    NUMBER_FIELD,
    AverageField,
    GroupDimension,
    Lifecycle,
    NameMatch,
    NameMode,
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.record_tables import has_started, state_ladder
from app.services.assistant.structured_queries import StructuredFact
from app.services.search.knowledge_builders import OPERATIONAL_STATUS_LABELS

#: What each dataset is called back to the user, read from the domain handbook.
#:
#: The shared domain mapping matches dashboard language: Change is "פעילות",
#: incidents are "טיקטים" and problems are "תקלות". Planning and rendering use one
#: mapping.
TABLE_NOUNS: dict[str, str] = ENTITY_NOUNS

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
    GroupDimension.CHANGE_TYPE: "מהות הפעילות",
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

#: The zone dates are shown in when the caller does not name one.
DEFAULT_DISPLAY_TIMEZONE = "Asia/Jerusalem"

#: Grammatical gender of each dataset's noun, for "נמצאה" / "נמצא" and for the
#: adjectives that follow it ("פתוחות" / "פתוחים").
_FEMININE = {CHANGE_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE}

_MENTION_NOTE = (
    "שימו לב: זו התאמה לפי אזכור בשדות התוכן, לא הוכחה לשיוך מובנה לשירות; "
    "ייתכנו רשומות רלוונטיות שאינן מזכירות אותו."
)

_SYNCED_NOTE = (
    "הנתונים משקפים את ServiceNow נכון לסנכרון האחרון ל־CloudVision, ואינם ניטור בזמן אמת."
)


def _ladder(table: str) -> dict[int, str]:
    """The state words of a table: the change's own ladder, and the live profile's for the rest.

    Read each time, not at import: the registry decides (the company's Problem 101 and 102 are
    both "בתחקור"), and a request now has its six states. The one definition is
    ``record_tables.state_ladder``, which the table under the sentence reads too.
    """
    return state_ladder(table)


#: What was done to the records in a window, where the clock has a plain word for it. An
#: activity's clock has none ("התחלה בפועל, ובהיעדרה מתוכננת"), so it is left out of the sentence.
_AXIS_VERBS: dict[str, str] = {
    TimeAxis.CREATED: "שנפתחו",
    TimeAxis.UPDATED: "שעודכנו",
}

#: A time window in the words people use for it, keyed by the label the planner gave it.
_WINDOW_PHRASES: dict[str, str] = {
    "7 הימים האחרונים": "בשבוע האחרון",
    "30 הימים האחרונים": "בחודש האחרון",
    "365 הימים האחרונים": "בשנה האחרונה",
    "היום": "היום",
    "אתמול": "אתמול",
    "השבוע": "השבוע",
    "החודש": "החודש",
    "מתחילת השבוע": "מתחילת השבוע",
    "מתחילת החודש": "מתחילת החודש",
    "השבוע הקודם": "בשבוע הקודם",
    "החודש הקודם": "בחודש הקודם",
    "השבוע הבא": "בשבוע הבא",
    "החודש הבא": "בחודש הבא",
    "מחר": "מחר",
    "מחרתיים": "מחרתיים",
    "שעתיים האחרונות": "בשעתיים האחרונות",
}

_COUNTED_WINDOW = re.compile(r"^(\d+) (\S+) (האחרונים|האחרונות|הקרובים|הקרובות)$")
_NAMED_MONTH_WINDOW = re.compile(r"^חודש (\S+)(?: (\d{4}))?$")
_RECENT_WINDOW = re.compile(r"^לאחרונה \((\d+) ימים אחרונים\)$")
_MONTH_SPAN_WINDOW = re.compile(r"^(.+) עד (.+)$")
_ISO_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$")

#: A day named by its weekday, as the planner's label writes it: "יום שלישי 2026-10-27", "שבת
#: 2026-10-31". The windows built from weekdays ("משלישי שעבר עד היום") are said with the weekday
#: and the date together, so a reader can check at once which day was meant.
_WEEKDAY_DAY_TEXT = r"((?:יום (?:ראשון|שני|שלישי|רביעי|חמישי|שישי)|שבת)) (\d{4}-\d{2}-\d{2})"
_WEEKDAY_DAY = re.compile(rf"^{_WEEKDAY_DAY_TEXT}$")
_WEEKDAY_SINCE = re.compile(rf"^מאז {_WEEKDAY_DAY_TEXT}$")
_WEEKDAY_UNTIL = re.compile(rf"^עד {_WEEKDAY_DAY_TEXT}$")
_WEEKDAY_RANGE = re.compile(rf"^{_WEEKDAY_DAY_TEXT}\.\.{_WEEKDAY_DAY_TEXT}$")

_HEX_ID = re.compile(r"^[0-9a-f]{32}$")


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
        parts.append("יום אחד" if days == 1 else f"{days} ימים")
    if hours:
        parts.append("שעה אחת" if hours == 1 else f"{hours} שעות")
    if minutes or not parts:
        parts.append("דקה אחת" if minutes == 1 else f"{minutes} דקות")
    if len(parts) == 1:
        return sign + parts[0]
    # "ו-25 דקות" with a numeral, "ודקה אחת" with a word.
    last = parts[-1]
    joiner = "ו-" if last[0].isdigit() else "ו"
    return f"{sign}{', '.join(parts[:-1])} {joiner}{last}"


def _group_key(dimension: GroupDimension | None, key: str, table: str) -> str:
    """A grouping key as a label where one exists, and untouched where none does.

    ``TEAM`` and ``CUSTOMER`` group by ServiceNow reference sys_ids on three of
    the four tables, and CloudVision holds no mapping for a customer at all, so
    those identities are shown as themselves rather than guessed at.
    """
    if not key:
        return "ללא סטטוס" if dimension is GroupDimension.STATE else "(ללא ערך)"
    if dimension is GroupDimension.STATE:
        try:
            # A state the profile has no word for is said as the number it is, "מצב 7": the same
            # words the chip under a table carries (``record_tables.status_groups``).
            return _ladder(table).get(int(key)) or f"מצב {int(key)}"
        except ValueError:
            return key
    if dimension is GroupDimension.CHANGE_TYPE:
        return _CHANGE_TYPE_HEBREW.get(key, key)
    return key


def _by_state_label(table: str, groups: dict[str, Any], *, blank: str) -> dict[str, int]:
    """A breakdown by state, with the states that share a word counted once.

    The company's Problem 101 (Open) and 102 (Investigating) are both "בתחקור": a reader is told
    one number for it, not two lines with the same name. The stored states stay as they are -
    this is only how the breakdown is said. A state with no word keeps its number, and a missing
    one is ``blank``.
    """
    merged: dict[str, int] = {}
    for key, count in groups.items():
        label = _group_key(GroupDimension.STATE, str(key), table) if str(key) else blank
        merged[label] = merged.get(label, 0) + int(count)
    return merged


def state_label(table: str, state: Any) -> str:
    """The word the product uses for a state code, or nothing when there is no ladder."""
    if state is None or state == "":
        return ""
    try:
        return _ladder(table).get(int(state), "")
    except (TypeError, ValueError):
        return ""


def _dimension_of(fact: StructuredFact) -> GroupDimension | None:
    try:
        return GroupDimension(fact.unit) if fact.unit else None
    except ValueError:
        return None


def _average_field_of(fact: StructuredFact) -> AverageField | None:
    try:
        return AverageField(fact.unit) if fact.unit else None
    except ValueError:
        return None


# -- dates --------------------------------------------------------------------------------------


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - an unknown zone must not break an answer
        return ZoneInfo(DEFAULT_DISPLAY_TIMEZONE)


def _local(value: Any, timezone: str) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(_zone(timezone))


def format_moment(value: Any, timezone: str = DEFAULT_DISPLAY_TIMEZONE) -> str:
    """``dd/mm/yyyy HH:MM`` in the product's zone, or empty when there is no date."""
    moment = _local(value, timezone)
    return moment.strftime("%d/%m/%Y %H:%M") if moment else ""


def format_day(value: Any, timezone: str = DEFAULT_DISPLAY_TIMEZONE) -> str:
    moment = _local(value, timezone)
    return moment.strftime("%d/%m/%Y") if moment else ""


def _day_label(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}/{month}/{year}"


def _labelled_window(label: str) -> str:
    """The planner's label for a window, said the way a person says it ("בשבוע האחרון")."""
    if label in _WINDOW_PHRASES:
        return _WINDOW_PHRASES[label]
    if counted := _COUNTED_WINDOW.match(label):
        count, unit, adjective = counted.groups()
        return f"ב-{count} {unit} {adjective}"
    if month := _NAMED_MONTH_WINDOW.match(label):
        name, year = month.groups()
        return f"ב{name} {year}" if year else f"ב{name}"
    if recent := _RECENT_WINDOW.match(label):
        return f"ב-{recent.group(1)} הימים האחרונים"
    if hours := _HOURS_WINDOW.match(label):
        day, first, last = hours.groups()
        return f"{_labelled_window(day)} בין {first} ל-{last}"
    if (weekday := _WEEKDAY_DAY.match(label)) is not None:
        return f"ב{weekday.group(1)} {_day_label(weekday.group(2))}"
    if (weekday := _WEEKDAY_SINCE.match(label)) is not None:
        # From that day through now, said with both ends like "מ-17/10 ועד היום".
        return f"מ{weekday.group(1)} {_day_label(weekday.group(2))} ועד היום"
    if (weekday := _WEEKDAY_UNTIL.match(label)) is not None:
        return f"עד {weekday.group(1)} {_day_label(weekday.group(2))}"
    if (weekdays := _WEEKDAY_RANGE.match(label)) is not None:
        first_name, first_day, last_name, last_day = weekdays.groups()
        return f"מ{first_name} {_day_label(first_day)} ועד {last_name} {_day_label(last_day)}"
    if _ISO_DAY.match(label):
        return f"ב-{_day_label(label)}"
    if (days := _ISO_RANGE.match(label)) is not None:
        first, last = days.groups()
        return f"בין {_day_label(first)} ל-{_day_label(last)}"
    if label.startswith("מאז ") and _ISO_DAY.match(label[len("מאז ") :]):
        # "From 17.10": that day and every day after it, up to now. Said with both ends, so a reader
        # can see at once that it is a span and not the one day.
        return f"מ-{_day_label(label[len('מאז ') :])} ועד היום"
    if label.startswith("עד ") and _ISO_DAY.match(label[len("עד ") :]):
        return f"עד {_day_label(label[len('עד ') :])}"
    if span := _MONTH_SPAN_WINDOW.match(label):
        return f"מ{span.group(1)} עד {span.group(2)}"
    return f"בטווח {label}"


#: A window of hours: "היום 22:00–02:00", "מחר 08:00–10:00", "2026-10-20 08:00–10:00".
_HOURS_WINDOW = re.compile(r"^(.+) (\d{2}:\d{2})–(\d{2}:\d{2})$")

#: Said after a window that asked for what was *active during* it, so a reader is told the
#: population includes what began before the window and carried on into it.
_OVERLAP_NOTE = " (כולל מה שהתחיל לפני כן והיה עדיין פעיל בטווח)"


def _window_text(fact: StructuredFact, timezone: str) -> str:
    """The window that was applied, as a phrase with no leading space ("בשבוע האחרון")."""
    window = fact.time_range
    if window is None:
        return ""
    text = _window_words(window, timezone)
    return f"{text}{_OVERLAP_NOTE}" if text and window.axis is TimeAxis.OVERLAP else text


def _window_words(window: TimeRange, timezone: str) -> str:
    if window.label:
        return _labelled_window(window.label)
    start = _local(window.start, timezone)
    end = _local(window.end, timezone)
    if start is None or end is None:
        return ""
    # Ends are exclusive. A window that ends at local midnight is shown through the
    # previous day, which is how a person would write it.
    shown_end = (
        end - timedelta(minutes=1) if end > start and end.hour == 0 and end.minute == 0 else end
    )
    first, last = start.strftime("%d/%m/%Y"), shown_end.strftime("%d/%m/%Y")
    return f"ב-{first}" if first == last else f"בין {first} ל-{last}"


def _window_phrase(fact: StructuredFact, timezone: str) -> str:
    """The window that was applied, in the words people use, led by a space."""
    text = _window_text(fact, timezone)
    return f" {text}" if text else ""


# -- the population a number describes -------------------------------------------------------


def display_names(values: tuple[str, ...]) -> list[str]:
    """The readable names among a filter's identities (a sys_id is not one)."""
    return [value for value in values if value and not _HEX_ID.match(value)]


def _adjective(table: str, plural: bool, *, closed: bool) -> str:
    feminine = table in _FEMININE
    base = "סגור" if closed else "פתוח"
    if plural:
        return base + ("ות" if feminine else "ים")
    return base + ("ה" if feminine else "")


def _names_phrase(table: str, names: tuple[NameMatch, ...], *, plural: bool) -> str:
    """What a question said about the records' names, as it is said back.

    For example "ששמן מתחיל ב'החלפת צומת'", or "שמספרן מתחיל ב'RITM'" when it was the number.

    The name is the subject, so "שמן" agrees with the records (שמה, שמו, שמן, שמם) and the verb with
    the name, which is masculine singular whatever the records are. "או" keeps the subject:
    "ששמם מתחיל ב'X' או ב'Y'".
    """
    feminine = table in _FEMININE
    owners = {
        NAME_FIELD: ("ששמן" if feminine else "ששמם")
        if plural
        else ("ששמה" if feminine else "ששמו"),
        NUMBER_FIELD: (
            ("שמספרן" if feminine else "שמספרם") if plural else ("שמספרה" if feminine else "שמספרו")
        ),
    }
    said = ""
    previous: NameMatch | None = None
    for match in names:
        quoted = f"'{match.term}'"
        if match.mode is NameMode.STARTS:
            core, object_only = f"מתחיל ב{quoted}", f"ב{quoted}"
        elif match.mode is NameMode.ENDS:
            core, object_only = f"נגמר ב{quoted}", f"ב{quoted}"
        elif match.mode is NameMode.CONTAINS:
            core, object_only = f"מכיל את {quoted}", quoted
        else:
            core = quoted if match.negate else f"הוא {quoted}"
            object_only = quoted
        predicate = f"אינו {core}" if match.negate else core
        joiner = " או " if match.or_previous else " ו"
        if previous is None:
            said = f"{owners[match.field]} {predicate}"
        elif match.field != previous.field:
            said += f"{joiner}{owners[match.field]} {predicate}"
        elif match.or_previous and (match.mode, match.negate) == (previous.mode, previous.negate):
            # "מתחיל ב'X' או ב'Y'": the verb is said once.
            said += f"{joiner}{object_only}"
        else:
            said += f"{joiner}{predicate}"
        previous = match
    return said


def _conditions(table: str, where: tuple[query_ir.Node, ...]) -> str:
    """The typed conditions a question carried, in the words of the registry's labels."""
    said: list[str] = []
    for node in where:
        try:
            said.append(query_compiler.describe(table, node))
        except (KeyError, query_ir.QueryError):
            # A condition that no longer reads against this table is still part of the question;
            # it is shown as it is stored rather than left out of the sentence.
            said.append(str(node.as_dict()))
    return " וגם ".join(said)


def _scope(fact: StructuredFact, *, plural: bool = True, definite: bool = False) -> str:
    """Who and what a count is about, beyond the dataset: service, team, state, openness.

    ``definite`` is for a noun that already has its article ("הטיקטים"): the adjective that
    follows it takes one too ("הפתוחים").
    """
    filters = fact.filters
    parts: list[str] = []
    services = display_names(filters.services)
    if services:
        parts.append(f"בשירות {services[0]}")
    teams = display_names(filters.teams)
    if teams:
        parts.append(f"של צוות {teams[0]}")
    if filters.states:
        ladder = _ladder(fact.table)
        labels = [ladder.get(code, str(code)) for code in filters.states]
        parts.append("במצב " + " או ".join(f"'{label}'" for label in labels))
    if filters.change_types:
        parts.append("מסוג " + " או ".join(f"'{kind}'" for kind in filters.change_types))
    if filters.text_terms:
        feminine = fact.table in _FEMININE
        if plural:
            verb = "שמזכירות" if feminine else "שמזכירים"
        else:
            verb = "שמזכירה" if feminine else "שמזכיר"
        terms = " או ".join(f"'{term}'" for term in filters.text_terms)
        parts.append(f"{verb} את {terms} בשדות התוכן")
    if filters.names:
        parts.append(_names_phrase(fact.table, filters.names, plural=plural))
    if filters.where:
        parts.append(_conditions(fact.table, filters.where))
    scope = " ".join(parts)
    if filters.lifecycle is not None:
        adjective = _adjective(fact.table, plural, closed=filters.lifecycle is Lifecycle.CLOSED)
        if definite:
            adjective = f"ה{adjective}"
        return f" {adjective}" + (f" {scope}" if scope else "")
    return f" {scope}" if scope else ""


def _freshness_note(fact: StructuredFact, timezone: str) -> str:
    """Why an empty answer is empty, when the source can say.

    "אין תקלות" and "אין ל-CloudVision מידע" are different statements and a bare
    zero reads as the second. The executor attaches the newest record's date on
    exactly the paths that can come back empty, so the sentence is a fact rather
    than an excuse - and it is absent entirely when there is nothing to say.
    """
    if fact.source_newest is None:
        return ""
    # A search by name that finds nothing says nothing about how fresh the source is: the words
    # are what matched nothing, and a date beside them reads as an excuse.
    if fact.filters.names:
        return ""
    return f" הרשומה העדכנית ביותר ב-ServiceNow היא מ-{format_day(fact.source_newest, timezone)}."


def _found(table: str, count: int) -> str:
    noun = _table_noun(table)
    singular = ENTITY_SINGULARS.get(table, noun)
    feminine = table in _FEMININE
    if count == 1:
        return f"נמצאה {singular} אחת" if feminine else f"נמצא {singular} אחד"
    return f"נמצאו {count} {noun}"


def _there_are(table: str, count: int) -> str:
    """The opening of a one-group breakdown: "ישנם 2 טיקטים", "ישנן 2 פעילויות", "יש טיקט אחד"."""
    noun = _table_noun(table)
    singular = ENTITY_SINGULARS.get(table, noun)
    feminine = table in _FEMININE
    if count == 1:
        return f"יש {singular} אחת" if feminine else f"יש {singular} אחד"
    return f"{'ישנן' if feminine else 'ישנם'} {count} {noun}"


def _group_clause(dimension: GroupDimension | None, key: str, table: str) -> str:
    """What a one-group breakdown says about its group: "על סטטוס 'חדש'", "של צוות Data"."""
    label = DIMENSION_NOUNS.get(dimension, "") if dimension is not None else ""  # type: ignore[arg-type]
    if not key:
        return f"ללא {label}" if label else "ללא ערך"
    shown = _group_key(dimension, key, table)
    if dimension is GroupDimension.STATE:
        return f"על סטטוס '{shown}'"
    if dimension is GroupDimension.TEAM:
        return f"של צוות {shown}"
    if dimension is GroupDimension.SERVICE:
        return f"בשירות {shown}"
    if dimension is GroupDimension.CUSTOMER:
        return f"של לקוח {shown}"
    if dimension is GroupDimension.PRIORITY:
        return f"בעדיפות {shown}"
    if dimension is GroupDimension.CHANGE_TYPE:
        return f"מסוג '{shown}'"
    return f"{label} {shown}".strip()


# -- one row of a listing ----------------------------------------------------------------------


def _row_line(
    row: dict[str, Any], fact: StructuredFact, timezone: str, *, with_text: bool = False
) -> str:
    number = row.get("number") or row.get("sys_id") or ""
    description = row.get("short_description") or ""
    pieces = [f"{number}: {description}".rstrip(": ")]
    label = state_label(fact.table, row.get("state"))
    if label:
        pieces.append(f"סטטוס: {label}")
    if fact.table == CHANGE_TABLE:
        # A started activity is placed by when it started; one that has not started by
        # its own status - waiting for approval, waiting to run, cancelled - is placed by
        # its plan, whatever a stray "actual start" field says.
        started = has_started(fact.table, row.get("state"))
        actual = format_moment(row.get("actual_start"), timezone) if started else ""
        planned = format_moment(row.get("planned_start"), timezone)
        if actual:
            pieces.append(f"התחילה בפועל: {actual}")
        elif planned:
            pieces.append(f"תחילה מתוכננת: {planned}")
        if row.get("service") and not display_names(fact.filters.services):
            pieces.append(f"שירות: {row['service']}")
    else:
        opened = format_moment(row.get("opened_at"), timezone)
        if opened:
            pieces.append(f"נפתח: {opened}" if fact.table == INCIDENT_TABLE else f"נפתחה: {opened}")
        if row.get("service") and not display_names(fact.filters.services):
            pieces.append(f"שירות: {row['service']}")
    # What the record says, for the questions that ask what was reported or requested: the
    # title often names the thing and the body names who and why.
    body = str(row.get("description") or "").strip() if with_text else ""
    if body and body != description.strip():
        pieces.append(f"פירוט: {body}")
    return "- " + " · ".join(pieces)


# -- the service catalogue ---------------------------------------------------------------------


def _owner_phrase(fact: StructuredFact) -> str:
    teams = display_names(fact.filters.teams)
    return f" בבעלות צוות {' ו־'.join(teams)}" if teams else ""


def _render_service_count(fact: StructuredFact) -> str:
    count = int(fact.value)
    owner = _owner_phrase(fact)
    if count == 0:
        return f"לא נמצאו שירותים{owner} בקטלוג השירותים של CloudVision."
    noun = "שירות אחד" if count == 1 else f"{count} שירותים"
    verb = "מופיע" if count == 1 else "מופיעים"
    return f"בקטלוג השירותים של CloudVision {verb} {noun}{owner}."


def _render_service_list(fact: StructuredFact) -> str:
    services = list(fact.value or [])
    owner = _owner_phrase(fact)
    if not services:
        return f"לא נמצאו שירותים{owner} בקטלוג השירותים של CloudVision."
    total = max(fact.contributing_count, len(services))
    noun = "שירות אחד" if total == 1 else f"{total} שירותים"
    verb = "נמצא" if total == 1 else "נמצאו"
    lines = [f"בקטלוג השירותים של CloudVision {verb} {noun}{owner}:"]
    for service in services:
        label = f"{service.get('name') or ''}".strip()
        if service.get("number"):
            label += f" ({service['number']})"
        parts = [label]
        if service.get("assignment_group") and not owner:
            parts.append(f"צוות אחראי: {service['assignment_group']}")
        status = OPERATIONAL_STATUS_LABELS.get(service.get("operational_status"))
        if status:
            parts.append(f"סטטוס תפעולי בקטלוג: {status}")
        lines.append("- " + " · ".join(part for part in parts if part))
    if total > len(services):
        lines.append(f"מוצגים {len(services)} מתוך {total}.")
    return "\n".join(lines)


# -- one fact ---------------------------------------------------------------------------------


#: Said when the question asked who reported or requested something. The mirror keeps a
#: user reference for it and no table of users, so a name appears only if it was written in
#: the record's text.
_REQUESTER_NOTE = (
    "שימו לב: במראה של CloudVision נשמר למבקש רק מזהה משתמש ולא שמו, "
    "ולכן שם מופיע כאן רק אם נכתב בטקסט הרשומה."
)


def render_fact(
    fact: StructuredFact,
    *,
    timezone: str = DEFAULT_DISPLAY_TIMEZONE,
    status_question: bool = False,
    owner_question: bool = False,
    content_question: bool = False,
    requester_question: bool = False,
    as_chips: bool = False,
) -> str:
    """One structured fact as a sentence. Formatting only.

    ``content_question`` asks for what the records say and not only which ones there are, so
    each row carries the body of the record beside its title; ``requester_question`` adds the
    one fact about who asked that the mirror cannot give. ``as_chips`` is a breakdown by status
    that sits under a table of records: it is said as the line that introduces the chips and one
    line a status, also when there is only one, because the page draws a chip for each.
    """
    noun = _table_noun(fact.table)

    if fact.operation is StructuredOperation.COUNT_RECORDS:
        count = int(fact.value)
        # Zero is a number the reader is told, not an absence they must infer.
        found = f"נמצאו 0 {noun}" if count == 0 else _found(fact.table, count)
        sentence = f"{found}{_scope(fact, plural=count != 1)}{_window_phrase(fact, timezone)}."
        note = f"\n{_MENTION_NOTE}" if fact.filters.text_terms else ""
        return f"{sentence}{_freshness_note(fact, timezone)}{note}".rstrip()

    if fact.operation is StructuredOperation.SERVICE_COUNT:
        return _render_service_count(fact)

    if fact.operation is StructuredOperation.SERVICE_LIST:
        return _render_service_list(fact)

    if fact.operation is StructuredOperation.SERVICE_LOOKUP:
        services = list(fact.value or [])
        if not services:
            return "השירות לא נמצא בקטלוג השירותים של CloudVision."
        lines: list[str] = []
        for service in services:
            # Only what the catalogue holds. A field it left empty is left out
            # rather than filled in - a service answer that describes the
            # technology instead of this deployment is the failure this path
            # exists to avoid.
            parts = [f"שירות {service.get('name') or ''}".strip()]
            if service.get("number"):
                parts.append(f"מספר בקטלוג: {service['number']}")
            if service.get("assignment_group"):
                parts.append(f"צוות אחראי: {service['assignment_group']}")
            elif owner_question:
                # Asked who owns it, the catalogue's silence is the answer - said, not implied.
                parts.append("צוות אחראי: לא מוגדר בקטלוג")
            status = OPERATIONAL_STATUS_LABELS.get(service.get("operational_status"))
            if status:
                parts.append(f"סטטוס תפעולי בקטלוג: {status}")
            if service.get("short_description"):
                parts.append(f"תיאור בקטלוג: {service['short_description']}")
            lines.append(" · ".join(part for part in parts if part))
        if status_question:
            lines.append(_SYNCED_NOTE)
        return "\n".join(lines)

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
        return (
            f"ממוצע {metric}: {value} (מתוך {fact.contributing_count} {noun}"
            f"{_scope(fact)}{_window_phrase(fact, timezone)})."
        )

    if fact.operation is StructuredOperation.GROUP_COUNT:
        dimension = _dimension_of(fact)
        label = DIMENSION_NOUNS.get(dimension, str(fact.unit or ""))  # type: ignore[arg-type]
        groups: dict[str, Any] = dict(fact.value or {})
        if dimension is GroupDimension.STATE:
            groups = _by_state_label(fact.table, groups, blank="")
        if not groups:
            return (
                f"לא נמצאו {noun}{_scope(fact)}{_window_phrase(fact, timezone)}."
                f"{_freshness_note(fact, timezone)}"
            )
        ordered = sorted(groups.items(), key=lambda item: (-int(item[1]), str(item[0])))
        if len(ordered) == 1 and not as_chips:
            # One group is not a breakdown: "ישנם 2 טיקטים על סטטוס 'חדש' בשבוע האחרון."
            key, count = ordered[0]
            return (
                f"{_there_are(fact.table, int(count))}{_scope(fact, plural=int(count) != 1)} "
                f"{_group_clause(dimension, str(key), fact.table)}{_window_phrase(fact, timezone)}."
            )
        window = fact.time_range
        verb = _AXIS_VERBS.get(str(window.axis), "") if window is not None else ""
        relative = f" {verb}" if verb else ""
        heading = (
            f"נציג את ה{noun}{_scope(fact, definite=True)}{relative}"
            f"{_window_phrase(fact, timezone)} לפי {label}:"
        )
        lines = [heading]
        for key, count in ordered[:MAX_GROUP_ROWS]:
            lines.append(f"- {_group_key(dimension, str(key), fact.table)}: {int(count)}")
        remaining = len(ordered) - MAX_GROUP_ROWS
        if remaining > 0:
            lines.append(f"- ועוד {remaining} ערכים נוספים")
        return "\n".join(lines)

    if fact.operation is StructuredOperation.RECORD_LOOKUP:
        rows = list(fact.value or [])
        if not rows:
            return "הרשומה לא נמצאה בנתונים הקיימים של CloudVision."
        return "\n\n".join(render_record(row, fact.table, timezone) for row in rows)

    # Record lists. The summaries were built by the structured layer; this only
    # lays them out.
    rows = list(fact.value or [])
    if not rows:
        note = f"\n{_MENTION_NOTE}" if fact.filters.text_terms else ""
        return (
            f"לא נמצאו {noun}{_scope(fact)}{_window_phrase(fact, timezone)}."
            f"{_freshness_note(fact, timezone)}{note}"
        )

    return "\n".join(
        [
            f"{_list_opener(fact, timezone)}:",
            *_list_body(
                fact,
                timezone,
                content_question=content_question,
                requester_question=requester_question,
            ),
        ]
    )


def _list_opener(fact: StructuredFact, timezone: str) -> str:
    """The line that presents a table of records, without its colon: "נמצאו 21 בקשות פתוחות".

    **The total, not the length of the page.** A reader shown ten rows cannot tell a complete
    answer from a truncated one, so the sentence says how many there are; the table says which
    page of them it is showing.
    """
    rows = list(fact.value or [])
    total = max(fact.contributing_count, fact.offset + len(rows))
    opener = (
        f"{_found(fact.table, total)}{_scope(fact, plural=total != 1)}"
        f"{_window_phrase(fact, timezone)}"
    )
    if fact.offset > 0:
        opener += f". להלן רשומות {fact.offset + 1}-{fact.offset + len(rows)}"
    return opener


def _list_body(
    fact: StructuredFact,
    timezone: str,
    *,
    content_question: bool = False,
    requester_question: bool = False,
) -> list[str]:
    """The rows of a listing, and the notes that qualify them."""
    lines = [
        _row_line(row, fact, timezone, with_text=content_question) for row in (fact.value or [])
    ]
    if fact.filters.text_terms:
        lines.append(_MENTION_NOTE)
    if requester_question:
        lines.append(_REQUESTER_NOTE)
    return lines


#: "מה מצב הטיקטים של הלקוחות?" - a question that asks for the state of a dataset.
_STATUS_ASKED = re.compile(r"^\s*ו?(?:מה|מהו)\s+(ה?מצב\b.*?)[\s?!.]*$")


def status_lead(question: str) -> str:
    """The line that presents the table for a question about status, in the question's words.

    "מה מצב הטיקטים של הלקוחות?" becomes "מצב הטיקטים של הלקוחות:". Empty when the question is not
    shaped that way, and the table is then presented by the sentence that says how many there are.
    """
    found = _STATUS_ASKED.match(question)
    return f"{found.group(1).strip()}:" if found else ""


def _status_name(table: str, key: str) -> str:
    """A status as the dashboards say it, or as its ServiceNow number where they have no word."""
    if not key:
        return "ללא סטטוס"
    if not key.lstrip("-").isdigit():
        return key  # already a word: a breakdown by state is merged by word before it is said
    return state_label(table, key) or f"מצב {key}"


def _status_summary(fact: StructuredFact) -> str:
    """What follows a table of records: how all of them divide by status, as the chips under it.

    Not "ten of them". The breakdown is over the whole population, which is what a page of ten
    cannot show. It is the line that introduces the statuses and one line a status ("- חדש: 11"),
    the same lines a question about status is answered with and also when there is only one: the
    page draws each as a chip, coloured as the dashboards colour that status, and a click on it
    lists the records that have it. Empty when the fact is not a breakdown by status.
    """
    if _dimension_of(fact) is not GroupDimension.STATE:
        return ""
    groups: dict[str, Any] = _by_state_label(fact.table, dict(fact.value or {}), blank="")
    if not groups:
        return ""
    ordered = sorted(groups.items(), key=lambda item: (-int(item[1]), str(item[0])))
    lines = ["לפי סטטוס:"]
    lines.extend(
        f"- {_status_name(fact.table, str(key))}: {int(count)}"
        for key, count in ordered[:MAX_GROUP_ROWS]
    )
    remaining = len(ordered) - MAX_GROUP_ROWS
    if remaining > 0:
        lines.append(f"- ועוד {remaining} סטטוסים")
    return "\n".join(lines)


def _records_page(
    listing: StructuredFact,
    breakdown: StructuredFact,
    *,
    breakdown_asked: bool,
    lead: str,
    timezone: str,
    content_question: bool,
    requester_question: bool,
) -> str:
    """A table of records the way it is read: the line that presents it, the rows, the summary.

    The rows are the table's own lines: the interface draws them as a table and keeps the
    sentences around it, so the page reads the same with or without one. ``breakdown_asked`` is
    a question about the status of the records, which is answered with the breakdown itself and
    not with a sentence about it.
    """
    if not listing.value:
        return render_fact(listing, timezone=timezone)
    opening = lead if breakdown_asked and lead else f"{_list_opener(listing, timezone)}:"
    lines = [
        opening,
        *_list_body(
            listing,
            timezone,
            content_question=content_question,
            requester_question=requester_question,
        ),
    ]
    summary = (
        render_fact(breakdown, timezone=timezone, as_chips=True)
        if breakdown_asked and breakdown.value
        else _status_summary(breakdown)
    )
    text = "\n".join(lines)
    return f"{text}\n\n{summary}" if summary else text


def render_record(row: dict[str, Any], table: str, timezone: str = DEFAULT_DISPLAY_TIMEZONE) -> str:
    """One record as a short card: identity, state, and the dates with the clock named."""
    singular = ENTITY_SINGULARS.get(table, _table_noun(table))
    number = row.get("number") or row.get("sys_id") or ""
    description = row.get("short_description") or ""
    head = f"{singular} {number}".strip()
    lines = [f"{head} · {description}" if description else head]
    label = state_label(table, row.get("state"))
    first = [f"סטטוס: {label}"] if label else []
    if row.get("service"):
        first.append(f"שירות: {row['service']}")
    if row.get("team"):
        first.append(f"צוות: {row['team']}")
    if row.get("change_type"):
        first.append(f"מהות: {row['change_type']}")
    if first:
        lines.append(" · ".join(first))
    if table == CHANGE_TABLE:
        start, end = row.get("planned_start"), row.get("planned_end")
        if start or end:
            planned = format_moment(start, timezone)
            if end:
                planned += f" – {format_moment(end, timezone)}"
            lines.append(f"חלון מתוכנן: {planned}")
        actual_start = format_moment(row.get("actual_start"), timezone)
        actual_end = format_moment(row.get("actual_end"), timezone)
        lines.append(
            "ביצוע בפועל: "
            + (
                " – ".join(part for part in (actual_start, actual_end) if part)
                if actual_start or actual_end
                else "לא תועדה התחלה בפועל"
            )
        )
    else:
        opened = format_moment(row.get("opened_at"), timezone)
        if opened:
            lines.append(f"נפתחה: {opened}" if table != INCIDENT_TABLE else f"נפתח: {opened}")
        resolved = format_moment(row.get("resolved_at"), timezone)
        if resolved:
            lines.append(f"נפתרה: {resolved}" if table != INCIDENT_TABLE else f"נפתר: {resolved}")
        if table == PROBLEM_TABLE and row.get("cause"):
            lines.append(f"סיבה שנרשמה: {row['cause']}")
    updated = format_moment(row.get("sys_updated_on"), timezone)
    if updated:
        lines.append(
            f"עודכן לאחרונה ב-ServiceNow: {updated}"
            if table == INCIDENT_TABLE
            else f"עודכנה לאחרונה ב-ServiceNow: {updated}"
        )
    return "\n".join(lines)


@dataclass(frozen=True)
class _RecordsPage:
    """The positions of a listing and the breakdown by status of the same records."""

    listing: int
    breakdown: int

    @property
    def first(self) -> int:
        return min(self.listing, self.breakdown)


def _record_pages(facts: list[StructuredFact]) -> dict[int, _RecordsPage]:
    """Which facts are the two halves of one page of records, by position."""
    pages: dict[int, _RecordsPage] = {}
    taken: set[int] = set()
    for position, fact in enumerate(facts):
        if fact.operation is not StructuredOperation.LIST_RECORDS:
            continue
        partner = next(
            (
                other
                for other, candidate in enumerate(facts)
                if other not in taken
                and candidate.operation is StructuredOperation.GROUP_COUNT
                and candidate.table == fact.table
            ),
            None,
        )
        if partner is None:
            continue
        taken.add(partner)
        page = _RecordsPage(listing=position, breakdown=partner)
        pages[position] = page
        pages[partner] = page
    return pages


def render_facts(
    facts: list[StructuredFact],
    *,
    window_label: str = "",
    timezone: str = DEFAULT_DISPLAY_TIMEZONE,
    status_question: bool = False,
    owner_question: bool = False,
    content_question: bool = False,
    requester_question: bool = False,
    question: str = "",
) -> str:
    """Every fact this turn computed, as a deterministic answer.

    The window is stated inside each fact's own sentence, in the words people use for it.
    ``window_label`` is kept for callers that have a window and no fact that carries it.

    A listing and a breakdown by status of the same records are one answer, a page of records:
    the line that presents the table, its rows, and the summary after it. ``question`` is the
    user's own text, which a question about status echoes in that line.
    """
    if not facts:
        return ""
    pages = _record_pages(facts)
    rendered: list[str] = []
    for index, fact in enumerate(facts):
        page = pages.get(index)
        if page is None:
            rendered.append(
                render_fact(
                    fact,
                    timezone=timezone,
                    status_question=status_question,
                    owner_question=owner_question,
                    content_question=content_question,
                    requester_question=requester_question,
                )
            )
        elif page.first == index:
            listing, breakdown = facts[page.listing], facts[page.breakdown]
            rendered.append(
                _records_page(
                    listing,
                    breakdown,
                    breakdown_asked=page.breakdown < page.listing,
                    lead=status_lead(question),
                    timezone=timezone,
                    content_question=content_question,
                    requester_question=requester_question,
                )
            )
    # What was done about the columns a person asked the table to carry: added, there already, none
    # of that kind, or left out for the limit - in the code's words, under the table.
    for fact in facts:
        if fact.operation is StructuredOperation.LIST_RECORDS:
            note = record_tables.column_note(
                fact.table, record_tables.ask_columns(fact.table, question)
            )
            if note:
                rendered.append(note)
    body = "\n\n".join(rendered)
    if window_label and not any(fact.time_range for fact in facts):
        return f"{body}\n\n(טווח זמן שהוחל: {window_label})"
    return body


__all__ = [
    "AVERAGE_NOUNS",
    "DEFAULT_DISPLAY_TIMEZONE",
    "DIMENSION_NOUNS",
    "MAX_GROUP_ROWS",
    "TABLE_NOUNS",
    "display_names",
    "format_day",
    "format_moment",
    "render_fact",
    "render_facts",
    "render_record",
    "state_label",
    "status_lead",
]
