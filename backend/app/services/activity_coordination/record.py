"""Activities' records, assembled for the coordination modal - several at a time.

A record is what the modal shows when an activity is opened:

* **the form fields the owner named** - a fixed list of Change fields
  (:data:`RECORD_FIELDS`), read with a field list of exactly those names. The
  instance's whole form is not read and then trimmed: ten values are asked for
  because ten are shown;
* **the files** - the Change's file-attachment columns (the company instance has
  two, "תחקירים קודמים") and the files added with the paperclip, as names, sizes and
  identities. The bytes are not read here; the page asks for a file when somebody
  opens it;
* **the six related tables**, exactly as they were.

**Several records cost about as much as one.** The board's activities are opened
one at a time by a person, but the page loads them all in the background as soon
as a filter is chosen, so that the click finds everything already there. Asked one
at a time that would be eight ServiceNow requests *per activity*; here a request
for twenty activities is the same eight requests - one for the form fields, one for
the files, one per related table - each asking for all twenty at once
(``sys_idIN``, ``<parent>IN``) and the answers divided up by parent afterwards.
The eight run side by side.

**Nothing is guessed, and nothing blanks the rest.** Every piece has its own state,
as before: loaded, forbidden, unavailable, failed. A related table that cannot be
read does not take the form with it; a file list that cannot be read does not take
the tables. And a piece the instance does not have - a field its dictionary does not
know, a table it does not hold - is absent rather than shown empty.

Everything is GET, through the client whose transport refuses every other verb.
"""

from __future__ import annotations

import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.services.activity_coordination import extra_fields, metadata, related
from app.services.activity_coordination.detail import MirrorSummary, open_client
from app.services.activity_coordination.values import KIND_BY_TYPE, FieldValue, convert
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowError,
)

#: The Change fields the record shows, in the order the Change form lays them out.
#: The owner's list, not the instance's: each is shown only if the instance's
#: dictionary has it, with the instance's own label (English for the standard
#: fields, the company's for its own). `business_service` is the "Service" field;
#: the configuration item (`cmdb_ci`) was a misreading of the owner's screenshot and
#: is not shown.
RECORD_FIELDS: tuple[str, ...] = (
    "number",
    "assignment_group",
    "business_service",
    "short_description",
    "description",
    "u_state",
    "u_type",
    "start_date",
    "u_duration",
    "end_date",
)

#: Every field the record reads: the ten above, then the owner's added fields (2026-11-04),
#: which are the registry's ``attributes`` of the Change mirror (:mod:`.extra_fields`).
FORM_FIELDS: tuple[str, ...] = (*RECORD_FIELDS, *extra_fields.EXTRA_FIELDS)

#: How many records one request may carry. Twenty keeps every ``IN`` query to a
#: sensible length and every answer to a few pages.
MAX_RECORDS_PER_REQUEST = 20

#: Rows of one related table shown per activity. More are said to exist, and the
#: page asks for them from the section's own endpoint.
SECTION_ROW_LIMIT = 50

#: A page of the batched related read, and how many pages are read at most. A
#: table that holds more than that for these activities is read as far as the cap
#: and says so (`has_more`) rather than looking complete.
_PAGE_ROWS = 200
_MAX_PAGES = 5

#: The attachments of a request's activities. The limit is generous, the files of
#: twenty Changes are not many, and a cap that was hit would be reported.
_ATTACHMENT_ROWS = 500

#: The ServiceNow requests of one call run side by side, this many at a time.
_WORKERS = 4

_SYS_ID = re.compile(r"^[0-9a-f]{32}$")

PIECE_LOADED = "loaded"
PIECE_NOT_CONFIGURED = "not_configured"
PIECE_FORBIDDEN = "forbidden"
PIECE_NOT_FOUND = "not_found"
PIECE_ERROR = "error"


@dataclass(frozen=True)
class RecordForm:
    #: ``loaded`` / ``not_configured`` / ``forbidden`` / ``not_found`` / ``error``.
    state: str
    fields: list[FieldValue] = field(default_factory=list)
    #: True when the live planned window differs from the mirror's. The record is
    #: fresher than the board, and two schedules must not pass as one snapshot.
    schedule_changed: bool = False
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class AttachmentFile:
    sys_id: str
    file_name: str
    content_type: str | None
    size_bytes: int | None
    created_at: datetime | None
    created_by: str | None
    #: What is stored locally for the file (the record is served from PostgreSQL; a
    #: file read straight from the source - the manual comparison tool - is always
    #: ``available``):
    #:
    #: ``available``  the stored bytes are of the current source version;
    #: ``outdated``   the stored bytes are of an *earlier* version, a newer one is
    #:                known and its bytes are not stored yet (``update_state`` says why);
    #: ``pending``    nothing stored yet, the first fetch is waiting;
    #: ``failed``     nothing stored, and the last attempt failed;
    #: ``too_large``  larger than the supported limit: never stored, never fetched.
    content_state: str = "available"
    #: For an ``outdated`` file: what became of the newer version - ``pending``,
    #: ``failed`` or ``too_large``.
    update_state: str | None = None
    #: An opaque token of the stored bytes' version, for a URL that changes when they do.
    version: str | None = None
    #: The newest source version observed, and the version the stored bytes belong to.
    source_updated_at: datetime | None = None
    stored_updated_at: datetime | None = None
    #: When the stored bytes were published to PostgreSQL - the copy's own moment, never
    #: the source's.
    stored_published_at: datetime | None = None


