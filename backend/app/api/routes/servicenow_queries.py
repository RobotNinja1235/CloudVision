"""The requests CloudVision sends to ServiceNow, table by table.

One read, from the database. It contacts nothing: what it shows was recorded as each request
left (:mod:`app.services.sync.dispatch_gate`), so it answers when the instance does not - which
is the moment someone opens it to ask what, exactly, was sent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import SessionDep, SettingsDep
from app.models.servicenow_plans import PHASE_GENERAL, PHASE_HOURLY
from app.schemas.servicenow_queries import (
    DatabaseTableResponse,
    DatabaseTablesResponse,
    GeneralSyncResponse,
    GeneralSyncTableResponse,
    ServiceNowOutputResponse,
    ServiceNowQueriesResponse,
    ServiceNowQueryResponse,
    ServiceNowQueryRules,
)
from app.services.servicenow.config import TABLE_NAME_RE, configured_instance
from app.services.sync import database_tables, quiet, servicenow_queries
from app.services.sync.general_sync import view as general_view

router = APIRouter(prefix="/servicenow")


def _query_response(item: servicenow_queries.TableQuery) -> dict[str, object]:
    """The fields every table of every category carries, from the one read of it."""
    return {
        "table": item.table,
        "url": item.url,
        "requested_at": item.requested_at,
        "status_code": item.status_code,
        "result_rows": item.result_rows,
        "purpose": item.purpose,
        "context": item.context,
        "error": item.error,
        "has_output": item.has_output,
        "duration_ms": item.duration_ms,
        "depends_on": item.depends_on,
        "link": item.link,
        "family": item.family,
        "role": item.role,
        "depth": item.depth,
        "decision": item.decision,
        "decision_reason": item.decision_reason,
        "cadence": item.cadence,
        "every_hours": item.every_hours,
        "derived_from": list(item.derived_from),
        "derived_at": item.derived_at,
    }


def _general(session: SessionDep, instance: str) -> GeneralSyncResponse:
    """The general sync as the window shows it: its window, where it ended, and each table."""
    found = general_view.read(session, instance=instance)
    return GeneralSyncResponse(
        state=found.state,
        run_id=found.run_id,
        months=found.months,
        window_from=found.window_from,
        anchor_at=found.anchor_at,
        handover_at=found.handover_at,
        started_at=found.started_at,
        finished_at=found.finished_at,
        note=found.note,
        waiting=found.waiting,
        tables=[
            GeneralSyncTableResponse(
                **_query_response(item.query),
                status=item.status,
                expected_rows=item.expected_rows,
                requests=item.requests,
                rows_received=item.rows_received,
                rows_written=item.rows_written,
                rows_failed=item.rows_failed,
                started_at=item.started_at,
                finished_at=item.finished_at,
                handed_over_at=item.handed_over_at,
                reason=item.reason,
                failure=item.error,
            )
            for item in found.tables
        ],
    )


def _rules(settings: SettingsDep) -> ServiceNowQueryRules:
    """What the window's explanation is written from: whether a table waits for its parent."""
    return ServiceNowQueryRules(quiet_enabled=quiet.policy_from(settings).active)


@router.get(
    "/queries",
    response_model=ServiceNowQueriesResponse,
    status_code=status.HTTP_200_OK,
    summary="The last request sent to ServiceNow for each table of the pull",
)
def read_servicenow_queries(
    session: SessionDep,
    settings: SettingsDep,
) -> ServiceNowQueriesResponse:
    """Each table the hourly pull reads, with the exact GET last sent for it.

    Always ``200``: an instance that is not configured, or a pull that has not yet run, is an
    empty list - an answer, not a fault. The address is shown as the instance's own transaction
    log writes it (decoded), so it can be copied into a browser or an API client unchanged.
    """
    instance = configured_instance(settings)
    tables = servicenow_queries.read(session, instance=instance)
    interval = settings.servicenow_sync_interval_minutes
    return ServiceNowQueriesResponse(
        generated_at=datetime.now(tz=UTC),
        interval_minutes=interval,
        keeps_answers=settings.servicenow_last_answer_bytes > 0,
        next_round_at=(
            servicenow_queries.next_round_at(session, interval_minutes=interval)
            if instance
            else None
        ),
        query_literal_zone=settings.servicenow_query_literal_zone,
        rules=_rules(settings),
        tables=[ServiceNowQueryResponse(**_query_response(item)) for item in tables],
        general=_general(session, instance),
    )


@router.get(
    "/database-tables",
    response_model=DatabaseTablesResponse,
    status_code=status.HTTP_200_OK,
    summary="The tables of CloudVision's database, with how many rows each holds",
)
def read_database_tables(session: SessionDep) -> DatabaseTablesResponse:
    """Names and row counts of every table of the database - no column, no row.

    Counted exactly where that is quick; a table too large to count within a few seconds reports
    the planner's estimate (``approximate``). Local only: nothing here reaches ServiceNow.
    """
    found = database_tables.read(session)
    return DatabaseTablesResponse(
        generated_at=datetime.now(tz=UTC),
        database=found.database,
        total_tables=len(found.tables),
        total_rows=found.total_rows,
        tables=[
            DatabaseTableResponse(name=item.name, rows=item.rows, approximate=item.approximate)
            for item in found.tables
        ],
    )


@router.get(
    "/queries/{table}/output",
    response_model=ServiceNowOutputResponse,
    status_code=status.HTTP_200_OK,
    summary="The answer to the last request sent for one table",
)
def read_servicenow_query_output(
    table: str,
    session: SessionDep,
    settings: SettingsDep,
    phase: Annotated[
        str,
        Query(
            pattern=f"^({PHASE_HOURLY}|{PHASE_GENERAL})$",
            description="Whose last request: the hourly pull's (default) or the general sync's",
        ),
    ] = PHASE_HOURLY,
) -> ServiceNowOutputResponse:
    """What the instance answered to the last request of ``table``, as much of it as was kept.

    ``output`` is null when the answer was not kept - the request is older than the feature, ended
    without an answer, or ``SERVICENOW_LAST_ANSWER_BYTES`` is 0 - and the response says so rather
    than being an error. ``404`` is a table with no stored request (or a name that cannot be a
    table). The list does not carry answers: this is asked for one table at a time, when a person
    opens it.
    """
    found = (
        servicenow_queries.output_of(
            session, instance=configured_instance(settings), table=table, phase=phase
        )
        if TABLE_NAME_RE.fullmatch(table)
        else None
    )
    if found is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="No request has been stored for this table."
        )
    return ServiceNowOutputResponse(
        table=found.table,
        requested_at=found.requested_at,
        result_rows=found.result_rows,
        output=found.text,
        output_bytes=found.size,
        omitted=found.omitted,
    )


__all__ = ["router"]
