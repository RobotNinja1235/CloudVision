"""The nightly comparison: what the source holds against what the copy holds.

Detection (:mod:`.detect`) sees rows that *changed*. A row ServiceNow deleted - a
rollback step removed from an activity - changes nothing the source can be asked
about by ``sys_updated_on``, and an activity whose only change is a deleted child is
never marked waiting. This is what finds it: an inventory of ``(sys_id, parent,
sys_updated_on)`` of the source's rows for the activities the copy holds, compared
with the copy's own rows, and any activity that differs is marked waiting - the
refresh that follows is what corrects it.

**A disappearance is only concluded from a read that completed.** The inventory is
read page by page until a page comes back short, and a read that failed, was
refused, or stopped at its page cap says nothing about what is gone: that stream is
reported as incomplete and nothing is concluded from it. And even a clean read that
suggests a read problem - an empty answer for a stream that held rows, or more than
the configured share of the activities that hold rows losing them at once - is reported
as ``suspect``. Comparison only *marks* activities; the refresh that reads them holds
such removals back until a later complete read, a confirmation time after the first,
still reports them (``refresh._decide_retirements``), and the operator is told.

"Gone" here is "not returned to this account": a deletion, a move out of scope, a
revoked permission. The copy cannot tell them apart and does not claim to; the rows
get ``missing_at`` and are kept. A *persistent* empty answer - an ACL that stayed
revoked - is applied after the confirmation, because from this side it is the same fact.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.activity_children import ActivityAttachmentFile, ActivityChildRow
from app.models.servicenow import ChangeRequest
from app.services.activity_children.detect import _mark_waiting
from app.services.activity_children.mapping import STREAM_ATTACHMENTS, SectionMapping
from app.services.activity_children.refresh import sections_to_read
from app.services.activity_children.streams import instant
from app.services.activity_coordination import metadata, related
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

#: Activities in one ``IN`` query of the inventory.
CHUNK = 100
#: Pages of one inventory query, at most. A query that reaches it is incomplete.
MAX_PAGES = 200
#: Removals fewer than this are never "suspicious", whatever the share.
MIN_SUSPECT = 5


@dataclass
class StreamComparison:
    stream: str
    status: str = "succeeded"
    #: ``complete`` / ``incomplete`` / ``suspect``.
    verdict: str = "complete"
    source_rows: int = 0
    held_rows: int = 0
    missing: int = 0
    added: int = 0
    changed: int = 0
    activities_marked: int = 0
    error: str | None = None


@dataclass
class ReconcileOutcome:
    streams: list[StreamComparison] = field(default_factory=list)

    @property
    def failed(self) -> list[StreamComparison]:
        return [s for s in self.streams if s.status == "failed"]

    @property
    def problems(self) -> list[StreamComparison]:
        return [s for s in self.streams if s.verdict != "complete" or s.status == "failed"]


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _inventory(
    client: ServiceNowClient, table: str, query: str, fields: list[str], page_size: int
) -> list[dict[str, Any]]:
    """Every row of a query, or an error: an inventory that stopped early is not one."""
    rows: list[dict[str, Any]] = []
    offset = 0
    for _ in range(MAX_PAGES):
        page = client.get_records(
            table,
            query=query,
            fields=fields,
            limit=page_size,
            offset=offset,
            display_value="false",
        )
        rows.extend(page)
        offset += len(page)
        if len(page) < page_size:
            return rows
    raise ServiceNowError(f"{table}: the inventory is larger than {MAX_PAGES} pages")


def _compare(
    session: Session,
    *,
    stream: str,
    held: dict[str, tuple[str, datetime | None]],
    source: dict[str, tuple[str, datetime | None]],
    scope_activities: set[str],
    max_fraction: float,
    now: datetime,
) -> StreamComparison:
    result = StreamComparison(stream=stream, source_rows=len(source), held_rows=len(held))
    dirty: set[str] = set()
    removed_activities: set[str] = set()
    for row_id, (parent, _) in held.items():
        if row_id not in source:
            result.missing += 1
            removed_activities.add(parent)
    for row_id, (parent, updated) in source.items():
        stored = held.get(row_id)
        if stored is None:
            result.added += 1
            dirty.add(parent)
        elif stored[0] != parent:
            result.changed += 1
            dirty.update({parent, stored[0]})
        elif updated is not None and (stored[1] is None or updated > stored[1]):
            result.changed += 1
            dirty.add(parent)

    held_activities = {parent for parent, _ in held.values()}
    ceiling = max(MIN_SUSPECT, int(len(held_activities or scope_activities) * max_fraction))
    collapsed = bool(held) and not source
    if len(removed_activities) > ceiling or collapsed:
        # Reported as suspect - and nothing is *retired* on the strength of it: the
        # activities are marked waiting, and the refresh that reads them holds back any
        # removal that looks like a read problem (see ``refresh._decide_retirements``)
        # until a later complete read still reports it. Additions and changes are only
        # ever "read this activity again".
        result.verdict = "suspect"
        logger.error(
            "activity_children_removals_suspect",
            extra={
                "component": "activity_children",
                "stream": stream,
                "activities": len(removed_activities),
                "ceiling": ceiling,
                "collapsed": collapsed,
            },
        )
    dirty |= removed_activities
    result.activities_marked = _mark_waiting(session, dirty, now)
    return result


def reconcile(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    mappings: Mapping[str, SectionMapping],
    *,
    instance: str,
    page_size: int,
    max_removal_fraction: float,
    now: datetime | None = None,
) -> ReconcileOutcome:
    """Compare every stream with the copy and mark the activities that differ."""
    moment = now or datetime.now(UTC)
    outcome = ReconcileOutcome()
    with session_factory() as session:
        scope = sorted(session.execute(select(ChangeRequest.sys_id)).scalars())
        session.commit()
    scope_set = set(scope)

    for mapping in sections_to_read(mappings).values():
        parent_field = mapping.parent_field or ""
        comparison = StreamComparison(stream=mapping.table)
        try:
            source: dict[str, tuple[str, datetime | None]] = {}
            for chunk in _chunks(scope, CHUNK):
                for row in _inventory(
                    client,
                    mapping.table,
                    f"{parent_field}IN{','.join(chunk)}^ORDERBYsys_id",
                    ["sys_id", "sys_updated_on", parent_field],
                    page_size,
                ):
                    source[related.identity(row.get("sys_id"))] = (
                        related.identity(row.get(parent_field)),
                        instant(row.get("sys_updated_on")),
                    )
        except ServiceNowError as error:
            comparison.status = "failed"
            comparison.verdict = "incomplete"
            comparison.error = sanitize_message(error)
            outcome.streams.append(comparison)
            continue
        with session_factory() as session:
            held = {
                row.sys_id: (row.activity_sys_id, row.source_updated_at)
                for row in session.execute(
                    select(ActivityChildRow).where(
                        ActivityChildRow.source_table == mapping.table,
                        ActivityChildRow.missing_at.is_(None),
                    )
                ).scalars()
            }
            comparison = _compare(
                session,
                stream=mapping.table,
                held=held,
                source=source,
                scope_activities=scope_set,
                max_fraction=max_removal_fraction,
                now=moment,
            )
            session.commit()
        outcome.streams.append(comparison)

    # The files' metadata.
    comparison = StreamComparison(stream=STREAM_ATTACHMENTS)
    table = metadata.CHANGE_TABLE
    try:
        source_files: dict[str, tuple[str, datetime | None]] = {}
        for chunk in _chunks(scope, CHUNK):
            for row in _inventory(
                client,
                "sys_attachment",
                f"table_sys_idIN{','.join(chunk)}"
                f"^table_nameIN{table},{metadata.FIELD_ATTACHMENT_PREFIX}{table}^ORDERBYsys_id",
                ["sys_id", "sys_updated_on", "table_sys_id"],
                page_size,
            ):
                source_files[related.identity(row.get("sys_id"))] = (
                    related.identity(row.get("table_sys_id")),
                    instant(row.get("sys_updated_on")),
                )
    except ServiceNowError as error:
        comparison.status = "failed"
        comparison.verdict = "incomplete"
        comparison.error = sanitize_message(error)
        outcome.streams.append(comparison)
        return outcome
    with session_factory() as session:
        held_files = {
            row.sys_id: (row.activity_sys_id, row.source_updated_at)
            for row in session.execute(
                select(ActivityAttachmentFile).where(
                    ActivityAttachmentFile.source_instance == instance,
                    ActivityAttachmentFile.missing_at.is_(None),
                )
            ).scalars()
        }
        comparison = _compare(
            session,
            stream=STREAM_ATTACHMENTS,
            held=held_files,
            source=source_files,
            scope_activities=scope_set,
            max_fraction=max_removal_fraction,
            now=moment,
        )
        session.commit()
    outcome.streams.append(comparison)
    return outcome


def count_activities_in_scope(session: Session) -> int:
    return int(session.execute(select(func.count()).select_from(ChangeRequest)).scalar_one())


__all__ = [
    "CHUNK",
    "MAX_PAGES",
    "MIN_SUSPECT",
    "ReconcileOutcome",
    "StreamComparison",
    "count_activities_in_scope",
    "reconcile",
]
