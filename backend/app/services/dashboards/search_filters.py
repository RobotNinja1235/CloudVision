"""The deep filter and the sort of the header's search lists.

"כל הפעילויות", "כל הטיקטים", "כל הבקשות" and "כל התקלות" are lists of every record a Cloud
Statistics page can show. The words typed above them find a record by what a reader remembers of
it; this is the rest - what a person who knows what they are looking for asks of a list in
ServiceNow: *field, condition, value*, as many as they like, and a click on a column heading to
order by it.

**A closed language, with no SQL in it.** A request names fields by key, operators from a short
list and values as text. What a key means - which column, which words, which stage a status stands
for - is decided here and by the page's own catalogue (``search_fields()`` in the page's module),
never by the caller; every value is a bound parameter; a field the page does not list is a
rejected request. A condition the person cannot have meant (a date that is not one, an operator the
field does not have) is a ``FilterError`` whose message is written for them, and the route answers
422: a filter that quietly matched nothing would draw an empty list that looks like a quiet period.

**The catalogue is the page's.** Each page declares its fields once - number, name, status, team,
service, project, SLA, the dates, the nature - with the words its lists call them. The same
declaration answers "which fields, which conditions, which choices" for the screen
(``describe``) and builds the SQL (``build``), so the screen cannot offer what the server would
refuse.

Three kinds of field:

``text``
    contains, does not contain, equals, starts with, ends with, empty, not empty - case-insensitive,
    a ``%`` or ``_`` typed is a character and not a wildcard.
``choice``
    is one of, is not one of, empty, not empty - over a closed list the server offers (a status's
    stages, the teams and services the page holds, the SLA levels, the nature). A status is
    chosen by its *stage* (what the page's rail calls it), so "נסגר" is a ticket Resolved *and*
    Closed.
``date``
    on, on or after, on or before, between, empty, not empty - whole local days in the application's
    zone, so "17/10" means the seventeenth where the person is, whatever the server's clock says.

**How conditions combine** is ServiceNow's own condition builder, so a person who has built a list
filter there builds this one the same way. A condition says how it joins the one before it
(``join``), and the three joins are the three marks of an encoded query:

``and`` (the default)
    ``^`` - the condition is one more that must hold.
``or``
    ``^OR`` - the condition is an *alternative of the condition before it*, not of the whole filter:
    ``A, B, C(or)`` is *A and (B or C)*, as ``A^B^ORC`` is in ServiceNow.
``new``
    ``^NQ`` - a new set of criteria: ``A, B, C(new), D`` is *(A and B) or (C and D)*. The sets are
    alternatives of one another.

The first condition has no one before it, so it is ``and`` or nothing. A request that names no
``join`` anywhere is read as ``match`` says - every condition (``all``, the default) or any one of
them (``any``) - which is how a filter was asked before the joins existed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, false, func, or_, select, true
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.servicenow import CmdbCiService, SysUserGroup
from app.services.dashboards.vocabulary import Stage, stage_clause

#: How a condition joins the one before it: ServiceNow's ``^``, ``^OR`` and ``^NQ``.
JOIN_AND, JOIN_OR, JOIN_NEW = "and", "or", "new"
JOINS = (JOIN_AND, JOIN_OR, JOIN_NEW)

#: A filter is a question, not a program: this many conditions, this many values in one, this long.
MAX_CONDITIONS = 12
MAX_VALUES = 60
MAX_VALUE_CHARS = 200
MAX_OPTIONS = 500

TEXT, CHOICE, DATE = "text", "choice", "date"

ASC, DESC = "asc", "desc"

#: How many values an operator takes: none, one, two (a span) or a list.
NONE, ONE, TWO, MANY = "none", "one", "two", "many"

#: Every operator, in the words a list of this kind says it, and how many values it takes.
OPERATORS: dict[str, tuple[str, str]] = {
    "contains": ("מכיל", ONE),
    "not_contains": ("אינו מכיל", ONE),
    "equals": ("שווה ל", ONE),
    "starts_with": ("מתחיל ב", ONE),
    "ends_with": ("נגמר ב", ONE),
    "in": ("הוא אחד מ", MANY),
    "not_in": ("אינו אחד מ", MANY),
    "on": ("בתאריך", ONE),
    "on_or_after": ("מתאריך", ONE),
    "on_or_before": ("עד תאריך", ONE),
    "between": ("בין תאריכים", TWO),
    "is_empty": ("ריק", NONE),
    "is_not_empty": ("אינו ריק", NONE),
}

#: Which operators a kind of field has, in the order they are offered.
KIND_OPERATORS: dict[str, tuple[str, ...]] = {
    TEXT: (
        "contains",
        "not_contains",
        "equals",
        "starts_with",
        "ends_with",
        "is_empty",
        "is_not_empty",
    ),
    CHOICE: ("in", "not_in", "is_empty", "is_not_empty"),
    DATE: ("on", "on_or_after", "on_or_before", "between", "is_empty", "is_not_empty"),
}


class FilterError(ValueError):
    """The filter or the sort says something the list cannot do. The message is for the person."""


@dataclass(frozen=True)
class Option:
    """One choice of a ``choice`` field: the value a condition carries, and how it is worded."""

    value: str
    label: str


@dataclass(frozen=True, eq=False)
class Field:
    """One thing a list can be filtered and ordered by.

    ``column`` is the SQL expression the comparison is made on. A ``choice`` field may say how its
    chosen values become a predicate (``chosen``: a status is chosen by stage, an SLA level by the
    stored values it stands for) and what it is ordered by (``sort``: a team by its name, not by the
    identity stored). ``text_valued`` says whether "empty" also means a blank string.
    """

    key: str
    label: str
    kind: str
    column: Any
    options: Callable[[Session], list[Option]] | None = None
    chosen: Callable[[list[str]], Any] | None = None
    sort: Any | None = None
    text_valued: bool = True

    @property
    def sort_expression(self) -> Any | None:
        if self.sort is not None:
            return self.sort
        return self.column if self.kind in (TEXT, DATE) else None

    @property
    def sortable(self) -> bool:
        return self.sort_expression is not None


@dataclass(frozen=True)
class Condition:
    """One thing asked of a field. ``join`` is how it joins the condition before it (``JOINS``);
    ``None`` is what the request's ``match`` says."""

    field: str
    operator: str
    values: tuple[str, ...] = ()
    join: str | None = None


