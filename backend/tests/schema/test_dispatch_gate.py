"""The budget is enforced where the request leaves: no claim, no GET - and one GET per claim.

Real PostgreSQL for the claims and the evidence; the HTTP side is an in-memory transport that
records what actually reached it, so "refused before it left" is measured, not assumed. Pinned:

* a request with no claim of its table in the slot it leaves in does not leave;
* a claim admits exactly one request - from the same thread, from another thread at the same
  moment, from another worker with a fresh gate, from a restarted process - and the second is
  refused with the reason;
* a claim of the previous slot, of another instance, or one that has ended admits nothing;
* a file's bytes are admitted only for the purpose that downloads files, and recorded;
* an endpoint no flow uses is refused;
* the record mode admits everything and writes it down as unbudgeted;
* a budget that cannot be read stops the request in enforce mode and does not stop an operator's
  recorded action;
* every decision is a row of evidence, with how the request ended.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.servicenow_plans import (
    CLAIM_ATTEMPTING,
    CLAIM_COMPLETED,
    CLAIM_FAILED,
    ServiceNowDispatch,
    ServiceNowRequestClaim,
)
from app.services.servicenow import access, dispatch
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDispatchRefused, ServiceNowError
from app.services.sync.dispatch_gate import (
    MODE_ENFORCE,
    MODE_OFF,
    MODE_RECORD,
    SlotDispatchGate,
    gate_for,
    mode_for,
)
from app.services.sync.slots import SlotBudget

pytestmark = pytest.mark.integration

HOST = "gate.service-now.test"
NOW = datetime(2026, 10, 19, 10, 20, 30, tzinfo=UTC)
HOUR = timedelta(hours=1)
FILE_ID = "f" * 32


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'")
            )

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


class Instance:
    """The far side: records every request that actually reached it."""

    def __init__(self) -> None:
        self.reached: list[str] = []
        self.failing = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.reached.append(request.url.path)
        if self.failing:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path.startswith("/api/now/attachment/"):
            return httpx.Response(200, content=b"the bytes", headers={"Content-Length": "9"})
        return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

    def client(self, host: str = HOST) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url=f"https://{host}", username="reader", password="secret", max_retries=0
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))


def budget(factory: sessionmaker[Session], now: datetime = NOW, instance: str = HOST) -> SlotBudget:
    return SlotBudget(factory, interval_seconds=3600, source_instance=instance, clock=lambda: now)


def gate(
    factory: sessionmaker[Session], now: datetime = NOW, *, mode: str = MODE_ENFORCE
) -> SlotDispatchGate:
    return SlotDispatchGate(factory, budget(factory, now), mode=mode, clock=lambda: now)


def read(client: ServiceNowClient, table: str = "incident") -> None:
    client.get_records(table, fields=["sys_id"], limit=1)


def inside(
    the_gate: SlotDispatchGate | None, work: Callable[[], Any], *, context: str = "scheduled"
) -> Any:
    with access.synchronization(context, gate=the_gate):
        return work()


def evidence(factory: sessionmaker[Session]) -> list[ServiceNowDispatch]:
    with factory() as session:
        return list(
            session.execute(select(ServiceNowDispatch).order_by(ServiceNowDispatch.id)).scalars()
        )


def claim_of(factory: sessionmaker[Session], table: str = "incident") -> ServiceNowRequestClaim:
    with factory() as session:
        return session.execute(
            select(ServiceNowRequestClaim).where(ServiceNowRequestClaim.source_table == table)
        ).scalar_one()


class TestNoClaimNoRequest:
    def test_a_request_with_no_claim_does_not_leave(self, factory: sessionmaker[Session]) -> None:
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            inside(gate(factory), lambda: read(far.client()))

        assert refused.value.reason == dispatch.REFUSED_UNRESERVED
        assert far.reached == []
        [row] = evidence(factory)
        assert (row.admitted, row.refusal, row.source_table) == (False, "unreserved", "incident")
        assert row.source_instance == HOST and row.budgeted is True

    def test_a_refused_request_is_not_an_attempt_of_the_run(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        def attempt() -> int:
            with pytest.raises(ServiceNowDispatchRefused):
                read(far.client())
            context = access.current()
            assert context is not None
            return context.ledger.attempts("incident")

        assert inside(gate(factory), attempt) == 0

    def test_a_claim_of_another_table_does_not_admit_this_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("problem")
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused):
            inside(gate(factory), lambda: read(far.client(), "incident"))

        assert far.reached == []


class TestOneRequestPerClaim:
    def test_a_claim_admits_one_request_and_marks_it_dispatched(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert budget(factory).claim("incident").granted
        far = Instance()

        inside(gate(factory), lambda: read(far.client()))

        assert far.reached == ["/api/now/table/incident"]
        held = claim_of(factory)
        assert (held.dispatch_count, held.state) == (1, CLAIM_ATTEMPTING)
        assert held.dispatched_at == NOW
        [row] = evidence(factory)
        assert (row.admitted, row.budgeted, row.resource) == (True, True, "table")
        assert row.slot_start == budget(factory).current_slot().start
        assert (row.status_code, row.finished_at, row.error) == (200, NOW, None)

    def test_the_second_request_is_refused_whatever_asks(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        inside(gate(factory), lambda: read(far.client()))

        # A page, a retry, a fill, a manual command, a restarted worker: all the same table.
        for context in ("scheduled", "startup", "manual"):
            with pytest.raises(ServiceNowDispatchRefused) as refused:
                inside(gate(factory), lambda: read(far.client()), context=context)
            assert refused.value.reason == dispatch.REFUSED_ALREADY_DISPATCHED

        assert far.reached == ["/api/now/table/incident"]
        assert [row.refusal for row in evidence(factory)] == [None, *["already_dispatched"] * 3]

    def test_concurrent_callers_exactly_one_is_admitted(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        the_gate = gate(factory)

        def one() -> str:
            try:
                read(far.client())
            except ServiceNowDispatchRefused as refused:
                return refused.reason
            return "sent"

        def many() -> list[str]:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [access.submit(pool, one) for _ in range(8)]
                return [future.result() for future in futures]

        outcomes = inside(the_gate, many)

        assert outcomes.count("sent") == 1
        assert outcomes.count("already_dispatched") == 7
        assert far.reached == ["/api/now/table/incident"]

    def test_a_claim_that_ended_without_a_send_admits_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)
        claim = slots.claim("incident")
        slots.finish("incident", CLAIM_FAILED, slot=claim.slot)
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            inside(gate(factory), lambda: read(far.client()))

        assert refused.value.reason == dispatch.REFUSED_CLAIM_CLOSED
        assert far.reached == []

    def test_the_next_slot_admits_again_after_a_new_claim(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        inside(gate(factory), lambda: read(far.client()))

        later = NOW + HOUR
        with pytest.raises(ServiceNowDispatchRefused):
            inside(gate(factory, later), lambda: read(far.client()))  # claimed in the old slot
        assert budget(factory, later).claim("incident").granted
        inside(gate(factory, later), lambda: read(far.client()))

        assert far.reached == ["/api/now/table/incident"] * 2


class TestTheSlotItLeavesIn:
    def test_a_claim_of_the_previous_slot_does_not_admit_a_request_of_this_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        slot = budget(factory).current_slot()  # writes the anchor: the slot is NOW's
        planned = slot.end - timedelta(seconds=2)
        assert budget(factory, planned).claim("incident").granted
        far = Instance()

        sent_after_the_slot_ended = slot.end + timedelta(seconds=2)
        with pytest.raises(ServiceNowDispatchRefused) as refused:
            inside(gate(factory, sent_after_the_slot_ended), lambda: read(far.client()))

        assert refused.value.reason == dispatch.REFUSED_UNRESERVED
        assert far.reached == []

    def test_a_claim_for_another_instance_does_not_admit_a_request_to_this_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory, instance="demo.service-now.test").claim("incident")
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused):
            inside(gate(factory), lambda: read(far.client(HOST)))

        assert far.reached == []


class TestFiles:
    def test_the_bytes_are_admitted_for_the_download_purpose_and_recorded(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        sink = io.BytesIO()

        def download() -> None:
            with access.purpose(access.PURPOSE_ATTACHMENT_DOWNLOAD):
                far.client().download_attachment(FILE_ID, sink, max_bytes=1000)

        inside(gate(factory), download)
        inside(gate(factory), download)  # a file is not a table: no claim, but every one counted

        assert sink.getvalue() == b"the bytes"
        rows = evidence(factory)
        assert [(r.resource, r.source_table, r.resource_key, r.admitted) for r in rows] == [
            ("binary", "sys_attachment", FILE_ID, True)
        ] * 2
        assert {r.purpose for r in rows} == {access.PURPOSE_ATTACHMENT_DOWNLOAD}

    def test_the_bytes_are_refused_for_any_other_purpose(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        with pytest.raises(ServiceNowDispatchRefused):
            inside(
                gate(factory),
                lambda: far.client().download_attachment(FILE_ID, io.BytesIO(), max_bytes=10),
            )

        assert far.reached == []


class TestAnEndpointNoFlowUses:
    def test_it_never_leaves(self, factory: sessionmaker[Session]) -> None:
        """The wire rules refuse it before it is counted; the gate is the second line."""
        far = Instance()

        with pytest.raises(ServiceNowError):
            inside(gate(factory), lambda: far.client()._get("/api/now/stats/incident"))

        assert far.reached == []

    def test_the_gate_itself_refuses_it_too(self, factory: sessionmaker[Session]) -> None:
        request = dispatch.DispatchRequest(
            kind=dispatch.KIND_OTHER,
            instance=HOST,
            table="/api/now/stats/incident",
            key=None,
            context="scheduled",
            purpose=None,
            run_id=None,
        )

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            gate(factory).admit(request)

        assert refused.value.reason == dispatch.REFUSED_UNKNOWN_ENDPOINT


class TestRecording:
    def test_the_record_mode_admits_everything_and_writes_it_down_as_unbudgeted(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        def twice() -> None:
            read(far.client())
            read(far.client())
            far.client().get_records("problem", fields=["sys_id"], limit=1)

        inside(gate(factory, mode=MODE_RECORD), twice, context="manual")

        assert far.reached == ["/api/now/table/incident"] * 2 + ["/api/now/table/problem"]
        rows = evidence(factory)
        assert [(r.source_table, r.budgeted, r.admitted, r.context) for r in rows] == [
            ("incident", False, True, "manual"),
            ("incident", False, True, "manual"),
            ("problem", False, True, "manual"),
        ]

    def test_an_ended_request_records_how(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        far.failing = True

        with pytest.raises(Exception):  # noqa: B017, PT011 - the client's own error type
            inside(gate(factory, mode=MODE_RECORD), lambda: read(far.client()))

        [row] = evidence(factory)
        assert (row.status_code, row.error) == (None, "ConnectError")
        assert row.finished_at == NOW


class TestWhenTheBudgetCannotBeRead:
    def broken(self) -> sessionmaker[Session]:
        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))

        return refuse  # type: ignore[return-value]

    def test_enforce_stops_the_request(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        the_gate = SlotDispatchGate(
            self.broken(), budget(factory), mode=MODE_ENFORCE, clock=lambda: NOW
        )
        budget(factory).current_slot()  # the anchor is written; the gate's own reads then fail

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            inside(the_gate, lambda: read(far.client()))

        assert refused.value.reason == dispatch.REFUSED_STORE_UNAVAILABLE
        assert far.reached == []

    def test_record_lets_an_explicit_operator_action_through(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        the_gate = SlotDispatchGate(
            self.broken(), budget(factory), mode=MODE_RECORD, clock=lambda: NOW
        )
        budget(factory).current_slot()

        inside(the_gate, lambda: read(far.client()), context="manual")

        assert far.reached == ["/api/now/table/incident"]


class TestNoGate:
    def test_a_context_with_no_gate_is_checked_only_by_the_ledger(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        inside(None, lambda: read(far.client()))

        assert far.reached == ["/api/now/table/incident"]
        assert evidence(factory) == []


class TestWhichGateAContextGets:
    @staticmethod
    def settings(**values: object) -> Settings:
        return Settings(servicenow_url=f"https://{HOST}", **values)  # type: ignore[arg-type]

    def test_the_schedule_is_enforced_while_the_single_request_mode_is_on(self) -> None:
        for context in (access.CONTEXT_STARTUP, access.CONTEXT_SCHEDULED):
            assert mode_for(self.settings(), context) == MODE_ENFORCE

    def test_the_nightly_comparison_and_an_explicit_unbudgeted_action_are_recorded(self) -> None:
        assert mode_for(self.settings(), access.CONTEXT_NIGHTLY) == MODE_RECORD
        assert mode_for(self.settings(), access.CONTEXT_MANUAL, unbudgeted=True) == MODE_RECORD
        assert mode_for(self.settings(), access.CONTEXT_SCHEDULED, unbudgeted=True) == MODE_RECORD

    def test_a_deployment_without_the_single_request_mode_has_no_claims_to_enforce(self) -> None:
        loose = self.settings(servicenow_sync_strict_single_request=False)

        assert mode_for(loose, access.CONTEXT_SCHEDULED) == MODE_RECORD

    def test_the_gate_can_be_set_to_record_or_off(self) -> None:
        assert (
            mode_for(self.settings(servicenow_dispatch_gate="record"), "scheduled") == MODE_RECORD
        )
        assert mode_for(self.settings(servicenow_dispatch_gate="off"), "scheduled") == MODE_OFF

    def test_a_gate_for_an_off_deployment_is_none_and_otherwise_carries_the_instance(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert gate_for(self.settings(servicenow_dispatch_gate="off"), factory, "scheduled") is None

        built = gate_for(self.settings(), factory, "scheduled")

        assert built is not None and built.mode == MODE_ENFORCE


def test_a_claim_is_what_a_service_reserves_and_a_dispatch_is_what_the_transport_sees(
    factory: sessionmaker[Session],
) -> None:
    """A claim without a dispatch is a request that never left (a service that gave up)."""
    slots = budget(factory)
    slots.claim("incident")
    slots.finish("incident", CLAIM_COMPLETED, slot=slots.current_slot())

    held = claim_of(factory)

    assert held.dispatch_count == 0 and held.dispatched_at is None
    assert evidence(factory) == []
