"""A record as a person reads it: the fields that have content, in the registry's order.

The dialog, the AI's record cards and the classifier's context all need the same thing from a
record - *which fields are there to say, and how are they said* - and each used to decide it by
itself. This is the one place: the registry (``config/servicenow_schema.toml``) says what a
field is (its type, its choices, its group and order, when it applies), the record says what it
holds, and this joins them:

1. **normalised values** - a typed column as stored, a registry attribute as the mirror kept it;
2. **visibility** - a field is shown when the registry says it is, its ``show_when`` holds for
   *this* record (nothing is evaluated: it is data), and it has content;
3. **a typed formatter** - a choice is its label, a boolean is a yes or a no, a list is its
   members, a time stays a time for the browser to put in the viewer's zone, a reference is its
   name;
4. **an order** - by group, then by the registry's ``order``, then by key: stable, never
   alphabetical by accident.

**Empty is not falsy.** ``None``, whitespace, markup with no text and an empty list are hidden;
``0``, ``False`` and ``"0"`` are answers and are shown ("לא", "0"). A reference that arrived without
a name is not shown as its identity - a thirty-two character id is not a name and is never
presented as one. A field the registry could not resolve is not an empty box: it is listed once, by
the record, as *not bound*.

**Nothing here reaches ServiceNow.** It reads what the mirror holds.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.services.servicenow.registry import (
    FieldDef,
    SourceDef,
    evaluate,
    get_registry,
    is_blank,
    is_unreadable,
)

#: The groups of a record's fields, in the order the dialog lays them out, with their words.
GROUP_ORDER: tuple[str, ...] = (
    "identity",
    "status",
    "content",
    "people",
    "time",
    "report",
    "other",
)
GROUP_LABELS_HE: dict[str, str] = {
    "identity": "זיהוי",
    "status": "מצב",
    "content": "תוכן",
    "people": "גורמים",
    "time": "זמנים",
    "report": "דיווח",
    "other": "נוסף",
}

YES = "כן"
NO = "לא"

_TRUE = {"true", "1", "yes", "y", "on", "t"}
_FALSE = {"false", "0", "no", "n", "off", "f"}
_BREAKS = re.compile(r"<\s*(?:br\s*/?|/p|/div|/li|/h[1-6])\s*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]*>")
_BLANK_LINES = re.compile(r"\n\s*\n\s*\n+")
_HEX_ID = re.compile(r"^[0-9a-fA-F]{32}$")


@dataclass(frozen=True)
class Shown:
    """One value, said: how the browser draws it (``kind``) and what it says (``text``)."""

    kind: str
    text: str | None
    raw: Any = None
    items: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "raw": json_safe(self.raw),
            "items": list(self.items),
        }


@dataclass(frozen=True)
class ShownField:
    key: str
    label: str
    group: str
    order: int
    evidence: str
    ai_expose: bool
    value: Shown
    #: The field's technical name in ServiceNow (a dot-walked path for a referenced value);
    #: ``None`` while the live profile has not resolved one.
    source: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "group": self.group,
            "group_label": GROUP_LABELS_HE.get(self.group, self.group),
            "order": self.order,
            "evidence": self.evidence,
            "source": self.source,
            "value": self.value.as_dict(),
        }


def json_safe(value: Any) -> Any:
    """A value the API can carry: times and decimals as text, containers made safe."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [json_safe(item) for item in value]
    return value


