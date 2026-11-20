"""What the "requests to ServiceNow" window shows of the general sync.

Read from what the database already recorded - nothing here contacts the instance, like the hourly
category beside it. A table of the general sync shows the last request the pass sent for it (the
address, when, how it ended - the same evidence as the hourly category, kept in a row of its own:
see ``servicenow_last_requests.phase``) and where the table stands: how many rows the instance said
the window held, how many were received and written, and whether the hourly sync was given its
position.

The pass is shown whole or not at all: before any general sync has run, ``state`` is ``not_run`` and
there are no tables, so the window can say so in one line instead of listing tables that were never
asked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.servicenow_general_sync import (
    ServiceNowGeneralSync,
    ServiceNowGeneralSyncTable,
)
from app.models.servicenow_plans import PHASE_GENERAL, ServiceNowLastRequest
from app.services.servicenow.request_url import readable_url
from app.services.sync import servicenow_queries
from app.services.sync.general_sync import gate
from app.services.sync.servicenow_queries import TableQuery

STATE_NOT_RUN = "not_run"

#: How the window names the general sync's tables: not hourly, not weekly.
CADENCE_GENERAL = "general"


@dataclass(frozen=True)
class GeneralTableView:
    """One table of the pass: its last request and where it stands."""

    query: TableQuery
    status: str
    expected_rows: int | None
    requests: int
    rows_received: int
    rows_written: int
    rows_failed: int
    started_at: datetime | None
    finished_at: datetime | None
    handed_over_at: datetime | None
    #: Why a table was not read (a skipped table), or why it failed.
    reason: str | None
    error: str | None


@dataclass(frozen=True)
class GeneralView:
    state: str
    run_id: int | None = None
    months: int | None = None
    window_from: datetime | None = None
    anchor_at: datetime | None = None
    handover_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    note: str | None = None
    #: Why the hourly rounds wait for the first sync (see :mod:`.gate`), or None.
    waiting: str | None = None
    tables: tuple[GeneralTableView, ...] = ()


def _duration_ms(started: datetime | None, ended: datetime | None) -> int | None:
    if started is None or ended is None or ended < started:
        return None
    return round((ended - started).total_seconds() * 1000)


def read(session: Session, *, instance: str, now: datetime | None = None) -> GeneralView:
    """The latest general sync of ``instance``, with the last request of each of its tables."""
    if not instance:
        return GeneralView(state=STATE_NOT_RUN)
    moment = now or datetime.now(UTC)
    run = session.execute(
        select(ServiceNowGeneralSync)
        .where(ServiceNowGeneralSync.source_instance == instance)
        .order_by(ServiceNowGeneralSync.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    waiting = gate.reason_in(session, instance, now=moment)
    if run is None:
        return GeneralView(state=STATE_NOT_RUN, waiting=waiting)

    states = {
        row.source_table: row
        for row in session.execute(
            select(ServiceNowGeneralSyncTable).where(ServiceNowGeneralSyncTable.run_id == run.id)
        ).scalars()
    }
    requests = {
        row.source_table: row
        for row in session.execute(
            select(ServiceNowLastRequest).where(
                ServiceNowLastRequest.source_instance == instance,
                ServiceNowLastRequest.phase == PHASE_GENERAL,
            )
        ).scalars()
    }
    present = set(states)
    items: list[GeneralTableView] = []
    for table, state in states.items():
        sent = requests.get(table)
        lineage = servicenow_queries.lineage_of(table, present)
        query = TableQuery(
            table=table,
            url=readable_url(sent.request_url) if sent is not None else None,
            requested_at=sent.requested_at if sent is not None else None,
            status_code=sent.status_code if sent is not None else None,
            result_rows=sent.result_rows if sent is not None else None,
            purpose=sent.purpose if sent is not None else None,
            context=sent.context if sent is not None else None,
            error=sent.error if sent is not None else None,
            duration_ms=_duration_ms(
                sent.requested_at if sent is not None else None,
                sent.finished_at if sent is not None else None,
            ),
            has_output=(
                sent is not None
                and sent.output_bytes is not None
                and sent.output_dispatch_id == sent.dispatch_id
            ),
            depends_on=lineage.depends_on,
            link=lineage.link,
            family=lineage.family,
            role=lineage.role,
            depth=lineage.depth,
            cadence=CADENCE_GENERAL,
        )
        detail: dict[str, Any] = dict(state.detail or {})
        items.append(
            GeneralTableView(
                query=query,
                status=state.status,
                expected_rows=state.expected_rows,
                requests=state.requests,
                rows_received=state.rows_received,
                rows_written=state.rows_written,
                rows_failed=state.rows_failed,
                started_at=state.started_at,
                finished_at=state.finished_at,
                handed_over_at=state.handed_over_at,
                reason=str(detail["reason"]) if detail.get("reason") else None,
                error=state.error,
            )
        )
    ordered_queries = servicenow_queries.ordered([item.query for item in items])
    position = {query.table: index for index, query in enumerate(ordered_queries)}
    items.sort(key=lambda item: position[item.query.table])
    return GeneralView(
        state=run.status,
        run_id=run.id,
        months=run.months,
        window_from=run.window_from,
        anchor_at=run.anchor_at,
        handover_at=run.handover_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        note=run.note,
        waiting=waiting,
        tables=tuple(items),
    )


def as_dict(view: GeneralView) -> dict[str, Any]:
    """A view as plain data (the command's ``--status``)."""
    return {
        "state": view.state,
        "run_id": view.run_id,
        "months": view.months,
        "window_from": view.window_from,
        "anchor_at": view.anchor_at,
        "hourly_sync_continues_from": view.handover_at,
        "started_at": view.started_at,
        "finished_at": view.finished_at,
        "waiting": view.waiting,
        "note": view.note,
        "tables": [
            {
                "table": item.query.table,
                "status": item.status,
                "expected_rows": item.expected_rows,
                "requests": item.requests,
                "rows_received": item.rows_received,
                "rows_written": item.rows_written,
                "rows_failed": item.rows_failed,
                "handed_over_at": item.handed_over_at,
                "reason": item.reason,
                "error": item.error,
                "last_request": item.query.url,
            }
            for item in view.tables
        ],
    }


__all__ = ["CADENCE_GENERAL", "STATE_NOT_RUN", "GeneralTableView", "GeneralView", "as_dict", "read"]
