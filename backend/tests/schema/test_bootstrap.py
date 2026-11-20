"""The first load of a table: planned, batched, handed over to the delta, and proven.

Real PostgreSQL and a mock instance counted at the HTTP transport. What is asserted is what the
owner asked for (chapters 20-23 of the 2026-10-19 brief):

* the plan says what each way in costs, and whether a catch-up can converge at all;
* the load is a state machine - an illegal step is refused, a scope that has begun is not changed;
* a batch continues *after the last row it read*, so a row edited while the load runs cannot make
  the batch boundary skip one that was not touched; a second batch in the same slot sends nothing;
* the hand-over puts the delta's position at the anchor (not at the end of the load, not backwards);
  the delta then reads what changed since - including a row already loaded - and only then is the
  load verified;
* a snapshot read from files is checked against its manifest, resumes, and never pretends to know
  when it was taken.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_bootstrap import (
    STATE_BASELINE_LOADED,
    STATE_BLOCKED,
    STATE_CATCHING_UP,
    STATE_NOT_STARTED,
    STATE_PAUSED,
    STATE_PLANNED,
    STATE_RUNNING,
    STATE_VERIFIED,
    STRATEGY_OFFLINE_IMPORT,
    STRATEGY_STAGED_API,
)
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.importer import InitialServiceNowImporter
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync import bootstrap
from app.services.sync.bootstrap import (
    BootstrapError,
    BootstrapService,
    ScopeChanged,
    StagedLoader,
    can_transition,
    estimate,
    import_directory,
    scope_of,
)
from app.services.sync.cursor import SyncCursor
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.slots import SlotBudget
from app.services.sync.watermark import require_cursor
from tests.schema.test_incremental_sync import incident_record, sys_id
from tests.schema.test_strict_single_request import CountingInstance

pytestmark = pytest.mark.integration

TABLE = "incident"
INSTANCE = "bootstrap-test.invalid"
T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)

WIPED = (
    "servicenow_bootstrap",
    "servicenow_request_claims",
    "source_records",
    "sync_state",
    "sync_runs",
    "incident",
)


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            for table in WIPED:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list

    wipe()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe()


def row(seed: str, updated: str, number: str | None = None, **extra: Any) -> dict[str, Any]:
    record = incident_record(seed, updated=updated, number=number or f"INC-{seed.upper()}")
    record.update(extra)
    return record


def client_for(instance: CountingInstance) -> ServiceNowClient:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None)


class World:
    """A service, a loader and an importer over one mock instance."""

    def __init__(
        self,
        instance: CountingInstance,
        factory: sessionmaker[Session],
        schema: Any,
        *,
        page_limit: int = 2,
        budget: SlotBudget | None = None,
        now: datetime = T0,
    ) -> None:
        self.instance = instance
        self.factory = factory
        self.schema = schema
        self.now = now
        self.service = BootstrapService(factory, instance=INSTANCE, clock=lambda: self.now)
        self.importer = InitialServiceNowImporter(
            client_for(instance), factory, schema, page_size=page_limit
        )
        self.loader = StagedLoader(
            self.service,
            client_for(instance),
            self.importer,
            schema,
            page_limit=page_limit,
            budget=budget,
        )

    def planned(
        self, *, strategy: str = STRATEGY_STAGED_API, lower: datetime | None = None
    ) -> bootstrap.LoadState:
        _resolved, columns, fingerprint = scope_of(self.schema, TABLE, lower, 1)
        return self.service.plan(
            table=TABLE,
            scope_fingerprint=fingerprint,
            columns=columns,
            lower_bound=lower,
            strategy=strategy,
            plan=estimate(rows=10, page_limit=2),
        )

    def running(self, **kwargs: Any) -> bootstrap.LoadState:
        self.planned(**kwargs)
        return self.service.start(TABLE)

    def drain(self, limit: int = 20) -> list[bootstrap.BatchOutcome]:
        outcomes = []
        for _ in range(limit):
            outcome = self.loader.run_batch(TABLE)
            outcomes.append(outcome)
            if outcome.status != bootstrap.OUTCOME_LOADED:
                break
        return outcomes


def numbers(factory: sessionmaker[Session]) -> set[str]:
    with factory() as session:
        return set(session.execute(text("SELECT number FROM incident")).scalars())


class TestThePlan:
    def test_the_staged_way_is_one_batch_per_slot(self) -> None:
        plan = estimate(rows=10_000, page_limit=2_000, interval_minutes=60)

        staged = plan["strategies"][STRATEGY_STAGED_API]
        assert staged["batches"] == 5 and staged["hours"] == 5
        assert staged["within_hourly_budget"] is True

    def test_the_offline_way_sends_nothing_to_servicenow(self) -> None:
        plan = estimate(rows=120_345, page_limit=2_000, export_rows_per_file=50_000)

        offline = plan["strategies"][STRATEGY_OFFLINE_IMPORT]
        assert offline["requests_to_servicenow"] == 0 and offline["files"] == 3

    def test_a_catch_up_that_outpaces_a_batch_per_slot_cannot_converge(self) -> None:
        # 60,000 changes a day is 2,500 an hour; a batch holds 2,000.
        plan = estimate(rows=100_000, page_limit=2_000, changes_per_day=60_000)

        assert plan["catch_up"]["converges_in_staged_mode"] is False
        assert plan["catch_up"]["catch_up_batches"] is None

    def test_a_catch_up_that_fits_says_how_many_batches_it_needs(self) -> None:
        plan = estimate(rows=100_000, page_limit=2_000, changes_per_day=4_800)

        catch_up = plan["catch_up"]
        assert catch_up["converges_in_staged_mode"] is True
        assert catch_up["rows_changed_during_a_staged_load"] == 4_800 * 50 // 24
        assert catch_up["catch_up_batches"] >= 1

    def test_nonsense_figures_are_refused(self) -> None:
        with pytest.raises(ValueError):
            estimate(rows=10, page_limit=0)


class TestTheStateMachine:
    def test_only_the_documented_steps_are_legal(self) -> None:
        assert can_transition(STATE_PLANNED, STATE_RUNNING)
        assert can_transition(STATE_RUNNING, STATE_BASELINE_LOADED)
        assert can_transition(STATE_BASELINE_LOADED, STATE_CATCHING_UP)
        assert not can_transition(STATE_NOT_STARTED, STATE_RUNNING)
        assert not can_transition(STATE_RUNNING, STATE_VERIFIED)
        assert not can_transition(STATE_BASELINE_LOADED, STATE_VERIFIED)
        assert not can_transition(STATE_VERIFIED, STATE_RUNNING)

    def test_a_load_cannot_start_before_it_is_planned(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world = World(CountingInstance({TABLE: []}), factory, sync_schema)

        with pytest.raises(BootstrapError):
            world.service.start(TABLE)

    def test_start_fixes_the_anchor_and_pause_resume_keep_the_position(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcd")]}
        )
        world = World(instance, factory, sync_schema)
        started = world.running()
        assert started.state == STATE_RUNNING and started.anchor_at == T0

        world.loader.run_batch(TABLE)
        paused = world.service.pause(TABLE)
        resumed = world.service.resume(TABLE)

        assert paused.state == STATE_PAUSED and resumed.state == STATE_RUNNING
        assert resumed.continuation == paused.continuation and resumed.rows_received == 2
        assert resumed.anchor_at == T0

    def test_a_scope_that_has_begun_is_not_silently_changed(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world = World(CountingInstance({TABLE: []}), factory, sync_schema)
        world.running()

        with pytest.raises(ScopeChanged):
            world.planned(lower=datetime(2025, 1, 1, tzinfo=UTC))

    def test_a_re_plan_before_the_start_is_allowed(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world = World(CountingInstance({TABLE: []}), factory, sync_schema)
        world.planned()

        again = world.planned(lower=datetime(2025, 1, 1, tzinfo=UTC))

        assert again.state == STATE_PLANNED and again.lower_bound_at is not None


class TestStagedBatches:
    def test_five_rows_with_a_page_of_two_are_three_batches_and_one_request_each(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcde")]}
        )
        world = World(instance, factory, sync_schema)
        world.running()

        outcomes = world.drain()

        assert [o.status for o in outcomes] == [
            bootstrap.OUTCOME_LOADED,
            bootstrap.OUTCOME_LOADED,
            bootstrap.OUTCOME_DONE,
        ]
        assert instance.requests_for(TABLE) == 3 and instance.methods == {"GET"}
        assert len(numbers(factory)) == 5
        state = world.service.state(TABLE)
        assert state.state == STATE_BASELINE_LOADED
        assert (state.batches, state.rows_received, state.expected_rows) == (3, 5, 5)

    def test_a_table_that_holds_exactly_the_page_ends_without_one_more_request(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcd")]}
        )
        world = World(instance, factory, sync_schema)
        world.running()

        outcomes = world.drain()

        assert [o.status for o in outcomes] == [bootstrap.OUTCOME_LOADED, bootstrap.OUTCOME_DONE]
        assert instance.requests_for(TABLE) == 2

    def test_an_empty_table_is_one_request_and_loaded(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance({TABLE: []})
        world = World(instance, factory, sync_schema)
        world.running()

        outcomes = world.drain()

        assert [o.status for o in outcomes] == [bootstrap.OUTCOME_DONE]
        assert world.service.state(TABLE).state == STATE_BASELINE_LOADED

    def test_a_crowded_second_across_the_batch_boundary_loses_and_repeats_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        crowded = "2026-10-05 08:00:00"
        instance = CountingInstance(
            {TABLE: [row(c, crowded) for c in "abc"] + [row("d", "2026-10-06 08:00:00")]}
        )
        world = World(instance, factory, sync_schema)
        world.running()

        world.drain()

        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D"}
        assert world.service.state(TABLE).rows_received == 4

    def test_a_row_edited_while_the_load_runs_does_not_make_the_boundary_skip_another(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The hazard of offset paging: a row leaving the window shifts the rest up one place."""
        rows = [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcdef")]
        instance = CountingInstance({TABLE: rows})
        world = World(instance, factory, sync_schema)
        world.running()
        world.loader.run_batch(TABLE)  # a, b

        # While the load runs, "a" (already read) is edited: it leaves the window for after T0.
        edited = [dict(r) for r in rows]
        edited[0]["sys_updated_on"] = "2026-10-19 13:00:00"
        instance.corpus = {TABLE: sorted(edited, key=lambda r: (r["sys_updated_on"], r["sys_id"]))}
        world.drain()

        # c, d, e, f - none skipped; a stays as it was read (the delta will re-read the edit).
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D", "INC-E", "INC-F"}

    def test_the_budgeted_way_sends_one_batch_per_slot_and_nothing_more(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcd")]}
        )
        budget = SlotBudget(
            factory, interval_seconds=3600, source_instance=INSTANCE, clock=lambda: T0
        )
        world = World(instance, factory, sync_schema, budget=budget)
        world.running()

        first = world.loader.run_batch(TABLE)
        second = world.loader.run_batch(TABLE)

        assert first.status == bootstrap.OUTCOME_LOADED
        assert second.status == bootstrap.OUTCOME_SLOT_CLAIMED and second.requests == 0
        assert instance.requests_for(TABLE) == 1

    def test_the_next_slot_continues_where_the_last_one_stopped(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcd")]}
        )
        clock = {"now": T0}
        budget = SlotBudget(
            factory, interval_seconds=3600, source_instance=INSTANCE, clock=lambda: clock["now"]
        )
        world = World(instance, factory, sync_schema, budget=budget)
        world.running()
        world.loader.run_batch(TABLE)

        clock["now"] = T0 + timedelta(hours=1)
        again = world.loader.run_batch(TABLE)

        assert again.status == bootstrap.OUTCOME_DONE
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D"}

    def test_a_failed_request_blocks_the_load_and_resume_continues_without_repeats(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcd")]}
        )
        instance.fail_on[(TABLE, 1)] = 500
        world = World(instance, factory, sync_schema)
        world.running()
        world.loader.run_batch(TABLE)

        failed = world.loader.run_batch(TABLE)

        assert failed.status == bootstrap.OUTCOME_BLOCKED
        blocked = world.service.state(TABLE)
        assert blocked.state == STATE_BLOCKED and blocked.blockage
        assert blocked.rows_received == 2

        world.service.resume(TABLE)
        done = world.loader.run_batch(TABLE)

        assert done.status == bootstrap.OUTCOME_DONE
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D"}

    def test_a_row_that_cannot_be_converted_is_kept_apart_not_dropped(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        bad = row("b", "2026-10-02 08:00:00", opened_at="not a date at all")
        instance = CountingInstance({TABLE: [row("a", "2026-10-01 08:00:00"), bad]})
        world = World(instance, factory, sync_schema)
        world.running()

        world.drain()

        state = world.service.state(TABLE)
        assert numbers(factory) == {"INC-A"}
        assert state.rows_failed == 1 and state.state == STATE_BASELINE_LOADED
        with factory() as session:
            failures = session.execute(
                text("SELECT failures FROM servicenow_bootstrap WHERE source_table = 'incident'")
            ).scalar_one()
        assert failures[0]["sys_id"] == sys_id("b")

    def test_a_batch_needs_a_running_load(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world = World(CountingInstance({TABLE: []}), factory, sync_schema)
        world.planned()

        with pytest.raises(BootstrapError):
            world.loader.run_batch(TABLE)

    def test_the_query_continues_strictly_after_the_last_row(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = CountingInstance(
            {TABLE: [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abc")]}
        )
        world = World(instance, factory, sync_schema)
        world.running()

        world.loader.run_batch(TABLE)
        world.loader.run_batch(TABLE)

        second = instance.queries_for(TABLE)[1]
        assert "sys_updated_on=2026-10-02 08:00:00" in second and f"sys_id>{sys_id('b')}" in second
        assert "sys_updated_on<=2026-10-19 12:00:00" in second


def strict_delta(
    instance: CountingInstance, factory: sessionmaker[Session], schema: Any, now: datetime
) -> ServiceNowSyncService:
    """The hourly delta - its own execution, with its own ledger, as the schedule runs it."""
    return ServiceNowSyncService(
        client_for(instance),
        factory,
        schema,
        page_size=500,
        overlap_seconds=0,
        clock=lambda: now,
        strict_single_request=True,
        strict_page_limit=100,
        require_total_count=True,
    )


class TestTheHandOverAndTheVerification:
    def loaded(self, factory: sessionmaker[Session], schema: Any) -> tuple[World, CountingInstance]:
        rows = [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abc")]
        instance = CountingInstance({TABLE: rows})
        world = World(instance, factory, schema)
        world.running()
        world.drain()
        return world, instance

    def test_the_deltas_position_goes_to_the_anchor_not_to_the_last_row_or_to_now(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world, _ = self.loaded(factory, sync_schema)

        handed = world.service.hand_over(TABLE)

        assert handed.state == STATE_CATCHING_UP
        with factory() as session:
            assert require_cursor(session, source_table=TABLE) == SyncCursor(T0, None)

    def test_a_position_already_past_the_anchor_is_never_moved_back(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world, _ = self.loaded(factory, sync_schema)
        with factory() as session, session.begin():
            from app.services.sync import watermark

            watermark.set_cursor(
                session, source_table=TABLE, cursor=SyncCursor(T0 + timedelta(hours=3), None)
            )

        world.service.hand_over(TABLE)

        with factory() as session:
            assert require_cursor(session, source_table=TABLE).updated_at == T0 + timedelta(hours=3)

    def test_rows_that_could_not_be_loaded_stop_the_hand_over(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        bad = row("b", "2026-10-02 08:00:00", opened_at="garbage")
        world = World(CountingInstance({TABLE: [bad]}), factory, sync_schema)
        world.running()
        world.drain()

        with pytest.raises(BootstrapError, match="could not be loaded"):
            world.service.hand_over(TABLE)

    def test_it_is_not_verified_before_a_delta_round_has_read_the_gap(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world, _ = self.loaded(factory, sync_schema)
        world.service.hand_over(TABLE)

        with pytest.raises(BootstrapError, match="no delta round"):
            world.service.verify(TABLE)

        assert world.service.state(TABLE).state == STATE_CATCHING_UP

    def test_the_delta_reads_what_changed_after_the_anchor_and_the_load_is_then_verified(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world, instance = self.loaded(factory, sync_schema)
        world.service.hand_over(TABLE)
        # After the anchor: "a" (already loaded) is edited, and "z" is new.
        instance.corpus[TABLE] = sorted(
            [
                *[r for r in instance.corpus[TABLE] if r["sys_id"] != sys_id("a")],
                row("a", "2026-10-19 12:30:00", "INC-A", short_description="edited later"),
                row("z", "2026-10-19 12:40:00"),
            ],
            key=lambda r: (r["sys_updated_on"], r["sys_id"]),
        )
        world.now = LATER

        with access.synchronization(access.CONTEXT_SCHEDULED):
            result = strict_delta(instance, factory, sync_schema, LATER).sync_all(
                datasets=[LogicalDataset.INCIDENTS]
            )
        verified = world.service.verify(TABLE)

        assert result.tables[0].status == "succeeded"
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-Z"}
        with factory() as session:
            edited = session.execute(
                text("SELECT short_description FROM incident WHERE number = 'INC-A'")
            ).scalar_one()
        assert edited == "edited later"
        assert verified.state == STATE_VERIFIED
        assert verified.evidence["delta_run_id"] is not None
        assert verified.evidence["local_rows"] == 4

    def test_a_catch_up_too_big_for_the_delta_is_carried_by_a_further_pass(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        world, instance = self.loaded(factory, sync_schema)
        world.service.hand_over(TABLE)
        # Far more changed since the anchor than the delta's single request (limit 100) can hold.
        later = [row(f"{i:03x}", "2026-10-19 12:30:00", f"INC-N{i}") for i in range(1, 131)]
        instance.corpus[TABLE] = sorted(
            [*instance.corpus[TABLE], *later], key=lambda r: (r["sys_updated_on"], r["sys_id"])
        )
        world.now = LATER
        with access.synchronization(access.CONTEXT_SCHEDULED):
            blocked = strict_delta(instance, factory, sync_schema, LATER).sync_all(
                datasets=[LogicalDataset.INCIDENTS]
            )
        assert blocked.tables[0].status != "succeeded"

        again = world.service.new_pass(TABLE)
        outcomes = world.drain(limit=200)

        assert again.state == STATE_RUNNING and again.pass_number == 2
        assert outcomes[-1].status == bootstrap.OUTCOME_DONE
        assert len(numbers(factory)) == 3 + 130


def export_dir(
    tmp_path: Path, rows: list[dict[str, Any]], *, per_file: int = 2, exported: str | None = None
) -> Path:
    directory = tmp_path / "export"
    directory.mkdir()
    files = []
    for index in range(0, len(rows), per_file):
        chunk = rows[index : index + per_file]
        path = directory / f"incident-{index // per_file + 1:04d}.json"
        content = json.dumps({"result": chunk})
        path.write_text(content, encoding="utf-8")
        files.append(
            {
                "name": path.name,
                "rows": len(chunk),
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            }
        )
    if exported is not None:
        manifest = {
            "table": TABLE,
            "exported_at": exported,
            "row_count": len(rows),
            "files": files,
        }
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


class TestTheOfflineWayIn:
    def offline(self, factory: sessionmaker[Session], schema: Any) -> World:
        world = World(CountingInstance({TABLE: []}), factory, schema)
        world.running(strategy=STRATEGY_OFFLINE_IMPORT)
        return world

    def rows(self) -> list[dict[str, Any]]:
        return [row(c, f"2026-10-0{i + 1} 08:00:00") for i, c in enumerate("abcde")]

    def test_a_snapshot_with_its_manifest_loads_and_sends_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported="2026-10-19T09:00:00+00:00")

        outcome = import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        state = world.service.state(TABLE)
        assert outcome.files == 3 and outcome.rows == 5
        assert state.state == STATE_BASELINE_LOADED
        assert state.anchor_at == datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
        assert state.expected_rows == 5 and state.rows_written == 5
        assert len(numbers(factory)) == 5
        assert world.instance.requests == []

    def test_a_file_that_differs_from_its_checksum_blocks_the_load_and_writes_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported="2026-10-19T09:00:00+00:00")
        victim = directory / "incident-0002.json"
        victim.write_text(victim.read_text(encoding="utf-8") + " ", encoding="utf-8")

        outcome = import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        assert outcome.state == STATE_BLOCKED and "checksum" in (outcome.blockage or "")
        assert numbers(factory) == set()

    def test_a_row_count_that_disagrees_with_the_manifest_blocks_the_load(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported="2026-10-19T09:00:00+00:00")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        manifest["row_count"] = 6
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        outcome = import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        assert outcome.state == STATE_BLOCKED and "manifest says 6" in (outcome.blockage or "")

    def test_an_export_with_no_manifest_and_no_moment_is_refused(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported=None)

        outcome = import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        assert outcome.state == STATE_BLOCKED and "unknown" in (outcome.blockage or "")
        assert numbers(factory) == set()

    def test_the_operator_can_name_the_moment_when_there_is_no_manifest(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported=None)
        moment = datetime(2026, 10, 18, 22, 0, tzinfo=UTC)

        import_directory(
            world.service, world.importer, sync_schema, TABLE, directory, exported_at=moment
        )

        state = world.service.state(TABLE)
        assert state.state == STATE_BASELINE_LOADED and state.anchor_at == moment

    def test_a_load_that_stopped_halfway_resumes_after_the_last_committed_batch(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported="2026-10-19T09:00:00+00:00")
        # The first file was loaded before the process died.
        first = json.loads((directory / "incident-0001.json").read_text(encoding="utf-8"))
        world.importer.write_page(bootstrap._resolved(sync_schema, TABLE), first["result"])
        world.service.record_batch(
            TABLE,
            received=2,
            written=2,
            failed=[],
            bytes_received=1,
            continuation={"file": 1, "row": 0},
            expected_rows=None,
            done=False,
        )

        outcome = import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        assert outcome.files == 2 and outcome.rows == 3
        assert len(numbers(factory)) == 5
        assert world.service.state(TABLE).state == STATE_BASELINE_LOADED

    def test_a_snapshot_is_handed_over_at_the_moment_it_was_taken(
        self, factory: sessionmaker[Session], sync_schema: Any, tmp_path: Path
    ) -> None:
        world = self.offline(factory, sync_schema)
        directory = export_dir(tmp_path, self.rows(), exported="2026-10-19T09:00:00+00:00")
        import_directory(world.service, world.importer, sync_schema, TABLE, directory)

        world.service.hand_over(TABLE)

        with factory() as session:
            assert require_cursor(session, source_table=TABLE) == SyncCursor(
                datetime(2026, 10, 19, 9, 0, tzinfo=UTC), None
            )
