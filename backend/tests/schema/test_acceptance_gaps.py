"""Acceptance scenarios (T07, T10, X02, X12) that no other test pinned directly.

The map in ``docs/operations/ACCEPTANCE_MAP.md`` points each of the owner's T01-T84 and
X01-X28 at a test; these are the ones that had none:

* T07 / T10 - a request that was sent and then timed out is *one* request: the client's retry, the
  one a default HTTP client would make, is refused by the gate before it leaves, and what remains is
  an uncertain claim the slot keeps spent;
* X12 - a process that dies between the claim and the answer leaves an *unfinished* dispatch, which
  the traffic report calls unfinished - not an answer that was received;
* X02 - a catalogue question renamed on the instance, with no answer touched, moves neither the
  ownership's nor the answer's clock; the variables plan reads the question's own third clock, so
  the rename is seen and the label refreshed - and a database that predates that clock still reads.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import servicenow_metrics as metrics
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowError
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_dispatch_gate import (
    NOW,
    budget,
    claim_of,
    evidence,
    gate,
    inside,
    read,
)
from tests.schema.test_request_variables_plan import (
    MTOM,
    START,
    answer,
    baseline,
    service,
    stamp,
    stored,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            for statement in (
                "DELETE FROM servicenow_dispatches",
                "DELETE FROM request_variables",
                "DELETE FROM servicenow_request_claims",
                "DELETE FROM servicenow_feed_baselines",
                "DELETE FROM sync_state WHERE source_name IN ('servicenow_feed', "
                "'servicenow_schedule')",
                "DELETE FROM sync_runs WHERE run_type = 'variables_sync'",
            ):
                connection.execute(text(statement))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


class TimingOut:
    """The far side: takes the request, then never answers in time."""

    def __init__(self) -> None:
        self.reached = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.reached += 1
        raise httpx.ReadTimeout("no answer", request=request)

    def client(self) -> ServiceNowClient:
        # A default HTTP integration retries: two more attempts after the first.
        config = ServiceNowConfig(
            base_url="https://gate.service-now.test",
            username="reader",
            password="secret",
            max_retries=2,
            retry_backoff_seconds=0.0,
        )
        return ServiceNowClient(
            config, transport=httpx.MockTransport(self.handle), sleep=lambda _s: None
        )


class TestATimeoutAfterTheRequestWasSent:
    def test_the_clients_own_retry_never_leaves_and_the_claim_stays_spent(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert budget(factory).claim("incident").granted
        far = TimingOut()

        with pytest.raises(ServiceNowError):
            inside(gate(factory), lambda: read(far.client()))

        # One request reached the instance, whatever the client was configured to do.
        assert far.reached == 1
        held = claim_of(factory)
        assert held.dispatch_count == 1
        rows = evidence(factory)
        admitted = [row for row in rows if row.admitted]
        assert len(admitted) == 1
        assert admitted[0].status_code is None and admitted[0].error
        assert admitted[0].finished_at is not None
        assert {row.refusal for row in rows if not row.admitted} <= {"already_dispatched"}

    def test_a_second_attempt_in_the_same_slot_is_refused_not_sent(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = TimingOut()
        with pytest.raises(ServiceNowError):
            inside(gate(factory), lambda: read(far.client()))

        with pytest.raises(ServiceNowError):
            inside(gate(factory), lambda: read(far.client()), context="manual")

        assert far.reached == 1


class TestAProcessThatDiedBetweenTheClaimAndTheAnswer:
    def test_the_report_calls_it_unfinished_not_an_answer(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = TimingOut()
        with pytest.raises(ServiceNowError):
            inside(gate(factory), lambda: read(far.client()))
        with factory() as session, session.begin():
            # What a process killed right after the claim left behind: no answer, no error, no end.
            session.execute(
                text(
                    "UPDATE servicenow_dispatches SET status_code = NULL, error = NULL, "
                    "finished_at = NULL"
                )
            )

        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW + timedelta(minutes=5))

        outcomes = report["requests"]["dispatched"]["table_request_outcomes"]
        assert outcomes == {"unfinished": 1}


@pytest.mark.usefixtures("variables_plan_on")
class TestAQuestionRenamedWithNoAnswerTouched:
    def test_the_label_is_refreshed(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        first = answer("a", name="requested_ram", label="Additional Amount of RAM (GiB)")
        instance = PlanInstance({MTOM: [first]})
        service(instance, factory).run_round()
        assert next(iter(stored(factory).values())).variable_label == (
            "Additional Amount of RAM (GiB)"
        )

        renamed: dict[str, Any] = dict(first)
        renamed["sc_item_option.item_option_new"] = {
            "value": first["sc_item_option.item_option_new"]["value"],
            "display_value": "Additional Amount of Memory (GiB)",
        }
        # The rename touched neither the ownership nor the answer: both clocks are where they were.
        assert renamed["sys_updated_on"] == first["sys_updated_on"]
        later = START + timedelta(minutes=90)
        renamed["sc_item_option.item_option_new.sys_updated_on"] = stamp(
            START + timedelta(minutes=60)
        )
        from tests.schema.test_request_variables_plan import again

        with again():
            service(PlanInstance({MTOM: [renamed]}), factory, now=later).run_round()

        assert next(iter(stored(factory).values())).variable_label == (
            "Additional Amount of Memory (GiB)"
        )