@dataclass(frozen=True)
class Sort:
    field: str
    direction: str = ASC


# --- reading what the caller sent ----------------------------------------------------------------


def parse_conditions(raw: str | None) -> tuple[Condition, ...]:
    """The conditions of a request: a JSON list of ``{"field", "operator", "values", "join"}``.

    ``join`` is optional (see the module's note on how conditions combine). Nothing is trusted: the
    shape, the sizes and the strings are checked here, and what a field and an operator *mean* is
    checked against the page's catalogue by :func:`build`.
    """
    if raw is None or not raw.strip():
        return ()
    try:
        payload = json.loads(raw)
    except ValueError:
        raise FilterError("הסינון אינו תקין.") from None
    if not isinstance(payload, list):
        raise FilterError("הסינון אינו תקין.")
    if len(payload) > MAX_CONDITIONS:
        raise FilterError(f"אפשר לסנן לפי עד {MAX_CONDITIONS} תנאים בבת אחת.")
    conditions: list[Condition] = []
    for item in payload:
        if not isinstance(item, Mapping) or set(item) - {"field", "operator", "values", "join"}:
            raise FilterError("הסינון אינו תקין.")
        field, operator = item.get("field"), item.get("operator")
        values = item.get("values", [])
        join = item.get("join")
        if not isinstance(field, str) or not isinstance(operator, str):
            raise FilterError("הסינון אינו תקין.")
        if join is not None and (not isinstance(join, str) or join.strip().lower() not in JOINS):
            raise FilterError("הסינון אינו תקין.")
        if not isinstance(values, list) or len(values) > MAX_VALUES:
            raise FilterError("הסינון אינו תקין.")
        cleaned: list[str] = []
        for value in values:
            if not isinstance(value, str | int | float) or isinstance(value, bool):
                raise FilterError("הסינון אינו תקין.")
            text = str(value).strip()
            if len(text) > MAX_VALUE_CHARS or "\x00" in text:
                raise FilterError("ערך בסינון ארוך מדי או אינו תקין.")
            if text:
                cleaned.append(text)
        conditions.append(
            Condition(
                field.strip(),
                operator.strip(),
                tuple(cleaned),
                join.strip().lower() if join is not None else None,
            )
        )
    return tuple(conditions)


