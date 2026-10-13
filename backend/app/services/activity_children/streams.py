"""The reads the synchronisation makes against ServiceNow: GET only.

Each function asks for *several* activities at once (``<parent>IN a,b,c``) and the
answers are divided up by parent afterwards, so a batch of twenty activities costs
the same few requests as one. They raise :class:`ServiceNowError` and decide
nothing: what a failure means for the batch is the caller's.

Only columns the stored mapping names are requested - the synchronisation never
asks for "everything the table has", and a column an administrator adds later does
not reach the copy on its own.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.services.activity_children.mapping import SectionMapping
from app.services.activity_coordination import metadata, related
from app.services.servicenow.client import ServiceNowClient

#: The attachments of a request's activities are read in one query; the cap is
#: generous (a Change has few files) and a cap that was reached is reported.
ATTACHMENT_ROWS = 1000

#: Pages of a table read for one batch, at most. A table holding more rows than
#: ``pages * page_size`` for these activities is reported as capped, and the batch is
#: split rather than accepted as complete.
MAX_PAGES = 5

ATTACHMENT_FIELDS = (
    "sys_id",
    "file_name",
    "table_name",
    "table_sys_id",
    "content_type",
    "size_bytes",
    "sys_created_on",
    "sys_created_by",
    "sys_updated_on",
)


def _in(ids: list[str]) -> str:
    return ",".join(ids)


def instant(value: object) -> datetime | None:
    """A ServiceNow ``YYYY-MM-DD HH:MM:SS`` (UTC) as an aware datetime, or None."""
    text = related.identity(value)
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None


@dataclass
class TableRows:
    #: The rows by the activity they belong to.
    by_parent: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: The read stopped at its page cap with more rows to come.
    capped: bool = False


def read_table_rows(
    client: ServiceNowClient, mapping: SectionMapping, ids: list[str], *, page_size: int
) -> TableRows:
    """Every row of one mapped table for these activities, with the approved columns."""
    parent = mapping.parent_field
    if parent is None:  # pragma: no cover - the caller reads only readable mappings
        raise ValueError("a table without a parent column is never read")
    names = list(mapping.column_map())
    fields = list(dict.fromkeys(["sys_id", "sys_created_on", "sys_updated_on", parent, *names]))
    order = "^ORDERBYu_order" if mapping.order_field else "^ORDERBYsys_created_on"
    query = f"{parent}IN{_in(ids)}{order}^ORDERBYsys_id"

    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    offset = 0
    capped = False
    for page in range(MAX_PAGES):
        rows, total = client.get_records_page(
            mapping.table,
            query=query,
            fields=fields,
            limit=page_size,
            offset=offset,
            display_value="all",
        )
        for row in rows:
            by_parent[related.identity(row.get(parent))].append(row)
        offset += len(rows)
        if not rows or len(rows) < page_size or (total is not None and offset >= total):
            break
        capped = page == MAX_PAGES - 1
    return TableRows(dict(by_parent), capped)


def read_attachments(client: ServiceNowClient, ids: list[str]) -> tuple[list[dict[str, Any]], bool]:
    """The metadata rows of these activities' files, the paperclip's and the columns'."""
    table = metadata.CHANGE_TABLE
    rows = client.get_records(
        "sys_attachment",
        query=(
            f"table_sys_idIN{_in(ids)}"
            f"^table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}"
            "^ORDERBYsys_created_on^ORDERBYsys_id"
        ),
        fields=list(ATTACHMENT_FIELDS),
        limit=ATTACHMENT_ROWS,
        display_value="false",
    )
    return rows, len(rows) >= ATTACHMENT_ROWS


def read_attachment_versions(
    client: ServiceNowClient, attachment_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """The source's *current* record of each of these files, in one request.

    The check that makes a download publishable: after the bytes of several files were
    received, one read of their ``sys_updated_on`` and size says whether the version the
    download was started for is still the version the source holds. A file the source no
    longer returns is simply absent from the answer.
    """
    if not attachment_ids:
        return {}
    rows = client.get_records(
        "sys_attachment",
        query=f"sys_idIN{_in(attachment_ids)}",
        fields=list(ATTACHMENT_FIELDS),
        limit=len(attachment_ids) + 1,
        display_value="false",
    )
    return {related.identity(row.get("sys_id")): row for row in rows}


def read_file_columns(
    client: ServiceNowClient, ids: list[str], columns: list[str]
) -> dict[str, dict[str, str]]:
    """What each activity's file-attachment columns hold: ``{activity: {column: id}}``."""
    if not columns:
        return {sys_id: {} for sys_id in ids}
    rows = client.get_records(
        metadata.CHANGE_TABLE,
        query=f"sys_idIN{_in(ids)}",
        fields=["sys_id", *columns],
        limit=len(ids),
        display_value="false",
    )
    held: dict[str, dict[str, str]] = {sys_id: {} for sys_id in ids}
    for row in rows:
        owner = related.identity(row.get("sys_id"))
        if owner in held:
            held[owner] = {
                name: related.identity(row.get(name))
                for name in columns
                if related.identity(row.get(name))
            }
    return held


__all__ = [
    "ATTACHMENT_FIELDS",
    "ATTACHMENT_ROWS",
    "MAX_PAGES",
    "TableRows",
    "instant",
    "read_attachment_versions",
    "read_attachments",
    "read_file_columns",
    "read_table_rows",
]
