"""A database belongs to one ServiceNow instance; a request to another does not leave.

Pointing the application at another instance - the demonstration PDI, then the company's - would
read the new instance from the old one's positions and write its rows beside the old ones, with no
error anywhere. The database therefore remembers its instance, and the dispatch gate refuses the
others until an operator adopts one deliberately. Real PostgreSQL; the far side is an in-memory
transport that records what reaches it.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.jobs import servicenow_instance as cli
from app.services.servicenow import access, dispatch
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDispatchRefused
from app.services.sync import instance_identity
from app.services.sync.dispatch_gate import MODE_ENFORCE, MODE_RECORD, SlotDispatchGate, gate_for
from app.services.sync.slots import SlotBudget

pytestmark = pytest.mark.integration

PDI = "dev285329.service-now.test"
COMPANY = "company.service-now.test"
NOW = datetime(2026, 10, 19, 10, 20, 30, tzinfo=UTC)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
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
        self.reached.append(f"{request.url.host}{request.url.path}")
        return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

    def client(self, host: str) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url=f"https://{host}", username="u", password="p", max_retries=0
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))


def gate(
    factory: sessionmaker[Session], host: str, *, guard: bool = True, mode: str = MODE_ENFORCE
) -> SlotDispatchGate:
    budget = SlotBudget(factory, interval_seconds=3600, source_instance=host, clock=lambda: NOW)
    return SlotDispatchGate(factory, budget, mode=mode, clock=lambda: NOW, guard_instance=guard)


def ask(
    factory: sessionmaker[Session], far: Instance, host: str, *, claim: bool = True, **options: Any
) -> None:
    if claim:
        SlotBudget(factory, interval_seconds=3600, source_instance=host, clock=lambda: NOW).claim(
            "incident"
        )
    with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate(factory, host, **options)):
        far.client(host).get_records("incident", fields=["sys_id"], limit=1)


class TestWhatTheDatabaseRemembers:
    def test_a_database_with_no_instance_adopts_the_first_one_it_is_asked_about(
        self, factory: sessionmaker[Session]
    ) -> None:
        verdict = instance_identity.verify(factory, PDI)

        assert verdict.state == instance_identity.STATE_ADOPTED
        with factory() as session:
            assert instance_identity.stored_instances(session) == (PDI,)

    def test_the_same_instance_again_is_fine_and_another_is_a_mismatch(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance_identity.verify(factory, PDI)

        assert instance_identity.verify(factory, PDI).state == instance_identity.STATE_OK
        other = instance_identity.verify(factory, COMPANY)

        assert other.state == instance_identity.STATE_MISMATCH and other.stored == (PDI,)

    def test_looking_without_adopting_leaves_the_database_empty(
        self, factory: sessionmaker[Session]
    ) -> None:
        verdict = instance_identity.verify(factory, PDI, adopt_if_empty=False)

        assert verdict.state == instance_identity.STATE_EMPTY
        with factory() as session:
            assert instance_identity.stored_instances(session) == ()

    def test_adopting_replaces_what_was_remembered_and_says_what(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance_identity.verify(factory, PDI)

        replaced = instance_identity.adopt(factory, COMPANY)

        assert replaced == (PDI,)
        assert instance_identity.verify(factory, COMPANY).state == instance_identity.STATE_OK

    def test_two_processes_starting_together_agree_on_one_instance(
        self, factory: sessionmaker[Session]
    ) -> None:
        def start(host: str) -> str:
            return instance_identity.verify(factory, host).state

        with ThreadPoolExecutor(max_workers=2) as pool:
            states = sorted(pool.map(start, [PDI, COMPANY]))

        assert states == sorted([instance_identity.STATE_ADOPTED, instance_identity.STATE_MISMATCH])
        with factory() as session:
            assert len(instance_identity.stored_instances(session)) == 1


class TestTheGateKeepsRequestsToTheDatabasesInstance:
    def test_the_first_request_adopts_and_the_same_instance_leaves(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()

        ask(factory, far, PDI)

        assert far.reached == [f"{PDI}/api/now/table/incident"]
        with factory() as session:
            assert instance_identity.stored_instances(session) == (PDI,)

    def test_a_request_to_another_instance_does_not_leave(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        ask(factory, far, PDI)

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            ask(factory, far, COMPANY)

        assert refused.value.reason == dispatch.REFUSED_INSTANCE_MISMATCH
        assert PDI in str(refused.value) and "servicenow_instance --status" in str(refused.value)
        assert far.reached == [f"{PDI}/api/now/table/incident"]  # nothing went to the company

    def test_an_unbudgeted_catch_up_is_held_to_it_too(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        ask(factory, far, PDI)

        with pytest.raises(ServiceNowDispatchRefused) as refused:
            ask(factory, far, COMPANY, claim=False, mode=MODE_RECORD)

        assert refused.value.reason == dispatch.REFUSED_INSTANCE_MISMATCH

    def test_a_tool_that_only_looks_may_look_at_another_instance(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        ask(factory, far, PDI)

        ask(factory, far, COMPANY, claim=False, mode=MODE_RECORD, guard=False)

        assert far.reached[-1] == f"{COMPANY}/api/now/table/incident"

    def test_the_refusal_is_on_the_record(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        ask(factory, far, PDI)
        with pytest.raises(ServiceNowDispatchRefused):
            ask(factory, far, COMPANY)

        with factory() as session:
            refusals = session.execute(
                text(
                    "SELECT source_instance, refusal FROM servicenow_dispatches WHERE NOT admitted"
                )
            ).all()
        assert refusals == [(COMPANY, "instance_mismatch")]

    def test_adopting_the_new_instance_lets_it_through(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        ask(factory, far, PDI)
        instance_identity.adopt(factory, COMPANY)

        ask(factory, far, COMPANY)

        assert far.reached[-1] == f"{COMPANY}/api/now/table/incident"

    def test_the_production_gate_is_guarded_and_a_tool_that_explores_is_not(
        self, factory: sessionmaker[Session]
    ) -> None:
        settings = Settings(servicenow_url=f"https://{PDI}")

        guarded = gate_for(settings, factory, access.CONTEXT_SCHEDULED)
        exploring = gate_for(
            settings, factory, access.CONTEXT_MANUAL, unbudgeted=True, explores=True
        )
        switched_off = gate_for(
            Settings(servicenow_url=f"https://{PDI}", servicenow_instance_guard=False),
            factory,
            access.CONTEXT_SCHEDULED,
        )

        assert guarded is not None and exploring is not None and switched_off is not None
        assert (guarded._guard, exploring._guard, switched_off._guard) == (True, False, False)


class TestTheCommand:
    @pytest.fixture(autouse=True)
    def _settings(self, monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]) -> None:
        monkeypatch.setattr(
            cli, "get_settings", lambda: Settings(servicenow_url=f"https://{COMPANY}")
        )
        monkeypatch.setattr(cli, "get_session_factory", lambda: factory)
        monkeypatch.setattr(cli, "configure_logging", lambda _settings: None)

    def test_status_of_a_database_that_remembers_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli.main(["--status"]) == cli.EXIT_OK
        assert "no instance on record yet" in capsys.readouterr().out

    def test_status_of_a_database_that_belongs_to_another_instance(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        instance_identity.verify(factory, PDI)

        assert cli.main(["--status"]) == cli.EXIT_OTHER_INSTANCE

        captured = capsys.readouterr()
        assert PDI in captured.out and "MISMATCH" in captured.err

    def test_adopting_needs_an_explicit_confirmation(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        instance_identity.verify(factory, PDI)

        assert cli.main(["--adopt", COMPANY]) == cli.EXIT_USAGE

        assert "--confirm" in capsys.readouterr().err
        with factory() as session:
            assert instance_identity.stored_instances(session) == (PDI,)

    def test_adopting_replaces_the_instance_and_the_status_then_matches(
        self, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
    ) -> None:
        instance_identity.verify(factory, PDI)

        assert cli.main(["--adopt", COMPANY, "--confirm"]) == cli.EXIT_OK
        assert cli.main(["--status"]) == cli.EXIT_OK

        out = capsys.readouterr().out
        assert f"replaced: {PDI}" in out and "match" in out
