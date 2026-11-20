"""Activities' records, assembled from PostgreSQL alone.

The same record :mod:`.record` builds from ServiceNow - the ten form fields, the
files, the six related tables - read from the copy the background synchronisation
keeps (:mod:`app.services.activity_children`). The shapes are the live ones, so the
page cannot tell which source answered; what changes is that **nothing here reaches
ServiceNow**, however many records are asked for, and so loading a board's records in
the background no longer costs the source anything.

Where each piece comes from:

* **the form fields** - the Change mirror, which holds all ten (the description as
  the source holds it, reduced to plain text exactly as the live path reduces it).
  Their labels are the instance's own, kept in the stored ``form`` mapping, with the
  well-known English and Hebrew labels as a fallback. Present only for a field the
  dictionary had, like the live record. After the ten come the owner's added fields
  (:mod:`.extra_fields`), which are not typed columns but the mirror's registry
  ``attributes``;
* **the files** - ``activity_attachment_files`` (metadata only), placed in the file
  column that holds their identity (``activity_child_state.file_columns``) or filed
  under its name, the rest "קבצים מצורפים" - the live rules, unchanged;
* **the six tables** - ``activity_child_rows``, converted with the same function the
  live path uses, so a value reads the same whichever way it arrived.

**Honest states.** An activity whose related data was never published says
``not_synced`` - not an empty table. A section whose mapping is ``unavailable``,
``unmapped``, ``forbidden`` or ``changed`` says so; a section with no stored mapping
at all says ``not_synced``. Nothing is shown from a partly published activity: the
publication is per activity and all-or-nothing (see :mod:`.refresh`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, distinct, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.activity_children import (
    CONTENT_FAILED,
    CONTENT_OVERSIZE,
    KEY_FILES,
    KEY_FORM,
    SOURCE_CHANGED,
    SOURCE_ERROR,
    SOURCE_FORBIDDEN,
    SOURCE_MAPPED,
    SOURCE_UNAVAILABLE,
    SOURCE_UNMAPPED,
    ActivityAttachmentContent,
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildSource,
    ActivityChildState,
)
from app.models.servicenow import (
    CHANGE_U_STATE_LABELS,
    CHANGE_U_TYPE_LABELS,
    ChangeRequest,
)
from app.services.activity_children.mapping import SectionMapping, load_mappings
from app.services.activity_coordination import extra_fields, metadata, related
from app.services.activity_coordination.detail import MirrorSummary
from app.services.activity_coordination.record import (
    GENERAL_FILES_LABEL,
    PIECE_LOADED,
    RECORD_FIELDS,
    SECTION_ROW_LIMIT,
    ActivityRecord,
    AttachmentFile,
    AttachmentGroup,
    RecordAttachments,
    RecordForm,
    RecordSection,
)
from app.services.activity_coordination.values import KIND_BY_TYPE, FieldValue, convert, plain_text
from app.services.servicenow.config import configured_instance

PIECE_NOT_SYNCED = "not_synced"

#: What the stored mapping did not name: the labels the instance gives the fields on
#: the owner's form, in English for the standard fields and Hebrew for the company's.
FALLBACK_LABELS: dict[str, tuple[str, str]] = {
    "number": ("Number", "text"),
    "assignment_group": ("Assignment group", "reference"),
    "business_service": ("Service", "reference"),
    "short_description": ("Short description", "text"),
    "description": ("Description", "text"),
    "u_state": ("סטטוס פעילות", "choice"),
    "u_type": ("סוג פעילות", "choice"),
    "start_date": ("Planned start date", "datetime"),
    "u_duration": ("משך מתוכנן", "duration"),
    "end_date": ("Planned end date", "datetime"),
}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# --- the form --------------------------------------------------------------------


def _form_fields(row: ChangeRequest, mappings: Mapping[str, SectionMapping]) -> list[FieldValue]:
    stored = mappings.get(KEY_FORM)
    known = {c.name: c for c in stored.columns} if stored is not None else None

    def label(name: str) -> str:
        if known and name in known:
            return known[name].label
        return FALLBACK_LABELS[name][0]

    duration = row.u_duration if row.u_duration is not None else row.db_duration
    description = (plain_text(row.description) or None) if row.description else None
    values: dict[str, tuple[str, str | None, str | None]] = {
        "number": ("text", row.number, row.number),
        "assignment_group": (
            "reference",
            (row.assignment_group or "").strip() or None,
            (row.assignment_group or "").strip() or None,
        ),
        "business_service": (
            "reference",
            (row.business_service or "").strip() or None,
            (row.business_service or "").strip() or None,
        ),
        "short_description": ("text", row.short_description, row.short_description),
        "description": ("text", description, description),
        "u_state": (
            "choice",
            None if row.u_state is None else str(row.u_state),
            None
            if row.u_state is None
            else CHANGE_U_STATE_LABELS.get(row.u_state, f"מצב {row.u_state}"),
        ),
        "u_type": (
            "choice",
            None if row.u_type is None else str(row.u_type),
            None
            if row.u_type is None
            else CHANGE_U_TYPE_LABELS.get(row.u_type, f"סוג {row.u_type}"),
        ),
        "start_date": ("datetime", _iso(row.start_date), _iso(row.start_date)),
        "u_duration": (
            "duration",
            None if duration is None else str(int(duration.total_seconds())),
            None,
        ),
        "end_date": ("datetime", _iso(row.end_date), _iso(row.end_date)),
    }
    fields: list[FieldValue] = []
    for name in RECORD_FIELDS:
        if known is not None and name not in known:
            continue  # the dictionary did not have it: absent, like the live record
        kind, value, display = values[name]
        if known is not None:
            # The kind the live record gives the same field: from the dictionary's
            # type (an integer state is a number there, not a choice).
            kind = KIND_BY_TYPE.get(known[name].internal_type, "text")
            kind = "text" if kind == "html" else kind
        fields.append(FieldValue(name, label(name), kind, value, display))

    # The added form fields (the owner, 2026-11-04) follow the ten. They are the registry's
    # `attributes`, not typed columns: a field the instance sent (even empty) is present, a field
    # its dictionary has is present (an activity without a value says so), and a field neither
    # knows is absent - like the live record.
    attributes = row.attributes or {}
    for name, key in extra_fields.EXTRA_FIELDS.items():
        meta = known.get(name) if known is not None else None
        if known is not None and meta is None and key not in attributes:
            continue
        kind = "text"
        if meta is not None:
            kind = KIND_BY_TYPE.get(meta.internal_type, "text")
            kind = "text" if kind == "html" else kind
        value, display = extra_fields.stored_value(name, attributes.get(key))
        shown = meta.label if meta else extra_fields.FALLBACK_LABELS[name]
        fields.append(FieldValue(name, shown, kind, value, display))
    return fields


# --- the files -------------------------------------------------------------------


@dataclass(frozen=True)
class StoredFile:
    """One file as the copy holds it: the observed metadata, and the stored version if any.

    ``stored_*`` come from the *content* row and describe the bytes that would be served;
    the bytes themselves are never selected here.
    """

    file: ActivityAttachmentFile
    stored_updated_at: datetime | None
    stored_bytes: int | None
    stored_sha256: str | None
    stored_name: str | None
    stored_type: str | None
    stored_published_at: datetime | None


def served_instance(session: Session, settings: Settings) -> str:
    """The instance whose copy the pages serve: the configured one, else the stored one.

    The local copy is **identified**, not configured: every stored file carries the instance
    it came from, and every verified mapping the instance it was verified against. Serving
    must not depend on ``SERVICENOW_URL`` being set - an environment that only *reads* the
    copy (a restore, a read-only replica, an unconfigured start) has no URL and still has
    every file - but it must never mix instances either, so:

    * with a URL configured, that instance, exactly as before: a copy of *another* instance
      (a clone, a different company) is not served;
    * without one, the single instance the stored copy names, if it names exactly one;
    * if it names none, or more than one, nothing is served (``""`` matches no stored row) -
      the page says the files are not synchronised rather than guess between instances.

    The identity is never inferred from a ``sys_id`` alone.
    """
    configured = configured_instance(settings)
    if configured:
        return configured
    stored: set[str] = set()
    stored.update(
        session.execute(
            select(distinct(ActivityChildSource.instance_host)).where(
                ActivityChildSource.instance_host.is_not(None)
            )
        ).scalars()
    )
    stored.update(
        session.execute(select(distinct(ActivityAttachmentFile.source_instance))).scalars()
    )
    stored.discard("")
    return next(iter(stored)) if len(stored) == 1 else ""


def version_token(updated_at: datetime, sha256: str) -> str:
    """A token that changes whenever the stored bytes' version does: ``<epoch>-<digest>``."""
    return f"{int(updated_at.timestamp())}-{sha256[:12]}"


