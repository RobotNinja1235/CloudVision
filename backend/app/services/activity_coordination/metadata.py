"""ServiceNow field and table metadata, read from the instance itself.

The coordination record shows a fixed list of Change fields and six related
tables. Neither can be fully written down in advance: the development instance
and the company instance do not have the same dictionary, and the six tables exist
on one and not the other. So what a field is called and what kind of value it
holds is *read* - from the metadata tables ServiceNow uses to describe itself -
and never assumed.

What each question is answered from:

* **What a field is called and what kind of value it holds** - ``sys_dictionary``
  including inherited ``task`` columns. Asked only for the fields the record
  shows (and for the file-attachment columns), in one narrow query: the whole
  dictionary of a Change is several hundred rows, and nothing here needs them.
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

(The form's own layout - which sections, which fields in which order - used to be
read here too, so that the modal could show everything the form shows. It no
longer does: the owner named the fields the record shows, and reading the rest
only to hide it was a request for hundreds of fields to display ten.)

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

#: Dictionary types that hold a file. A file-attachment column stores the file as
#: a ``sys_attachment`` record, which is how the record can show it and offer it.
ATTACHMENT_FIELD_TYPES = ("file_attachment", "user_image")

#: ServiceNow files the attachments behind a file-attachment *column* under a table
#: name of this prefix plus the table's own (``ZZ_YYchange_request``), and the
#: attachments added with the paperclip under the table's plain name. Both belong
#: to the record; they are told apart by which table name they carry.
FIELD_ATTACHMENT_PREFIX = "ZZ_YY"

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
class RecordMeta:
    """What the instance says about the fields a record shows."""

    #: The wanted fields the dictionary knows, by name. A wanted field it does not
    #: know is absent here, and so absent from the record: shown only if it exists.
    fields: dict[str, FieldMeta]
    #: Every file-attachment column of the table, in name order.
    attachment_fields: tuple[FieldMeta, ...]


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


def _fields_from_entries(
    entries: list[dict[str, Any]], hierarchy: list[str]
) -> dict[str, FieldMeta]:
    """Column name -> metadata. The nearest declaration wins for inherited columns."""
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


_DICTIONARY_FIELDS = ["name", "element", "column_label", "internal_type", "reference"]


def read_dictionary(
    client: ServiceNowClient, table: str, *, inherited: bool
) -> dict[str, FieldMeta]:
    """Column name -> metadata for the whole table. The nearest declaration wins."""
    entries = client.get_dictionary_entries(table, include_inherited=inherited)
    hierarchy = client.get_table_hierarchy(table) if inherited else [table]
    return _fields_from_entries(entries, hierarchy)


def read_record_meta(client: ServiceNowClient, table: str, wanted: tuple[str, ...]) -> RecordMeta:
    """Only the dictionary rows the record needs: the wanted fields, and file columns.

    Two narrow queries rather than the table's whole dictionary - a Change inherits
    from ``task`` and has several hundred columns, of which the record shows a
    handful. ``wanted`` is the product's own list of element names, never anything
    from a request, and each is validated as an identifier before it is placed in a
    query.
    """
    validate_table_name(table)
    for element in wanted:
        validate_table_name(element)
    hierarchy = client.get_table_hierarchy(table)
    tables = ",".join(hierarchy)

    wanted_rows = client.get_records(
        "sys_dictionary",
        query=f"nameIN{tables}^elementIN{','.join(wanted)}",
        fields=_DICTIONARY_FIELDS,
        limit=max(200, len(wanted) * 4),
        display_value="all",
    )
    file_rows = client.get_records(
        "sys_dictionary",
        query=f"nameIN{tables}^internal_typeIN{','.join(ATTACHMENT_FIELD_TYPES)}",
        fields=_DICTIONARY_FIELDS,
        limit=200,
        display_value="all",
    )
    known = _fields_from_entries(wanted_rows, hierarchy)
    files = _fields_from_entries(file_rows, hierarchy)
    return RecordMeta(
        fields={name: known[name] for name in wanted if name in known},
        attachment_fields=tuple(files[name] for name in sorted(files)),
    )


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


def _with_company_names(
    columns: tuple[FieldMeta, ...],
    dictionary: dict[str, FieldMeta],
    renames: tuple[tuple[str, str], ...],
    parent_field: str | None,
) -> tuple[FieldMeta, ...]:
    """The columns, with the company's spelling in place of the demonstration's.

    ``renames`` pairs a misspelled column of the demonstration instance with the company's name.
    Where the dictionary holds the company's column it takes the misspelled one's place (or the
    end of the list, when the layout never showed the misspelled one) and the misspelled column is
    dropped; where it does not, nothing changes.
    """
    result = list(columns)
    for wrong, right in renames:
        company = dictionary.get(right)
        if company is None or not _visible_column(company, parent_field):
            continue
        names = [column.name for column in result]
        if wrong in names:
            index = names.index(wrong)
            result[index] = company
            if right in names[:index] + names[index + 1 :]:
                result = [c for i, c in enumerate(result) if i != index]
        elif right not in names:
            result.append(company)
    return tuple(result)


def read_related_table(
    client: ServiceNowClient,
    table: str,
    *,
    parent_table: str = CHANGE_TABLE,
    renames: tuple[tuple[str, str], ...] = (),
    fields: tuple[str, ...] = (),
) -> RelatedTableMeta:
    """Everything the instance says about one related table of a Change.

    ``fields`` is the section's explicit contract (``SectionSpec.fields``): when given, exactly
    those columns the table has are kept, in that order, and the table's list layout is not even
    read. Otherwise the Default list layout decides which columns, and in what order."""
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

    if fields:
        ordered = [dictionary[name] for name in fields if name in dictionary]
    else:
        layout = read_list_layout(client, table)
        if layout:
            ordered = [dictionary[name] for name in layout if name in dictionary]
        else:
            ordered = sorted(dictionary.values(), key=lambda meta: meta.name)
    columns = tuple(meta for meta in ordered if _visible_column(meta, parent_field))
    columns = _with_company_names(columns, dictionary, renames, parent_field)

    return RelatedTableMeta(table, True, parent_field, source, reason, columns)


__all__ = [
    "ATTACHMENT_FIELD_TYPES",
    "CHANGE_TABLE",
    "DEFAULT_VIEW",
    "FIELD_ATTACHMENT_PREFIX",
    "HIDDEN_TYPES",
    "FieldMeta",
    "RecordMeta",
    "RelatedTableMeta",
    "cached",
    "clear_cache",
    "read_dictionary",
    "read_form_related_lists",
    "read_list_layout",
    "read_record_meta",
    "read_related_table",
    "table_exists",
]
