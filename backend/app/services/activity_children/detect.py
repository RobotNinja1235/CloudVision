"""Finding out which activities' related data changed in ServiceNow.

A child row changing says nothing about its Change: editing a rollback step stamps
the *step's* ``sys_updated_on``, not the Change's. So the parent's own watermark
cannot find it, and every related table - and the file metadata - has a watermark of
its own, walked the way the Change mirror's is: by ``(sys_updated_on, sys_id)``, a
strict total order, in keyset pages.

**Detection does not copy rows - except in the delta mode.** It reads only the identity, the
timestamp and the parent column of what changed, and *marks the activities concerned as waiting*;
the refresh (:mod:`.refresh`) then reads those activities whole and publishes them together. The
cursor and the marks are written in one transaction, so a position never moves past a change whose
mark was not stored. In the strict single-request mode (the hourly budget) that second look would
be a second request to a table already spent for the slot, so the delta mode asks for the approved
columns and applies the rows themselves (:mod:`.delta`), again in the transaction that moves the
cursor.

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

**The hourly budget.** With the strict single request on (the default of a deployment), a stream
is asked **once per slot**: its table's request is claimed in ``servicenow_request_claims``
*before* it is sent, so a start-up after a restart, or a second worker, inside the same hour finds
the claim and asks nothing (``slot_claimed`` - not a failure; the next slot takes the whole gap
from the stream's cursor). The one request has no second page and no retry: an answer that is not
*shown* to be the whole window - it fills the limit, the instance counts it larger, sends no count,
or names a next page - **blocks** the stream (``blocked_capacity`` / ``incomplete_response``) -
nothing is marked and the cursor does not move. The activities' refresh (:mod:`.refresh`) is not
part of this budget.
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
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.services.activity_children import delta
from app.services.activity_children.mapping import (
    SOURCE_NAME,
    STREAM_ATTACHMENTS,
    SectionMapping,
)
from app.services.activity_children.refresh import sections_to_read
from app.services.activity_coordination import metadata, related
from app.services.servicenow import access, completeness
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError, ServiceNowSchemaMismatchError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import quiet, watermark
from app.services.sync.cursor import (
    SyncCursor,
    build_single_query,
    closed_through,
    cursor_of,
)
from app.services.sync.plan_support import blockage_for
from app.services.sync.results import INCOMPLETE_RESPONSE, STATUS_SKIPPED
from app.services.sync.slots import SLOT_CLAIMED, Claim, SlotBudget

logger = get_logger(__name__)

DATE_FIELD = "sys_updated_on"


class StreamCapacityBlocked(RuntimeError):
    """A stream's one allowed answer is not shown to hold the whole window (strict mode).

    ``reason`` is why (see :mod:`app.services.servicenow.completeness`) and ``blockage`` the label
    the stream's result carries: a window larger than the answer, or an answer that proves nothing.
    """

    def __init__(self, message: str, *, reason: str = completeness.REASON_AT_LIMIT) -> None:
        super().__init__(message)
        self.reason = reason

    @property
    def blockage(self) -> str:
        return blockage_for(self.reason)


@dataclass
class StreamResult:
    stream: str
    status: str = "succeeded"
    pages: int = 0
    rows_seen: int = 0
    activities_marked: int = 0
    #: The delta mode: rows applied from the stream's one read, and the activities they touch
    #: (a moved row touches two). Nothing is marked to be read again.
    rows_applied: int = 0
    activities_touched: int = 0
    error: str | None = None
    #: The position the stream's cursor was before and after.
    started_at: datetime | None = None
    ended_at: datetime | None = None
    #: Why a stream that was not read, or not completed, did not advance: ``slot_claimed`` (the
    #: table was already asked in this hourly slot), ``blocked_capacity`` (the one answer may
    #: have been cut off) or ``quiet_dependent`` (nothing gave a reason to ask: see
    #: :mod:`app.services.sync.quiet`). None for a stream that was read.
    blockage: str | None = None
    #: The word that says why the read was sent or skipped (``parent_moved``, ``retry``,
    #: ``quiet`` ...); None when no decision was made (the catch-up asks every stream).
    decision: str | None = None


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
    strict: bool = False,
    require_total: bool = True,
    display_value: str = "false",
    overlap_seconds: int = 0,
) -> Iterator[tuple[list[dict[str, Any]], SyncCursor, bool]]:
    """Yield pages of changed rows by position, each with where it ends and whether it is the last.

    The same single-query keyset walk the Change mirror uses: everything after the cursor -
    the rest of its second or anything later, both branches of one ``^NQ`` query, with the
    upper bound and this stream's scope (``extra_query``, the attachment stream's table
    filter) on each - ordered by ``sys_updated_on`` and ``sys_id``. A full page is followed by
    the same query from the exact row it ended on; a short one ends the walk.

    ``strict`` makes it one request and no more: the answer is read for what it says about
    itself (the instance's ``X-Total-Count`` and any next page), and one that is not *shown* to
    be the whole window - it fills the limit, the count says more, or says nothing, or a next
    page is named - raises :class:`StreamCapacityBlocked` instead of being followed by a second
    page. ``page_size`` is then the limit of that one request.

    ``overlap_seconds`` makes the first request reach back from the position (an exact one too):
    a row that became visible late - committed after the timestamp it carries, at or before the
    position - is behind a cursor that asks only for what follows, and is never seen otherwise.
    The few rows read twice are applied again in place (the rows are keyed by ``sys_id``), and the
    position still never moves backwards. Later pages of a walk continue from where the walk is.
    """
    first = True
    while True:
        read = (
            watermark.resolve_read_cursor(cursor, overlap_seconds)
            if first and overlap_seconds > 0
            else cursor
        )
        first = False
        query = build_single_query(DATE_FIELD, read, sync_to, scope=extra_query)
        if strict:
            # No ``sysparm_limit``: the instance's own default page applies (the owner's rule,
            # 2026-11-06); the answer is judged against ``page_size`` (the strict page limit).
            answer = client.get_records_envelope(
                table, query=query, fields=fields, limit=None, display_value=display_value
            )
            raw = answer.rows
            verdict = completeness.judge(answer, limit=page_size, require_total=require_total)
            if not verdict.complete:
                assert verdict.reason is not None
                remedy = (
                    "look at what the instance sends (X-Total-Count, Link), or decide with "
                    "SERVICENOW_SYNC_REQUIRE_TOTAL_COUNT"
                    if blockage_for(verdict.reason) == INCOMPLETE_RESPONSE
                    else "the window holds more than one answer can: set "
                    "SERVICENOW_SYNC_STRICT_SINGLE_REQUEST=false for one catch-up run"
                )
                raise StreamCapacityBlocked(
                    f"{table}: the one answer is not shown to be the whole window - "
                    f"{verdict.detail}. Nothing was marked and the position did not move; "
                    f"{remedy}.",
                    reason=verdict.reason,
                )
        else:
            raw = client.get_records(
                table, query=query, fields=fields, limit=page_size, display_value=display_value
            )
        page = [row for row in raw if read.precedes(*cursor_of(row, DATE_FIELD))]
        if raw and not page:
            raise ServiceNowSchemaMismatchError(
                f"{table}: the source returned {len(raw)} row(s) at or before the requested "
                "cursor boundary, so synchronisation cannot make progress"
            )
        if page:
            ends = cursor
            for row in page:
                ends = ends.advanced_to(*cursor_of(row, DATE_FIELD))
            if ends == cursor and read is cursor:
                raise ServiceNowSchemaMismatchError(
                    f"{table}: a page returned rows that do not advance the cursor"
                )
            # An answer of replayed rows only (the overlap) ends where the position already is.
            yield page, ends, len(raw) < page_size or strict
            cursor = ends
        if len(raw) < page_size or strict:
            # Strict: unreachable past the block above for a long answer; kept so that the strict
            # walk can never turn into a second request.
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
    #: The columns the stream asks for: those that say who the row belongs to - and, in the delta
    #: mode, every approved column, because the rows themselves are what is applied.
    fields: list[str]
    #: How the copy remembers where it filed this row, to find the parent it left.
    previous_parent: Any
    #: Set for a section stream in the delta mode: the rows read are applied to the copy (see
    #: :mod:`.delta`) instead of marking their activities to be read again.
    mapping: SectionMapping | None = None
    section_key: str | None = None


def _streams(mappings: Mapping[str, SectionMapping], *, delta_mode: bool = False) -> list[_Stream]:
    result = [
        _Stream(
            name=mapping.table,
            table=mapping.table,
            parent_field=mapping.parent_field or "",
            extra_query="",
            fields=(
                delta.section_fields(mapping)
                if delta_mode
                else ["sys_id", DATE_FIELD, mapping.parent_field or ""]
            ),
            previous_parent=ActivityChildRow,
            mapping=mapping if delta_mode else None,
            section_key=key if delta_mode else None,
        )
        for key, mapping in sections_to_read(mappings).items()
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
    slot_budget: SlotBudget | None = None,
    strict: bool = False,
    require_total: bool = True,
    overlap_seconds: int = 0,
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
            if stream.section_key is not None:
                # From here on this stream has seen every change: an activity created after this
                # moment has all its related rows in the delta (see :mod:`.delta`).
                delta.remember_streams_started(session, start.updated_at)
            session.commit()
            result.started_at = result.ended_at = start.updated_at
            return result
        cursor = watermark.require_cursor(
            session, source_table=stream.name, source_name=SOURCE_NAME
        )
        session.commit()
    result.started_at = cursor.updated_at
    result.ended_at = cursor.updated_at

    claim: Claim | None = None
    run_id = bound_run_id()
    if slot_budget is not None:
        # Claimed before it is sent. A refusal is not a failure: the table was already asked in
        # this hourly slot (a start-up after a restart, a second worker), the holder of the
        # claim covers the window, and the next slot takes the whole gap from the cursor.
        claim = slot_budget.claim(stream.table, run_id=run_id)
        if not claim.granted:
            result.status = STATUS_SKIPPED
            result.blockage = SLOT_CLAIMED
            return result

    try:
        for page, ends_at, final in _walk(
            client,
            stream.table,
            fields=stream.fields,
            extra_query=stream.extra_query,
            cursor=cursor,
            sync_to=sync_to,
            page_size=page_size,
            strict=strict,
            require_total=require_total,
            display_value="all" if stream.mapping is not None else "false",
            overlap_seconds=overlap_seconds,
        ):
            closed = closed_through(sync_to, skew)
            sealed = ends_at.sealed_below(closed)
            if final and sealed.updated_at < closed:
                # The window ends with this page: it is closed in the transaction that stores the
                # page, so the page and the position still land together.
                sealed = SyncCursor(updated_at=closed, sys_id=None)
            if stream.mapping is not None and stream.section_key is not None:
                # The delta mode: the rows read ARE the update. They are applied, and the position
                # moves, in one transaction - no activity is marked to be read again, so no table
                # is asked a second time.
                with session_factory() as session:
                    applied = delta.apply_rows(
                        session, stream.mapping, stream.section_key, page, now=now
                    )
                    watermark.set_cursor(
                        session, source_table=stream.name, cursor=sealed, source_name=SOURCE_NAME
                    )
                    session.commit()
                result.rows_applied += applied.rows
                result.activities_touched += len(applied.activities)
            else:
                parents = {
                    related.identity(row.get("sys_id")): related.identity(
                        row.get(stream.parent_field)
                    )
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
    except StreamCapacityBlocked as error:
        # Nothing of the window was marked and the cursor did not move: not the source's failure
        # and not a partial success. The other streams carry on.
        result.status = "failed"
        result.blockage = error.blockage
        result.error = sanitize_message(error)
        logger.error(
            "activity_children_detect_blocked",
            extra={
                "component": "activity_children",
                "stream": stream.name,
                "blockage": error.blockage,
                "reason": error.reason,
                "page_limit": page_size,
            },
        )
    except ServiceNowError as error:
        result.status = "failed"
        result.error = sanitize_message(error)
        logger.warning(
            "activity_children_detect_failed",
            extra={"component": "activity_children", "stream": stream.name, "error": result.error},
        )
    else:
        # The walk reached the end of its window: the position moves to the newest closed second
        # of it (never `sync_to`, which may still gain rows; the next read reaches back by the
        # overlap from there). A stream with nothing new then asks for nothing next time. With
        # rows, the last page already moved it, in its own transaction; an answer with none has
        # nothing to commit it with, and moves it alone.
        if result.pages == 0:
            closed = closed_through(sync_to, skew)
            with session_factory() as session:
                state = watermark.set_cursor(
                    session,
                    source_table=stream.name,
                    cursor=SyncCursor(updated_at=closed, sys_id=None),
                    source_name=SOURCE_NAME,
                )
                session.commit()
                moved_to = state.last_successful_watermark
            if moved_to is not None and moved_to > result.ended_at:
                result.ended_at = moved_to
    if slot_budget is not None and claim is not None and claim.granted:
        # How the request ended; the budget stays spent either way.
        slot_budget.finish(
            stream.table,
            CLAIM_COMPLETED if result.status == "succeeded" else CLAIM_FAILED,
            slot=claim.slot,
            run_id=run_id,
        )
    return result


def bound_run_id() -> int | None:
    """The run record the requests of this execution belong to, when one is bound."""
    context = access.current()
    return context.run_id if context is not None else None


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
    slot_budget: SlotBudget | None = None,
    strict_single_request: bool = False,
    strict_page_limit: int = completeness.SERVER_DEFAULT_LIMIT,
    require_total_count: bool = True,
    delta_mode: bool | None = None,
    overlap_seconds: int = 0,
    decisions: Mapping[str, quiet.Decision] | None = None,
) -> DetectOutcome:
    """Walk every stream from its cursor, marking the activities that changed.

    ``skip_streams`` names streams not to ask for. The files' stream is skipped while the files
    window is on: that one list is the answer for the window's files (and sees what a scan cannot -
    deletions), so asking the same table twice in a cycle buys nothing.

    ``decisions`` (the strict hourly cycle only) says, per stream, whether the read is worth
    sending this hour (:mod:`app.services.sync.quiet`). A stream that is skipped is recorded as
    such - status ``skipped``, blockage ``quiet_dependent`` - and its position stays where it is,
    so the next read that is sent asks for everything since. A stream with no decision is read.

    ``strict_single_request`` makes each stream one request with no second page and no retry
    (``strict_page_limit`` is that request's limit); ``slot_budget`` - used only in that mode -
    makes it one request per table per hourly slot, whoever asks.

    ``delta_mode`` (the default follows ``strict_single_request``) makes the related-table streams
    read the approved columns and *apply* the rows (:mod:`.delta`) instead of marking their
    activities to be read again: one request per table is then all a changed row ever costs. The
    files stream and the Change's file columns are not part of it - see :mod:`.delta`. In that mode
    ``overlap_seconds`` makes each stream's request reach back from its position (see ``_walk``);
    it is ignored otherwise, because a replayed row would mark its activity waiting again.
    """
    moment = now or datetime.now(UTC)
    outcome = DetectOutcome()
    budget = slot_budget if strict_single_request else None
    applying = strict_single_request if delta_mode is None else delta_mode
    with access.single_request_per_table(strict_single_request):
        for stream in _streams(mappings, delta_mode=applying):
            if stream.name in skip_streams:
                continue
            decision = (decisions or {}).get(stream.name) if strict_single_request else None
            if decision is not None and decision.skip:
                with session_factory() as session:
                    held = watermark.get_watermark(
                        session, source_table=stream.name, source_name=SOURCE_NAME
                    )
                outcome.streams.append(
                    StreamResult(
                        stream=stream.name,
                        status=STATUS_SKIPPED,
                        blockage=quiet.QUIET_DEPENDENT,
                        decision=decision.reason,
                        started_at=held,
                        ended_at=held,
                    )
                )
                continue
            result = _detect_stream(
                client,
                session_factory,
                stream,
                instance=instance,
                page_size=strict_page_limit if strict_single_request else page_size,
                sync_to=moment,
                skew=timedelta(seconds=clock_skew_seconds),
                now=moment,
                slot_budget=budget,
                strict=strict_single_request,
                require_total=require_total_count,
                overlap_seconds=overlap_seconds if applying else 0,
            )
            if decision is not None:
                result.decision = decision.reason
            outcome.streams.append(result)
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
    "StreamCapacityBlocked",
    "StreamResult",
    "bound_run_id",
    "detect_changes",
    "mark_parents_with_file_columns_changed",
]
