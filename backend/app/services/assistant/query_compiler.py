"""Checks a question tree against the registry and turns it into a parameterised ``WHERE``.

:mod:`app.services.assistant.query_ir` is the language; this is the meaning. A field key means
whatever the registry says it means *for the live profile*: ``impact`` is a choice whose stored
values are ``1`` to ``4`` in the company's instance, and whose ``Urgent`` is ``4`` there and does
not exist in the development one. ``environment`` is ``u_environment``, a typed column the
company's incident has and the PDI does not. A word the user wrote ("Urgent", "פרודקשן", "Bug") is
matched to a stored value through the registry's choice list - by value, by label, by Hebrew label
or by key - and never through a table of its own, so a label changed in the registry changes what
is understood, what is filtered and what is said back, all at once.

**What the language can reach is decided here, not by the caller.** A field is queryable when it is
one of a table's core columns (number, name, description, state, dates, team, service) or the
registry marks it ``ai_expose``; it is never a column picked by name. Each kind of field accepts
only the operators that mean something for it:

========== ===========================================================================
text       equals, in, starts_with, ends_with, contains, not_contains, is_(not_)empty
choice     equals, in, is_(not_)empty - a value is a word the registry lists
number     equals, in, gt, lt, is_(not_)empty
datetime   gt, lt, is_(not_)empty - always with an offset, never a bare local time
bool       equals, is_(not_)empty
reference  equals, in, is_(not_)empty - by a full identity (32 hex), never by part of a name
========== ===========================================================================

A reference is a ServiceNow ``sys_id``: ``starts_with`` on it would compare a prefix of a hash while
the person meant a name. Resolving a name to an identity is the entity resolver's job; the tree
carries the identity.

**Where a field lives.** A typed mirror column is compared as it is. A registry *attribute* (kept
in the table's JSONB ``attributes``) is compared by what it holds: text as text, a number or a
yes/no as that type, a choice by its stored value - each read through a guard that yields ``NULL``
when the stored JSON is not that type, so a value kept as text because the instance sent it in a
shape its type could not read (``quality = unreadable``) is never compared as if it were a number
or a date. A date, a reference or a list kept under ``attributes`` cannot be asked about: it is not
one value to compare, and the language says so rather than guessing.

Text is matched as written: a ``%`` or ``_`` in the words is a character, not a wildcard, and every
value is a bound parameter. Nothing here builds SQL from a string.

A request whose state is one the owner decided is shown nowhere (Closed Incomplete, On Hold) cannot
be asked for by state - it is refused, the same way the natural-language path refuses it - and the
visibility rule that hides those states from every count and list is applied by the query builder
whatever the tree says.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Boolean, Numeric, and_, case, func, or_
from sqlalchemy.sql.elements import ColumnElement

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.query_ir import (
    MAX_DEPTH,
    MAX_IN_VALUES,
    MAX_LEAVES,
    MAX_VALUE_CHARS,
    VALUELESS,
    Group,
    Node,
    Operator,
    Predicate,
    QueryError,
    depth,
    leaves,
)
from app.services.search.sources import SERVICENOW_MODELS
from app.services.servicenow import vocabulary as servicenow_vocabulary
from app.services.servicenow.registry import FieldDef, get_registry, mirror_source

TEXT, CHOICE, NUMBER, DATETIME, BOOL, REFERENCE = (
    "text",
    "choice",
    "number",
    "datetime",
    "bool",
    "reference",
)

ALLOWED: dict[str, frozenset[Operator]] = {
    TEXT: frozenset(
        {
            Operator.EQUALS,
            Operator.IN,
            Operator.STARTS_WITH,
            Operator.ENDS_WITH,
            Operator.CONTAINS,
            Operator.NOT_CONTAINS,
            Operator.IS_EMPTY,
            Operator.IS_NOT_EMPTY,
        }
    ),
    CHOICE: frozenset({Operator.EQUALS, Operator.IN, Operator.IS_EMPTY, Operator.IS_NOT_EMPTY}),
    NUMBER: frozenset(
        {
            Operator.EQUALS,
            Operator.IN,
            Operator.GT,
            Operator.LT,
            Operator.IS_EMPTY,
            Operator.IS_NOT_EMPTY,
        }
    ),
    DATETIME: frozenset({Operator.GT, Operator.LT, Operator.IS_EMPTY, Operator.IS_NOT_EMPTY}),
    BOOL: frozenset({Operator.EQUALS, Operator.IS_EMPTY, Operator.IS_NOT_EMPTY}),
    REFERENCE: frozenset({Operator.EQUALS, Operator.IN, Operator.IS_EMPTY, Operator.IS_NOT_EMPTY}),
}

_OPERATOR_WORDS: dict[Operator, str] = {
    Operator.EQUALS: "שווה ל",
    Operator.IN: "אחד מ",
    Operator.STARTS_WITH: "מתחיל ב",
    Operator.ENDS_WITH: "נגמר ב",
    Operator.CONTAINS: "מכיל את ",
    Operator.NOT_CONTAINS: "אינו מכיל את ",
    Operator.IS_EMPTY: "ריק",
    Operator.IS_NOT_EMPTY: "אינו ריק",
    Operator.GT: "גדול מ",
    Operator.LT: "קטן מ",
}

_HEX_ID = re.compile(r"^[0-9a-fA-F]{32}$")
_NUL = "\x00"

#: What a record of each table is always queryable by, beyond the fields the registry marks for
#: the assistant: its number, name and description, its state, its dates and its owner.
_CORE_KEYS: dict[str, frozenset[str]] = {
    table: frozenset(
        {
            "number",
            "short_description",
            "description",
            "problem_description",
            "state",
            "opened_at",
            "resolved_at",
            "assignment_group",
            "business_service",
        }
    )
    for table in (INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE)
}


@dataclass(frozen=True)
class QueryField:
    """One field the language can name: what it is called, how it is stored, what it holds."""

    key: str
    table: str
    label_he: str
    kind: str
    #: The typed mirror column, or ``None`` when the value lives under ``attributes``.
    column: str | None = None
    #: The ``attributes`` key, for a field kept there.
    attribute: str | None = None
    #: The registry choice list that names this field's values.
    choices: str | None = None
    #: A number or a choice stored as an integer.
    integer: bool = False


# Change is the one mirror the registry does not describe field by field (its request is a
# contract in code), so its queryable fields are listed here, by column.
_CHANGE_FIELDS: tuple[QueryField, ...] = (
    QueryField("number", CHANGE_TABLE, "מספר", TEXT, column="number"),
    QueryField("short_description", CHANGE_TABLE, "שם הפעילות", TEXT, column="short_description"),
    QueryField("description", CHANGE_TABLE, "תיאור", TEXT, column="description"),
    QueryField("start_date", CHANGE_TABLE, "התחלה מתוכננת", DATETIME, column="start_date"),
    QueryField("end_date", CHANGE_TABLE, "סיום מתוכנן", DATETIME, column="end_date"),
    QueryField(
        "actual_start", CHANGE_TABLE, "התחלה בפועל", DATETIME, column="db_actual_start_date"
    ),
    QueryField("actual_end", CHANGE_TABLE, "סיום בפועל", DATETIME, column="db_actual_end_date"),
    QueryField("assignment_group", CHANGE_TABLE, "צוות", REFERENCE, column="assignment_group"),
    QueryField("business_service", CHANGE_TABLE, "שירות", REFERENCE, column="business_service"),
)

_KIND_OF_TYPE: dict[str, str] = {
    "string": TEXT,
    "text": TEXT,
    "html": TEXT,
    "integer": NUMBER,
    "decimal": NUMBER,
    "boolean": BOOL,
    "glide_date_time": DATETIME,
    "glide_date": DATETIME,
    "reference": REFERENCE,
    "choice": CHOICE,
}


def _field_of(table: str, item: FieldDef) -> QueryField | None:
    """The language's view of a registry field, or ``None`` when it cannot be asked about."""
    if item.masked or not item.resolved or not item.fetch:
        return None
    kind = CHOICE if item.choices else _KIND_OF_TYPE.get(item.type)
    if kind is None:  # a list field: its members are not one value to compare
        return None
    if item.is_attribute:
        # Kept under ``attributes``. Text, a number and a yes/no are compared by what the JSON
        # holds; a choice by its stored value (its label rides beside it). A date, a reference and
        # a list are not one plain value there, and are not asked about.
        if kind in (TEXT, NUMBER, BOOL):
            return QueryField(item.key, table, item.label_he, kind, attribute=item.store_name)
        if kind == CHOICE and item.choices:
            return QueryField(
                item.key,
                table,
                item.label_he,
                kind,
                attribute=item.store_name,
                choices=item.choices,
            )
        return None
    return QueryField(
        item.key,
        table,
        item.label_he,
        kind,
        column=item.store_name,
        choices=item.choices,
        integer=item.type == "integer",
    )


