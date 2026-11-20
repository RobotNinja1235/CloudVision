"""A new database does not read an instance another database's readers already ask (H01-H12).

An empty budget ledger is not evidence that the slot's one request was not already spent. A
database that requires a handoff sends nothing - start-up, scheduled or manual - until the
handoff is declared on the shared hourly grid and its boundary has passed. Real PostgreSQL; the
far side is an in-memory transport that records what reaches it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.services.servicenow import access, dispatch
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDispatchRefused
from app.services.sync import handoff
from app.services.sync.dispatch_gate import MODE_ENFORCE, MODE_RECORD, SlotDispatchGate, gate_for
from app.services.sync.slots import SlotBudget, read_anchor

pytestmark = pytest.mark.integration

HOST = "dev285329.service-now.test"
HOUR = timedelta(hours=1)
ANCHOR = datetime(2026, 10, 16, 15, 6, 11, tzinfo=UTC)
NOW = datetime(2026, 10, 19, 17, 30, 0, tzinfo=UTC)
BOUNDARY = datetime(2026, 10, 19, 18, 6, 11, tzinfo=UTC)
STOPPED = datetime(2026, 10, 19, 17, 20, 0, tzinfo=UTC)
DATABASE = "postgresql+psycopg://u:p@127.0.0.1:5432/db"


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_handoff"))
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text(
                    "DELETE FROM sync_state WHERE source_name IN "
                    "('servicenow_instance', 'servicenow_schedule')"
                )
            )

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


class Instance:
    def __init__(self) -> None:
        self.reached: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.reached.append(request.url.path)
        return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

    def client(self) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url=f"https://{HOST}", username="u", password="p", max_retries=0
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))


def declare(factory: sessionmaker[Session], **changes: Any) -> Any:
    values: dict[str, Any] = {
        "instance": HOST,
        "not_before": BOUNDARY,
        "previous_reader": "dev scheduler (database cloudvision)",
        "previous_reader_stopped_at": STOPPED,
        "interval": HOUR,
        "grid_anchor": ANCHOR,
        "now": NOW,
    }
    return handoff.declare(factory, **{**values, **changes})


def gate(
    factory: sessionmaker[Session],
    clock: datetime,
    *,
    mode: str = MODE_ENFORCE,
    required: bool = True,
) -> SlotDispatchGate:
    budget = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: clock)
    return SlotDispatchGate(
        factory,
        budget,
        mode=mode,
        clock=lambda: clock,
        guard_instance=True,
        require_handoff=required,
    )


def ask(factory: sessionmaker[Session], far: Instance, clock: datetime, **options: Any) -> None:
    SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: clock).claim(
        "incident"
    )
    with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate(factory, clock, **options)):
        far.client().get_records("incident", fields=["sys_id"], limit=1)


class TestTheDeclaration:
    def test_h01_it_records_who_stopped_when_and_from_which_boundary(
        self, factory: sessionmaker[Session]
    ) -> None:
        row = declare(factory)

        assert (row.not_before, row.grid_anchor) == (BOUNDARY, ANCHOR)
        assert row.previous_reader.startswith("dev scheduler")
        with factory() as session:
            assert read_anchor(session) == ANCHOR  # the new database now has the shared grid

    def test_h02_a_boundary_off_the_grid_is_refused(self, factory: sessionmaker[Session]) -> None:
        with pytest.raises(handoff.HandoffError, match="not a boundary"):
            declare(factory, not_before=BOUNDARY + timedelta(minutes=7))

    def test_h03_a_boundary_before_the_previous_reader_stopped_is_refused(
        self, factory: sessionmaker[Session]
    ) -> None:
        with pytest.raises(handoff.HandoffError, match="at or after"):
            declare(factory, not_before=BOUNDARY - HOUR, previous_reader_stopped_at=STOPPED)

    def test_h04_a_reader_that_stops_in_the_future_is_refused(
        self, factory: sessionmaker[Session]
    ) -> None:
        with pytest.raises(handoff.HandoffError, match="future"):
            declare(factory, previous_reader_stopped_at=NOW + timedelta(minutes=1))

    def test_h05_nobody_named_is_refused(self, factory: sessionmaker[Session]) -> None:
        with pytest.raises(handoff.HandoffError, match="previous reader"):
            declare(factory, previous_reader="   ")

    def test_h06_it_is_declared_once_and_never_edited(self, factory: sessionmaker[Session]) -> None:
        declare(factory)

        with pytest.raises(handoff.HandoffError, match="already declared"):
            declare(factory, not_before=BOUNDARY + HOUR)

    def test_h07_a_different_grid_than_the_database_already_has_is_refused(
        self, factory: sessionmaker[Session]
    ) -> None:
        declare(factory, instance="first.service-now.test")

        with pytest.raises(handoff.HandoffError, match="different slot grid"):
            declare(factory, grid_anchor=ANCHOR + timedelta(minutes=10))

    def test_h08_the_next_boundary_is_on_the_grid_and_after_the_moment(self) -> None:
        after = datetime(2026, 10, 19, 17, 30, tzinfo=UTC)

        assert handoff.next_boundary(ANCHOR, HOUR, after) == BOUNDARY
        assert handoff.next_boundary(ANCHOR, HOUR, BOUNDARY) == BOUNDARY + HOUR


class TestTheGate:
    def test_h09_without_a_declaration_nothing_leaves(self, factory: sessionmaker[Session]) -> None:
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused) as caught:
            ask(factory, far, BOUNDARY + timedelta(minutes=5))

        assert caught.value.reason == dispatch.REFUSED_HANDOFF_MISSING
        assert far.reached == []

    def test_h10_before_the_boundary_nothing_leaves_and_after_it_one_request_does(
        self, factory: sessionmaker[Session]
    ) -> None:
        declare(factory)
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused) as caught:
            ask(factory, far, BOUNDARY - timedelta(seconds=1))
        assert caught.value.reason == dispatch.REFUSED_HANDOFF_PENDING
        assert far.reached == []

        ask(factory, far, BOUNDARY)
        assert len(far.reached) == 1

    def test_h11_an_explicit_unbudgeted_action_waits_for_the_handoff_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        with (
            pytest.raises(ServiceNowDispatchRefused) as caught,
            access.synchronization(
                access.CONTEXT_MANUAL, gate=gate(factory, NOW, mode=MODE_RECORD)
            ),
        ):
            far.client().get_records("incident", fields=["sys_id"], limit=1)

        assert caught.value.reason == dispatch.REFUSED_HANDOFF_MISSING
        assert far.reached == []

    def test_h12_switching_the_budget_off_does_not_switch_the_handoff_off(
        self, factory: sessionmaker[Session]
    ) -> None:
        required = Settings(
            database_url=DATABASE,
            servicenow_url=f"https://{HOST}",
            servicenow_dispatch_gate="off",
            servicenow_handoff_required=True,
        )
        free = Settings(
            database_url=DATABASE, servicenow_url=f"https://{HOST}", servicenow_dispatch_gate="off"
        )

        assert gate_for(required, factory, access.CONTEXT_SCHEDULED) is not None
        assert gate_for(free, factory, access.CONTEXT_SCHEDULED) is None

    def test_a_database_that_does_not_require_it_is_unaffected(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        ask(factory, far, NOW, required=False)

        assert len(far.reached) == 1
