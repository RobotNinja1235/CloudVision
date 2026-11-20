"""Running the activity children cycle the way a deployment does: strict, on the hourly budget.

Shared by the tests that pin what one slot asks of each table
(``test_activity_children_slot_budget`` and ``test_activity_children_strict_cycle``). Everything is
measured at the HTTP transport of the in-memory instance of :mod:`activity_children_support`,
which honours the queries it is sent.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityChildRow, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.services.activity_children import detect
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_children.service import ActivityChildrenSyncService, CycleResult
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.sync.dispatch_gate import MODE_ENFORCE, SlotDispatchGate
from app.services.sync.slots import SlotBudget
from app.services.sync.watermark import get_watermark

from .activity_children_support import INSTANCE, FakeServiceNow, row, sys_id
from .attachment_world import CHANGE, EXECUTION, NOW, A, service, settings, world

__all__ = [
    "FILES",
    "SECOND",
    "add_activity",
    "asked",
    "budgeted",
    "child_rows",
    "claims",
    "client_that_alters",
    "client_that_alters_the_walk",
    "cursor_of_stream",
    "detections",
    "enforced",
    "last_run_metadata",
    "run",
    "states",
    "step",
    "stream",
    "synced",
    "wipe_budget",
]

FILES = "sys_attachment"
#: Ten minutes after the first cycle, which only starts the cursors: the first cycle that walks.
SECOND = NOW + timedelta(minutes=10)


def step(n: int, activity: str, subject: str, *, updated: str) -> dict[str, str]:
    """A row of the execution table, as the instance stores it."""
    return row(
        sys_id=sys_id("e", n),
        u_change=activity,
        u_order=str(n),
        u_subject=subject,
        sys_created_on="2026-10-01 08:00:00",
        sys_updated_on=updated,
    )


def synced(session_factory: sessionmaker[Session], **overrides: object) -> FakeServiceNow:
    """A world whose first cycle has published everything and started every stream's cursor."""
    fake = world(session_factory)
    fake.put(EXECUTION, step(1, A, "Deploy", updated="2026-10-05 08:00:00"))
    assert service(fake, session_factory, **overrides).run_cycle().status == "succeeded"
    return fake


def budgeted(
    fake: FakeServiceNow,
    session_factory: sessionmaker[Session],
    *,
    now: datetime = SECOND,
    limit: int = 2000,
    strict: bool = True,
    client: ServiceNowClient | None = None,
    require_total: bool = True,
    **overrides: object,
) -> ActivityChildrenSyncService:
    """A fresh service - a fresh object, as a restarted process is - on the hourly budget.

    The waiting rule is off unless a test asks for it (``dependent_quiet_enabled=True``): these
    worlds measure the budget, the claims and the single request, and a table that waits for its
    quiet parent sends none.
    """
    overrides.setdefault("dependent_quiet_enabled", False)
    return ActivityChildrenSyncService(
        client or fake.client(),
        session_factory,
        settings(**overrides),
        clock=lambda: now,
        slot_budget=SlotBudget(
            session_factory,
            interval_seconds=3600,
            source_instance=INSTANCE,
            clock=lambda: now,
        ),
        strict_single_request=strict,
        strict_page_limit=limit,
        require_total_count=require_total,
    )


def client_that_alters(
    fake: FakeServiceNow,
    table: str,
    alter: Callable[[httpx.Response], None],
    *,
    only_when: Callable[[httpx.Request], bool] = lambda request: True,
) -> ServiceNowClient:
    """A client whose answers for ``table`` (to the requests ``only_when`` accepts) are altered."""

    def handler(request: httpx.Request) -> httpx.Response:
        response = fake.handle(request)
        if request.url.path == f"/api/now/table/{table}" and only_when(request):
            alter(response)
        return response

    return ServiceNowClient(
        ServiceNowConfig(
            base_url="https://fake.service-now.test",
            username="reader",
            password="secret",
            max_retries=0,
        ),
        transport=httpx.MockTransport(handler),
    )


