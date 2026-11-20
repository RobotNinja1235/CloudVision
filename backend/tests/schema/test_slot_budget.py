"""The hourly request budget is durable: claimed before it is sent, shared by every process.

Real PostgreSQL. The property under test is that exactly **one** caller wins a table's request in a
slot - however many workers, restarts or manual commands ask - and that a fresh run id, a fresh
service object or a fresh process changes nothing, because the budget is the *slot*, not the run.

The mirror's own cycle uses the same budget (``ServiceNowSyncService(slot_budget=...)``); those
tests are at the end.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_plans import (
    CLAIM_ATTEMPTING,
    CLAIM_COMPLETED,
    CLAIM_FAILED,
    ServiceNowRequestClaim,
)
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.results import STATUS_SLOT_CLAIMED
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.slots import SlotBudget, ensure_anchor, read_anchor
from tests.schema.test_incremental_sync import incident_record
from tests.schema.test_strict_single_request import CountingInstance, records
from tests.schema.test_sync_cursor_boundaries import (
    BASE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    SYNC_TO,
    TABLES,
    place_cursor,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 15, 12, 30, 17, 400_000, tzinfo=UTC)
HOUR = timedelta(hours=1)
INSTANCE = "company.service-now.test"


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            for table in TABLES:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


def budget(
    factory: sessionmaker[Session],
    now: datetime = NOW,
    interval: int = 3600,
    instance: str = INSTANCE,
) -> SlotBudget:
    return SlotBudget(
        factory, interval_seconds=interval, source_instance=instance, clock=lambda: now
    )


def claims(factory: sessionmaker[Session]) -> list[ServiceNowRequestClaim]:
    with factory() as session:
        return list(
            session.execute(
                select(ServiceNowRequestClaim).order_by(
                    ServiceNowRequestClaim.source_table, ServiceNowRequestClaim.slot_start
                )
            ).scalars()
        )


class TestTheAnchor:
    def test_it_is_written_once_to_the_second_and_never_moves(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            assert read_anchor(session) is None

        first = ensure_anchor(factory, NOW)
        later = ensure_anchor(factory, NOW + timedelta(days=30, minutes=7))

        assert first == NOW.replace(microsecond=0)
        assert later == first
        with factory() as session:
            assert read_anchor(session) == first

    def test_every_budget_object_reads_the_same_anchor(
        self, factory: sessionmaker[Session]
    ) -> None:
        one = budget(factory, NOW)
        other = budget(factory, NOW + timedelta(hours=5, minutes=13))

        assert one.anchor() == other.anchor() == NOW.replace(microsecond=0)

    def test_two_processes_starting_together_agree(self, factory: sessionmaker[Session]) -> None:
        moments = [NOW + timedelta(seconds=index) for index in range(8)]

        with ThreadPoolExecutor(max_workers=8) as pool:
            anchors = list(pool.map(lambda moment: ensure_anchor(factory, moment), moments))

        assert len(set(anchors)) == 1


class TestTheClaim:
    def test_the_first_caller_is_granted_and_the_second_is_refused_with_the_state(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)

        first = slots.claim(CHANGE_TABLE)
        second = slots.claim(CHANGE_TABLE)

        assert first.granted and first.existing_state is None
        assert not second.granted and second.existing_state == CLAIM_ATTEMPTING
        assert first.slot == second.slot

    def test_a_fresh_budget_object_or_process_is_refused_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim(CHANGE_TABLE)

        again = budget(factory, NOW + timedelta(minutes=20)).claim(CHANGE_TABLE)

        assert not again.granted

    def test_the_budget_is_the_instances_table_not_the_consumers(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)

        assert slots.claim(CHANGE_TABLE).granted
        assert slots.claim(INCIDENT_TABLE).granted
        # Another consumer of the same physical table is the same budget: refused, and it can see
        # that the table is claimed. (The consumer's name is attribution, nothing more.)
        assert not slots.claim(CHANGE_TABLE, source_name="servicenow_feed").granted
        assert slots.is_claimed(CHANGE_TABLE, source_name="servicenow_feed")
        assert [claim.source_name for claim in claims(factory)] == ["servicenow", "servicenow"]

    def test_another_instance_has_a_budget_of_its_own(self, factory: sessionmaker[Session]) -> None:
        company = budget(factory, instance="company.service-now.test")
        demo = budget(factory, instance="demo.service-now.test")

        assert company.claim(CHANGE_TABLE).granted
        assert demo.claim(CHANGE_TABLE).granted
        assert not company.claim(CHANGE_TABLE).granted
        assert not demo.claim(CHANGE_TABLE).granted
        assert {claim.source_instance for claim in claims(factory)} == {
            "company.service-now.test",
            "demo.service-now.test",
        }

    def test_a_claim_written_before_the_instance_was_part_of_the_key_still_binds_its_slot(
        self, factory: sessionmaker[Session]
    ) -> None:
        slot = budget(factory).current_slot()
        with factory() as session, session.begin():
            session.add(
                ServiceNowRequestClaim(
                    source_instance="",
                    source_name="servicenow",
                    source_table=CHANGE_TABLE,
                    slot_start=slot.start,
                    state=CLAIM_COMPLETED,
                )
            )

        refused = budget(factory).claim(CHANGE_TABLE)

        assert not refused.granted and refused.existing_state == CLAIM_COMPLETED
        assert budget(factory).is_claimed(CHANGE_TABLE)
        # Only its own slot: the next one is a new budget.
        assert budget(factory, NOW + HOUR).claim(CHANGE_TABLE).granted

    def test_the_next_slot_is_a_new_budget(self, factory: sessionmaker[Session]) -> None:
        budget(factory).claim(CHANGE_TABLE)

        next_slot = budget(factory, NOW + HOUR).claim(CHANGE_TABLE)

        assert next_slot.granted
        assert [claim.slot_start for claim in claims(factory)] == [
            NOW.replace(microsecond=0),
            NOW.replace(microsecond=0) + HOUR,
        ]

    def test_is_claimed_asks_without_claiming(self, factory: sessionmaker[Session]) -> None:
        slots = budget(factory)

        assert not slots.is_claimed(CHANGE_TABLE)
        assert claims(factory) == []
        slots.claim(CHANGE_TABLE)
        assert slots.is_claimed(CHANGE_TABLE) and not slots.is_claimed(INCIDENT_TABLE)

    def test_finishing_records_how_it_ended_and_the_budget_stays_spent(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)
        claim = slots.claim(CHANGE_TABLE)

        slots.finish(CHANGE_TABLE, CLAIM_COMPLETED, slot=claim.slot, note="x" * 500)

        [held] = claims(factory)
        assert held.state == CLAIM_COMPLETED and held.finished_at is not None
        assert held.note is not None and len(held.note) == 200
        assert not slots.claim(CHANGE_TABLE).granted

    def test_a_claim_ends_as_completed_or_failed_and_nothing_else(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)
        claim = slots.claim(CHANGE_TABLE)

        with pytest.raises(ValueError, match="completed or failed"):
            slots.finish(CHANGE_TABLE, CLAIM_ATTEMPTING, slot=claim.slot)
        slots.finish(CHANGE_TABLE, CLAIM_FAILED, slot=claim.slot)

        assert claims(factory)[0].state == CLAIM_FAILED

    def test_finishing_a_claim_nobody_made_does_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = budget(factory)

        slots.finish(CHANGE_TABLE, CLAIM_COMPLETED, slot=slots.current_slot())

        assert claims(factory) == []

    def test_a_process_that_died_leaves_attempting_and_the_slot_stays_spent(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim(CHANGE_TABLE)

        refused = budget(factory, NOW + timedelta(minutes=40)).claim(CHANGE_TABLE)

        assert not refused.granted and refused.existing_state == CLAIM_ATTEMPTING

    def test_exactly_one_of_many_simultaneous_callers_wins(
        self, factory: sessionmaker[Session]
    ) -> None:
        workers = 12
        gate = threading.Barrier(workers)

        def contender(_index: int) -> bool:
            slots = budget(factory)
            slots.anchor()  # the anchor exists before the race is about the claim
            gate.wait()
            return slots.claim(CHANGE_TABLE).granted

        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(contender, range(workers)))

        assert outcomes.count(True) == 1
        assert len(claims(factory)) == 1

    def test_the_interval_is_the_slot(self, factory: sessionmaker[Session]) -> None:
        slots = budget(factory, interval=1800)

        assert slots.interval == timedelta(minutes=30)
        assert slots.current_slot().end - slots.current_slot().start == timedelta(minutes=30)


def mirror(
    instance: CountingInstance,
    factory: sessionmaker[Session],
    schema: Any,
    *,
    slots: SlotBudget | None,
    strict: bool = True,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=2,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        factory,
        schema,
        page_size=500,
        overlap_seconds=0,
        clock=lambda: SYNC_TO,
        strict_single_request=strict,
        strict_page_limit=100,
        slot_budget=slots,
    )


def later_run() -> Any:
    return access.synchronization(access.CONTEXT_SCHEDULED)


class TestTheMirrorCycleSharesTheBudget:
    def setup_cursors(self, factory: sessionmaker[Session]) -> None:
        place_cursor(factory, CHANGE_TABLE, BASE)
        place_cursor(factory, INCIDENT_TABLE, BASE)

    def test_the_request_is_claimed_before_it_leaves(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        seen: list[str] = []

        class Watching(CountingInstance):
            def __call__(self, request: httpx.Request) -> httpx.Response:
                with factory() as session:
                    seen.extend(
                        session.execute(select(ServiceNowRequestClaim.state)).scalars().all()
                    )
                return super().__call__(request)

        mirror(
            Watching({CHANGE_TABLE: records(2)}), factory, sync_schema, slots=budget(factory)
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert seen == [CLAIM_ATTEMPTING]
        assert [claim.state for claim in claims(factory)] == [CLAIM_COMPLETED]

    def test_a_second_cycle_in_the_same_slot_asks_for_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        slots = budget(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(2)}), factory, sync_schema, slots=slots
        ).sync_all(datasets=[LogicalDataset.CHANGES])
        second = CountingInstance({CHANGE_TABLE: records(2)})

        with later_run():
            result = mirror(second, factory, sync_schema, slots=slots).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert result.status == STATUS_SLOT_CLAIMED and result.succeeded
        assert second.requests == []

    def test_a_start_up_after_a_scheduled_round_is_the_same_budget(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        slots = budget(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(2)}), factory, sync_schema, slots=slots
        ).sync_all(datasets=[LogicalDataset.CHANGES])
        catch_up = CountingInstance({CHANGE_TABLE: records(2)})

        with access.synchronization(access.CONTEXT_STARTUP):
            mirror(catch_up, factory, sync_schema, slots=budget(factory)).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert catch_up.requests == []

    def test_only_the_tables_not_yet_claimed_are_asked(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        slots = budget(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(2)}), factory, sync_schema, slots=slots
        ).sync_all(datasets=[LogicalDataset.CHANGES])
        second = CountingInstance(
            {
                CHANGE_TABLE: records(2),
                INCIDENT_TABLE: [incident_record("a", updated="2026-08-19 12:05:00", number="I-A")],
            }
        )

        with later_run():
            result = mirror(second, factory, sync_schema, slots=slots).sync_all(
                datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
            )

        by_table = {table.source_table: table for table in result.tables}
        assert second.requests_for(CHANGE_TABLE) == 0 and second.requests_for(INCIDENT_TABLE) == 1
        assert by_table[CHANGE_TABLE].status == "skipped"
        assert by_table[CHANGE_TABLE].blockage == "slot_claimed"
        assert by_table[INCIDENT_TABLE].status == "succeeded"

    def test_the_next_slot_asks_again(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(2)}),
            factory,
            sync_schema,
            slots=budget(factory),
        ).sync_all(datasets=[LogicalDataset.CHANGES])
        next_round = CountingInstance({CHANGE_TABLE: records(2)})

        with later_run():
            mirror(next_round, factory, sync_schema, slots=budget(factory, NOW + HOUR)).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert next_round.requests_for(CHANGE_TABLE) == 1

    def test_a_failed_request_spends_the_slot_and_is_not_repeated_in_it(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        slots = budget(factory)
        failing = CountingInstance({CHANGE_TABLE: records(2)})
        failing.fail_on[(CHANGE_TABLE, 0)] = 500
        mirror(failing, factory, sync_schema, slots=slots).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )
        retry = CountingInstance({CHANGE_TABLE: records(2)})

        with later_run():
            mirror(retry, factory, sync_schema, slots=slots).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert [claim.state for claim in claims(factory)] == [CLAIM_FAILED]
        assert failing.requests_for(CHANGE_TABLE) == 1 and retry.requests == []

    def test_a_blocked_table_spends_the_slot_too(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        slots = budget(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(5)}, claim=400),
            factory,
            sync_schema,
            slots=slots,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert [claim.state for claim in claims(factory)] == [CLAIM_FAILED]

    def test_without_a_budget_the_cycle_is_as_it_was(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.setup_cursors(factory)
        first = CountingInstance({CHANGE_TABLE: records(2)})
        second = CountingInstance({CHANGE_TABLE: records(2)})

        mirror(first, factory, sync_schema, slots=None).sync_all(datasets=[LogicalDataset.CHANGES])
        with later_run():
            mirror(second, factory, sync_schema, slots=None).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert first.requests_for(CHANGE_TABLE) == 1 and second.requests_for(CHANGE_TABLE) == 1
        assert claims(factory) == []

    def test_the_paging_walk_an_operator_chose_has_no_budget(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """Only the strict mode is one request per table; a catch-up walk is not budgeted."""
        self.setup_cursors(factory)

        service = mirror(
            CountingInstance({CHANGE_TABLE: records(2)}),
            factory,
            sync_schema,
            slots=budget(factory),
            strict=False,
        )
        service.sync_all(datasets=[LogicalDataset.CHANGES])

        assert service._slot_budget is None
        assert claims(factory) == []

    def test_a_dry_run_is_an_operators_look_and_neither_claims_nor_spends_the_slot(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """It writes nothing and moves no position, so it covers no window: the schedule's round
        in the same hour must still be able to run."""
        self.setup_cursors(factory)
        slots = budget(factory)
        mirror(
            CountingInstance({CHANGE_TABLE: records(2)}), factory, sync_schema, slots=slots
        ).sync_all(datasets=[LogicalDataset.CHANGES], dry_run=True)
        scheduled = CountingInstance({CHANGE_TABLE: records(2)})

        with later_run():
            mirror(scheduled, factory, sync_schema, slots=slots).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert scheduled.requests_for(CHANGE_TABLE) == 1
        assert [claim.state for claim in claims(factory)] == [CLAIM_COMPLETED]