def parse_sort(raw: str | None) -> Sort | None:
    """``field:asc`` or ``field:desc``; nothing is the page's own order."""
    if raw is None or not raw.strip():
        return None
    field, _, direction = raw.strip().partition(":")
    direction = (direction or ASC).lower()
    if not field or direction not in (ASC, DESC):
        raise FilterError("סדר המיון אינו תקין.")
    return Sort(field, direction)


# --- the SQL -------------------------------------------------------------------------------------


def _field(fields: Sequence[Field], key: str) -> Field:
    for field in fields:
        if field.key == key:
            return field
    raise FilterError("אי אפשר לסנן או למיין לפי השדה הזה ברשימה הזאת.")


def _blank(field: Field) -> Any:
    column = field.column
    if field.text_valued:
        return or_(column.is_(None), func.btrim(column) == "")
    return column.is_(None)


def _zone() -> ZoneInfo:
    return ZoneInfo(get_settings().app_timezone)


def _day_start(value: str, field: Field) -> datetime:
    """The start of a local calendar day. A text that is not a date is the person's to fix."""
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise FilterError(f"התאריך בתנאי על {field.label} אינו תקין.") from None
    return datetime.combine(day, time.min, tzinfo=_zone())


def _text_condition(field: Field, operator: str, values: tuple[str, ...]) -> Any:
    column = field.column
    if operator == "is_empty":
        return _blank(field)
    if operator == "is_not_empty":
        return ~_blank(field)
    value = values[0]
    if operator == "contains":
        return column.icontains(value, autoescape=True)
    if operator == "not_contains":
        # A record with no value certainly does not contain the words.
        return or_(column.is_(None), ~column.icontains(value, autoescape=True))
    if operator == "equals":
        return func.lower(func.btrim(column)) == value.strip().casefold()
    if operator == "starts_with":
        return column.istartswith(value, autoescape=True)
    return column.iendswith(value, autoescape=True)  # ends_with


def _choice_condition(field: Field, operator: str, values: tuple[str, ...]) -> Any:
    if operator == "is_empty":
        return _blank(field)
    if operator == "is_not_empty":
        return ~_blank(field)
    chosen = list(values)
    inside = field.chosen(chosen) if field.chosen is not None else field.column.in_(chosen)
    if operator == "in":
        return inside
    # "Is not one of" keeps a record that has no value: it is certainly none of them.
    return or_(_blank(field), ~inside)


def _date_condition(field: Field, operator: str, values: tuple[str, ...]) -> Any:
    column = field.column
    if operator == "is_empty":
        return column.is_(None)
    if operator == "is_not_empty":
        return column.isnot(None)
    first = _day_start(values[0], field)
    one_day = timedelta(days=1)
    if operator == "on":
        return and_(column >= first, column < first + one_day)
    if operator == "on_or_after":
        return column >= first
    if operator == "on_or_before":
        return column < first + one_day
    last = _day_start(values[1], field)  # between
    if last < first:
        raise FilterError(f"בתנאי על {field.label} תאריך הסיום קודם לתאריך ההתחלה.")
    return and_(column >= first, column < last + one_day)


_CONDITIONS = {TEXT: _text_condition, CHOICE: _choice_condition, DATE: _date_condition}


