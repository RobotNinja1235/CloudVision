"""Turning one ServiceNow field, as the Table API returns it, into a display value.

Records are read with ``sysparm_display_value=all``, so every field arrives as
``{"value": ..., "display_value": ...}``. Which half a reader should see depends
on the field's type, and getting that wrong is how a sys_id ends up on screen
where a person's name belongs, or a duration renders as a date in 1970:

* a **reference** or a **choice** shows its display value - the raw half is an
  identity or a code;
* a **date-time** is returned as an ISO instant in UTC, never as the display
  string, which is formatted in the *API account's* zone and preference - the
  browser formats it in the application zone like every other instant;
* a **duration** is a Glide Duration, an offset from ``1970-01-01 00:00:00``,
  and is returned as whole seconds so ``0`` stays a measured zero;
* **HTML** is reduced to plain text here. The browser never receives markup
  from a source record, so nothing a record contains can execute.

An empty value is reported as empty, distinctly from a zero or a ``false``.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.services.activity_coordination.metadata import FieldMeta

KIND_BY_TYPE: dict[str, str] = {
    "glide_date_time": "datetime",
    "due_date": "datetime",
    "glide_date": "date",
    "glide_duration": "duration",
    "timer": "duration",
    "boolean": "boolean",
    "reference": "reference",
    "html": "html",
    "translated_html": "html",
    "integer": "number",
    "decimal": "number",
    "float": "number",
    "longint": "number",
}

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TAG = re.compile(r"<[^>]*>")
_BREAK = re.compile(r"(?i)<\s*(br|/p|/div|/li|/tr)\s*/?>")


@dataclass(frozen=True)
class FieldValue:
    name: str
    label: str
    kind: str
    #: The machine form: an ISO instant, whole seconds, "true"/"false", or text.
    value: str | None
    #: What a person reads. For a reference, the name; for a choice, the label.
    display: str | None


def _halves(raw: object) -> tuple[str, str]:
    if isinstance(raw, dict):
        value = raw.get("value")
        shown = raw.get("display_value")
        return ("" if value is None else str(value), "" if shown is None else str(shown))
    text = "" if raw is None else str(raw)
    return text, text


def _instant(text: str) -> str | None:
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return parsed.isoformat().replace("+00:00", "Z")


def _seconds(text: str) -> str | None:
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return str(int((parsed - _EPOCH).total_seconds()))


def plain_text(markup: str) -> str:
    """Markup reduced to text: line breaks kept, tags dropped, entities decoded."""
    with_breaks = _BREAK.sub("\n", markup)
    text = html.unescape(_TAG.sub("", with_breaks))
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def convert(raw: object, meta: FieldMeta) -> FieldValue:
    """One field, in the form the browser renders."""
    kind = KIND_BY_TYPE.get(meta.internal_type, "text")
    value, shown = _halves(raw)
    if value == "" and shown == "":
        return FieldValue(meta.name, meta.label, kind, None, None)

    if kind == "datetime":
        instant = _instant(value)
        return FieldValue(meta.name, meta.label, kind, instant, shown or value)
    if kind == "duration":
        return FieldValue(meta.name, meta.label, kind, _seconds(value), shown or None)
    if kind == "boolean":
        truthy = value.lower() == "true"
        return FieldValue(
            meta.name, meta.label, kind, "true" if truthy else "false", "כן" if truthy else "לא"
        )
    if kind == "html":
        text = plain_text(shown or value)
        return FieldValue(meta.name, meta.label, "text", text or None, text or None)
    if kind == "reference":
        return FieldValue(meta.name, meta.label, kind, value or None, shown or None)
    # Choices, numbers and text: the display half is the label a person reads.
    return FieldValue(meta.name, meta.label, kind, value or None, shown or value or None)


__all__ = ["KIND_BY_TYPE", "FieldValue", "convert", "plain_text"]