def _content_state(stored: StoredFile) -> tuple[str, str | None]:
    file = stored.file
    problem = (
        "too_large"
        if file.content_status == CONTENT_OVERSIZE
        else "failed"
        if file.content_status == CONTENT_FAILED
        else "pending"
    )
    if stored.stored_updated_at is None:
        return problem, None
    current = file.source_updated_at is None or stored.stored_updated_at >= file.source_updated_at
    return ("available", None) if current else ("outdated", problem)


def _file_of(stored: StoredFile) -> AttachmentFile:
    """What the record says about a file: the version it can *serve*, and the state."""
    file = stored.file
    state, update_state = _content_state(stored)
    serving = stored.stored_updated_at is not None
    return AttachmentFile(
        sys_id=file.sys_id,
        file_name=(stored.stored_name if serving else None) or file.file_name or "קובץ",
        content_type=(stored.stored_type if serving else file.content_type),
        size_bytes=stored.stored_bytes if serving else file.size_bytes,
        created_at=file.source_created_at,
        created_by=file.source_created_by,
        content_state=state,
        update_state=update_state,
        version=(
            version_token(stored.stored_updated_at, stored.stored_sha256 or "")
            if serving and stored.stored_updated_at is not None
            else None
        ),
        source_updated_at=file.source_updated_at,
        stored_updated_at=stored.stored_updated_at,
        stored_published_at=stored.stored_published_at,
    )