def query_fields(table: str) -> dict[str, QueryField]:
    """Every field the language can name on this table, for the live profile."""
    if table == CHANGE_TABLE:
        return {item.key: item for item in _CHANGE_FIELDS}
    source = mirror_source(table)
    if source is None:
        return {}
    core = _CORE_KEYS.get(table, frozenset())
    fields: dict[str, QueryField] = {}
    for item in source.fields:
        if item.key not in core and not item.ai_expose:
            continue
        built = _field_of(table, item)
        if built is None:
            continue
        model = SERVICENOW_MODELS[table]
        if built.column is not None and not hasattr(model, built.column):
            continue  # a company column this deployment's mirror does not have
        fields[built.key] = built
    return fields


# --- values -----------------------------------------------------------------------------------


def _fold(value: Any) -> str:
    return " ".join(str(value).casefold().split())


def _text(field: QueryField, value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        raise QueryError(f"הערך בתנאי על {field.label_he} חייב להיות טקסט.")
    text = str(value).strip()
    if not text:
        raise QueryError(f"הערך בתנאי על {field.label_he} ריק.")
    if len(text) > MAX_VALUE_CHARS or _NUL in text:
        raise QueryError(f"הערך בתנאי על {field.label_he} ארוך מדי או אינו תקין.")
    return text


def _number(field: QueryField, value: Any) -> Decimal:
    if isinstance(value, bool):
        raise QueryError(f"הערך בתנאי על {field.label_he} חייב להיות מספר.")
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise QueryError(f"הערך בתנאי על {field.label_he} חייב להיות מספר.") from None


def _moment(field: QueryField, value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            raise QueryError(f"התאריך בתנאי על {field.label_he} אינו תקין.") from None
    else:
        raise QueryError(f"התאריך בתנאי על {field.label_he} אינו תקין.")
    if parsed.tzinfo is None:
        # A bare local time has no instant. Guessing the zone is how a boundary lands an hour off.
        raise QueryError(f"לתאריך בתנאי על {field.label_he} חסר אזור זמן.")
    return parsed


_TRUE = frozenset({"true", "1", "yes", "כן"})
_FALSE = frozenset({"false", "0", "no", "לא"})


def _boolean(field: QueryField, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    word = _fold(value)
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    raise QueryError(f"הערך בתנאי על {field.label_he} חייב להיות כן או לא.")


def _stored(field: QueryField, raw: str) -> Any:
    """A choice's stored value in the column's own type."""
    return int(raw) if field.integer and raw.lstrip("-").isdigit() else raw


def choice_values(field: QueryField, word: Any) -> list[Any]:
    """Every stored value the registry gives this word, for the live profile.

    By value, label, Hebrew label or key - so ``4``, ``Urgent`` and ``urgent`` are one thing, and a
    Hebrew label two states share ("בתחקור") is both of them. Raises when the profile has no such
    word, and says what it does have.
    """
    assert field.choices is not None
    wanted = _fold(word)
    listed = get_registry().choice_set(field.choices).values.values()
    found = [
        item
        for item in listed
        if wanted
        in {_fold(item.value), _fold(item.label), _fold(item.label_he or ""), _fold(item.key or "")}
    ]
    if not found:
        known = ", ".join(item.text(hebrew=True) for item in listed)
        said = str(word).replace("_", " ").title() if str(word).isascii() else str(word)
        if not known:
            raise QueryError(
                f"לשדה {field.label_he} אין ערכים מוגדרים ב-ServiceNow הזה, ולכן אי אפשר לסנן לפיו."
            )
        raise QueryError(
            f"'{said}' אינו ערך של {field.label_he} ב-ServiceNow הזה. הערכים הקיימים: {known}."
        )
    return [_stored(field, item.value) for item in found]


def _hidden(field: QueryField, values: list[Any]) -> bool:
    """Whether every value is a request state that is shown nowhere."""
    if field.table != REQUEST_ITEM_TABLE or field.key != "state":
        return False
    hidden = set(servicenow_vocabulary.hidden_request_states())
    return bool(values) and all(value in hidden for value in values)


# --- validation ---------------------------------------------------------------------------------


def _members(leaf: Predicate) -> list[Any]:
    if not isinstance(leaf.value, tuple | list):
        raise QueryError("בתנאי 'אחד מ' יש לציין רשימת ערכים.")
    if not 1 <= len(leaf.value) <= MAX_IN_VALUES:
        raise QueryError(f"בתנאי 'אחד מ' אפשר לציין בין 1 ל-{MAX_IN_VALUES} ערכים.")
    return list(leaf.value)


def _prepare(field: QueryField, leaf: Predicate) -> list[Any]:
    """The leaf's values, checked for this field and in its stored form."""
    operator = leaf.operator
    if operator not in ALLOWED[field.kind]:
        word = _OPERATOR_WORDS[operator].strip()
        if field.kind == REFERENCE:
            raise QueryError(
                f"{field.label_he} הוא הפניה: אפשר לסנן לפי זיהוי מלא בלבד, "
                f"ולא לפי '{word}' על חלק משם."
            )
        raise QueryError(f"אי אפשר להשתמש ב'{word}' על השדה {field.label_he}.")
    if operator in VALUELESS:
        if leaf.value not in (None, "", ()):
            raise QueryError(f"לתנאי '{_OPERATOR_WORDS[operator]}' אין ערך.")
        return []
    if leaf.value is None:
        raise QueryError(f"לתנאי על {field.label_he} חסר ערך.")
    raw = _members(leaf) if operator is Operator.IN else [leaf.value]
    if operator is not Operator.IN and isinstance(leaf.value, tuple | list):
        raise QueryError(f"התנאי על {field.label_he} מקבל ערך אחד.")
    if field.kind == CHOICE:
        values: list[Any] = []
        for word in raw:
            for stored in choice_values(field, _text(field, word)):
                if stored not in values:
                    values.append(stored)
        if _hidden(field, values):
            raise QueryError("בקשות במצב הזה לא מוצגות ב-CloudVision, ולכן אי אפשר לסנן אותן.")
        return values
    if field.kind == REFERENCE:
        values = [_text(field, item) for item in raw]
        for item in values:
            if not _HEX_ID.match(item):
                raise QueryError(
                    f"{field.label_he} הוא הפניה: יש לציין אותו לפי זיהוי מלא (32 תווים), "
                    "ולא לפי שם."
                )
        return values
    if field.kind == NUMBER:
        return [_number(field, item) for item in raw]
    if field.kind == DATETIME:
        return [_moment(field, item) for item in raw]
    if field.kind == BOOL:
        return [_boolean(field, item) for item in raw]
    return [_text(field, item) for item in raw]


def _check_shape(node: Node) -> None:
    if depth(node) > MAX_DEPTH:
        raise QueryError("התנאי מורכב מדי: אפשר לקנן עד ארבע רמות.")
    if sum(1 for _ in leaves(node)) > MAX_LEAVES:
        raise QueryError(f"התנאי מורכב מדי: עד {MAX_LEAVES} תנאים בשאלה אחת.")
    if isinstance(node, Group) and not node.items:
        raise QueryError("קבוצת תנאים ריקה.")
    if isinstance(node, Group):
        for item in node.items:
            _check_shape(item)


def validate(table: str, node: Node) -> Node:
    """The tree itself when this table can answer it; :class:`QueryError` when it cannot.

    Run at planning time, so a question the deployment cannot express becomes a clarification
    that says why - "Urgent" in an instance that has no such level - rather than a query that
    quietly returns nothing.
    """
    _check_shape(node)
    fields = query_fields(table)
    for leaf in leaves(node):
        field = fields.get(leaf.field)
        if field is None:
            raise QueryError(f"אי אפשר לסנן לפי '{leaf.field}' בסוג הרשומות הזה.")
        _prepare(field, leaf)
    return node


# --- compilation --------------------------------------------------------------------------------


#: A decimal the registry stores as a JSON string ("12.50"): digits, one optional point.
_DECIMAL_TEXT = r"^-?[0-9]+(\.[0-9]+)?$"


def _expression(field: QueryField) -> Any:
    model = SERVICENOW_MODELS[field.table]
    if field.column is not None:
        return getattr(model, field.column)
    stored = model.attributes[field.attribute]  # type: ignore[attr-defined]
    kind = func.jsonb_typeof(stored)
    # Each typed read is guarded by the JSON's own type, so a value of another shape - including
    # one kept as text because its type could not read it - is NULL, never a failed cast.
    if field.kind == NUMBER:
        return case(
            (kind == "number", stored.astext.cast(Numeric)),
            (
                and_(kind == "string", stored.astext.op("~")(_DECIMAL_TEXT)),
                stored.astext.cast(Numeric),
            ),
            else_=None,
        )
    if field.kind == BOOL:
        return case((kind == "boolean", stored.astext.cast(Boolean)), else_=None)
    if field.kind == CHOICE:
        return case(
            (and_(kind == "object", stored["quality"].astext.is_(None)), stored["value"].astext),
            else_=None,
        )
    return stored.astext


def _empty(field: QueryField, column: Any) -> ColumnElement[bool]:
    if field.kind in (TEXT, CHOICE, REFERENCE) and not field.integer:
        return or_(column.is_(None), func.btrim(column) == "")
    return column.is_(None)


def _leaf(field: QueryField, leaf: Predicate) -> ColumnElement[bool]:
    column = _expression(field)
    operator = leaf.operator
    values = _prepare(field, leaf)
    if operator is Operator.IS_EMPTY:
        return _empty(field, column)
    if operator is Operator.IS_NOT_EMPTY:
        return ~_empty(field, column)
    if operator is Operator.IN and field.kind == TEXT:
        return func.lower(func.btrim(column)).in_([value.casefold() for value in values])
    if operator is Operator.IN or (field.kind == CHOICE and operator is Operator.EQUALS):
        return column.in_(values)
    value = values[0]
    if operator is Operator.EQUALS:
        if field.kind == TEXT:
            return func.lower(func.btrim(column)) == value.casefold()
        return column == value
    if operator is Operator.STARTS_WITH:
        return column.istartswith(value, autoescape=True)
    if operator is Operator.ENDS_WITH:
        return column.iendswith(value, autoescape=True)
    if operator is Operator.CONTAINS:
        return column.icontains(value, autoescape=True)
    if operator is Operator.NOT_CONTAINS:
        # A record with no value certainly does not contain the words.
        return or_(column.is_(None), ~column.icontains(value, autoescape=True))
    if operator is Operator.GT:
        return column > value
    return column < value


def compile_node(table: str, node: Node) -> ColumnElement[bool]:
    """A ``WHERE`` clause for the tree. Every value is a bound parameter, none is formatted in."""
    validate(table, node)
    return _compile(query_fields(table), node)


def _compile(fields: dict[str, QueryField], node: Node) -> ColumnElement[bool]:
    if isinstance(node, Predicate):
        return _leaf(fields[node.field], node)
    parts = [_compile(fields, item) for item in node.items]
    return and_(*parts) if node.op == "all" else or_(*parts)


# --- saying it ----------------------------------------------------------------------------------


def _said_value(field: QueryField, values: list[Any]) -> str:
    if field.kind == CHOICE:
        assert field.choices is not None
        choices = get_registry().choice_set(field.choices)
        labels: list[str] = []
        for value in values:
            label = choices.label(value, hebrew=True) or str(value)
            if label not in labels:
                labels.append(label)
        return " או ".join(labels)
    if field.kind == DATETIME:
        return ", ".join(value.strftime("%d/%m/%Y %H:%M") for value in values)
    if field.kind == BOOL:
        return "כן" if values[0] else "לא"
    return ", ".join(str(value) for value in values)


def describe(table: str, node: Node) -> str:
    """The condition as a phrase that follows the records: "עם Impact Urgent".

    One shape for every field, so it reads the same in a count, a list and a clarification:
    ``עם <field> <value>`` for a choice or a value, ``עם <field> שמתחיל ב'X'`` for a part of a
    text, ``בלי <field>`` for an empty one. "וגם" joins what is required together, "או" what is
    alternative, and a group inside a group is bracketed.
    """
    if isinstance(node, Group):
        joiner = " וגם " if node.op == "all" else " או "
        return joiner.join(
            f"({describe(table, item)})" if isinstance(item, Group) else describe(table, item)
            for item in node.items
        )
    field = query_fields(table)[node.field]
    values = _prepare(field, node)
    operator = node.operator
    label = field.label_he
    if operator is Operator.IS_EMPTY:
        return f"בלי {label}"
    if operator is Operator.IS_NOT_EMPTY:
        return f"עם {label}"
    said = _said_value(field, values)
    if operator in (Operator.EQUALS, Operator.IN):
        return f"עם {label} {said}"
    if operator is Operator.GT:
        word = "אחרי " if field.kind == DATETIME else "גדול מ-"
        return f"עם {label} {word}{said}"
    if operator is Operator.LT:
        word = "לפני " if field.kind == DATETIME else "קטן מ-"
        return f"עם {label} {word}{said}"
    return f"עם {label} ש{_OPERATOR_WORDS[operator]}'{said}'"


__all__ = [
    "ALLOWED",
    "QueryField",
    "choice_values",
    "compile_node",
    "describe",
    "query_fields",
    "validate",
]
