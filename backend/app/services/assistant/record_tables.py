"""The table of records an answer shows: its columns, and the words in its cells.

A question that names activities, tickets, problems or requests is answered with a table of ten
records a page (``rendering.py`` writes the sentence around it; the page draws the table). This
module is the one place that says **what the table is made of**, so the executor that builds a row,
the page that draws it and the knowledge the assistant is taught about it cannot disagree:

* **the columns of each table**, in reading order, each with the row field it shows and the kind of
  cell it is (``RECORD_TABLE_COLUMNS``). They travel with the listing (``columns``), so the page
  does not keep a list of its own and a stored conversation is drawn the way a new one is;
* **the status word** of a row (``status_of`` / ``state_word``): an activity's own ``u_state``
  ladder, and for the other three **the word the Cloud Statistics page of that table says** - the
  stage its rail draws the state at ("נסגר" for a ticket Resolved or Closed, "נפתחה" for a
  request, "נפתר" for a problem Resolved or Closed) - and only for a state no page draws, the
  registry's own word. One function, so a status is the same word, and the same colour, in the
  table, in the sentence under it, in the chips below it, in the dashboards and in the
  assistant's briefing. (``status_groups`` is the breakdown the chips are drawn from.)
* **whether an activity has started** (``has_started``, ``STARTED_STATES``). Only a started
  activity has a *start in fact* or an *end in fact* to show: one that is waiting for approval,
  waiting to run or cancelled is placed by its plan, whatever a stray ``db_actual_start_date``
  says (the ChangeForge rule that the planner's start is the operational start gives a
  not-yet-started activity one). The sentence under the table already said so. The *row* keeps what
  the mirror holds - the answer about a single record needs the stray start to say the data is
  inconsistent - and the *column* says when its cell is shown (``visible_when``), so the page draws
  a dash for an activity that has not started and no one has to re-derive the rule.

* **the columns a person may ask for** (``OPTIONAL_COLUMNS``, ``ask_columns``): "עם עמודה של
  מהות", "הוסף עמודות סיום מתוכנן ועדכון אחרון". A closed catalogue per table - only what the rows
  already carry - at most ``MAX_EXTRA_COLUMNS`` at a time, and every word of the answer about them
  (what was added, what the table has no column for, what the limit left out) is written here and
  not by a model.

A status with no word - a state the registry does not list - keeps its number and is never guessed
into a word (``state_label`` is ``None``): the page shows the number as the number it is.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.models.servicenow import (
    CHANGE_TABLE,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_IMPLEMENT,
    CHANGE_U_STATE_LABELS,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.dashboards.vocabulary import (
    LADDER_PROBLEM,
    LADDER_REQUEST,
    LADDER_TICKET,
    PROBLEM_STAGES,
    REQUEST_STAGES,
    TICKET_STAGES,
    Stage,
    stage_key,
    stage_of,
)
from app.services.servicenow import registry as servicenow_registry
from app.services.servicenow import vocabulary as servicenow_vocabulary

#: The ``u_state`` values in which an activity has begun: in execution, and finished.
STARTED_STATES: frozenset[int] = frozenset({CHANGE_U_STATE_IMPLEMENT, CHANGE_U_STATE_CLOSED})

# -- the kinds of cell ---------------------------------------------------------------------------

#: The record's number, and the way into its ServiceNow form.
NUMBER = "number"
#: What the record is called: the only cell that reads right to left from its start, and the one a
#: name search marks.
NAME = "name"
#: The status word, drawn as a chip.
STATUS = "status"
#: Words: a service, a team, a project.
TEXT = "text"
#: A moment: the day and the hour, in the application's zone.
MOMENT = "moment"

CELL_KINDS: tuple[str, ...] = (NUMBER, NAME, STATUS, TEXT, MOMENT)


@dataclass(frozen=True)
class RecordColumn:
    """One column of a records table.

    ``key`` is what the column is (stable, for a test or a style), ``label`` its Hebrew heading,
    ``kind`` the kind of cell, and ``field`` the key of the row the cell reads. ``note`` says what
    the cell means - for a maintainer, and for the knowledge the assistant is taught
    (``knowledge-packs/ai_knowledge/behavior/table_formats.md`` lists the same columns).

    ``visible_states`` is the rule for a cell that only some rows have: the cell is drawn only for a
    row whose ``state`` is one of these, and is a dash for every other. It is sent with the column
    (``visible_when``), so the page applies it and does not know what it means.
    """

    key: str
    label: str
    kind: str
    field: str
    note: str = ""
    visible_states: tuple[int, ...] | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "field": self.field,
        }
        if self.visible_states is not None:
            payload["visible_when"] = {"field": "state", "in": list(self.visible_states)}
        return payload


_NUMBER = RecordColumn("number", "מספר", NUMBER, "number", "המזהה שאדם מקליד, וקישור אל הרשומה.")
_NAME = RecordColumn("name", "שם", NAME, "short_description", "כותרת הרשומה. של בקשה: שם הפריט.")
_STATUS = RecordColumn(
    "status", "סטטוס", STATUS, "state_label", "המילה של הסטטוס, כמו בדשבורדים. בלי מילה: המספר."
)
_SERVICE = RecordColumn("service", "שירות", TEXT, "service", "שם השירות, לא מזהה. ריק אם אין.")
_TEAM = RecordColumn("team", "צוות", TEXT, "team", "שם הצוות המטפל, לא מזהה. ריק אם אין.")
_PROJECT = RecordColumn("project", "פרויקט", TEXT, "project", "שם הפרויקט. ריק אם אין.")
_CLUSTER = RecordColumn(
    "cluster", "קלאסטר", TEXT, "cluster", "הקלאסטר של הבקשה (משתנה הקטלוג cluster). ריק אם אין."
)
_OPENED = RecordColumn(
    "opened", "נפתח בתאריך", MOMENT, "opened_at", "מתי הרשומה נפתחה. הכותרת כמו בעמודי הסטטיסטיקות."
)
_PLANNED_START = RecordColumn(
    "planned_start", "התחלה מתוכננת", MOMENT, "planned_start", "מתי הפעילות אמורה להתחיל."
)
_ACTUAL_START = RecordColumn(
    "actual_start",
    "התחלה בפועל",
    MOMENT,
    "actual_start",
    "מתי הפעילות התחילה. רק לפעילות שהתחילה (בביצוע או הסתיימה); לשאר ריק.",
    visible_states=tuple(sorted(STARTED_STATES)),
)

_UPDATED = RecordColumn(
    "updated",
    "עודכן בתאריך",
    MOMENT,
    "sys_updated_on",
    "מתי הרשומה עודכנה לאחרונה במראה של CloudVision.",
)
_DESCRIPTION = RecordColumn(
    "description", "תיאור", TEXT, "description", "תיאור הרשומה כפי שנכתב, מקוצר. ריק אם אין."
)
_PLANNED_END = RecordColumn(
    "planned_end", "סיום מתוכנן", MOMENT, "planned_end", "מתי הפעילות אמורה להסתיים."
)
_ACTUAL_END = RecordColumn(
    "actual_end",
    "סיום בפועל",
    MOMENT,
    "actual_end",
    "מתי הפעילות הסתיימה. רק לפעילות שהסתיימה; לשאר ריק.",
    visible_states=(CHANGE_U_STATE_CLOSED,),
)
_NATURE = RecordColumn(
    "nature", "מהות", TEXT, "change_type", "מהות הפעילות (תחזוקה, שדרוג...). ריק אם אין."
)
_IMPACT = RecordColumn(
    "impact", "SLA", TEXT, "impact_label", "רמת ה-SLA של הטיקט, כמו בעמודי הסטטיסטיקות."
)
_RESOLVED = RecordColumn(
    "resolved", "נפתר בתאריך", MOMENT, "resolved_at", "מתי הרשומה נפתרה. ריק אם עוד לא."
)
_CAUSE = RecordColumn(
    "cause", "סיבה", TEXT, "cause", "מה שנרשם בשדה הסיבה של התקלה. ריק אם לא נרשמה סיבה."
)

_HEAD = (_NUMBER, _NAME, _STATUS, _TEAM, _SERVICE)

#: The columns of each table, in the order they are read (the first is the rightmost on the page).
RECORD_TABLE_COLUMNS: dict[str, tuple[RecordColumn, ...]] = {
    CHANGE_TABLE: (*_HEAD, _PLANNED_START, _ACTUAL_START),
    INCIDENT_TABLE: (*_HEAD, _PROJECT, _OPENED),
    PROBLEM_TABLE: (*_HEAD, _OPENED),
    REQUEST_ITEM_TABLE: (*_HEAD, _PROJECT, _CLUSTER, _OPENED),
}

#: The columns a person may ask a table to carry beyond its own - only ones the rows already hold,
#: so asking for one never costs a second query - in the order the answer offers them.
OPTIONAL_COLUMNS: dict[str, tuple[RecordColumn, ...]] = {
    CHANGE_TABLE: (_PLANNED_END, _ACTUAL_END, _NATURE, _UPDATED, _DESCRIPTION),
    INCIDENT_TABLE: (_IMPACT, _RESOLVED, _UPDATED, _DESCRIPTION),
    PROBLEM_TABLE: (_RESOLVED, _CAUSE, _UPDATED, _DESCRIPTION),
    REQUEST_ITEM_TABLE: (_UPDATED, _DESCRIPTION),
}

#: The most columns one answer's table is asked to carry beyond its own. A table that is a wall of
#: columns cannot be read, and a person who asked for more is told what was left out.
MAX_EXTRA_COLUMNS = 3

#: The registry's source of each table the page draws, for the one field the profile may hide.
_SOURCE_OF_TABLE: dict[str, str] = {
    INCIDENT_TABLE: servicenow_vocabulary.INCIDENT,
    PROBLEM_TABLE: servicenow_vocabulary.PROBLEM,
    REQUEST_ITEM_TABLE: servicenow_vocabulary.REQUEST_ITEM,
}


def field_shown(table: str, field_key: str) -> bool:
    """False only for a field the registry *declares* and has stopped showing or fetching.

    The same rule the record's dialog follows (``dashboards.details._declared_shown``): removing a
    field in the registry (``show = false`` / ``fetch = false``) means its old value is "no longer
    shown or exposed", in a table as in a dialog. A field the registry does not declare is the
    code's to show.
    """
    source = _SOURCE_OF_TABLE.get(table)
    if source is None:
        return True
    for item in servicenow_registry.get_registry().source(source).fields:
        if item.key == field_key:
            return bool(item.show and item.fetch and item.resolved)
    return True


def shows_project(table: str) -> bool:
    """Whether this table has a project to show: a ticket and a request, when the registry says."""
    return _PROJECT in RECORD_TABLE_COLUMNS.get(table, ()) and field_shown(table, "u_project")


def shows_cluster(table: str) -> bool:
    """Whether this table has a cluster to show: a request's, when the registry says so."""
    return _CLUSTER in RECORD_TABLE_COLUMNS.get(table, ()) and field_shown(table, "cluster")