def _attachments(
    files: list[StoredFile],
    held: Mapping[str, Any],
    mappings: Mapping[str, SectionMapping],
) -> RecordAttachments:
    """One activity's files, each in the column it belongs to (the live rules)."""
    columns = mappings[KEY_FILES].columns if KEY_FILES in mappings else ()
    claimed: set[str] = set()
    groups: list[AttachmentGroup] = []
    for column in columns:
        identity = str(held.get(column.name) or "")
        matched: list[AttachmentFile] = []
        for stored in files:
            row = stored.file
            filed_by_column = row.table_name.startswith(metadata.FIELD_ATTACHMENT_PREFIX)
            by_name = filed_by_column and row.file_name == column.name
            if row.sys_id == identity or by_name:
                matched.append(_file_of(stored))
                claimed.add(row.sys_id)
        groups.append(AttachmentGroup(field=column.name, label=column.label, files=matched))
    loose = [_file_of(stored) for stored in files if stored.file.sys_id not in claimed]
    if loose:
        groups.append(AttachmentGroup(field=None, label=GENERAL_FILES_LABEL, files=loose))
    return RecordAttachments(state=PIECE_LOADED, groups=groups)


# --- the six tables --------------------------------------------------------------


def _order_key(mapping: SectionMapping) -> Any:
    order = mapping.order_field

    def key(row: ActivityChildRow) -> tuple[Any, ...]:
        number: float | None = None
        if order:
            raw = row.values.get(order)
            text = raw.get("value") if isinstance(raw, dict) else raw
            try:
                number = float(text) if text not in (None, "") else None
            except (TypeError, ValueError):
                number = None
        created = row.source_created_at or datetime.min.replace(tzinfo=UTC)
        return (number is None, number or 0.0, created, row.sys_id)

    return key


