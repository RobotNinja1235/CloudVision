"""A worker that lost its run lock cannot dispatch or write a position (T06).

The advisory lock that serialises a cycle is released when its connection ends, and cannot tell
the worker that held it. These tests take the lock, let another process take it over - by
raising the fence the way a new holder does, and once for real, by killing the first holder's
backend - and check what the first worker can still do: nothing that sends, nothing that is
committed.

Real PostgreSQL; the far side is an in-memory transport that records what reached it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.models.sync import SyncState
from app.services.servicenow import access, dispatch
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDispatchRefused
from app.services.sync import fencing, watermark
from app.services.sync.cursor import SyncCursor
from app.services.sync.dispatch_gate import MODE_ENFORCE, MODE_RECORD, SlotDispatchGate
from app.services.sync.locking import advisory_lock, advisory_lock_key, servicenow_sync_lock
from app.services.sync.slots import SlotBudget

pytestmark = pytest.mark.integration

KEY = advisory_lock_key("cloudvision:tests:fencing")
FENCE = f"lock:{KEY}"
HOST = "fence.service-now.test"
NOW = datetime(2026, 10, 19, 10, 20, 30, tzinfo=UTC)
PROBE = "fencing_probe"


@pytest.fixture
def engine(schema_engine: Engine) -> Iterator[Engine]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_fences WHERE name = :n"), {"n": FENCE})
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name IN ('servicenow_schedule', :p)"),
                {"p": PROBE},
            )

    empty()
    yield schema_engine
    empty()


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def token_of(engine: Engine) -> int | None:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT token FROM servicenow_fences WHERE name = :n"), {"n": FENCE}
        ).scalar_one_or_none()


def write_position(factory: sessionmaker[Session], table: str = "probe") -> None:
    """What a cycle does at the end of a page: a position, in a transaction of its own."""
    with factory() as session, session.begin():
        watermark.set_cursor(
            session,
            source_table=table,
            cursor=SyncCursor(updated_at=NOW, sys_id="a" * 32),
            source_name=PROBE,
        )


def positions(factory: sessionmaker[Session]) -> list[str]:
    with factory() as session:
        return sorted(
            session.execute(select(SyncState.source_table).where(SyncState.source_name == PROBE))
            .scalars()
            .all()
        )


class TestTheTokenIsTakenWithTheLock:
    def test_each_holder_takes_the_next_token_and_carries_it(self, engine: Engine) -> None:
        taken = []
        for _ in range(3):
            with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
                with advisory_lock(engine, KEY, component="test") as acquired:
                    assert acquired
                    fence = access.current_fence()
                    assert fence is not None and fence.name == FENCE
                    taken.append(fence.token)
                assert access.current_fence() is None  # the token goes with the lock

        assert taken == [1, 2, 3] and token_of(engine) == 3

    def test_the_sync_lock_is_fenced_the_same_way(self, engine: Engine) -> None:
        with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
            with servicenow_sync_lock(engine, KEY) as acquired:
                assert acquired and access.current_fence() is not None

        assert token_of(engine) == 1

    def test_a_lock_that_is_busy_gives_no_token(self, engine: Engine) -> None:
        with (
            access.synchronization(access.CONTEXT_SCHEDULED),
            advisory_lock(engine, KEY, component="a"),
            advisory_lock(engine, KEY, component="b") as acquired,
        ):
            assert not acquired and access.current_fence() is not None  # still A's

        assert token_of(engine) == 1


class TestAWorkerThatLostTheLock:
    def test_it_writes_no_position_and_what_it_read_is_rolled_back_with_it(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
            with advisory_lock(engine, KEY, component="old") as acquired:
                assert acquired
                write_position(factory, "before")  # still the holder: written
                fencing.advance(engine, FENCE)  # another process takes the lock over

                with pytest.raises(fencing.LeaseLost), factory() as session, session.begin():
                    session.add(SyncState(source_name=PROBE, source_table="the_rows_it_read"))
                    watermark.set_cursor(
                        session,
                        source_table="after",
                        cursor=SyncCursor(updated_at=NOW, sys_id="b" * 32),
                        source_name=PROBE,
                    )

        # The position, and the rows that were to land with it, are not there.
        assert positions(factory) == ["before"]

    def test_the_new_holder_writes_normally(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
            with advisory_lock(engine, KEY, component="old") as acquired:
                assert acquired
                fencing.advance(engine, FENCE)
        with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
            with advisory_lock(engine, KEY, component="new") as acquired:
                assert acquired
                write_position(factory, "new_holder")

        assert positions(factory) == ["new_holder"]

    def test_it_sends_nothing_more_and_the_slots_budget_is_not_spent(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        reached: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            reached.append(request.url.path)
            return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

        client = ServiceNowClient(
            ServiceNowConfig(base_url=f"https://{HOST}", username="u", password="p", max_retries=0),
            transport=httpx.MockTransport(handle),
        )
        slots = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)
        gate = SlotDispatchGate(factory, slots, mode=MODE_ENFORCE, clock=lambda: NOW)

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):  # noqa: SIM117
            with advisory_lock(engine, KEY, component="old") as acquired:
                assert acquired and slots.claim("incident").granted
                fencing.advance(engine, FENCE)  # the lock was taken over after the claim

                with pytest.raises(ServiceNowDispatchRefused) as refused:
                    client.get_records("incident", fields=["sys_id"], limit=1)

        assert refused.value.reason == dispatch.REFUSED_LEASE_LOST
        assert reached == []
        with engine.connect() as connection:
            spent = connection.execute(
                text("SELECT dispatch_count FROM servicenow_request_claims")
            ).scalar_one()
            refusals = (
                connection.execute(
                    text("SELECT refusal FROM servicenow_dispatches WHERE NOT admitted")
                )
                .scalars()
                .all()
            )
        assert spent == 0 and refusals == ["lease_lost"]

    def test_the_holder_that_still_holds_it_is_admitted(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        reached: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            reached.append(request.url.path)
            return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

        client = ServiceNowClient(
            ServiceNowConfig(base_url=f"https://{HOST}", username="u", password="p", max_retries=0),
            transport=httpx.MockTransport(handle),
        )
        slots = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)
        gate = SlotDispatchGate(factory, slots, mode=MODE_ENFORCE, clock=lambda: NOW)

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):  # noqa: SIM117
            with advisory_lock(engine, KEY, component="holder") as acquired:
                assert acquired and slots.claim("incident").granted
                client.get_records("incident", fields=["sys_id"], limit=1)

        assert reached == ["/api/now/table/incident"]

    def test_an_unbudgeted_catch_up_that_was_taken_over_is_stopped_too(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        reached: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            reached.append(request.url.path)
            return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

        client = ServiceNowClient(
            ServiceNowConfig(base_url=f"https://{HOST}", username="u", password="p", max_retries=0),
            transport=httpx.MockTransport(handle),
        )
        slots = SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)
        gate = SlotDispatchGate(factory, slots, mode=MODE_RECORD, clock=lambda: NOW)

        with access.synchronization(access.CONTEXT_MANUAL, gate=gate):  # noqa: SIM117
            with advisory_lock(engine, KEY, component="catch-up") as acquired:
                assert acquired
                client.get_records("incident", fields=["sys_id"], limit=1)  # holder: recorded
                fencing.advance(engine, FENCE)

                with pytest.raises(ServiceNowDispatchRefused) as refused:
                    client.get_records("problem", fields=["sys_id"], limit=1)

        assert refused.value.reason == dispatch.REFUSED_LEASE_LOST
        assert reached == ["/api/now/table/incident"]


class TestTheLockReallyLost:
    """The first holder's backend is killed; another process takes the lock; the first goes on."""

    @staticmethod
    def holder_pid(engine: Engine) -> int:
        with engine.connect() as connection:
            return int(
                connection.execute(
                    text(
                        "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted "
                        "AND ((classid::bigint << 32) | objid::bigint) = :key"
                    ),
                    {"key": KEY},
                ).scalar_one()
            )

    def test_the_old_worker_is_fenced_off_after_the_takeover(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        takeover: dict[str, Any] = {}

        def new_worker() -> None:
            with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117
                with advisory_lock(engine, KEY, component="new") as acquired:
                    fence = access.current_fence()
                    takeover["acquired"] = acquired
                    takeover["token"] = fence.token if fence else None
                    write_position(factory, "written_by_the_new_holder")

        old_wrote: list[str] = []
        try:
            with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117
                with advisory_lock(engine, KEY, component="old") as acquired:
                    assert acquired
                    old = access.current_fence()
                    assert old is not None
                    with engine.connect() as admin:
                        admin.execute(
                            text("SELECT pg_terminate_backend(:pid)"),
                            {"pid": self.holder_pid(engine)},
                        )
                        admin.commit()
                    thread = threading.Thread(target=new_worker)
                    thread.start()
                    thread.join(timeout=30)

                    assert takeover == {"acquired": True, "token": old.token + 1}
                    with pytest.raises(fencing.LeaseLost):
                        write_position(factory, "written_by_the_old_holder")
                    old_wrote.append("tried")
        except DBAPIError:
            # The old holder's own unlock, on the connection that was killed: expected.
            pass

        assert old_wrote == ["tried"]
        assert positions(factory) == ["written_by_the_new_holder"]


class TestTheCheckAndTheTakeoverDoNotInterleave:
    def test_a_newer_holder_waits_for_the_transaction_that_checked(
        self, engine: Engine, factory: sessionmaker[Session]
    ) -> None:
        with access.synchronization(access.CONTEXT_SCHEDULED):  # noqa: SIM117 - two scopes
            with advisory_lock(engine, KEY, component="holder") as acquired:
                assert acquired
                finished = threading.Event()

                def newer() -> None:
                    fencing.advance(engine, FENCE)
                    finished.set()

                with factory() as session, session.begin():
                    assert fencing.is_current(session)  # FOR SHARE, held until this commits
                    thread = threading.Thread(target=newer)
                    thread.start()
                    time.sleep(0.6)
                    waited = not finished.is_set()
                thread.join(timeout=30)

        assert waited and finished.is_set()


def test_nothing_is_fenced_without_a_fence(factory: sessionmaker[Session]) -> None:
    """A position written outside a lock (a test, a tool) is not refused."""
    with access.synchronization(access.CONTEXT_MANUAL):
        assert access.current_fence() is None
        write_position(factory, "no_lock")

    assert positions(factory) == ["no_lock"]