def client_that_alters_the_walk(
    fake: FakeServiceNow, alter: Callable[[httpx.Response], None]
) -> ServiceNowClient:
    """A client whose answers to the execution stream's walk are changed by ``alter``."""
    return client_that_alters(
        fake,
        EXECUTION,
        alter,
        only_when=lambda request: (
            "sys_updated_on<=" in str(request.url.params.get("sysparm_query"))
        ),
    )


def run(
    service_: ActivityChildrenSyncService, *, gate: SlotDispatchGate | None = None
) -> CycleResult:
    """One scheduled execution: its own context, so its own ledger, as every run has.

    With a ``gate`` every request of the run must pass the durable budget at the transport.
    """
    with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):
        return service_.run_cycle()


def enforced(
    session_factory: sessionmaker[Session], now: datetime = SECOND, *, mode: str = MODE_ENFORCE
) -> SlotDispatchGate:
    """The gate the schedule runs under, on the fake instance's key, at ``now``."""
    return SlotDispatchGate(
        session_factory,
        SlotBudget(
            session_factory,
            interval_seconds=3600,
            source_instance=INSTANCE,
            clock=lambda: now,
        ),
        mode=mode,
        clock=lambda: now,
    )


def detections(fake: FakeServiceNow, table: str) -> list[str]:
    """The queries that walk a stream from its cursor (the fill's ``IN`` reads are not these).

    Only a walk carries the window's upper bound on ``sys_updated_on``.
    """
    return [query for query in fake.queries_for(table) if "sys_updated_on<=" in query]


def stream(result: CycleResult, name: str) -> detect.StreamResult:
    assert result.detect is not None
    return next(s for s in result.detect.streams if s.stream == name)


def claims(schema_engine: Engine) -> dict[str, str]:
    with schema_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT source_table, state FROM servicenow_request_claims ORDER BY 1")
        ).all()
    return {table: state for table, state in rows}


def cursor_of_stream(session_factory: sessionmaker[Session], name: str) -> object:
    with session_factory() as session:
        return get_watermark(session, source_table=name, source_name=SOURCE_NAME)


def wipe_budget(engine: Engine) -> None:
    """Forget the hourly claims and the schedule they were counted against."""
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM servicenow_dispatches"))
        connection.execute(text("DELETE FROM servicenow_request_claims"))
        connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'"))


def asked(fake: FakeServiceNow) -> dict[str, int]:
    """How many Table API requests each table the cycle can read has received so far."""
    return {table: len(fake.calls_to(table)) for table in (CHANGE, EXECUTION, FILES)}


def add_activity(
    session_factory: sessionmaker[Session], identity: str, *, created: datetime
) -> None:
    """An activity the mirror holds, created in the source at ``created``."""
    with session_factory() as session, session.begin():
        session.add(
            ChangeRequest(
                sys_id=identity,
                number=f"CHG{identity[:6]}",
                short_description="new",
                sys_created_on=created,
                sys_updated_on=created,
                u_state=-3,
                u_type=0,
            )
        )


def states(session_factory: sessionmaker[Session]) -> dict[str, ActivityChildState]:
    """The publication state of every activity that has one."""
    with session_factory() as session:
        found = {
            s.activity_sys_id: s for s in session.execute(select(ActivityChildState)).scalars()
        }
        session.expunge_all()
        session.commit()
    return found


def child_rows(session_factory: sessionmaker[Session]) -> dict[str, ActivityChildRow]:
    """Every related row the copy holds, by ``sys_id``."""
    with session_factory() as session:
        found = {r.sys_id: r for r in session.execute(select(ActivityChildRow)).scalars()}
        session.expunge_all()
        session.commit()
    return found


def last_run_metadata(engine: Engine) -> dict[str, Any]:
    """What the latest children cycle wrote about itself (``sync_runs.metadata``)."""
    with engine.connect() as connection:
        found = connection.execute(
            text(
                "SELECT metadata FROM sync_runs "
                "WHERE run_type = 'activity_children_sync' ORDER BY id DESC LIMIT 1"
            )
        ).scalar_one()
    return dict(found)