def _section(
    spec: related.SectionSpec,
    mapping: SectionMapping | None,
    rows: list[ActivityChildRow],
    published: bool,
) -> RecordSection:
    if mapping is None:
        return RecordSection(spec, PIECE_NOT_SYNCED, "no_mapping")
    columns = list(mapping.columns)
    if mapping.state == SOURCE_UNAVAILABLE:
        return RecordSection(
            spec, "unavailable", mapping.reason or "table_not_found", columns=columns
        )
    if mapping.state == SOURCE_UNMAPPED:
        return RecordSection(spec, "unmapped", mapping.reason, columns=columns)
    if mapping.state == SOURCE_FORBIDDEN:
        return RecordSection(spec, "forbidden", mapping.reason, columns=columns)
    if mapping.state in (SOURCE_CHANGED, SOURCE_ERROR):
        return RecordSection(spec, mapping.state, mapping.reason, columns=columns)
    if mapping.state != SOURCE_MAPPED or not published:
        return RecordSection(spec, PIECE_NOT_SYNCED, None, columns=columns)

    named = mapping.column_map()
    ordered = sorted(rows, key=_order_key(mapping))
    shown = ordered[:SECTION_ROW_LIMIT]
    return RecordSection(
        spec,
        PIECE_LOADED,
        columns=columns,
        rows=[
            related.RelatedRow(
                sys_id=row.sys_id,
                cells=[convert(row.values.get(name), column) for name, column in named.items()],
            )
            for row in shown
        ],
        total=len(ordered),
        has_more=len(ordered) > SECTION_ROW_LIMIT,
    )


# --- the whole call --------------------------------------------------------------


def read_records_db(
    session: Session,
    summaries: Mapping[str, MirrorSummary],
    *,
    instance: str,
    fetched_at: datetime | None = None,
) -> dict[str, ActivityRecord]:
    """The record of every activity in `summaries`, from PostgreSQL, in few statements.

    `fetched_at` is when the copy of the Change itself was last checked against the
    source (the mirror's own last complete cycle); the caller knows it. `instance` is the
    source instance the copy belongs to: a file of another instance is not this record's.

    The files are read in the same statement as the version of their stored bytes, so
    what the record says about a file is the version that would be served - and no
    byte is selected.
    """
    ids = list(summaries)
    if not ids:
        return {}
    mappings = load_mappings(session)

    changes = {
        row.sys_id: row
        for row in session.execute(
            select(ChangeRequest).where(ChangeRequest.sys_id.in_(ids))
        ).scalars()
    }
    states = {
        state.activity_sys_id: state
        for state in session.execute(
            select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(ids))
        ).scalars()
    }
    rows_by: dict[str, dict[str, list[ActivityChildRow]]] = defaultdict(lambda: defaultdict(list))
    for row in session.execute(
        select(ActivityChildRow).where(
            ActivityChildRow.activity_sys_id.in_(ids), ActivityChildRow.missing_at.is_(None)
        )
    ).scalars():
        rows_by[row.activity_sys_id][row.section_key].append(row)
    files_by: dict[str, list[StoredFile]] = defaultdict(list)
    content = ActivityAttachmentContent
    file_model = ActivityAttachmentFile
    for row in session.execute(
        select(
            file_model,
            content.source_updated_at,
            content.byte_count,
            content.sha256,
            content.file_name,
            content.content_type,
            content.published_at,
        )
        .outerjoin(
            content,
            and_(
                content.source_instance == file_model.source_instance,
                content.sys_id == file_model.sys_id,
            ),
        )
        .where(
            file_model.source_instance == instance,
            file_model.activity_sys_id.in_(ids),
            file_model.missing_at.is_(None),
        )
        .order_by(file_model.source_created_at, file_model.sys_id)
    ).all():
        files_by[row[0].activity_sys_id].append(StoredFile(row[0], *row[1:]))

    records: dict[str, ActivityRecord] = {}
    for sys_id, summary in summaries.items():
        change = changes.get(sys_id)
        state = states.get(sys_id)
        published = state is not None and state.synced_at is not None
        form = (
            RecordForm(
                state=PIECE_LOADED,
                fields=_form_fields(change, mappings),
                schedule_changed=False,
                fetched_at=fetched_at,
            )
            if change is not None
            else RecordForm(state="not_found")
        )
        if published and state is not None:
            attachments = _attachments(files_by.get(sys_id, []), state.file_columns, mappings)
        else:
            attachments = RecordAttachments(state=PIECE_NOT_SYNCED)
        records[sys_id] = ActivityRecord(
            summary=summary,
            form=form,
            attachments=attachments,
            sections=[
                _section(
                    spec,
                    mappings.get(spec.key),
                    rows_by.get(sys_id, {}).get(spec.key, []),
                    published,
                )
                for spec in related.SECTIONS
            ],
        )
    return records