def plain_text(value: str) -> str:
    """What a person would see of some markup: line breaks kept, tags and entities gone."""
    broken = _BREAKS.sub("\n", value)
    text = html.unescape(_TAGS.sub("", broken)).replace(chr(160), " ")
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def parse_boolean(value: Any) -> bool | None:
    """True or False for a value that is one, None for anything else - never a guess."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float | Decimal):
        return {1: True, 0: False}.get(int(value)) if value in (0, 1) else None
    if isinstance(value, str):
        word = value.strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
    return None


def _choices(field: FieldDef):  # noqa: ANN202 - the registry's ChoiceSet
    return get_registry().choice_set(field.choices) if field.choices else None


def _label_of(raw: Any) -> str | None:
    """The label a stored choice, reference or list carries, when it carries one."""
    if isinstance(raw, Mapping):
        label = raw.get("label")
        return str(label).strip() if label not in (None, "") else None
    return None


def _value_of(raw: Any) -> Any:
    if isinstance(raw, Mapping):
        if "value" in raw:
            return raw["value"]
        if "values" in raw:
            return raw["values"]
    return raw


def _decimal_text(value: Any) -> str:
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    text = format(number.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


def format_value(field: FieldDef, raw: Any, *, hebrew: bool = True) -> Shown | None:
    """A stored value, said by its type. ``None`` when there is nothing to say."""
    if field.masked or is_blank(raw):
        return None
    if is_unreadable(raw):
        # The instance's own text, as it came: said as text, never as a date or a number it is not.
        text = str(raw.get("value") or "").strip()
        return Shown("text", text, raw) if text else None
    kind = field.type
    choices = _choices(field)
    value = _value_of(raw)

    if kind == "boolean":
        flag = parse_boolean(value)
        return None if flag is None else Shown("boolean", YES if flag else NO, flag)

    if kind in ("string", "text", "html"):
        text = plain_text(str(value)) if kind == "html" or "<" in str(value) else str(value).strip()
        if not text:
            return None
        if choices is not None and (label := choices.label(text, hebrew=hebrew)):
            return Shown("choice", label, raw)
        return Shown("text", text, raw)

    if kind == "integer":
        label = choices.label(value, hebrew=hebrew) if choices is not None else None
        if label:
            return Shown("choice", label, raw)
        try:
            return Shown("number", str(int(Decimal(str(value)))), raw)
        except (ArithmeticError, ValueError):
            return Shown("text", str(value), raw)

    if kind == "decimal":
        try:
            return Shown("number", _decimal_text(value), raw)
        except (ArithmeticError, ValueError):
            return Shown("text", str(value), raw)

    if kind in ("glide_date_time", "glide_date"):
        text = value.isoformat() if isinstance(value, datetime | date) else str(value).strip()
        return Shown("datetime" if kind == "glide_date_time" else "date", text, raw)

    if kind == "reference":
        label = _label_of(raw)
        if label and not _HEX_ID.match(label) and label != str(value):
            return Shown("reference", label, raw)
        # An identity is not a name, so it is not shown as one.
        return None

    if kind == "choice":
        label = (choices.label(value, hebrew=hebrew) if choices is not None else None) or _label_of(
            raw
        )
        text = label or str(value).strip()
        return Shown("choice", text, raw) if text else None

    if kind == "list":
        members = [str(item).strip() for item in value] if isinstance(value, list) else [str(value)]
        members = [item for item in members if item]
        if not members:
            return None
        labelled: list[str] = []
        for member in members:
            label = choices.label(member, hebrew=hebrew) if choices is not None else None
            labelled.append(label or member)
        if choices is None or not any(choices.get(member) for member in members):
            # No ladder for it: the instance's own display text is what there is to say.
            instance = _label_of(raw)
            parts = [part.strip() for part in instance.split(",")] if instance else []
            if parts and len(parts) == len(members):
                labelled = parts
        return Shown("list", ", ".join(labelled), raw, tuple(labelled))

    return Shown("text", str(value), raw)


def record_values(source: SourceDef, row: Any) -> dict[str, Any]:
    """Every field of the source for this record, by semantic key (what a ``show_when`` compares).

    A typed column is read as stored; a registry attribute from the table's ``attributes``. A key
    the record does not hold is absent - and absent is not ``False``.
    """
    attributes = getattr(row, "attributes", None) or {}
    values: dict[str, Any] = {}
    for item in source.fields:
        if item.is_attribute:
            if item.store_name in attributes:
                values[item.key] = attributes[item.store_name]
        elif item.store_name and hasattr(row, item.store_name):
            values[item.key] = getattr(row, item.store_name)
    return values


def shown_fields(source_key: str, row: Any, *, hebrew: bool = True) -> list[ShownField]:
    """The fields of a record that are to be shown, in order, each with its formatted value."""
    source = get_registry().source(source_key)
    values = record_values(source, row)
    shown: list[ShownField] = []
    for item in source.shown_fields():
        if not evaluate(item.show_when, values):
            continue
        said = format_value(item, values.get(item.key), hebrew=hebrew)
        if said is None:
            continue
        shown.append(
            ShownField(
                key=item.key,
                label=item.label_he or item.key,
                group=item.group,
                order=item.order,
                evidence=item.evidence,
                ai_expose=item.ai_expose,
                value=said,
                source=item.source,
            )
        )
    return sorted(shown, key=_position)


def _position(item: ShownField) -> tuple[int, int, str]:
    group = GROUP_ORDER.index(item.group) if item.group in GROUP_ORDER else len(GROUP_ORDER)
    return (group, item.order, item.key)


def unbound_fields(source_key: str) -> list[dict[str, str]]:
    """Fields the registry lists as shown but the live profile has no name for: said once."""
    source = get_registry().source(source_key)
    return [
        {"key": item.key, "label": item.label_he or item.key, "binding": item.binding or ""}
        for item in source.unresolved_fields()
        if item.show
    ]


def classification_context(
    source_key: str, row: Any, *, limit: int = 600, hebrew: bool = True
) -> list[tuple[str, str]]:
    """The registry-named fields a classifier may read beside a record's title and text.

    The names come from the source's ``classification_inputs`` (so adding or removing an input is
    a registry edit); each is said the way the dialog says it and clipped. A field with nothing to
    say is left out - nothing is written as "unknown" to fill a gap.
    """
    source = get_registry().source(source_key)
    wanted = [str(key) for key in source.plan("classification_inputs", [])]
    values = record_values(source, row)
    context: list[tuple[str, str]] = []
    for key in wanted:
        if not source.has_field(key):
            continue
        item = source.field(key)
        if not item.resolved or not item.fetch:
            continue
        said = format_value(item, values.get(key), hebrew=hebrew)
        if said is None or not said.text:
            continue
        text = said.text if len(said.text) <= limit else said.text[: limit - 1].rstrip() + "…"
        context.append((item.label_he or key, text))
    return context


# --- the variables of a request ----------------------------------------------------------------


def variable_views(rows: Iterable[Any], *, hebrew: bool = True) -> list[dict[str, Any]]:
    """A request's variables as the dialog lists them: only the ones with content, in form order.

    Every row is one *ownership* (a variable of this request); two with one name are two. A row
    that was cleared (``is_empty``), a secret (``masked``) or a technical payload the registry
    names is not shown. ``0``, ``false`` and ``"0"`` are answers. A reference answer holds an
    identity and no name, so it is shown as a reference and never as that identity.
    """
    source = get_registry().source("request_variables")
    never = {str(name).strip().lower() for name in source.plan("exclude_names", [])}
    views: list[tuple[tuple[int, int, str, str], dict[str, Any]]] = []
    for row in rows:
        name = str(row.variable_name or "").strip()
        if not name or name.lower() in never or row.masked or row.is_empty:
            continue
        said = _say_variable(row)
        if said is None:
            continue
        order = row.variable_order
        views.append(
            (
                (0 if order is not None else 1, order or 0, name.lower(), row.ownership_sys_id),
                {
                    "name": name,
                    "label": row.variable_label or name,
                    "order": order,
                    "value": said.as_dict(),
                },
            )
        )
    return [view for _, view in sorted(views, key=lambda pair: pair[0])]


def _say_variable(row: Any) -> Shown | None:
    raw = row.value_text
    if is_blank(raw):
        return None
    kind = row.value_kind
    if kind == "boolean":
        flag = parse_boolean(raw)
        return (
            Shown("boolean", YES if flag else NO, flag)
            if flag is not None
            else Shown("text", str(raw).strip(), raw)
        )
    if kind == "reference" or (isinstance(raw, str) and _HEX_ID.match(raw.strip())):
        return Shown("reference", None, raw)
    text = plain_text(str(raw)) if "<" in str(raw) else str(raw).strip()
    if not text:
        return None
    return Shown("number" if kind == "number" else "text", text, raw)


def fields_as_dicts(fields: Sequence[ShownField]) -> list[dict[str, Any]]:
    return [item.as_dict() for item in fields]


__all__ = [
    "GROUP_LABELS_HE",
    "GROUP_ORDER",
    "NO",
    "YES",
    "Shown",
    "ShownField",
    "classification_context",
    "fields_as_dicts",
    "format_value",
    "json_safe",
    "parse_boolean",
    "plain_text",
    "record_values",
    "shown_fields",
    "unbound_fields",
    "variable_views",
]
