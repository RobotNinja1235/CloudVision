"""Refreshing a batch of activities: read every stream, publish them together.

This is the one place the copy is written. A batch is a handful of activities (twenty
at most); for them it reads **every** stream - the file columns, the file metadata
and each mapped related table - and only when *all* of them were read does it write
anything, in one transaction. So the copy of an activity is always one moment of the
source, never the tables that happened to arrive and the ones that did not:

* if any read fails, nothing is written and the activities keep what they had; the
  failure is recorded on them (``attempted_at``, ``failure_count``, ``last_error``)
  so the next cycle backs off instead of hammering a table that is down;
* if a table holds more rows for the batch than the page cap reads, the batch is
  split in two and each half read again - a capped read is never accepted as
  complete, and a single activity that exceeds the cap fails.

Rows the source no longer returns are not deleted: they get ``missing_at`` and the
record leaves them out. A row that moved to another activity is updated in place,
and the activity it left - which this batch may not contain - is marked as waiting
for its own refresh.

**Files** are handled here as *metadata only*: the version the source reports
(``sys_updated_on``, kept as written and parsed), its size and name, and the durable
state of the download work (``content_status``). A file that is new, or whose version
moved, is left ``pending`` in the same transaction that publishes the activity - so the
work to fetch its bytes is recorded before anything else can fail, and it does not
depend on any watermark. The bytes themselves are fetched by :mod:`.content`, never in
here. A file whose removal is confirmed has its stored bytes deleted in the same
transaction that retires it.

Everything read is GET, through the client whose transport refuses every other verb.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, bindparam, delete, or_, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from app.core.logging import get_logger
from app.models.activity_children import (
    CONTENT_AVAILABLE,
    CONTENT_FAILED,
    CONTENT_OVERSIZE,
    CONTENT_PENDING,
    KEY_FILES,
    KEY_FORM,
    ActivityAttachmentContent,
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildState,
)
from app.services.activity_children import streams
from app.services.activity_children.mapping import SectionMapping, required_version
from app.services.activity_coordination import related
from app.services.activity_coordination.attachments import MAX_FILE_BYTES
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

_ERROR_LIMIT = 500

#: Removals fewer than this many rows are never judged by their *share* of a batch.
MIN_ROW_REMOVAL = 5
#: The default time a suspicious removal waits for confirmation.
DEFAULT_CONFIRM_AFTER = timedelta(hours=6)
DEFAULT_MAX_REMOVAL_FRACTION = 0.2


@dataclass
class RefreshOutcome:
    refreshed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    rows_seen: int = 0
    files_seen: int = 0
    #: Removals held back as suspicious, and removals applied.
    removals_pending: int = 0
    removals_applied: int = 0

    def merge(self, other: RefreshOutcome) -> None:
        self.refreshed.extend(other.refreshed)
        self.failed.update(other.failed)
        self.rows_seen += other.rows_seen
        self.files_seen += other.files_seen
        self.removals_pending += other.removals_pending
        self.removals_applied += other.removals_applied


@dataclass
class _Read:
    tables: dict[str, streams.TableRows]
    attachments: list[dict[str, object]]
    held: dict[str, dict[str, str]]
    capped: bool


def sections_to_read(mappings: Mapping[str, SectionMapping]) -> dict[str, SectionMapping]:
    """The related tables the synchronisation may read: mapped, with a parent column."""
    return {
        key: mapping
        for key, mapping in mappings.items()
        if key not in (KEY_FORM, KEY_FILES) and mapping.readable
    }


def _read_everything(
    client: ServiceNowClient,
    mappings: Mapping[str, SectionMapping],
    ids: list[str],
    *,
    page_size: int,
    concurrency: int,
) -> _Read:
    readable = sections_to_read(mappings)
    file_columns = [c.name for c in mappings[KEY_FILES].columns] if KEY_FILES in mappings else []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        table_futures = {
            key: access.submit(
                pool, streams.read_table_rows, client, mapping, ids, page_size=page_size
            )
            for key, mapping in readable.items()
        }
        attachment_future = access.submit(pool, streams.read_attachments, client, ids)
        held_future = access.submit(pool, streams.read_file_columns, client, ids, file_columns)
        # `.result()` re-raises the first ServiceNowError, which is what the caller
        # treats as the whole batch failing.
        tables = {key: future.result() for key, future in table_futures.items()}
        attachments, attachments_capped = attachment_future.result()
        held = held_future.result()
    capped = attachments_capped or any(rows.capped for rows in tables.values())
    return _Read(tables, attachments, held, capped)  # type: ignore[arg-type]


def removal_due(now: datetime, confirm_after: timedelta) -> ColumnElement[bool]:
    """SQL: the activity holds a held-back removal first seen at least ``confirm_after`` ago.

    Such an activity is read again - this is the "revisit" of a removal that was not applied
    yet. Before the time is up a re-read could not decide anything (the removal is applied
    only by a complete read at least ``confirm_after`` after the first sighting), so the
    activity is left alone until then; after it, the first complete read decides.
    """
    return text(
        "EXISTS (SELECT 1 FROM jsonb_each_text(activity_child_state.pending_removals) AS held "
        "WHERE held.value::timestamptz <= :removal_cutoff)"
    ).bindparams(bindparam("removal_cutoff", now - confirm_after, type_=DateTime(timezone=True)))  # type: ignore[return-value]


def _decide_retirements(
    *,
    key: str,
    held: dict[str, set[str]],
    returned: set[str],
    states: Mapping[str, ActivityChildState],
    now: datetime,
    confirm_after: timedelta,
    max_fraction: float,
    outcome: RefreshOutcome,
    emptied_is_suspect: bool = True,
) -> set[str]:
    """Which of the rows the source did not return may be retired now.

    A row missing from a *complete* read is retired when that is plausible - a few
    rows of an activity that still has others. It is **held back** when it looks like a
    read problem instead of a deletion:

    * an activity's section that held rows and now returns none (the source answered
      with an empty page - an ACL change or a filtered result looks exactly like this);
    * a large share of the batch's rows vanishing at once.

    A held-back removal is remembered on the activity (``pending_removals``) with when
    it was first seen, and the rows stay as they were. The activity is read again once
    the removal is due (at least ``confirm_after`` after the first sighting, see
    :func:`removal_due`), or sooner if the source reports a change to it; the removal is
    applied only by such a complete read that still reports it, and a read that sees the
    rows again clears it.

    What this cannot tell apart: a section emptied on purpose, and one emptied because
    the account lost sight of it, that *persists* past the confirmation time. Both are
    applied then - from CloudVision's side they are the same fact.
    """
    removed_by = {
        activity: {row_id for row_id in rows if row_id not in returned}
        for activity, rows in held.items()
    }
    total_removed = sum(len(rows) for rows in removed_by.values())
    total_held = sum(len(rows) for rows in held.values())
    share_suspect = (
        total_removed >= MIN_ROW_REMOVAL
        and total_held > 0
        and total_removed / total_held > max_fraction
    )
    retire: set[str] = set()
    for activity, removed in removed_by.items():
        state = states.get(activity)
        pending = dict(state.pending_removals or {}) if state is not None else {}
        if not removed:
            pending.pop(key, None)
        else:
            emptied = emptied_is_suspect and len(removed) == len(held[activity])
            if not (emptied or share_suspect):
                retire |= removed
                pending.pop(key, None)
                outcome.removals_applied += len(removed)
            else:
                first = pending.get(key)
                seen = datetime.fromisoformat(first) if first else None
                if seen is not None and now - seen >= confirm_after:
                    retire |= removed
                    pending.pop(key, None)
                    outcome.removals_applied += len(removed)
                else:
                    pending.setdefault(key, now.isoformat())
                    outcome.removals_pending += len(removed)
        if state is not None:
            state.pending_removals = pending
    return retire


@dataclass
class FileChanges:
    """What applying one complete listing of files did to the copy."""

    added: int = 0
    changed: int = 0
    retired: int = 0


def apply_file_listing(
    session: Session,
    *,
    ids: Sequence[str],
    listing: Sequence[Mapping[str, object]],
    instance: str,
    now: datetime,
    states: Mapping[str, ActivityChildState],
    confirm_after: timedelta,
    max_fraction: float,
    outcome: RefreshOutcome,
    moved_from: set[str],
    emptied_is_suspect: bool = True,
    complete_ids: Collection[str] | None = None,
) -> FileChanges:
    """Apply the source's COMPLETE list of the files of ``ids`` to the copy, in ``session``.

    ``listing`` must be everything the source holds for these activities - the caller has proved
    that - because a file it does not name is a file the source no longer has:

    * a file seen for the first time, or at a newer version (or after having been removed), is
      kept ``pending`` for :mod:`.content` to fetch, in the same transaction;
    * a file the list no longer holds is retired - its bytes deleted with it, the metadata row kept
      as the tombstone - unless that looks like a read problem rather than a deletion (see
      :func:`_decide_retirements`), when it is held back and remembered on the activity;
    * a file that moved to another activity is updated in place and the activity it left is
      marked as waiting for its own refresh (``moved_from``).

    ``emptied_is_suspect`` says whether an activity that loses *all* its files is treated as a
    possible read problem (the default: the batch refresh) or as what it usually is - somebody
    deleted the last file (the window refresh, which reads a whole list and would see a lost
    permission as a loss of many files at once, which is held back either way).

    ``complete_ids`` names the activities whose list is COMPLETE; by default that is every one of
    ``ids``. An activity in ``ids`` but not in ``complete_ids`` has only some of its files in
    ``listing`` (the files the source changed in a window, whichever activity they are on): its
    new and changed files are applied, and a file the list does not name is NOT read as gone.

    Nothing is committed: the caller owns the transaction.
    """
    wanted = set(ids)
    complete = wanted if complete_ids is None else set(complete_ids)
    changes = FileChanges()
    returned_files = {
        related.identity(row.get("sys_id")): row
        for row in listing
        if related.identity(row.get("table_sys_id")) in wanted
    }
    outcome.files_seen = len(returned_files)
    known_files = (
        session.execute(
            select(ActivityAttachmentFile).where(
                ActivityAttachmentFile.source_instance == instance,
                or_(
                    ActivityAttachmentFile.activity_sys_id.in_(ids),
                    ActivityAttachmentFile.sys_id.in_(list(returned_files)),
                ),
            )
        )
        .scalars()
        .all()
    )
    files_by_id = {row.sys_id: row for row in known_files}
    stored_versions: dict[str, datetime] = {
        sys_id: stored_at
        for sys_id, stored_at in session.execute(
            select(
                ActivityAttachmentContent.sys_id,
                ActivityAttachmentContent.source_updated_at,
            ).where(
                ActivityAttachmentContent.source_instance == instance,
                ActivityAttachmentContent.sys_id.in_(list(returned_files)),
            )
        ).all()
    }
    for sys_id, row in returned_files.items():
        activity = related.identity(row.get("table_sys_id"))
        size_text = related.identity(row.get("size_bytes"))
        raw_version = related.identity(row.get("sys_updated_on")) or None
        observed_at = streams.instant(row.get("sys_updated_on"))
        size = int(size_text) if size_text.isdigit() else None
        fields = {
            "activity_sys_id": activity,
            "table_name": related.identity(row.get("table_name")),
            "file_name": related.identity(row.get("file_name")) or None,
            "content_type": related.identity(row.get("content_type")) or None,
            "size_bytes": size,
            "source_created_by": related.identity(row.get("sys_created_by")) or None,
            "source_created_at": streams.instant(row.get("sys_created_on")),
            "source_updated_at": observed_at,
            "source_updated_raw": raw_version,
            "missing_at": None,
        }
        prior_file = files_by_id.get(sys_id)
        moved = prior_file is not None and prior_file.activity_sys_id != activity
        if prior_file is None:
            prior_file = ActivityAttachmentFile(
                source_instance=instance, sys_id=sys_id, collected_at=now, **fields
            )
            prior_file.content_status = CONTENT_PENDING
            prior_file.content_failure_count = 0
            session.add(prior_file)
            new_version = True
            changes.added += 1
        else:
            if moved and prior_file.activity_sys_id not in wanted:
                moved_from.add(prior_file.activity_sys_id)
            new_version = (
                prior_file.source_updated_at != observed_at
                or prior_file.size_bytes != size
                or prior_file.missing_at is not None
            )
            if new_version:
                changes.changed += 1
                # When this version was first seen: what the wait for its bytes is counted from.
                # A file listed again unchanged is not collected anew - a list every cycle would
                # otherwise restart that wait, and rewrite every row, every cycle.
                prior_file.collected_at = now
            for name, value in fields.items():
                setattr(prior_file, name, value)
        _settle_content_state(
            prior_file,
            stored_version=stored_versions.get(sys_id),
            new_version=new_version,
        )
    retire_files = set()
    held_files: dict[str, set[str]] = {}
    for file_id, prior_file in files_by_id.items():
        if prior_file.activity_sys_id in complete and prior_file.missing_at is None:
            held_files.setdefault(prior_file.activity_sys_id, set()).add(file_id)
    for file_id in _decide_retirements(
        key=KEY_FILES,
        held=held_files,
        returned=set(returned_files),
        states=states,
        now=now,
        confirm_after=confirm_after,
        max_fraction=max_fraction,
        outcome=outcome,
        emptied_is_suspect=emptied_is_suspect,
    ):
        files_by_id[file_id].missing_at = now
        retire_files.add(file_id)
    if retire_files:
        # A file the source no longer has is not kept as a hidden archive: its bytes
        # go in the transaction that retires it. The metadata row stays as the
        # tombstone.
        session.execute(
            delete(ActivityAttachmentContent).where(
                ActivityAttachmentContent.source_instance == instance,
                ActivityAttachmentContent.sys_id.in_(sorted(retire_files)),
            )
        )
    changes.retired = len(retire_files)
    return changes


def _publish(
    session_factory: sessionmaker[Session],
    mappings: Mapping[str, SectionMapping],
    ids: list[str],
    read: _Read,
    *,
    instance: str,
    now: datetime,
    confirm_after: timedelta = DEFAULT_CONFIRM_AFTER,
    max_fraction: float = DEFAULT_MAX_REMOVAL_FRACTION,
) -> RefreshOutcome:
    wanted = set(ids)
    outcome = RefreshOutcome()
    version = required_version(mappings)
    with session_factory() as session:
        moved_from: set[str] = set()
        states = {
            state.activity_sys_id: state
            for state in session.execute(
                select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(ids))
            ).scalars()
        }
        for activity in ids:
            if activity not in states:
                states[activity] = ActivityChildState(activity_sys_id=activity)
                states[activity].pending_removals = {}
                session.add(states[activity])
        for key, mapping in sections_to_read(mappings).items():
            names = list(mapping.column_map())
            returned: dict[str, tuple[str, dict[str, object]]] = {}
            for activity, rows in read.tables[key].by_parent.items():
                if activity not in wanted:
                    continue
                for row in rows:
                    returned[related.identity(row.get("sys_id"))] = (activity, row)
            outcome.rows_seen += len(returned)

            existing = (
                session.execute(
                    select(ActivityChildRow).where(
                        ActivityChildRow.source_table == mapping.table,
                        or_(
                            ActivityChildRow.activity_sys_id.in_(ids),
                            ActivityChildRow.sys_id.in_(list(returned)),
                        ),
                    )
                )
                .scalars()
                .all()
            )
            by_id = {row.sys_id: row for row in existing}
            for sys_id, (activity, row) in returned.items():
                values = {name: row.get(name) for name in names}
                prior = by_id.get(sys_id)
                if prior is None:
                    session.add(
                        ActivityChildRow(
                            source_table=mapping.table,
                            sys_id=sys_id,
                            section_key=key,
                            activity_sys_id=activity,
                            values=values,
                            source_created_at=streams.instant(_raw(row.get("sys_created_on"))),
                            source_updated_at=streams.instant(_raw(row.get("sys_updated_on"))),
                            collected_at=now,
                            mapping_version=mapping.mapping_version,
                        )
                    )
                    continue
                if prior.activity_sys_id != activity and prior.activity_sys_id not in wanted:
                    moved_from.add(prior.activity_sys_id)
                prior.section_key = key
                prior.activity_sys_id = activity
                prior.values = values
                prior.source_created_at = streams.instant(_raw(row.get("sys_created_on")))
                prior.source_updated_at = streams.instant(_raw(row.get("sys_updated_on")))
                prior.collected_at = now
                prior.mapping_version = mapping.mapping_version
                prior.missing_at = None
            held: dict[str, set[str]] = {}
            for row_id, prior in by_id.items():
                if prior.activity_sys_id in wanted and prior.missing_at is None:
                    held.setdefault(prior.activity_sys_id, set()).add(row_id)
            for row_id in _decide_retirements(
                key=key,
                held=held,
                returned=set(returned),
                states=states,
                now=now,
                confirm_after=confirm_after,
                max_fraction=max_fraction,
                outcome=outcome,
            ):
                by_id[row_id].missing_at = now

        # --- the files' metadata: the observed version, and the work it leaves -------------
        apply_file_listing(
            session,
            ids=ids,
            listing=read.attachments,
            instance=instance,
            now=now,
            states=states,
            confirm_after=confirm_after,
            max_fraction=max_fraction,
            outcome=outcome,
            moved_from=moved_from,
        )

        # --- the publication: every activity of the batch, together -------------
        for activity in ids:
            state = states[activity]
            state.synced_at = now
            # A held-back removal is remembered in ``pending_removals``, not as "changed":
            # the activity is read again when the removal falls due (``pending_removals``
            # older than the confirmation time - see ``removal_due``), or at once if the
            # source reports a real change to it. Re-reading it every cycle in between
            # would repeat a read that cannot yet decide anything.
            state.dirty_since = None
            state.file_columns = read.held.get(activity, {})
            state.mapping_version = version
            state.attempted_at = now
            state.failure_count = 0
            state.last_error = None
        left = {
            state.activity_sys_id: state
            for state in session.execute(
                select(ActivityChildState).where(
                    ActivityChildState.activity_sys_id.in_(sorted(moved_from))
                )
            ).scalars()
        }
        for activity in sorted(moved_from):
            state = left.get(activity)
            if state is None:
                session.add(ActivityChildState(activity_sys_id=activity, dirty_since=now))
            elif state.dirty_since is None:
                state.dirty_since = now
        session.commit()
    outcome.refreshed = list(ids)
    return outcome


def _settle_content_state(
    file: ActivityAttachmentFile, *, stored_version: datetime | None, new_version: bool
) -> None:
    """Decide the download work a file's observed version leaves, durably.

    * stored bytes are of the observed version -> ``available``;
    * a version the source reports as larger than the supported limit -> ``oversize``
      (terminal for that version; a later version starts over);
    * otherwise ``pending`` - and a failure recorded for an *older* version is cleared,
      because it says nothing about this one. An unchanged version keeps its ``failed``
      state and back-off, so a file that keeps failing is not hammered by every refresh,
      and keeps ``oversize``: that is terminal for the version, so listing the same file
      again - which the files window does every cycle - never starts the download over.
    """
    version = file.source_updated_at
    if stored_version is not None and version is not None and stored_version >= version:
        file.content_status = CONTENT_AVAILABLE
        file.content_failure = None
        file.content_failure_count = 0
        file.content_retry_after = None
        return
    if file.size_bytes is not None and file.size_bytes > MAX_FILE_BYTES:
        file.content_status = CONTENT_OVERSIZE
        file.content_failure = "too_large"
        file.content_retry_after = None
        return
    if new_version or file.content_status == CONTENT_AVAILABLE:
        file.content_status = CONTENT_PENDING
        file.content_failure = None
        file.content_failure_count = 0
        file.content_retry_after = None
    elif file.content_status not in (
        CONTENT_PENDING,
        CONTENT_FAILED,
        CONTENT_OVERSIZE,
    ):  # pragma: no cover
        file.content_status = CONTENT_PENDING


def _raw(value: object) -> object:
    """The raw half of a field read with ``display_value=all``."""
    return related.identity(value)


def record_failure(
    session_factory: sessionmaker[Session], ids: list[str], message: str, *, now: datetime
) -> None:
    """Remember that a batch could not be read, without touching what it had."""
    with session_factory() as session:
        states = {
            state.activity_sys_id: state
            for state in session.execute(
                select(ActivityChildState).where(ActivityChildState.activity_sys_id.in_(ids))
            ).scalars()
        }
        for activity in ids:
            state = states.get(activity)
            if state is None:
                state = ActivityChildState(activity_sys_id=activity)
                session.add(state)
                state.failure_count = 0
            state.attempted_at = now
            state.failure_count = (state.failure_count or 0) + 1
            state.last_error = message[:_ERROR_LIMIT]
        session.commit()


def refresh_activities(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    mappings: Mapping[str, SectionMapping],
    ids: list[str],
    *,
    instance: str,
    page_size: int,
    concurrency: int,
    now: datetime | None = None,
    confirm_after: timedelta = DEFAULT_CONFIRM_AFTER,
    max_fraction: float = DEFAULT_MAX_REMOVAL_FRACTION,
) -> RefreshOutcome:
    """Read and publish these activities, or change nothing and say why."""
    ids = list(dict.fromkeys(ids))
    outcome = RefreshOutcome()
    if not ids:
        return outcome
    moment = now or datetime.now(UTC)
    try:
        read = _read_everything(client, mappings, ids, page_size=page_size, concurrency=concurrency)
    except ServiceNowError as error:
        message = sanitize_message(error)
        logger.warning(
            "activity_children_refresh_failed",
            extra={"component": "activity_children", "activities": len(ids), "error": message},
        )
        record_failure(session_factory, ids, message, now=moment)
        outcome.failed = {activity: message for activity in ids}
        return outcome

    if read.capped:
        if len(ids) == 1:
            message = "the activity has more related rows than one read can take"
            record_failure(session_factory, ids, message, now=moment)
            outcome.failed = {ids[0]: message}
            return outcome
        middle = len(ids) // 2
        for half in (ids[:middle], ids[middle:]):
            outcome.merge(
                refresh_activities(
                    client,
                    session_factory,
                    mappings,
                    half,
                    instance=instance,
                    page_size=page_size,
                    concurrency=concurrency,
                    now=moment,
                    confirm_after=confirm_after,
                    max_fraction=max_fraction,
                )
            )
        return outcome

    outcome.merge(
        _publish(
            session_factory,
            mappings,
            ids,
            read,
            instance=instance,
            now=moment,
            confirm_after=confirm_after,
            max_fraction=max_fraction,
        )
    )
    return outcome


__all__ = ["RefreshOutcome", "record_failure", "refresh_activities", "sections_to_read"]
