"""ServiceNow form and table metadata, read from the instance itself.

The coordination modal promises "everything the Change form shows" and six
related tables. Neither can be written down in advance: the development
instance and the company instance do not have the same form, and the six
tables exist on one and not the other. So the layout is *read* - from the
metadata tables ServiceNow uses to draw its own form - and never assumed.

What each question is answered from:

* **Which fields, in which sections, in which order** - ``sys_ui_form`` /
  ``sys_ui_form_section`` / ``sys_ui_section`` / ``sys_ui_element`` for the
  Default view. A section defined on the table but not placed on the form is
  not on the form, and is not shown.
* **What a field is called and what kind of value it holds** - ``sys_dictionary``
  including inherited ``task`` columns.
* **Whether a related table exists** - ``sys_db_object``. The Table API answers
  an unknown table with a generic 400, which cannot be told apart from a
  malformed request; the table catalogue can.
* **How a related table hangs off a Change** - the form's own related-list
  definition (``sys_ui_related_list_entry``, whose ``<table>.<field>`` names the
  parent column exactly), or failing that a single ``sys_dictionary`` reference
  column pointing at ``change_request``. Never a column name guessed from a
  screenshot.
* **Which columns a related table shows** - its Default list layout
  (``sys_ui_list_element``), falling back to its own dictionary.

Metadata is cached per instance for a configured time. It changes when an
administrator edits a form, and re-reading it on every modal would multiply the
cost of every click. Everything is GET, through the read-only client.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import validate_table_name

CHANGE_TABLE = "change_request"

#: ServiceNow's encoded-query spelling of the Default view, whose
#: ``sys_ui_view.name`` is the empty string.
DEFAULT_VIEW = "view.name=NULL"

# --- cache ---------------------------------------------------------------------

_cache: dict[tuple[str, ...], tuple[float, Any]] = {}
_lock = threading.Lock()


def cached[T](key: tuple[str, ...], ttl_seconds: float, load: Callable[[], T]) -> T:
    """Return a fresh cached value or load one. Failures are never cached."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit is not None and now - hit[0] < ttl_seconds:
            return hit[1]  # type: ignore[no-any-return]
    value = load()
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def clear_cache() -> None:
    """Forget everything. For tests, and for an operator who just edited a form."""
    with _lock:
        _cache.clear()


# --- shapes --------------------------------------------------------------------


@dataclass(frozen=True)
class FieldMeta:
    name: str
    label: str
    internal_type: str
    reference: str | None


@dataclass(frozen=True)
class FormSection:
    caption: str
    elements: tuple[str, ...]


@dataclass(frozen=True)
class RelatedTableMeta:
    """What the instance says about one related table."""

    table: str
    exists: bool
    #: The parent column and how it was established, or None.
    parent_field: str | None
    relationship_source: str | None
    #: Why no parent column could be established, when it could not.
    unresolved_reason: str | None
    columns: tuple[FieldMeta, ...]


def _value(field: object) -> str:
    if isinstance(field, dict):
        field = field.get("value")
    return "" if field is None else str(field)


def _display(field: object) -> str:
    if isinstance(field, dict):
        shown = field.get("display_value")
        return "" if shown is None else str(shown)
    return "" if field is None else str(field)


# --- readers -------------------------------------------------------------------


def read_dictionary(
    client: ServiceNowClient, table: str, *, inherited: bool
) -> dict[str, FieldMeta]:
    """Column name -> metadata. The nearest declaration wins for inherited columns."""
    entries = client.get_dictionary_entries(table, include_inherited=inherited)
    hierarchy = client.get_table_hierarchy(table) if inherited else [table]
    rank = {name: index for index, name in enumerate(hierarchy)}

    fields: dict[str, tuple[int, FieldMeta]] = {}
    for entry in entries:
        name = _value(entry.get("element"))
        if not name:
            continue  # the table's own collection row
        owner = _value(entry.get("name"))
        meta = FieldMeta(
            name=name,
            label=_display(entry.get("column_label")) or name,
            internal_type=_value(entry.get("internal_type")),
            reference=_value(entry.get("reference")) or None,
        )
        order = rank.get(owner, len(rank))
        current = fields.get(name)
        if current is None or order < current[0]:
            fields[name] = (order, meta)
    return {name: meta for name, (_, meta) in fields.items()}