@dataclass(frozen=True)
class AttachmentGroup:
    #: The file-attachment column's technical name, or None for the files added
    #: to the record itself.
    field: str | None
    label: str
    files: list[AttachmentFile]


@dataclass(frozen=True)
class RecordAttachments:
    #: ``loaded`` / ``not_configured`` / ``forbidden`` / ``error``.
    state: str
    groups: list[AttachmentGroup] = field(default_factory=list)


@dataclass(frozen=True)
class RecordSection:
    spec: related.SectionSpec
    state: str
    reason: str | None = None
    columns: list[metadata.FieldMeta] = field(default_factory=list)
    rows: list[related.RelatedRow] = field(default_factory=list)
    #: The number of rows the activity has, when this read saw them all.
    total: int | None = None
    #: More rows exist than are in `rows`, or may.
    has_more: bool = False


@dataclass(frozen=True)
class ActivityRecord:
    summary: MirrorSummary
    form: RecordForm
    attachments: RecordAttachments
    sections: list[RecordSection]


# --- what each request returns, before it is divided among the activities ----------


@dataclass(frozen=True)
class _Forms:
    state: str
    meta: metadata.RecordMeta | None = None
    records: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Files:
    state: str
    rows: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class _Table:
    spec: related.SectionSpec
    state: str
    reason: str | None = None
    meta: metadata.RelatedTableMeta | None = None
    by_parent: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: The read stopped at its page cap with more rows to come.
    capped: bool = False


def _state_of(error: ServiceNowError) -> str:
    return PIECE_FORBIDDEN if isinstance(error, ServiceNowAuthorizationError) else PIECE_ERROR


