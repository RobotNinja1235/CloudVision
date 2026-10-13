"""Finding out which activities' related data changed in ServiceNow.

A child row changing says nothing about its Change: editing a rollback step stamps
the *step's* ``sys_updated_on``, not the Change's. So the parent's own watermark
cannot find it, and every related table - and the file metadata - has a watermark of
its own, walked the way the Change mirror's is: by ``(sys_updated_on, sys_id)``, a
strict total order, in keyset pages.

**Detection does not copy rows.** It reads only the identity, the timestamp and the
parent column of what changed, and *marks the activities concerned as waiting*; the
refresh (:mod:`.refresh`) then reads those activities whole and publishes them
together. The cursor and the marks are written in one transaction, so a position
never moves past a change whose mark was not stored.

A row that moved from one activity to another dirties both: the new parent from the
source, the old one from the copy's own record of where the row used to be.

**The first run has nothing to walk from.** A stream with no cursor starts from "a
little before now"; everything older is covered by the fill, which reads every
activity the copy has not published yet. (Starting from the epoch would mark every
activity waiting on the first cycle for no reason, and starting from "now" without
the fill would lose what was there before.)

The cursor, the second-sealing and the ordering are the Change mirror's own
(:mod:`app.services.sync.cursor`): a position inside a second the source may still be
writing into is written down as the second itself and read again whole.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.activity_children import (
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildState,
)
from app.models.servicenow import ChangeRequest
from app.services.activity_children.mapping import (
    SOURCE_NAME,
    STREAM_ATTACHMENTS,
    SectionMapping,
)
from app.services.activity_children.refresh import sections_to_read
from app.services.activity_coordination import metadata, related
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError, ServiceNowSchemaMismatchError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import watermark
from app.services.sync.cursor import (
    SyncCursor,
    build_single_query,
    closed_through,
    cursor_of,
)

logger = get_logger(__name__)

DATE_FIELD = "sys_updated_on"


@dataclass
class StreamResult:
    stream: str
    status: str = "succeeded"
    pages: int = 0
    rows_seen: int = 0
    activities_marked: int = 0
    error: str | None = None
    #: The position the stream's cursor was before and after.
    started_at: datetime | None = None
    ended_at: datetime | None = None


@dataclass
class DetectOutcome:
    streams: list[StreamResult] = field(default_factory=list)

    @property
    def failed(self) -> list[StreamResult]:
        return [s for s in self.streams if s.status == "failed"]


def _walk(
    client: ServiceNowClient,
    table: str,
    *,
    fields: list[str],
    extra_query: str,
    cursor: SyncCursor,
    sync_to: datetime,
    page_size: int,
) -> Iterator[tuple[list[dict[str, Any]], SyncCursor]]:
    """Yield pages of changed rows by position, each with where it ends.

    The same single-query keyset walk the Change mirror uses: everything after the cursor -
    the rest of its second or anything later, both branches of one ``^NQ`` query, with the
    upper bound and this stream's scope (``extra_query``, the attachment stream's table
    filter) on each - ordered by ``sys_updated_on`` and ``sys_id``. A full page is followed by
    the same query from the exact row it ended on; a short one ends the walk.
    """
    while True:
        query = build_single_query(DATE_FIELD, cursor, sync_to, scope=extra_query)
        raw = client.get_records(
            table, query=query, fields=fields, limit=page_size, display_value="false"
        )
        page = [row for row in raw if cursor.precedes(*cursor_of(row, DATE_FIELD))]
        if raw and not page:
            raise ServiceNowSchemaMismatchError(
                f"{table}: the source returned {len(raw)} row(s) at or before the requested "
                "cursor boundary, so synchronisation cannot make progress"
            )
        if page:
            ends = cursor
            for row in page:
                ends = ends.advanced_to(*cursor_of(row, DATE_FIELD))
            if ends == cursor:
                raise ServiceNowSchemaMismatchError(
                    f"{table}: a page returned rows that do not advance the cursor"
                )
            yield page, ends
            cursor = ends
        if len(raw) < page_size:
            return


def _mark_waiting(session: Session, activities: set[str], now: datetime) -> int:
    """Mark the activities - the ones the mirror knows - as waiting for a refresh."""
    if not activities:
        return 0
    known = set(
        session.execute(
            select(ChangeRequest.sys_id).where(ChangeRequest.sys_id.in_(sorted(activities)))
        ).scalars()
    )
    if not known:
        return 0
    statement = pg_insert(ActivityChildState).values(
        [{"activity_sys_id": activity, "dirty_since": now} for activity in sorted(known)]
    )
    # Already waiting keeps its original time: that is how long it has been waiting.
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[ActivityChildState.activity_sys_id],
            set_={"dirty_since": statement.excluded.dirty_since},
            where=ActivityChildState.dirty_since.is_(None),
        )
    )
    return len(known)


@dataclass(frozen=True)
class _Stream:
    name: str
    table: str
    parent_field: str
    #: An extra encoded-query condition (the attachment stream's table filter).
    extra_query: str
    #: The columns that say who the row belongs to.
    fields: list[str]
    #: How the copy remembers where it filed this row, to find the parent it left.
    previous_parent: Any


def _streams(mappings: Mapping[str, SectionMapping]) -> list[_Stream]:
    result = [
        _Stream(
            name=mapping.table,
            table=mapping.table,
            parent_field=mapping.parent_field or "",
            extra_query="",
            fields=["sys_id", DATE_FIELD, mapping.parent_field or ""],
            previous_parent=ActivityChildRow,
        )
        for mapping in sections_to_read(mappings).values()
    ]
    table = metadata.CHANGE_TABLE
    result.append(
        _Stream(
            name=STREAM_ATTACHMENTS,
            table="sys_attachment",
            parent_field="table_sys_id",
            extra_query=f"table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}",
            fields=["sys_id", DATE_FIELD, "table_sys_id", "table_name"],
            previous_parent=ActivityAttachmentFile,
        )
    )
    return result


def _previous_parents(
    session: Session,
    stream: _Stream,
    row_ids: list[str],
    parents_now: dict[str, str],
    *,
    instance: str,
) -> set[str]:
    """The activities these rows used to be filed under, where that differs."""
    if not row_ids:
        return set()
    model = stream.previous_parent
    statement = select(model.sys_id, model.activity_sys_id).where(model.sys_id.in_(row_ids))
    if model is ActivityAttachmentFile:
        # A file is the one *this instance* calls that.
        statement = statement.where(ActivityAttachmentFile.source_instance == instance)
    stored = session.execute(statement).all()
    return {
        activity
        for sys_id, activity in stored
        if parents_now.get(sys_id) is not None and parents_now[sys_id] != activity
    }


def _detect_stream(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    stream: _Stream,
    *,
    instance: str,
    page_size: int,
    sync_to: datetime,
    skew: timedelta,
    now: datetime,
) -> StreamResult:
    result = StreamResult(stream=stream.name)
    with session_factory() as session:
        state = watermark.get_watermark(session, source_table=stream.name, source_name=SOURCE_NAME)
        if state is None:
            # First run for this stream: begin a little before now. Everything older
            # is the fill's.
            start = SyncCursor(updated_at=sync_to - timedelta(minutes=5), sys_id=None)
            watermark.set_cursor(
                session, source_table=stream.name, cursor=start, source_name=SOURCE_NAME
            )
            session.commit()
            result.started_at = result.ended_at = start.updated_at
            return result
        cursor = watermark.require_cursor(
            session, source_table=stream.name, source_name=SOURCE_NAME
        )
        session.commit()
    result.started_at = cursor.updated_at
    result.ended_at = cursor.updated_at

    try:
        for page, ends_at in _walk(
            client,
            stream.table,
            fields=stream.fields,
            extra_query=stream.extra_query,
            cursor=cursor,
            sync_to=sync_to,
            page_size=page_size,
        ):
            sealed = ends_at.sealed_below(closed_through(sync_to, skew))
            parents = {
                related.identity(row.get("sys_id")): related.identity(row.get(stream.parent_field))
                for row in page
            }
            with session_factory() as session:
                affected = {parent for parent in parents.values() if parent}
                affected |= _previous_parents(
                    session, stream, list(parents), parents, instance=instance
                )
                result.activities_marked += _mark_waiting(session, affected, now)
                # The position moves in the same transaction that stores the marks.
                watermark.set_cursor(
                    session, source_table=stream.name, cursor=sealed, source_name=SOURCE_NAME
                )
                session.commit()
            result.pages += 1
            result.rows_seen += len(page)
            result.ended_at = sealed.updated_at
    except ServiceNowError as error:
        result.status = "failed"
        result.error = sanitize_message(error)
        logger.warning(
            "activity_children_detect_failed",
            extra={"component": "activity_children", "stream": stream.name, "error": result.error},
        )
    return result


def mark_parents_with_file_columns_changed(session: Session, *, now: datetime) -> int:
    """Activities whose Change was edited since their data was published.

    Only needed because a file column's value lives on the Change itself, and the
    Change's edits are found by the mirror's own synchronisation, not by a stream of
    this module. The cost of a false alarm is one activity read again.
    """
    changed = (
        session.execute(
            select(ChangeRequest.sys_id)
            .join(ActivityChildState, ActivityChildState.activity_sys_id == ChangeRequest.sys_id)
            .where(
                ActivityChildState.synced_at.is_not(None),
                ActivityChildState.dirty_since.is_(None),
                ChangeRequest.sys_updated_on > ActivityChildState.synced_at,
            )
        )
        .scalars()
        .all()
    )
    return _mark_waiting(session, set(changed), now)


def detect_changes(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    mappings: Mapping[str, SectionMapping],
    *,
    instance: str,
    page_size: int,
    clock_skew_seconds: int = 1,
    has_file_columns: bool = False,
    skip_streams: frozenset[str] = frozenset(),
    now: datetime | None = None,
) -> DetectOutcome:
    """Walk every stream from its cursor, marking the activities that changed.

    ``skip_streams`` names streams not to ask for. The files' stream is skipped while the files
    window is on: that one list is the answer for the window's files (and sees what a scan cannot -
    deletions), so asking the same table twice in a cycle buys nothing.
    """
    moment = now or datetime.now(UTC)
    outcome = DetectOutcome()
    for stream in _streams(mappings):
        if stream.name in skip_streams:
            continue
        outcome.streams.append(
            _detect_stream(
                client,
                session_factory,
                stream,
                instance=instance,
                page_size=page_size,
                sync_to=moment,
                skew=timedelta(seconds=clock_skew_seconds),
                now=moment,
            )
        )
    if has_file_columns:
        with session_factory() as session:
            marked = mark_parents_with_file_columns_changed(session, now=moment)
            session.commit()
        outcome.streams.append(
            StreamResult(stream="change_request.file_columns", activities_marked=marked)
        )
    return outcome


__all__ = [
    "DATE_FIELD",
    "DetectOutcome",
    "StreamResult",
    "detect_changes",
    "mark_parents_with_file_columns_changed",
]
