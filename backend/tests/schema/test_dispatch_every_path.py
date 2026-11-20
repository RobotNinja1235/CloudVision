"""Every scheduled path leaves through a claim: nothing it sends is refused by the enforced gate.

The gate refuses a request with no claim. That is only safe to switch on if the code that sends on
the schedule claims first - everywhere, not only where a test happened to look. This runs each
production flow that is not the activity children (those are in ``test_dispatch_whole_cycle``) under
the enforcing gate, against a recording instance and real PostgreSQL:

* the mirror's strict cycle (a table per request);
* the source round's first-response plan (the journal of the Urgent tickets, one request);
* the source round's request-variables plan (one dot-walked request).

For each: the run succeeds, every table was admitted exactly once against its claim, nothing was
refused, and the instance saw exactly what the evidence says.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_plans import ServiceNowDispatch, ServiceNowRequestClaim
from app.services.servicenow import access, registry
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.dispatch_gate import MODE_ENFORCE, SlotDispatchGate
from app.services.sync.slots import SlotBudget
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_first_response_plan import JOURNAL, OPENED, entry, ticket
from tests.schema.test_first_response_plan import answers as first_answers
from tests.schema.test_first_response_plan import service as journal_service
from tests.schema.test_incremental_sync import incident_record
from tests.schema.test_request_variables_plan import MTOM, answer, baseline, stored
from tests.schema.test_request_variables_plan import service as variables_service
from tests.schema.test_slot_budget import mirror
from tests.schema.test_strict_single_request import CountingInstance, records
from tests.schema.test_sync_cursor_boundaries import (
    BASE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    TABLES,
    place_cursor,
)

pytestmark = pytest.mark.integration

#: The host every one of these helpers builds its client for.
HOST = "cloudvision-demo.invalid"
NOW = datetime(2026, 10, 15, 12, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _company_profile() -> Iterator[None]:
    """Urgent is Impact 4 in the company; the journal plan reads the live profile.

    The journal read is the demonstration's since 2026-11-19 (the company reads the first answer
    from its SLAs), so it is switched on here: this file is about the claim every plan leaves
    through, and the journal plan is one of them.
    """
    company = registry.load_registry(profile=registry.PROFILE_COMPANY)
    on = dataclasses.replace(company.source("first_response"), enabled=True)
    with registry.use_registry(company, first_response=on):
        yield


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            for table in TABLES:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(text("DELETE FROM incident_first_responses"))
            connection.execute(text("DELETE FROM request_variables"))
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(
                text(
                    "DELETE FROM sync_state "
                    "WHERE source_name IN ('servicenow_feed', 'servicenow_schedule')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM sync_runs WHERE run_type IN "
                    "('first_response_sync', 'variables_sync')"
                )
            )

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


def the_budget(factory: sessionmaker[Session]) -> SlotBudget:
    return SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: NOW)


def the_gate(factory: sessionmaker[Session]) -> SlotDispatchGate:
    return SlotDispatchGate(factory, the_budget(factory), mode=MODE_ENFORCE, clock=lambda: NOW)


def evidence(factory: sessionmaker[Session]) -> list[ServiceNowDispatch]:
    with factory() as session:
        return list(
            session.execute(select(ServiceNowDispatch).order_by(ServiceNowDispatch.id)).scalars()
        )


def claims(factory: sessionmaker[Session]) -> list[ServiceNowRequestClaim]:
    with factory() as session:
        return list(session.execute(select(ServiceNowRequestClaim)).scalars())


def admitted_once(factory: sessionmaker[Session], *tables: str) -> None:
    """Each table left exactly once, against its claim; nothing was refused."""
    rows = evidence(factory)
    assert [r.refusal for r in rows if not r.admitted] == []
    assert sorted(r.source_table for r in rows if r.admitted and r.budgeted) == sorted(tables)
    held = claims(factory)
    assert sorted(c.source_table for c in held) == sorted(tables)
    assert {c.dispatch_count for c in held} == {1}
    assert {c.source_instance for c in held} == {HOST}


class TestTheMirrorCycle:
    def test_each_table_leaves_through_its_claim(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(factory, CHANGE_TABLE, BASE)
        place_cursor(factory, INCIDENT_TABLE, BASE)
        instance = CountingInstance(
            {
                CHANGE_TABLE: records(2),
                INCIDENT_TABLE: [incident_record("a", updated="2026-08-19 12:05:00", number="I-A")],
            }
        )

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=the_gate(factory)):
            result = mirror(instance, factory, sync_schema, slots=the_budget(factory)).sync_all(
                datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
            )

        assert result.succeeded
        assert (instance.requests_for(CHANGE_TABLE), instance.requests_for(INCIDENT_TABLE)) == (
            1,
            1,
        )
        admitted_once(factory, CHANGE_TABLE, INCIDENT_TABLE)

    def test_a_restart_in_the_slot_sends_and_is_refused_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(factory, CHANGE_TABLE, BASE)
        first = CountingInstance({CHANGE_TABLE: records(2)})
        with access.synchronization(access.CONTEXT_SCHEDULED, gate=the_gate(factory)):
            mirror(first, factory, sync_schema, slots=the_budget(factory)).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )
        second = CountingInstance({CHANGE_TABLE: records(2)})

        with access.synchronization(access.CONTEXT_STARTUP, gate=the_gate(factory)):
            result = mirror(second, factory, sync_schema, slots=the_budget(factory)).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert result.succeeded and second.requests == []
        admitted_once(factory, CHANGE_TABLE)


class TestTheFirstResponseRound:
    def test_the_journal_leaves_through_its_claim(self, factory: sessionmaker[Session]) -> None:
        urgent = ticket(factory, "a1")
        rows = [entry("e1", on=urgent, who="Dana.Agent", when=OPENED + timedelta(minutes=30))]
        instance = PlanInstance({JOURNAL: rows})

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=the_gate(factory)):
            round_ = journal_service(instance, factory, slots=the_budget(factory)).run_round()

        assert round_.status == "succeeded"
        assert first_answers(factory)[urgent].first_response_at == OPENED + timedelta(minutes=30)
        assert instance.requests_for(JOURNAL) == 1
        admitted_once(factory, JOURNAL)


@pytest.mark.usefixtures("variables_plan_on")
class TestTheRequestVariablesRound:
    def test_the_ownership_table_leaves_through_its_claim(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a1", request="1"), answer("a2", request="2")]})

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=the_gate(factory)):
            round_ = variables_service(instance, factory, slots=the_budget(factory)).run_round()

        assert round_.status == "succeeded"
        assert len(stored(factory)) == 2 and instance.requests_for(MTOM) == 1
        admitted_once(factory, MTOM)

    def test_the_two_plans_of_one_round_do_not_share_a_claim(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Different tables are different budgets: both leave in the same slot."""
        baseline(factory)
        urgent = ticket(factory, "a1")
        journal = PlanInstance(
            {JOURNAL: [entry("e1", on=urgent, who="Dana.Agent", when=OPENED + timedelta(hours=1))]}
        )
        variables = PlanInstance({MTOM: [answer("a1")]})
        gate = the_gate(factory)

        with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):
            journal_service(journal, factory, slots=the_budget(factory)).run_round()
        with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):
            variables_service(variables, factory, slots=the_budget(factory)).run_round()

        admitted_once(factory, JOURNAL, MTOM)