def read_form_layout(client: ServiceNowClient, table: str) -> list[FormSection]:
    """The Default-view form: sections in form order, fields in section order.

    Formatters, splits, annotations and embedded lists are layout, not data,
    and are dropped here.
    """
    validate_table_name(table)
    forms = client.get_records(
        "sys_ui_form",
        query=f"name={table}^{DEFAULT_VIEW}",
        fields=["sys_id"],
        limit=1,
    )
    section_ids: list[str] = []
    if forms:
        placements = client.get_records(
            "sys_ui_form_section",
            query=f"sys_ui_form={_value(forms[0].get('sys_id'))}^ORDERBYposition",
            fields=["sys_ui_section", "position"],
            limit=100,
        )
        section_ids = [_value(p.get("sys_ui_section")) for p in placements]

    sections = client.get_records(
        "sys_ui_section",
        query=f"name={table}^{DEFAULT_VIEW}",
        fields=["sys_id", "caption"],
        limit=100,
    )
    captions = {_value(s.get("sys_id")): _value(s.get("caption")) for s in sections}
    if not section_ids:
        # No form record: the sections as defined, the untitled main one first.
        section_ids = sorted(captions, key=lambda sid: (captions[sid] != "", captions[sid]))

    layout: list[FormSection] = []
    for section_id in section_ids:
        if section_id not in captions:
            continue
        elements = client.get_records(
            "sys_ui_element",
            query=f"sys_ui_section={section_id}^ORDERBYposition",
            fields=["element", "type"],
            limit=500,
        )
        names = tuple(
            _value(element.get("element"))
            for element in elements
            if not _value(element.get("type"))
            and not _value(element.get("element")).startswith(".")
        )
        layout.append(FormSection(caption=captions[section_id], elements=names))
    return layout


def read_form_related_lists(client: ServiceNowClient, table: str) -> list[str]:
    """``<table>.<field>`` entries of the Default-view related lists."""
    validate_table_name(table)
    headers = client.get_records(
        "sys_ui_related_list",
        query=f"name={table}^{DEFAULT_VIEW}",
        fields=["sys_id"],
        limit=5,
    )
    entries: list[str] = []
    for header in headers:
        rows = client.get_records(
            "sys_ui_related_list_entry",
            query=f"list_id={_value(header.get('sys_id'))}^ORDERBYposition",
            fields=["related_list"],
            limit=200,
        )
        entries.extend(_value(row.get("related_list")) for row in rows)
    return [entry for entry in entries if entry]


def read_list_layout(client: ServiceNowClient, table: str) -> list[str]:
    """Column names of a table's Default list view, in order. Empty if none."""
    validate_table_name(table)
    lists = client.get_records(
        "sys_ui_list",
        query=f"name={table}^{DEFAULT_VIEW}^parentISEMPTY",
        fields=["sys_id"],
        limit=1,
    )
    if not lists:
        return []
    elements = client.get_records(
        "sys_ui_list_element",
        query=f"list_id={_value(lists[0].get('sys_id'))}^ORDERBYposition",
        fields=["element"],
        limit=200,
    )
    return [name for name in (_value(e.get("element")) for e in elements) if name]


def table_exists(client: ServiceNowClient, table: str) -> bool:
    """Whether the instance's table catalogue knows this table."""
    validate_table_name(table)
    rows = client.get_records("sys_db_object", query=f"name={table}", fields=["name"], limit=1)
    return bool(rows)


#: Column types that are an activity stream or a secret rather than a value a
#: table row should show.
HIDDEN_TYPES = frozenset({"journal", "journal_input", "journal_list", "password", "password2"})


def _visible_column(meta: FieldMeta, parent_field: str | None) -> bool:
    return (
        not meta.name.startswith("sys_")
        and meta.name != parent_field
        and meta.internal_type not in HIDDEN_TYPES
        and meta.internal_type != "collection"
    )


def read_related_table(
    client: ServiceNowClient, table: str, *, parent_table: str = CHANGE_TABLE
) -> RelatedTableMeta:
    """Everything the instance says about one related table of a Change."""
    validate_table_name(table)
    if not table_exists(client, table):
        return RelatedTableMeta(table, False, None, None, "table_not_found", ())

    dictionary = read_dictionary(client, table, inherited=True)

    parent_field: str | None = None
    source: str | None = None
    reason: str | None = None

    form_entries = [
        entry.split(".", 1)[1]
        for entry in read_form_related_lists(client, parent_table)
        if entry.startswith(f"{table}.") and "." in entry
    ]
    if len(set(form_entries)) == 1:
        parent_field, source = form_entries[0], "form_related_list"
    else:
        references = sorted(
            meta.name
            for meta in dictionary.values()
            if meta.internal_type == "reference" and meta.reference == parent_table
        )
        if len(references) == 1:
            parent_field, source = references[0], "dictionary_reference"
        elif not references:
            reason = "no_parent_reference"
        else:
            reason = "ambiguous_parent_reference"

    layout = read_list_layout(client, table)
    if layout:
        ordered = [dictionary[name] for name in layout if name in dictionary]
    else:
        ordered = sorted(dictionary.values(), key=lambda meta: meta.name)
    columns = tuple(meta for meta in ordered if _visible_column(meta, parent_field))

    return RelatedTableMeta(table, True, parent_field, source, reason, columns)


__all__ = [
    "CHANGE_TABLE",
    "DEFAULT_VIEW",
    "HIDDEN_TYPES",
    "FieldMeta",
    "FormSection",
    "RelatedTableMeta",
    "cached",
    "clear_cache",
    "read_dictionary",
    "read_form_layout",
    "read_form_related_lists",
    "read_list_layout",
    "read_related_table",
    "table_exists",
]