@dataclass(frozen=True)
class Publication:
    """Where one activity's related data stands, for the record's freshness."""

    published_at: datetime | None
    #: A change was reported that the published data has not caught up with.
    waiting: bool
    #: The last attempt to read it failed: what is shown is from an earlier read.
    refresh_failed: bool
    #: The source stopped listing something that is still shown, and the removal is held
    #: back until a later complete read confirms it (``activity_child_state.pending_removals``).
    removal_pending: bool = False


def publications(session: Session, ids: Iterable[str]) -> dict[str, Publication]:
    wanted = list(ids)
    if not wanted:
        return {}
    found = {
        state.activity_sys_id: Publication(
            published_at=state.synced_at,
            waiting=state.dirty_since is not None or bool(state.pending_removals),
            refresh_failed=(state.failure_count or 0) > 0,
            removal_pending=bool(state.pending_removals),
        )
        for state in session.execute(
            select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(wanted))
        ).scalars()
    }
    return {sys_id: found.get(sys_id, Publication(None, False, False)) for sys_id in wanted}


def published_at(session: Session, ids: Iterable[str]) -> dict[str, datetime | None]:
    """When each activity's related data was last published, if ever."""
    wanted = list(ids)
    if not wanted:
        return {}
    found = {
        state.activity_sys_id: state.synced_at
        for state in session.execute(
            select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(wanted))
        ).scalars()
    }
    return {sys_id: found.get(sys_id) for sys_id in wanted}


def read_section_db(
    session: Session, spec: related.SectionSpec, sys_id: str, *, offset: int, limit: int
) -> related.SectionResult:
    """One section's rows from PostgreSQL, a page at a time."""
    mappings = load_mappings(session)
    mapping = mappings.get(spec.key)
    state = session.get(ActivityChildState, sys_id)
    published = state is not None and state.synced_at is not None
    if mapping is None:
        return related.SectionResult(
            spec, PIECE_NOT_SYNCED, "no_mapping", offset=offset, limit=limit
        )
    columns = list(mapping.columns)
    base: dict[str, Any] = {
        "parent_field": mapping.parent_field,
        "relationship_source": mapping.relationship_source,
        "columns": columns,
        "offset": offset,
        "limit": limit,
    }
    if mapping.state == SOURCE_UNAVAILABLE:
        return related.SectionResult(
            spec, "unavailable", mapping.reason or "table_not_found", **base
        )
    if mapping.state == SOURCE_UNMAPPED:
        return related.SectionResult(spec, "unmapped", mapping.reason, **base)
    if mapping.state == SOURCE_FORBIDDEN:
        return related.SectionResult(spec, "forbidden", mapping.reason, **base)
    if mapping.state in (SOURCE_CHANGED, SOURCE_ERROR):
        return related.SectionResult(spec, mapping.state, mapping.reason, **base)
    if not published:
        return related.SectionResult(spec, PIECE_NOT_SYNCED, None, **base)

    held = sorted(
        session.execute(
            select(ActivityChildRow).where(
                ActivityChildRow.activity_sys_id == sys_id,
                ActivityChildRow.section_key == spec.key,
                ActivityChildRow.missing_at.is_(None),
            )
        ).scalars(),
        key=_order_key(mapping),
    )
    named = mapping.column_map()
    page = held[offset : offset + limit]
    return related.SectionResult(
        spec,
        PIECE_LOADED,
        rows=[
            related.RelatedRow(
                sys_id=row.sys_id,
                cells=[convert(row.values.get(name), column) for name, column in named.items()],
            )
            for row in page
        ],
        total=len(held),
        **base,
    )


__all__ = [
    "FALLBACK_LABELS",
    "PIECE_NOT_SYNCED",
    "Publication",
    "StoredFile",
    "version_token",
    "publications",
    "published_at",
    "read_records_db",
    "read_section_db",
]