def _in(ids: list[str]) -> str:
    return ",".join(ids)


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _raw_instant(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _int(raw: object) -> int | None:
    text = related.identity(raw)
    return int(text) if text.isdigit() else None


# --- the form fields -------------------------------------------------------------------


def _read_forms(client: ServiceNowClient, ids: list[str], ttl_seconds: float) -> _Forms:
    try:
        meta = metadata.cached(
            (client.host, "record-meta", metadata.CHANGE_TABLE),
            ttl_seconds,
            lambda: metadata.read_record_meta(client, metadata.CHANGE_TABLE, FORM_FIELDS),
        )
        wanted = [name for name in FORM_FIELDS if name in meta.fields]
        files = [column.name for column in meta.attachment_fields]
        rows = client.get_records(
            metadata.CHANGE_TABLE,
            query=f"sys_idIN{_in(ids)}",
            fields=["sys_id", *wanted, *files],
            limit=len(ids),
            display_value="all",
        )
    except ServiceNowError as error:
        return _Forms(state=_state_of(error))
    return _Forms(
        state=PIECE_LOADED,
        meta=meta,
        records={related.identity(row.get("sys_id")): row for row in rows},
    )


def _value_of(raw: object, meta: metadata.FieldMeta) -> FieldValue:
    """One form field in the form the browser renders: the generic reading, or an added field's own.

    The added fields are read by the same function that reads the copy's stored form of them
    (:func:`.extra_fields.live_value`), so the copy and the source agree on what a list reads as.
    """
    if meta.name not in extra_fields.EXTRA_FIELDS:
        return convert(raw, meta)
    kind = KIND_BY_TYPE.get(meta.internal_type, "text")
    kind = "text" if kind == "html" else kind
    value, display = extra_fields.live_value(meta.name, raw)
    return FieldValue(meta.name, meta.label, kind, value, display)


def _form_of(summary: MirrorSummary, forms: _Forms, fetched_at: datetime) -> RecordForm:
    if forms.state != PIECE_LOADED or forms.meta is None:
        return RecordForm(state=forms.state)
    record = forms.records.get(summary.sys_id)
    if record is None:
        return RecordForm(state=PIECE_NOT_FOUND)

    known = forms.meta.fields
    values = [_value_of(record.get(name), known[name]) for name in FORM_FIELDS if name in known]
    live = {
        name: _instant(convert(record.get(name), known[name]).value)
        for name in ("start_date", "end_date")
        if name in known
    }
    changed = ("start_date" in live and live["start_date"] != summary.planned_start) or (
        "end_date" in live and live["end_date"] != summary.planned_end
    )
    return RecordForm(
        state=PIECE_LOADED,
        fields=values,
        schedule_changed=bool(changed),
        fetched_at=fetched_at,
    )


# --- the files --------------------------------------------------------------------------


def _read_files(client: ServiceNowClient, ids: list[str]) -> _Files:
    """Every attachment row of these activities: the paperclip's and the columns'."""
    table = metadata.CHANGE_TABLE
    try:
        rows = client.get_records(
            "sys_attachment",
            query=(
                f"table_sys_idIN{_in(ids)}"
                f"^table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}"
                "^ORDERBYsys_created_on^ORDERBYsys_id"
            ),
            fields=[
                "sys_id",
                "file_name",
                "table_name",
                "table_sys_id",
                "content_type",
                "size_bytes",
                "sys_created_on",
                "sys_created_by",
            ],
            limit=_ATTACHMENT_ROWS,
            display_value="false",
        )
    except ServiceNowError as error:
        return _Files(state=_state_of(error))
    return _Files(state=PIECE_LOADED, rows=rows)


def _file_of(row: dict[str, Any]) -> AttachmentFile:
    created = related.identity(row.get("sys_created_on"))
    return AttachmentFile(
        sys_id=related.identity(row.get("sys_id")),
        file_name=related.identity(row.get("file_name")) or "קובץ",
        content_type=related.identity(row.get("content_type")) or None,
        size_bytes=_int(row.get("size_bytes")),
        created_at=_raw_instant(created) if created else None,
        created_by=related.identity(row.get("sys_created_by")) or None,
    )


#: What the files that are not in a column are called.
GENERAL_FILES_LABEL = "קבצים מצורפים"


def _attachments_of(
    sys_id: str, forms: _Forms, files: _Files, owners: dict[str, list[dict[str, Any]]]
) -> RecordAttachments:
    """One activity's files, each in the column it belongs to.

    A file-attachment column holds the identity of its file, so a file is the one a
    column says it is. Where a column holds nothing the file can still be found by
    the table name ServiceNow files column attachments under and the column's own
    name; anything left over is a file added to the record. A column with no file
    is still listed - an empty "previous investigations" says nothing was
    uploaded, which is a statement and not an absence.
    """
    if files.state != PIECE_LOADED:
        return RecordAttachments(state=files.state)

    rows = owners.get(sys_id, [])
    record = forms.records.get(sys_id) if forms.state == PIECE_LOADED else None
    columns = forms.meta.attachment_fields if forms.meta is not None else ()

    claimed: set[str] = set()
    groups: list[AttachmentGroup] = []
    for column in columns:
        held = related.identity(record.get(column.name)) if record else ""
        matched: list[AttachmentFile] = []
        for row in rows:
            row_id = related.identity(row.get("sys_id"))
            filed_by_column = related.identity(row.get("table_name")).startswith(
                metadata.FIELD_ATTACHMENT_PREFIX
            )
            by_name = filed_by_column and related.identity(row.get("file_name")) == column.name
            if row_id == held or by_name:
                matched.append(_file_of(row))
                claimed.add(row_id)
        groups.append(AttachmentGroup(field=column.name, label=column.label, files=matched))

    loose = [_file_of(row) for row in rows if related.identity(row.get("sys_id")) not in claimed]
    if loose:
        groups.append(AttachmentGroup(field=None, label=GENERAL_FILES_LABEL, files=loose))
    return RecordAttachments(state=PIECE_LOADED, groups=groups)


# --- the related tables ---------------------------------------------------------------


def _read_table(
    client: ServiceNowClient, spec: related.SectionSpec, ids: list[str], ttl_seconds: float
) -> _Table:
    try:
        meta = related.load_meta(client, spec, ttl_seconds)
    except ServiceNowAuthorizationError:
        return _Table(spec, PIECE_FORBIDDEN, "metadata_forbidden")
    except ServiceNowError:
        return _Table(spec, PIECE_ERROR, "metadata_read_failed")
    if not meta.exists:
        return _Table(spec, "unavailable", meta.unresolved_reason, meta)
    parent = meta.parent_field
    if parent is None:
        return _Table(spec, "unmapped", meta.unresolved_reason, meta)

    columns = {column.name: column for column in meta.columns}
    fields = list(dict.fromkeys(["sys_id", parent, *columns]))
    query = f"{parent}IN{_in(ids)}{related.order_clause(columns)}"

    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    offset = 0
    capped = False
    try:
        for page in range(_MAX_PAGES):
            rows, total = client.get_records_page(
                spec.table,
                query=query,
                fields=fields,
                limit=_PAGE_ROWS,
                offset=offset,
                display_value="all",
            )
            for row in rows:
                by_parent[related.identity(row.get(parent))].append(row)
            offset += len(rows)
            finished = not rows or len(rows) < _PAGE_ROWS or (total is not None and offset >= total)
            if finished:
                break
            capped = page == _MAX_PAGES - 1
    except ServiceNowAuthorizationError:
        return _Table(spec, PIECE_FORBIDDEN, "rows_forbidden", meta)
    except ServiceNowError:
        return _Table(spec, PIECE_ERROR, "rows_read_failed", meta)
    return _Table(spec, PIECE_LOADED, None, meta, dict(by_parent), capped)


def _section_of(sys_id: str, table: _Table) -> RecordSection:
    columns = list(table.meta.columns) if table.meta is not None else []
    if table.state != PIECE_LOADED:
        return RecordSection(table.spec, table.state, table.reason, columns=columns)

    named = {column.name: column for column in columns}
    held = table.by_parent.get(sys_id, [])
    shown = held[:SECTION_ROW_LIMIT]
    return RecordSection(
        table.spec,
        PIECE_LOADED,
        columns=columns,
        rows=[
            related.RelatedRow(
                sys_id=related.identity(row.get("sys_id")),
                cells=[convert(row.get(name), column) for name, column in named.items()],
            )
            for row in shown
        ],
        # What the activity has is known when the read reached the end of the table's
        # rows for these activities - even if only the first rows are shown. A read
        # that stopped at its cap knows only a floor, and says so.
        total=None if table.capped else len(held),
        has_more=table.capped or len(held) > SECTION_ROW_LIMIT,
    )


# --- the whole call ---------------------------------------------------------------------


def _unconfigured(summary: MirrorSummary) -> ActivityRecord:
    return ActivityRecord(
        summary=summary,
        form=RecordForm(state=PIECE_NOT_CONFIGURED),
        attachments=RecordAttachments(state=PIECE_NOT_CONFIGURED),
        sections=[
            RecordSection(spec, PIECE_NOT_CONFIGURED, "servicenow_not_configured")
            for spec in related.SECTIONS
        ],
    )


def read_records(
    settings: Settings, summaries: dict[str, MirrorSummary]
) -> dict[str, ActivityRecord]:
    """The record of every activity in `summaries`, for the cost of one.

    `summaries` is keyed by `sys_id` and holds only activities the mirror knows; the
    caller has read it. At most :data:`MAX_RECORDS_PER_REQUEST` are accepted - the
    caller is the HTTP layer, which bounds the request before it gets here, and a
    larger call is a programming error rather than something to quietly truncate.
    """
    ids = list(summaries)
    if len(ids) > MAX_RECORDS_PER_REQUEST:
        raise ValueError(f"at most {MAX_RECORDS_PER_REQUEST} records may be read at once")
    for sys_id in ids:
        if not _SYS_ID.match(sys_id):
            raise ValueError("every sys_id must be 32 lowercase hex characters")
    if not ids:
        return {}

    try:
        client = open_client(settings)
    except ServiceNowConfigurationError:
        return {sys_id: _unconfigured(summary) for sys_id, summary in summaries.items()}

    ttl = settings.activity_coordination_metadata_ttl_seconds
    with client, ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        # `access.submit`, not `pool.submit`: the manual comparison's context must follow
        # its reads into the pool, or they are refused like any other caller's.
        forms_future = access.submit(pool, _read_forms, client, ids, ttl)
        files_future = access.submit(pool, _read_files, client, ids)
        table_futures = [
            access.submit(pool, _read_table, client, spec, ids, ttl) for spec in related.SECTIONS
        ]
        forms = forms_future.result()
        files = files_future.result()
        tables = [future.result() for future in table_futures]

    fetched_at = datetime.now(UTC)
    owners: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in files.rows:
        owners[related.identity(row.get("table_sys_id"))].append(row)

    return {
        sys_id: ActivityRecord(
            summary=summary,
            form=_form_of(summary, forms, fetched_at),
            attachments=_attachments_of(sys_id, forms, files, owners),
            sections=[_section_of(sys_id, table) for table in tables],
        )
        for sys_id, summary in summaries.items()
    }


__all__ = [
    "FORM_FIELDS",
    "GENERAL_FILES_LABEL",
    "MAX_RECORDS_PER_REQUEST",
    "RECORD_FIELDS",
    "SECTION_ROW_LIMIT",
    "ActivityRecord",
    "AttachmentFile",
    "AttachmentGroup",
    "RecordAttachments",
    "RecordForm",
    "RecordSection",
    "read_records",
]