def condition_clause(fields: Sequence[Field], condition: Condition) -> Any:
    """One condition as a predicate, or a ``FilterError`` for what the page's list cannot say."""
    field = _field(fields, condition.field)
    allowed = KIND_OPERATORS[field.kind]
    if condition.operator not in allowed:
        raise FilterError(f"אי אפשר להשתמש בתנאי הזה על {field.label}.")
    arity = OPERATORS[condition.operator][1]
    given = len(condition.values)
    if arity == NONE and given:
        raise FilterError(f"לתנאי על {field.label} אין ערך.")
    if arity == ONE and given != 1:
        raise FilterError(f"לתנאי על {field.label} חסר ערך.")
    if arity == TWO and given != 2:
        raise FilterError(f"לתנאי על {field.label} חסרים שני תאריכים.")
    if arity == MANY and given < 1:
        raise FilterError(f"לתנאי על {field.label} חסר ערך.")
    return _CONDITIONS[field.kind](field, condition.operator, condition.values)


def order_clauses(
    fields: Sequence[Field], sort: Sort | None, tie_break: Iterable[Any]
) -> list[Any]:
    """The ORDER BY the person asked for - or none - with the page's own tie-breaks after it."""
    if sort is None:
        return []
    field = _field(fields, sort.field)
    expression = field.sort_expression
    if expression is None:
        raise FilterError(f"אי אפשר למיין לפי {field.label}.")
    ordered = expression.desc() if sort.direction == DESC else expression.asc()
    return [ordered.nullslast(), *tie_break]


def criteria(conditions: Sequence[Condition], *, match: str = "all") -> list[list[list[Condition]]]:
    """The conditions as ServiceNow reads them: sets of criteria, each a list of terms that must all
    hold, each term a list of alternatives of which one must.

    ``A, B, C(or), D(new), E`` is ``[[[A], [B, C]], [[D], [E]]]`` - *(A and (B or C)) or (D and E)*.
    A condition that names no join takes the request's ``match``: ``and``, or ``or`` for ``any``.
    """
    if match not in ("all", "any"):
        raise FilterError("אפשר להתאים לכל התנאים או לאחד מהם.")
    sets: list[list[list[Condition]]] = []
    for index, condition in enumerate(conditions):
        join = condition.join or (JOIN_OR if match == "any" and index > 0 else JOIN_AND)
        if index == 0:
            if join != JOIN_AND:
                raise FilterError("התנאי הראשון בסינון אין לפניו תנאי שאפשר לחבר אליו.")
            sets.append([[condition]])
        elif join == JOIN_NEW:
            sets.append([[condition]])
        elif join == JOIN_OR:
            sets[-1][-1].append(condition)
        else:
            sets[-1].append([condition])
    return sets


def build(
    fields: Sequence[Field],
    conditions: Sequence[Condition],
    *,
    match: str = "all",
) -> list[Any]:
    """The WHERE clauses of the conditions, joined as :func:`criteria` reads them.

    Every condition is checked against the page's catalogue, whatever set or alternative it is in:
    one the list cannot say is refused, never left out of an "or".
    """
    kept = criteria(conditions, match=match)
    if not kept:
        return []
    sets = [
        and_(
            *(
                or_(*(condition_clause(fields, alternative) for alternative in term))
                for term in terms
            )
        )
        for terms in kept
    ]
    return [sets[0] if len(sets) == 1 else or_(*sets)]


# --- what the screen is told ---------------------------------------------------------------------


def describe(fields: Sequence[Field], session: Session) -> list[dict[str, Any]]:
    """The catalogue the screen draws its filter from: fields, their conditions and choices."""
    described: list[dict[str, Any]] = []
    for field in fields:
        entry: dict[str, Any] = {
            "key": field.key,
            "label": field.label,
            "kind": field.kind,
            "operators": [
                {"key": key, "label": OPERATORS[key][0], "arity": OPERATORS[key][1]}
                for key in KIND_OPERATORS[field.kind]
            ],
            "sortable": field.sortable,
            "options": None,
        }
        if field.options is not None:
            entry["options"] = [
                {"value": option.value, "label": option.label}
                for option in field.options(session)[:MAX_OPTIONS]
            ]
        described.append(entry)
    return described


