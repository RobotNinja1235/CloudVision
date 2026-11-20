"""Which of the activity cycle's dependent reads are worth sending this hour.

The cycle asks the six related tables and the files list every hour, behind the Change mirror. In
a quiet period nothing is found - on the demonstration instance the six tables returned
nothing in 101 to 103 of 103 consecutive cycles - and each empty answer is a request, a claim and a
round trip. :mod:`app.services.sync.quiet` holds the rule (the owner's: a read is not sent while
the Change mirror, its parent, gave no output); this module collects what the rule needs from the
copy: the stream's position, whether the Change mirror has seen an activity move since, and whether
the stream's last attempt failed.

A skipped read is not a gap: a stream's position, and the files list's two positions, move only
after a complete answer, so the next read that is sent asks for everything since. Nothing here
talks to ServiceNow.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncRun
from app.services.activity_children import window_files
from app.services.activity_children.mapping import SOURCE_NAME, STREAM_ATTACHMENTS, SectionMapping
from app.services.activity_children.refresh import sections_to_read
from app.services.sync import quiet, watermark

#: The run type of one activity cycle (its ``extra`` holds the streams and the files list).
RUN_TYPE_SYNC = "activity_children_sync"

#: How many finished cycles back to look for the last read that was actually sent.
HISTORY_RUNS = 12


def parent_moved(session: Session, since: datetime, overlap: timedelta) -> bool:
    """Whether the Change mirror holds an activity that moved after ``since`` (less the overlap)."""
    return bool(
        session.execute(
            select(exists().where(ChangeRequest.sys_updated_on > since - overlap))
        ).scalar_one()
    )


def _recent_cycles(session: Session) -> list[dict[str, object]]:
    rows = session.execute(
        select(SyncRun.extra)
        .where(SyncRun.source_name == SOURCE_NAME, SyncRun.run_type == RUN_TYPE_SYNC)
        .order_by(SyncRun.id.desc())
        .limit(HISTORY_RUNS)
    ).scalars()
    return [extra for extra in rows if isinstance(extra, dict)]


@dataclass(frozen=True)
class Attempt:
    """How a dependent's last *sent* read ended: failed (or cut off), or returned ``rows``."""

    failed: bool
    rows: int | None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def last_stream_attempt(session: Session, stream: str) -> Attempt | None:
    """The stream's last read that was actually sent; None when no read is on record.

    A cycle in which the stream was skipped (quiet, or its slot claimed) says nothing about the
    table, so the search goes on to the cycle before it.
    """
    for extra in _recent_cycles(session):
        for entry in extra.get("streams") or []:  # type: ignore[attr-defined]
            if not isinstance(entry, dict) or entry.get("stream") != stream:
                continue
            if entry.get("status") == "failed":
                return Attempt(failed=True, rows=None)
            if entry.get("status") == "succeeded" and not entry.get("blockage"):
                return Attempt(failed=False, rows=_count(entry.get("rows_seen")))
    return None


def last_files_attempt(session: Session) -> Attempt | None:
    """The files list's last request that was sent; None when none is on record."""
    for extra in _recent_cycles(session):
        entry = extra.get(window_files.EXTRA_KEY)
        if isinstance(entry, dict) and entry.get("list_requests"):
            if entry.get("state") == window_files.STATE_FAILED:
                return Attempt(failed=True, rows=None)
            return Attempt(failed=False, rows=_count(entry.get("rows")))
    return None


def decide_streams(
    session_factory: sessionmaker[Session],
    mappings: Mapping[str, SectionMapping],
    settings: Settings,
) -> dict[str, quiet.Decision]:
    """For each detection stream, send its read or skip it. Keyed by the stream's name.

    The streams are the related tables and - only while the files window is off - the attachment
    table's own scan; with the window on, the files are one list (:func:`decide_files`).
    """
    policy = quiet.policy_from(settings)
    overlap = timedelta(seconds=settings.servicenow_sync_overlap_seconds)
    names = [mapping.table for mapping in sections_to_read(mappings).values()]
    if not settings.activity_files_window_enabled:
        names.append(STREAM_ATTACHMENTS)
    decisions: dict[str, quiet.Decision] = {}
    with session_factory() as session:
        for name in names:
            position = watermark.get_watermark(session, source_table=name, source_name=SOURCE_NAME)
            moved = parent_moved(session, position, overlap) if position is not None else False
            attempt = last_stream_attempt(session, name)
            decisions[name] = quiet.decide(
                policy,
                position=position,
                parent_moved=moved,
                has_read=attempt is not None,
                last_failed=bool(attempt and attempt.failed),
            )
        session.commit()
    return decisions


def decide_files(session_factory: sessionmaker[Session], settings: Settings) -> quiet.Decision:
    """Send the files list or skip it.

    The list is two branches (see :mod:`.window_files`): the files of the activities the mirror
    pulled, and the files that changed on their own. The first is empty when no activity moved since
    the cohort's position - that is the "parent" signal, and the owner's rule is that a parent with
    no output means no request: the second branch (a child-only change) waits for the parent too.
    """
    policy = quiet.policy_from(settings)
    overlap = timedelta(seconds=settings.servicenow_sync_overlap_seconds)
    with session_factory() as session:
        files_position = watermark.get_watermark(
            session, source_table=window_files.FILES_POSITION, source_name=SOURCE_NAME
        )
        cohort_position = watermark.get_watermark(
            session, source_table=window_files.COHORT_POSITION, source_name=SOURCE_NAME
        )
        if cohort_position is None:
            files_position = None  # the first look at the cohort is always sent
        moved = False
        if cohort_position is not None:
            moved = parent_moved(session, cohort_position, overlap)
        attempt = last_files_attempt(session)
        decision = quiet.decide(
            policy,
            position=files_position,
            parent_moved=moved,
            has_read=attempt is not None,
            last_failed=bool(attempt and attempt.failed),
        )
        session.commit()
    return decision


__all__ = [
    "HISTORY_RUNS",
    "RUN_TYPE_SYNC",
    "Attempt",
    "decide_files",
    "decide_streams",
    "last_files_attempt",
    "last_stream_attempt",
    "parent_moved",
]