def columns_for(table: str, extra: Iterable[str] = ()) -> list[RecordColumn]:
    """The columns this table is drawn with, without the ones the registry has stopped showing.

    ``extra`` is the keys of the optional columns a person asked for: the ones this table offers
    (``OPTIONAL_COLUMNS``) and no others, once each, at most ``MAX_EXTRA_COLUMNS``, after the
    table's own columns and in the order they were asked.
    """
    columns = [
        column
        for column in RECORD_TABLE_COLUMNS.get(table, ())
        if (column is not _PROJECT or shows_project(table))
        and (column is not _CLUSTER or shows_cluster(table))
    ]
    offered = {column.key: column for column in OPTIONAL_COLUMNS.get(table, ())}
    asked = [key for key in dict.fromkeys(extra) if key in offered]
    columns.extend(offered[key] for key in asked[:MAX_EXTRA_COLUMNS])
    return columns


def column_payload(table: str, extra: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The columns as a listing carries them, for the page."""
    return [column.as_dict() for column in columns_for(table, extra)]


# -- the columns a person asks for ---------------------------------------------------------------

#: The table nouns the answer about columns uses ("אין עמודה של פרויקט בטבלה של פעילויות").
_TABLE_OF = {
    CHANGE_TABLE: "פעילויות",
    INCIDENT_TABLE: "טיקטים",
    PROBLEM_TABLE: "תקלות",
    REQUEST_ITEM_TABLE: "בקשות",
}

#: What a column is called when it is asked for, by the key it may stand for - the first key a
#: table has wins, so "סיום" is an activity's planned end and a ticket's resolution. The article and
#: the connectors ("ה", "ו", "וגם") are the person's and are read off before the word.
_COLUMN_WORDS: dict[str, tuple[str, ...]] = {
    "תאריך סיום מתוכנן": ("planned_end",),
    "תאריך סיום בפועל": ("actual_end",),
    "סיום מתוכנן": ("planned_end",),
    "סיום בפועל": ("actual_end",),
    "תאריך סיום": ("planned_end", "resolved"),
    "סיום": ("planned_end", "resolved"),
    "התחלה מתוכננת": ("planned_start",),
    "תחילה מתוכננת": ("planned_start",),
    "התחלה בפועל": ("actual_start",),
    "תחילה בפועל": ("actual_start",),
    "תאריך פתיחה": ("opened",),
    "מועד פתיחה": ("opened",),
    "נפתח": ("opened",),
    "פתיחה": ("opened",),
    "תאריך פתרון": ("resolved",),
    "תאריך סגירה": ("resolved",),
    "נפתר": ("resolved",),
    "פתרון": ("resolved",),
    "סגירה": ("resolved",),
    "עדכון אחרון": ("updated",),
    "תאריך עדכון": ("updated",),
    "עודכן": ("updated",),
    "עדכון": ("updated",),
    "מספר": ("number",),
    "כותרת": ("name",),
    "שם": ("name",),
    "סטטוס": ("status",),
    "מצב": ("status",),
    "צוות": ("team",),
    "קבוצה": ("team",),
    "שירות": ("service",),
    "פרויקט": ("project",),
    "קלאסטר": ("cluster",),
    "אשכול": ("cluster",),
    "cluster": ("cluster",),
    "מהות": ("nature",),
    "סיווג": ("nature",),
    "סוג": ("nature",),
    "תיאור": ("description",),
    "פירוט": ("description",),
    "sla": ("impact",),
    "impact": ("impact",),
    "דחיפות": ("impact",),
    "סיבה": ("cause",),
    "גורם": ("cause",),
}

#: The word that says the question is about the columns of the table.
_COLUMN_MARKER = re.compile(r"(?<![א-ת])[וש]?ה?(?:עמודות|עמודה|עמודת|טורים|טור)(?![א-ת])")

#: A column word with its connector ("ו", "וגם", a comma) and the little words around it.
_COLUMN_TERM = re.compile(
    r"\s*(?:[,،:：]\s*)?(?:(?:וגם|וכן|ו|גם)\s*)?(?:(?:ה?(?:חדשה|נוספת|נוספות|חדשות)|של|את)\s+)*"
    r"[-־]?(?:ה)?(?P<word>"
    + "|".join(re.escape(word) for word in sorted(_COLUMN_WORDS, key=len, reverse=True))
    + r")(?![א-תA-Za-z0-9])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ColumnAsk:
    """What a question asked of a table's columns, and what could and could not be done.

    ``keys`` are the optional columns that are added (in the order asked, within the limit);
    ``present`` the labels of columns the table draws already; ``unavailable`` the words the table
    has no column for; ``overflow`` the labels the limit left out. ``asked`` is whether the question
    spoke of columns at all.
    """

    asked: bool = False
    keys: tuple[str, ...] = ()
    present: tuple[str, ...] = ()
    unavailable: tuple[str, ...] = ()
    overflow: tuple[str, ...] = ()


def ask_columns(table: str, question: str) -> ColumnAsk:
    """The columns a question asks the table of ``table`` to carry.

    Only what *follows* the word "עמודה" counts, as a list of column words ("עמודה של מהות וסיום
    מתוכנן"): a word the question uses to filter ("בשירות Redis") is never read as a column. The
    words are a closed list; a word that is no column of this table is said, never dropped.
    """
    markers = list(_COLUMN_MARKER.finditer(question))
    if not markers:
        return ColumnAsk()
    own = {column.key: column for column in columns_for(table)}
    offered = {column.key: column for column in OPTIONAL_COLUMNS.get(table, ())}
    keys: list[str] = []
    present: list[str] = []
    unavailable: list[str] = []
    overflow: list[str] = []
    for marker in markers:
        position = marker.end()
        while (found := _COLUMN_TERM.match(question, position)) is not None:
            position = found.end()
            word = found.group("word")
            options = _COLUMN_WORDS.get(word) or _COLUMN_WORDS.get(word.lower(), ())
            key = next((item for item in options if item in own or item in offered), None)
            if key is None:
                unavailable.append(word)
            elif key in own:
                present.append(own[key].label)
            elif key in keys:
                continue
            elif len(keys) < MAX_EXTRA_COLUMNS:
                keys.append(key)
            else:
                overflow.append(offered[key].label)
    return ColumnAsk(
        asked=True,
        keys=tuple(keys),
        present=tuple(dict.fromkeys(present)),
        unavailable=tuple(dict.fromkeys(unavailable)),
        overflow=tuple(dict.fromkeys(overflow)),
    )


def _joined(labels: Iterable[str]) -> str:
    items = list(labels)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " ו" + items[-1]


def column_note(table: str, ask: ColumnAsk) -> str:
    """What the answer says about the columns that were asked for, in the code's words.

    Nothing for a question that did not speak of columns. Otherwise: which were added, which the
    table already had, which it has no column for (with what *can* be added) and which the limit
    left out. A request for columns that named no column the table knows says what it can add.
    """
    if not ask.asked:
        return ""
    offered = [column.label for column in OPTIONAL_COLUMNS.get(table, ())]
    noun = _TABLE_OF.get(table, "רשומות")
    sentences: list[str] = []
    if ask.keys:
        by_key = {column.key: column.label for column in OPTIONAL_COLUMNS.get(table, ())}
        labels = [by_key[key] for key in ask.keys if key in by_key]
        sentences.append(
            f"הוספתי לטבלה את העמודה: {labels[0]}."
            if len(labels) == 1
            else f"הוספתי לטבלה את העמודות: {_joined(labels)}."
        )
    if ask.present and not ask.keys:
        sentences.append(
            f"העמודה {ask.present[0]} כבר בטבלה."
            if len(ask.present) == 1
            else f"העמודות {_joined(ask.present)} כבר בטבלה."
        )
    if ask.unavailable:
        sentences.append(
            f"בטבלה של {noun} אין עמודה של {_joined(ask.unavailable)}"
            + (f"; אפשר להוסיף: {_joined(offered)}." if offered else ".")
        )
    if ask.overflow:
        sentences.append(
            f"אפשר להוסיף עד {MAX_EXTRA_COLUMNS} עמודות בכל פעם; "
            f"לא הוספתי: {_joined(ask.overflow)}."
        )
    if not sentences and offered:
        sentences.append(
            f"אפשר להוסיף לטבלה של {noun} עד {MAX_EXTRA_COLUMNS} עמודות מתוך: {_joined(offered)}."
        )
    return " ".join(sentences)


# -- the words of a status -----------------------------------------------------------------------

#: The rail each table has on its Cloud Statistics page: the stages (the words the page says and the
#: key its colour is looked up by) and the registry ladder that places a stored state at one. An
#: activity has none - its strip is its own ``u_state`` ladder and it is coloured by the number.
_RAIL_OF_TABLE: dict[str, tuple[tuple[Stage, ...], str]] = {
    INCIDENT_TABLE: (TICKET_STAGES, LADDER_TICKET),
    PROBLEM_TABLE: (PROBLEM_STAGES, LADDER_PROBLEM),
    REQUEST_ITEM_TABLE: (REQUEST_STAGES, LADDER_REQUEST),
}


@dataclass(frozen=True)
class Status:
    """What a state is called on the pages, and the stage that colours it.

    ``word`` is ``None`` for a state the profile does not list (it is shown as the number it is,
    never guessed into a word). ``key`` is the stage the page draws the state at - a ticket, a
    request or a problem is coloured by it - and ``None`` for an activity (coloured by its state
    number) and for a state no rail draws (a ticket On Hold or Canceled): those get a plain chip.
    """

    word: str | None
    key: str | None = None


def _state_number(state: Any) -> int | None:
    """A stored state (``4``, ``"4"``, ``4.0``) as a number, ``None`` for none or for no number."""
    if state is None or isinstance(state, bool) or str(state).strip() == "":
        return None
    try:
        return int(str(state).strip().split(".")[0])
    except ValueError:
        return None


def status_of(table: str, state: Any) -> Status:
    """The status of a state of this table, as the Cloud Statistics page of it says it."""
    number = _state_number(state)
    if number is None:
        return Status(None)
    if table == CHANGE_TABLE:
        # An activity has its own ladder, the instance's custom ``u_state`` (a contract in code, not
        # a profile choice - the built-in ``state`` is not an authority for it).
        return Status(CHANGE_U_STATE_LABELS.get(number))
    rail = _RAIL_OF_TABLE.get(table)
    if rail is None:
        return Status(None)
    stages, ladder = rail
    stage = stage_of(stages, stage_key(ladder, number))
    if stage is not None:
        return Status(stage.label, stage.key)
    # A state no rail draws (On Hold, Canceled, Closed Incomplete): the registry's own word.
    return Status(servicenow_vocabulary.state_label(table, number))


def state_ladder(table: str) -> dict[int, str]:
    """The status words of a table, in Hebrew: what each stored state is called on the pages.

    Two states may share a word (a ticket Resolved and Closed are both "נסגר"; the company's
    problem Open and Investigating are both "בתחקור"); the number is what tells them apart.
    """
    if table == CHANGE_TABLE:
        return dict(CHANGE_U_STATE_LABELS)
    registry = servicenow_vocabulary.state_ladder(table, hebrew=True)
    return {code: status_of(table, code).word or word for code, word in registry.items()}


def state_word(table: str, state: Any) -> str | None:
    """The word for a state of this table, or ``None`` when there is none (never a guess)."""
    return status_of(table, state).word


def status_groups(table: str, counts: Mapping[Any, Any]) -> list[dict[str, Any]]:
    """A breakdown by state, one group per word: the chips an answer wears under its table.

    ``counts`` is what the query grouped - the stored state, as text, and how many records hold it.
    The states that share a word are one group (a reader is told one number for "נסגר", not two),
    and each group says everything a chip needs: its ``label``, the stage ``key`` it is coloured
    by (``None`` for an activity - the page colours it by ``states[0]`` - and for a state no rail
    draws), the stored ``states`` it stands for (so a click can ask for exactly those records) and
    its ``count``. A record with no state is a group with no states: it is counted and is not
    something a click could narrow to.

    Most records first, then by word, as the sentence under the table reads them.
    """
    merged: dict[str, dict[str, Any]] = {}
    for raw, count in counts.items():
        number = _state_number(raw)
        if number is None:
            label, key, states = "ללא סטטוס", None, []
        else:
            status = status_of(table, number)
            label, key, states = status.word or f"מצב {number}", status.key, [number]
        group = merged.setdefault(label, {"label": label, "key": key, "states": [], "count": 0})
        group["count"] += int(count)
        for state in states:
            if state not in group["states"]:
                group["states"].append(state)
    for group in merged.values():
        group["states"].sort()
    return sorted(merged.values(), key=lambda group: (-group["count"], group["label"]))


# -- an activity that has started ----------------------------------------------------------------


def has_started(table: str, state: Any) -> bool:
    """Whether a row of this table is an activity that has actually begun."""
    if table != CHANGE_TABLE or state is None or isinstance(state, bool):
        return False
    try:
        return int(state) in STARTED_STATES
    except (TypeError, ValueError):
        return False


# -- a stored listing, as a new one would be -----------------------------------------------------


def normalised(listing: dict[str, Any]) -> dict[str, Any]:
    """A listing - live or stored - in the form the page draws.

    A conversation written before this shape existed carries rows with a status *number* and no
    word (or, for an activity, the word missing altogether), and no columns. Read back, it is
    brought to what a new answer says: the word from the same ladder the executor uses now (never
    stored twice, in a form that could drift from the ladder) and the table's columns - which
    carry the rule for a cell only some rows have. The rows are otherwise as they were stored, and
    anything else in the payload is returned as it was.
    """
    table = str(listing.get("source_table"))
    if table not in RECORD_TABLE_COLUMNS:
        return listing
    if listing.get("operation") == "group_count" and listing.get("unit") == "state":
        # The breakdown by status under a table, from before its chips existed: the same groups a
        # new answer carries, from the same words.
        value = listing.get("value")
        return {**listing, "groups": status_groups(table, value if isinstance(value, dict) else {})}
    if listing.get("operation") != "list_records":
        return listing

    def row_of(row: Any) -> Any:
        if not isinstance(row, dict):
            return row
        # The words and the stage key are read from the ladder of today, never stored twice in a
        # form that could drift from it: a row stored with an older word is told the current one.
        status = status_of(table, row.get("state"))
        return {**row, "state_label": status.word, "state_key": status.key}

    def rows_of(rows: Any) -> Any:
        return [row_of(row) for row in rows] if isinstance(rows, list) else rows

    # The columns a person asked for stay: a stored listing's extras are the ones it was drawn with.
    offered = {column.key for column in OPTIONAL_COLUMNS.get(table, ())}
    stored = listing.get("columns")
    extra = (
        [item["key"] for item in stored if isinstance(item, dict) and item.get("key") in offered]
        if isinstance(stored, list)
        else []
    )
    return {
        **listing,
        "value": rows_of(listing.get("value")),
        "representative_records": rows_of(listing.get("representative_records")),
        "columns": column_payload(table, extra),
    }


def column_labels(tables: Iterable[str] = RECORD_TABLE_COLUMNS) -> dict[str, list[str]]:
    """Each table's column headings, for a test or a document that must say the same."""
    return {table: [column.label for column in columns_for(table)] for table in tables}


__all__ = [
    "CELL_KINDS",
    "MAX_EXTRA_COLUMNS",
    "MOMENT",
    "NAME",
    "NUMBER",
    "OPTIONAL_COLUMNS",
    "RECORD_TABLE_COLUMNS",
    "STARTED_STATES",
    "STATUS",
    "TEXT",
    "ColumnAsk",
    "RecordColumn",
    "Status",
    "ask_columns",
    "column_labels",
    "column_note",
    "column_payload",
    "columns_for",
    "field_shown",
    "has_started",
    "normalised",
    "shows_project",
    "state_ladder",
    "state_word",
    "status_groups",
    "status_of",
]