# --- pieces every page's catalogue is made of ----------------------------------------------------


def stage_options(stages: Sequence[Stage]) -> list[Option]:
    """A status is offered as the stages of the page's rail, in the words of the rail."""
    return [Option(stage.key, stage.label) for stage in stages]


def stage_chosen(column: Any, ladder: str) -> Callable[[list[str]], Any]:
    """The predicate for the stages chosen: a record is in one of them when its state is one the
    registry's ladder keys to it. A stage the instance has no state for matches nothing."""

    def chosen(keys: list[str]) -> Any:
        return or_(*(stage_clause(column, ladder, key) for key in keys))

    return chosen


def stage_order(column: Any, ladder: str, stages: Sequence[Stage]) -> Any:
    """Ordering by status is ordering by the rail: new, awaiting the caller, in progress, closed."""
    return case(
        *[(stage_clause(column, ladder, stage.key), index) for index, stage in enumerate(stages)],
        else_=len(stages),
    )


def group_name(column: Any) -> Any:
    """The name of the assignment group a column holds the identity of, for ordering by team."""
    return select(SysUserGroup.name).where(SysUserGroup.sys_id == column).scalar_subquery()


def service_name(column: Any) -> Any:
    """The name of the business service a column holds the identity of, for ordering by service."""
    return select(CmdbCiService.name).where(CmdbCiService.sys_id == column).scalar_subquery()


def group_options(session: Session, column: Any) -> list[Option]:
    """Every assignment group the table holds, named as its lists name it, by name."""
    from app.services.analytics.common import team_options

    options: list[Option] = []
    for team in team_options(session, column):
        identity = str(team["team_id"])
        name = team["team_name"] or f"צוות לא ממופה · {identity[:8]}"
        options.append(Option(identity, name))
    return options


def service_options(session: Session, column: Any) -> list[Option]:
    """Every business service the table holds, by name (one the catalogue does not name: none)."""
    identities = [
        value
        for (value,) in session.execute(select(column).where(column.isnot(None)).distinct()).all()
        if value
    ]
    if not identities:
        return []
    rows = session.execute(
        select(CmdbCiService.sys_id, CmdbCiService.name).where(CmdbCiService.sys_id.in_(identities))
    ).all()
    named = sorted(
        ((identity, name) for identity, name in rows if name), key=lambda row: row[1].casefold()
    )
    return [Option(identity, name) for identity, name in named]


def named_options(session: Session, column: Any) -> list[Option]:
    """The distinct names a text column holds, for a team or service that is stored as its name."""
    names = sorted(
        {
            value.strip()
            for (value,) in session.execute(
                select(column).where(column.isnot(None)).distinct()
            ).all()
            if value and value.strip()
        },
        key=str.casefold,
    )
    return [Option(name, name) for name in names]


def always() -> Any:
    """A predicate that holds for every record (the SLA levels chosen are all of them)."""
    return true()


def never() -> Any:
    """A predicate that holds for no record (a level the instance has no value for)."""
    return false()


__all__ = [
    "ASC",
    "CHOICE",
    "DATE",
    "DESC",
    "JOINS",
    "JOIN_AND",
    "JOIN_NEW",
    "JOIN_OR",
    "KIND_OPERATORS",
    "OPERATORS",
    "TEXT",
    "Condition",
    "Field",
    "FilterError",
    "Option",
    "Sort",
    "always",
    "build",
    "condition_clause",
    "criteria",
    "describe",
    "group_name",
    "group_options",
    "named_options",
    "never",
    "order_clauses",
    "parse_conditions",
    "parse_sort",
    "service_name",
    "service_options",
    "stage_chosen",
    "stage_options",
    "stage_order",
]
