"""The source round and its generic window plan, against real PostgreSQL and a mock instance.

A round runs the plans the registry has on, one request per table, under one lock. This file covers
the round itself (ordering, statuses, the lock, the duplicate guard) and the generic window plan
that stages ``task_sla`` and ``contract_sla`` rows - which are **off** in the registry, so these
tests build their service with the feeds explicitly. The request-variables and first-response plans
have files of their own.

What is asserted is what the owner asked for, in the terms the owner used:

* a source table gets **one** GET per round, whoever needs it, and a failure is not repeated;
* the window is ``changed since the exact position, up to the round's moment`` - the upper bound
  and the table's scope on **both** branches of the query - and the position written is the last
  row read (sealed), never the moment the round ended;
* an answer that may be cut off blocks the table: nothing written, the position kept, no second
  request;
* a plan with no baseline is not read; a bootstrap writes one without a request;
* rows are upserted by (table, sys_id), replays change nothing, an older answer never replaces a
  newer row, and nothing is removed because a later answer did not mention it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow_feed import ServiceNowFeedBaseline, ServiceNowFeedRow
from app.models.sync import SyncRun
from app.services.servicenow import access, registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDuplicateRequestPrevented
from app.services.sync import feeds
from app.services.sync.cursor import SyncCursor
from app.services.sync.feeds import (
    FEEDS,
    FeedRunResult,
    FeedSpec,
    FeedSyncService,
    FeedTableResult,
)
from app.services.sync.first_response_plan import UrgentJournalPlan
from app.services.sync.locking import servicenow_sync_lock
from app.services.sync.plan_support import PlanTableResult
from app.services.sync.results import BLOCKED_CAPACITY, INCOMPLETE_RESPONSE
from app.services.sync.variables_plan import RequestVariablesPlan
from app.services.sync.watermark import require_cursor
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_incremental_sync import sys_id

pytestmark = pytest.mark.integration

#: The round's moment, and a position well before it.
NOW = datetime(2026, 10, 15, 12, 30, tzinfo=UTC)
START = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)

TASK_SLA = "task_sla"
CONTRACT = "contract_sla"
MTOM = "sc_item_option_mtom"
JOURNAL = "sys_journal_field"
ALL_TABLES = (TASK_SLA, CONTRACT)


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM request_variables"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
            connection.execute(
                text(
                    "DELETE FROM sync_runs "
                    "WHERE run_type IN ('feed_sync', 'variables_sync', 'first_response_sync')"
                )
            )

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def row(
    table: str,
    seed: str,
    *,
    updated: datetime,
    created: datetime | None = None,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "sys_id": sys_id(seed),
        "sys_created_on": stamp(created or updated),
        "sys_updated_on": stamp(updated),
        **fields,
    }


def service(
    instance: PlanInstance,
    factory: sessionmaker[Session],
    *,
    limit: int = 100,
    retries: int = 2,
    now: datetime = NOW,
    engine: Engine | None = None,
    feed_specs: tuple[FeedSpec, ...] = FEEDS,
    plans: tuple[Any, ...] = (),
    keep_days: int = 400,
    require_total: bool = True,
    overlap: int = 300,
) -> FeedSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=retries,
        retry_backoff_seconds=0.0,
    )
    return FeedSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        factory,
        engine=engine,
        feeds=feed_specs,
        plans=plans,
        limit=limit,
        clock=lambda: now,
        keep_days=keep_days,
        require_total_count=require_total,
        overlap_seconds=overlap,
    )


def later() -> Any:
    """A second round is a second entered context: the ledger counts one run per context."""
    return access.synchronization(access.CONTEXT_SCHEDULED)


def baseline_all(factory: sessionmaker[Session], *, at: datetime = START) -> None:
    for table in feeds.baseline_tables():
        feeds.bootstrap(factory, table, since=at)


def staged(factory: sessionmaker[Session], table: str) -> list[ServiceNowFeedRow]:
    with factory() as session:
        return list(
            session.execute(
                select(ServiceNowFeedRow)
                .where(ServiceNowFeedRow.source_table == table)
                .order_by(ServiceNowFeedRow.sys_id)
            ).scalars()
        )


def position(factory: sessionmaker[Session], table: str) -> SyncCursor:
    with factory() as session:
        return require_cursor(session, source_table=table, source_name=feeds.FEED_SOURCE)


def result_of(round_: FeedRunResult, table: str) -> FeedTableResult:
    return next(t for t in round_.tables if t.table == table)


def only(table: str) -> tuple[FeedSpec, ...]:
    return tuple(spec for spec in FEEDS if spec.table == table)


def full_corpus() -> dict[str, list[dict[str, Any]]]:
    at = START + timedelta(minutes=5)
    return {
        TASK_SLA: [
            row(
                TASK_SLA, "c", updated=at, task={"link": "x", "value": sys_id("1")}, sla=sys_id("9")
            )
        ],
        CONTRACT: [row(CONTRACT, "d", updated=at, name="Priority Critical - Iron Swords")],
    }


class TestEveryFeedTableIsOneRequestPerRound:
    def test_two_tables_two_requests(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        round_ = service(instance, factory).run_round()

        assert round_.status == "succeeded"
        assert {table: instance.requests_for(table) for table in ALL_TABLES} == dict.fromkeys(
            ALL_TABLES, 1
        )
        assert len(instance.requests) == 2
        assert round_.planned == 2 and round_.fetched == 2 and round_.requests == 2
        assert round_.duplicate_request_prevented == 0

    def test_only_get_requests_leave(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        assert instance.methods == {"GET"}

    def test_a_table_is_not_asked_twice_by_two_consumers(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The same table registered twice (two consumers each wanting their own read) is refused
        at the transport and counted - there is no way to make the second request."""
        baseline_all(factory)
        instance = PlanInstance(full_corpus())
        twice = (FEEDS[0], FEEDS[0])

        with pytest.raises(ServiceNowDuplicateRequestPrevented):
            service(instance, factory, feed_specs=twice).run_round()

        context = access.current()
        assert context is not None
        assert instance.requests_for(TASK_SLA) == 1
        assert context.ledger.duplicates_prevented == 1

    def test_the_request_asks_for_the_union_of_what_the_consumers_need(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        assert {
            "sys_id",
            "sys_created_on",
            "sys_updated_on",
            "task",
            "sla",
        } <= instance.fields_asked(TASK_SLA)
        assert {"sys_id", "sys_updated_on", "name"} <= instance.fields_asked(CONTRACT)

    def test_raw_values_are_read_not_display_values(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        assert {r.url.params.get("sysparm_display_value") for r in instance.requests} == {"false"}

    def test_every_table_of_a_round_shares_one_upper_bound(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        bounds = set()
        for request in instance.requests:
            query = request.url.params.get("sysparm_query", "")
            bounds.update(part.split("<=", 1)[1] for part in query.split("^") if "<=2026" in part)
        assert bounds == {stamp(NOW)}


class TestTheRowsAreKept:
    def test_rows_land_by_table_and_identity_with_references_reduced(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()

        [sla] = staged(factory, TASK_SLA)
        assert sla.sys_id == sys_id("c")
        assert sla.payload == {"task": sys_id("1"), "sla": sys_id("9")}
        assert sla.sys_updated_on == START + timedelta(minutes=5)

    def test_an_empty_value_is_stored_as_none_not_as_a_string(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        corpus = full_corpus()
        corpus[TASK_SLA] = [
            row(TASK_SLA, "c", updated=START + timedelta(minutes=5), task="", sla="")
        ]

        service(PlanInstance(corpus), factory).run_round()

        [sla] = staged(factory, TASK_SLA)
        assert sla.payload == {"task": None, "sla": None}

    def test_a_replayed_round_creates_nothing_new(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        with later():
            service(PlanInstance(full_corpus()), factory).run_round()

        assert [len(staged(factory, table)) for table in ALL_TABLES] == [1, 1]

    def test_a_changed_row_is_updated_in_place(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()

        changed = full_corpus()
        changed[TASK_SLA] = [
            row(
                TASK_SLA,
                "c",
                updated=START + timedelta(minutes=20),
                task=sys_id("1"),
                sla=sys_id("8"),
            )
        ]
        with later():
            service(PlanInstance(changed), factory).run_round()

        [sla] = staged(factory, TASK_SLA)
        assert sla.payload["sla"] == sys_id("8")

    def test_an_older_answer_never_replaces_a_newer_row(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE servicenow_feed_rows SET sys_updated_on = :new, "
                    'payload = \'{"sla": "newest"}\' '
                    "WHERE source_table = 'task_sla'"
                ),
                {"new": START + timedelta(hours=9)},
            )
            connection.execute(
                text(
                    "UPDATE sync_state SET last_successful_watermark = :p, watermark_sys_id = NULL "
                    "WHERE source_name = 'servicenow_feed' AND source_table = 'task_sla'"
                ),
                {"p": START},
            )

        with later():
            service(PlanInstance(full_corpus()), factory).run_round()

        [sla] = staged(factory, TASK_SLA)
        assert sla.payload == {"sla": "newest"}

    def test_a_row_the_source_stops_mentioning_is_not_removed(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Deletions are not read: silence is not a statement."""
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        with later():
            service(PlanInstance({}), factory).run_round()

        assert [len(staged(factory, table)) for table in ALL_TABLES] == [1, 1]


class TestThePositionIsWhereTheReadReached:
    def test_it_is_the_last_row_read_not_the_moment_the_round_ended(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory, now=NOW + timedelta(hours=3)).run_round()

        cursor = position(factory, TASK_SLA)
        assert cursor == SyncCursor(START + timedelta(minutes=5), sys_id("c"))

    def test_a_row_in_a_second_that_may_still_gain_rows_is_not_claimed_exactly(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The position is sealed below the open seconds: a restart re-reads the whole second."""
        baseline_all(factory)
        corpus = full_corpus()
        corpus[TASK_SLA] = [
            row(
                TASK_SLA, "c", updated=NOW - timedelta(seconds=1), task=sys_id("1"), sla=sys_id("9")
            )
        ]

        service(PlanInstance(corpus), factory).run_round()

        cursor = position(factory, TASK_SLA)
        assert cursor.sys_id is None
        assert cursor.updated_at == NOW - timedelta(seconds=1)

    def test_an_empty_complete_answer_moves_the_position_to_the_closed_second(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)

        service(PlanInstance({}), factory).run_round()

        cursor = position(factory, TASK_SLA)
        assert START < cursor.updated_at < NOW
        assert cursor.sys_id is None
        # Never the round's own moment: that second may still be written into.
        assert cursor.updated_at <= NOW - timedelta(seconds=2)

    def test_the_position_never_moves_back(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        before = position(factory, TASK_SLA)
        with later():
            service(PlanInstance({}), factory, now=START + timedelta(minutes=6)).run_round()

        assert position(factory, TASK_SLA).updated_at >= before.updated_at

    def test_the_rows_the_position_describes_commit_with_it(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If anything fails in the write, neither the rows nor the position is there."""
        baseline_all(factory)
        before = position(factory, TASK_SLA)

        from sqlalchemy.exc import OperationalError

        original = feeds.watermark.set_cursor

        def explode(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("source_table") == TASK_SLA:
                raise OperationalError("write", {}, Exception("connection lost"))
            return original(*args, **kwargs)

        monkeypatch.setattr(feeds.watermark, "set_cursor", explode)

        round_ = service(PlanInstance(full_corpus()), factory).run_round()

        failed = result_of(round_, TASK_SLA)
        assert failed.status == "failed" and failed.reason == feeds.REASON_FEED_FAILED
        assert staged(factory, TASK_SLA) == []
        assert position(factory, TASK_SLA) == before
        # The other table was not held back by it.
        assert len(staged(factory, CONTRACT)) == 1


class TestTheWindow:
    def test_an_exact_position_asks_for_the_rest_of_its_second_and_all_after_up_to_the_moment(
        self, factory: sessionmaker[Session]
    ) -> None:
        """With no overlap configured the position is read as it stands: after the exact row."""
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory, overlap=0).run_round()
        with later():
            instance = PlanInstance({})
            service(instance, factory, now=NOW + timedelta(hours=1), overlap=0).run_round()

        query = instance.queries_for(TASK_SLA)[0]
        first, second = query.split("^NQ")
        bound = f"sys_updated_on<={stamp(NOW + timedelta(hours=1))}"
        assert bound in first and bound in second
        assert f"sys_id>{sys_id('c')}" in second

    def test_with_an_overlap_the_window_reaches_back_from_an_exact_position(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A row can become visible behind the position after it was read: ask for the overlap."""
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        covered = position(factory, TASK_SLA)
        assert covered.sys_id is not None
        with later():
            instance = PlanInstance({})
            service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        query = instance.queries_for(TASK_SLA)[0]
        assert "^NQ" not in query
        assert f"sys_updated_on>={stamp(covered.updated_at - timedelta(seconds=300))}" in query

    def test_a_row_that_becomes_visible_late_behind_the_position_is_recovered(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The counterexample: a lower id in the position's own second appears afterwards."""
        feeds.bootstrap(factory, TASK_SLA, since=START)
        second = START + timedelta(minutes=5)
        high = row(TASK_SLA, "f", updated=second, task=sys_id("1"), sla=sys_id("9"))
        corpus = {TASK_SLA: [high]}
        service(PlanInstance(corpus), factory, feed_specs=only(TASK_SLA)).run_round()
        assert [r.sys_id for r in staged(factory, TASK_SLA)] == [sys_id("f")]

        # Another transaction commits afterwards; its row carries the same second and a lower id.
        low = row(TASK_SLA, "a", updated=second, task=sys_id("1"), sla=sys_id("9"))
        with later():
            service(
                PlanInstance({TASK_SLA: [high, low]}),
                factory,
                now=NOW + timedelta(hours=1),
                feed_specs=only(TASK_SLA),
            ).run_round()

        assert {r.sys_id for r in staged(factory, TASK_SLA)} == {sys_id("f"), sys_id("a")}

    def test_the_tables_scope_is_on_both_branches(self, factory: sessionmaker[Session]) -> None:
        scope = f"sla={sys_id('9')}"
        scoped = (FeedSpec(TASK_SLA, ("task", "sla"), consumers=("sla_matches",), scope=scope),)
        feeds.bootstrap(factory, TASK_SLA, since=START)
        service(PlanInstance(full_corpus()), factory, feed_specs=scoped, overlap=0).run_round()
        with later():
            instance = PlanInstance({})
            service(
                instance,
                factory,
                now=NOW + timedelta(hours=1),
                feed_specs=scoped,
                overlap=0,
            ).run_round()

        first, second = instance.queries_for(TASK_SLA)[0].split("^NQ")
        for branch in (first, second):
            assert scope in branch.split("^")

    def test_no_state_filter_narrows_a_feed(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        for request in instance.requests:
            query = request.url.params.get("sysparm_query", "")
            for word in ("active=", "state=", "u_new_status", "urgent"):
                assert word not in query

    def test_every_feed_is_positioned_by_its_update_time(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        assert {spec.date_field for spec in FEEDS} == {"sys_updated_on"}
        for table in ALL_TABLES:
            assert "sys_updated_on>=" in instance.queries_for(table)[0]

    def test_rows_that_share_the_positions_second_are_not_dropped(
        self, factory: sessionmaker[Session]
    ) -> None:
        crowded = START + timedelta(minutes=5)
        feeds.bootstrap(factory, TASK_SLA, since=crowded)
        corpus = {
            TASK_SLA: [
                row(TASK_SLA, letter, updated=crowded, task=sys_id("1"), sla=sys_id("9"))
                for letter in "abc"
            ]
        }

        service(PlanInstance(corpus), factory, feed_specs=only(TASK_SLA)).run_round()

        assert len(staged(factory, TASK_SLA)) == 3

    def test_an_answer_broader_than_asked_does_not_re_process_covered_rows(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory, overlap=0).run_round()
        covered = position(factory, TASK_SLA)
        corpus = full_corpus()

        class Broad(PlanInstance):
            def _select(self, table: str, query: str) -> list[dict[str, Any]]:
                # The instance answers with the covered row again (a re-read, an inclusive bound).
                return list(self.corpus.get(table, []))

        with later():
            round_ = service(
                Broad({TASK_SLA: corpus[TASK_SLA]}),
                factory,
                feed_specs=only(TASK_SLA),
                overlap=0,
            ).run_round()

        assert result_of(round_, TASK_SLA).written == 0
        assert position(factory, TASK_SLA).updated_at >= covered.updated_at

    def test_a_row_inside_the_overlap_is_written_again_and_the_position_does_not_go_back(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        covered = position(factory, TASK_SLA)
        corpus = full_corpus()

        with later():
            round_ = service(
                PlanInstance({TASK_SLA: corpus[TASK_SLA]}),
                factory,
                now=NOW + timedelta(hours=1),
                feed_specs=only(TASK_SLA),
            ).run_round()

        # The covered row is inside the overlap: read again, upserted in place (still one row).
        assert result_of(round_, TASK_SLA).written == 1
        assert len(staged(factory, TASK_SLA)) == 1
        after = position(factory, TASK_SLA)
        assert (after.updated_at, after.sys_id or "") >= (covered.updated_at, covered.sys_id or "")


class TestTaskSlaAsksForTheTwoDefinitionsOnly:
    """The two SLAs an incident is given when it opens (2026-11-10): no other SLA rows."""

    IRON = "9dff9923c3bb8f94d3819a2ed4013180"
    RESOLVED = "ab12cd34ef56ab12cd34ef56ab12cd34"

    @pytest.fixture
    def both_ids(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.core.config import Settings
        from app.services.sync import sla_scope

        chosen = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            false_urgent_sla_sys_id=self.IRON,
            resolved_incident_sla_sys_id=self.RESOLVED,
        )
        monkeypatch.setattr(sla_scope, "get_settings", lambda: chosen)

    def corpus(self) -> dict[str, list[dict[str, Any]]]:
        at = START + timedelta(minutes=5)
        return {
            TASK_SLA: [
                row(TASK_SLA, "1", updated=at, task=sys_id("t1"), sla=self.IRON),
                row(TASK_SLA, "2", updated=at, task=sys_id("t2"), sla=self.RESOLVED),
                # A response SLA, a priority-1 resolution SLA ...: rows nobody uses.
                row(TASK_SLA, "3", updated=at, task=sys_id("t3"), sla=sys_id("other")),
                row(TASK_SLA, "4", updated=at, task=sys_id("t4"), sla=sys_id("another")),
            ]
        }

    def test_the_request_names_both_definitions_on_both_branches(
        self, factory: sessionmaker[Session], both_ids: None
    ) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)
        first = PlanInstance(self.corpus())
        service(first, factory, feed_specs=only(TASK_SLA), overlap=0).run_round()
        with later():
            instance = PlanInstance({})
            service(
                instance,
                factory,
                now=NOW + timedelta(hours=1),
                feed_specs=only(TASK_SLA),
                overlap=0,
            ).run_round()

        branches = instance.queries_for(TASK_SLA)[0].split("^NQ")
        assert len(branches) == 2
        for branch in branches:
            assert f"slaIN{self.IRON},{self.RESOLVED}" in branch.split("^")

    def test_only_the_rows_of_those_two_are_written(
        self, factory: sessionmaker[Session], both_ids: None
    ) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)

        round_ = service(
            PlanInstance(self.corpus()), factory, feed_specs=only(TASK_SLA), overlap=0
        ).run_round()

        assert result_of(round_, TASK_SLA).written == 2
        assert {r.payload["sla"] for r in staged(factory, TASK_SLA)} == {self.IRON, self.RESOLVED}

    def test_an_instance_that_ignores_the_condition_is_refused_and_nothing_is_written(
        self, factory: sessionmaker[Session], both_ids: None
    ) -> None:
        """It answers with the whole table: the rows are not the ones asked for."""

        class IgnoresTheCondition(PlanInstance):
            def _select(self, table: str, query: str) -> list[dict[str, Any]]:
                return list(self.corpus.get(table, []))

        feeds.bootstrap(factory, TASK_SLA, since=START)
        before = position(factory, TASK_SLA)

        round_ = service(
            IgnoresTheCondition(self.corpus()), factory, feed_specs=only(TASK_SLA), overlap=0
        ).run_round()

        outcome = result_of(round_, TASK_SLA)
        assert not outcome.succeeded
        assert outcome.blockage == "capability_missing"
        assert "did not apply the condition" in (outcome.error_summary or "")
        assert staged(factory, TASK_SLA) == []
        assert position(factory, TASK_SLA) == before
        with factory() as session:
            run = session.execute(
                select(SyncRun).where(SyncRun.source_table == TASK_SLA)
            ).scalar_one()
            assert run.status == "failed"

    def test_the_condition_is_the_settings_and_not_the_spec(
        self, factory: sessionmaker[Session]
    ) -> None:
        """With no id given the request names the definitions, and still passes the transport."""
        feeds.bootstrap(factory, TASK_SLA, since=START)
        instance = PlanInstance({})
        with later():
            service(instance, factory, feed_specs=only(TASK_SLA), overlap=0).run_round()

        query = instance.queries_for(TASK_SLA)[0]
        assert "^ORsla.name=" in query or "sla=" in query or "slaIN" in query


class TestNoBaselineNoRead:
    def test_a_feed_with_no_baseline_is_not_read_at_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance = PlanInstance(full_corpus())

        round_ = service(instance, factory).run_round()

        assert instance.requests == []
        assert all(t.blockage == feeds.BASELINE_MISSING for t in round_.tables)
        assert round_.requests == 0 and round_.status == feeds.STATUS_IDLE

    def test_only_the_feeds_that_lack_one_wait(self, factory: sessionmaker[Session]) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)
        instance = PlanInstance(full_corpus())

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(TASK_SLA) == 1
        assert len(instance.requests) == 1
        assert result_of(round_, TASK_SLA).succeeded
        assert result_of(round_, CONTRACT).blockage == feeds.BASELINE_MISSING
        assert round_.status == "succeeded"  # the waiting one is not a failure

    def test_a_baseline_without_a_position_is_still_not_read(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
        instance = PlanInstance(full_corpus())

        service(instance, factory).run_round()

        assert instance.requests_for(TASK_SLA) == 0


class TestBootstrap:
    def test_it_writes_a_baseline_and_a_position_and_makes_no_request(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline = feeds.bootstrap(factory, TASK_SLA, since=START)

        assert baseline.mode == feeds.MODE_SINCE and baseline.baseline_at == START
        assert position(factory, TASK_SLA) == SyncCursor(START, None)

    def test_from_now_says_that_history_is_not_covered(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline = feeds.bootstrap(factory, CONTRACT, since=None, now=NOW)

        assert baseline.mode == feeds.MODE_FROM_NOW
        assert baseline.baseline_at < NOW
        assert position(factory, CONTRACT).updated_at == baseline.baseline_at

    def test_a_plan_with_two_positions_gets_both(self, factory: sessionmaker[Session]) -> None:
        feeds.bootstrap(factory, MTOM, since=START)

        for logical in feeds.PLAN_CURSOR_TABLES[MTOM]:
            assert position(factory, logical) == SyncCursor(START, None)

    def test_a_baseline_is_not_moved_once_it_exists(self, factory: sessionmaker[Session]) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)

        with pytest.raises(ValueError, match="already has a baseline"):
            feeds.bootstrap(factory, TASK_SLA, since=START - timedelta(days=1))

    def test_a_table_that_is_not_a_plan_has_no_baseline(
        self, factory: sessionmaker[Session]
    ) -> None:
        for table in ("incident", JOURNAL, "sc_item_option", "sys_user"):
            with pytest.raises(KeyError):
                feeds.bootstrap(factory, table, since=START)

    def test_a_time_without_a_zone_is_refused(self, factory: sessionmaker[Session]) -> None:
        with pytest.raises(ValueError, match="timezone"):
            feeds.bootstrap(factory, TASK_SLA, since=datetime(2026, 10, 1))

    def test_the_first_round_after_a_since_baseline_reads_the_whole_window(
        self, factory: sessionmaker[Session]
    ) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START - timedelta(days=30))
        old = START - timedelta(days=10)
        corpus = {TASK_SLA: [row(TASK_SLA, "c", updated=old, task=sys_id("1"), sla=sys_id("9"))]}

        service(PlanInstance(corpus), factory, feed_specs=only(TASK_SLA)).run_round()

        assert len(staged(factory, TASK_SLA)) == 1

    def test_the_tables_that_take_a_baseline_are_the_feeds_and_the_variables(self) -> None:
        assert feeds.baseline_tables() == (TASK_SLA, CONTRACT, "kb_category", MTOM)


class TestAnAnswerThatMayBeCutOffBlocksTheTable:
    def many(self, count: int) -> dict[str, list[dict[str, Any]]]:
        corpus = full_corpus()
        corpus[TASK_SLA] = [
            row(
                TASK_SLA,
                f"{index:x}" if index < 16 else "0",
                updated=START + timedelta(minutes=index + 1),
                task=sys_id("1"),
                sla=sys_id("9"),
            )
            for index in range(count)
        ]
        return corpus

    def test_an_answer_that_fills_the_limit_is_blocked_and_nothing_is_written(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        before = position(factory, TASK_SLA)
        instance = PlanInstance(self.many(5))

        round_ = service(instance, factory, limit=5).run_round()

        blocked = result_of(round_, TASK_SLA)
        assert blocked.blockage == BLOCKED_CAPACITY and not blocked.succeeded
        assert staged(factory, TASK_SLA) == []
        assert position(factory, TASK_SLA) == before

    def test_no_second_request_is_made_for_the_rest(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.many(5))

        service(instance, factory, limit=5).run_round()

        assert instance.requests_for(TASK_SLA) == 1

    def test_a_short_answer_the_instance_counts_as_larger_is_blocked_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.many(2), claim=900)

        round_ = service(instance, factory).run_round()

        assert all(t.blockage == BLOCKED_CAPACITY for t in round_.tables)
        assert all(staged(factory, table) == [] for table in ALL_TABLES)

    def test_an_answer_with_no_count_is_blocked_whatever_its_length(
        self, factory: sessionmaker[Session]
    ) -> None:
        """No count is not 'nothing more': the answer proves nothing about what it left out."""
        baseline_all(factory)
        before = position(factory, TASK_SLA)
        instance = PlanInstance(self.many(2), send_count=False)

        round_ = service(instance, factory).run_round()

        assert all(t.blockage == INCOMPLETE_RESPONSE for t in round_.tables)
        assert all(staged(factory, table) == [] for table in ALL_TABLES)
        assert position(factory, TASK_SLA) == before
        assert instance.requests_for(TASK_SLA) == 1

    def test_a_named_next_page_blocks_the_table_and_is_not_read(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.many(2), next_link=True)

        round_ = service(instance, factory).run_round()

        assert all(t.blockage == BLOCKED_CAPACITY for t in round_.tables)
        assert instance.requests_for(TASK_SLA) == 1
        assert all(staged(factory, table) == [] for table in ALL_TABLES)

    def test_a_deployment_that_cannot_send_counts_can_say_so(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.many(2), send_count=False)

        round_ = service(instance, factory, require_total=False).run_round()

        assert round_.status == "succeeded"
        assert len(staged(factory, TASK_SLA)) == 2

    def test_the_other_tables_are_not_held_back_and_the_round_says_partial(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.many(5))

        round_ = service(instance, factory, limit=5).run_round()

        assert round_.status == "partial"
        assert [t.table for t in round_.blocked] == [TASK_SLA]
        assert len(staged(factory, CONTRACT)) == 1

    def test_the_block_is_visible_on_the_run_record(self, factory: sessionmaker[Session]) -> None:
        baseline_all(factory)

        service(PlanInstance(self.many(5)), factory, limit=5).run_round()

        with factory() as session:
            run = session.execute(
                select(SyncRun).where(
                    SyncRun.run_type == "feed_sync", SyncRun.source_table == TASK_SLA
                )
            ).scalar_one()
        assert run.status == "failed"
        assert run.extra["blockage"] == BLOCKED_CAPACITY
        assert run.extra["http_requests"] == 1

    def test_a_larger_limit_clears_it_from_the_same_position(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        corpus = self.many(5)
        service(PlanInstance(corpus), factory, limit=5).run_round()

        with later():
            round_ = service(PlanInstance(corpus), factory, limit=50).run_round()

        assert result_of(round_, TASK_SLA).succeeded
        assert len(staged(factory, TASK_SLA)) == 5


class TestFailuresAreNotSuccessAndAreNotRepeated:
    def test_a_server_error_is_not_retried_and_leaves_the_position(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        before = position(factory, TASK_SLA)
        instance = PlanInstance(full_corpus())
        instance.fail_on[(TASK_SLA, 0)] = 503

        round_ = service(instance, factory, retries=3).run_round()

        assert instance.requests_for(TASK_SLA) == 1
        failed = result_of(round_, TASK_SLA)
        assert failed.status == "failed" and failed.reason == feeds.REASON_UNAVAILABLE
        assert position(factory, TASK_SLA) == before
        assert staged(factory, TASK_SLA) == []

    def test_a_global_failure_stops_the_round_and_skips_the_rest_untouched(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())
        instance.fail_on[(TASK_SLA, 0)] = 503

        round_ = service(instance, factory).run_round()

        assert len(instance.requests) == 1
        assert [t.status for t in round_.tables[1:]] == ["skipped"]
        assert round_.status == "failed"

    def test_a_forbidden_table_does_not_stop_the_others(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())
        instance.fail_on[(TASK_SLA, 0)] = 403

        round_ = service(instance, factory).run_round()

        forbidden = result_of(round_, TASK_SLA)
        assert forbidden.reason == feeds.REASON_FORBIDDEN
        assert len(instance.requests) == 2
        assert round_.status == "partial"

    def test_the_next_round_takes_the_whole_gap_of_the_table_that_failed(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        failing = PlanInstance(full_corpus())
        failing.fail_on[(TASK_SLA, 0)] = 403
        service(failing, factory).run_round()

        with later():
            instance = PlanInstance(full_corpus())
            round_ = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert result_of(round_, TASK_SLA).succeeded
        assert len(staged(factory, TASK_SLA)) == 1
        # The first query of the failed table started at the old position (less the overlap that
        # is always read back), not at "an hour ago".
        start = stamp(START - timedelta(seconds=300))
        assert f"sys_updated_on>={start}" in instance.queries_for(TASK_SLA)[0]

    def test_one_table_succeeding_does_not_hide_another_failing(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())
        instance.fail_on[(CONTRACT, 0)] = 403

        round_ = service(instance, factory).run_round()

        assert round_.status == "partial"
        assert [t.table for t in round_.not_advanced] == [CONTRACT]


class TestOneRoundAtATime:
    def test_a_round_that_cannot_take_the_lock_makes_no_request(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(full_corpus())

        with servicenow_sync_lock(schema_engine, feeds.FEED_LOCK_KEY) as held:
            assert held
            round_ = service(instance, factory, engine=schema_engine).run_round()

        assert round_.status == feeds.STATUS_ALREADY_RUNNING
        assert instance.requests == []

    def test_the_lock_is_released_after_a_round(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory, engine=schema_engine).run_round()

        with servicenow_sync_lock(schema_engine, feeds.FEED_LOCK_KEY) as acquired:
            assert acquired


class TestHousekeeping:
    def test_old_event_rows_are_pruned_by_age_and_dimensions_are_kept(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline_all(factory)
        service(PlanInstance(full_corpus()), factory).run_round()
        with schema_engine.begin() as connection:
            connection.execute(
                text("UPDATE servicenow_feed_rows SET sys_updated_on = :old"),
                {"old": NOW - timedelta(days=900)},
            )

        with later():
            service(PlanInstance({}), factory, now=NOW + timedelta(hours=1)).run_round()

        assert staged(factory, TASK_SLA) == []
        assert len(staged(factory, CONTRACT)) == 1


class TestTheRound:
    """Plans and feeds in one round: one request each, in the order the registry runs them."""

    def corpus(self) -> dict[str, list[dict[str, Any]]]:
        return {**full_corpus(), MTOM: [], JOURNAL: []}

    def test_the_plans_run_first_then_the_feeds(self, factory: sessionmaker[Session]) -> None:
        round_service = service(
            PlanInstance(self.corpus()),
            factory,
            plans=(RequestVariablesPlan(), UrgentJournalPlan()),
        )

        assert round_service.tables == (MTOM, JOURNAL, TASK_SLA, CONTRACT)

    @pytest.mark.usefixtures("variables_plan_on")
    def test_a_round_of_all_of_them_costs_one_request_per_table_that_has_something_owed(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.corpus())

        round_ = service(
            instance, factory, plans=(RequestVariablesPlan(), UrgentJournalPlan())
        ).run_round()

        # No Urgent ticket is waiting, so the journal costs nothing; the others cost one each.
        assert {table: instance.requests_for(table) for table in (MTOM, TASK_SLA, CONTRACT)} == {
            MTOM: 1,
            TASK_SLA: 1,
            CONTRACT: 1,
        }
        assert instance.requests_for(JOURNAL) == 0
        assert round_.planned == 4 and round_.fetched == 3 and round_.requests == 3
        assert round_.status == "succeeded"
        assert (
            max(
                sum(1 for r in instance.requests if r.url.path.endswith(table))
                for table in {r.url.path.rsplit("/", 1)[-1] for r in instance.requests}
            )
            == 1
        )

    @pytest.mark.usefixtures("variables_plan_on")
    def test_a_global_failure_in_the_first_plan_skips_every_later_table(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline_all(factory)
        instance = PlanInstance(self.corpus())
        instance.fail_on[(MTOM, 0)] = 503

        round_ = service(
            instance, factory, plans=(RequestVariablesPlan(), UrgentJournalPlan())
        ).run_round()

        assert len(instance.requests) == 1
        assert [t.status for t in round_.tables] == ["failed", "skipped", "skipped", "skipped"]

    def test_the_registry_decides_which_plans_are_built(
        self, factory: sessionmaker[Session]
    ) -> None:
        from app.services.sync.source_round import enabled_plans

        names = [type(plan).__name__ for plan in enabled_plans()]

        # The people plan is off since 2026-11-06 (a person travels with the record) and the
        # variables plan since 2026-11-07 (the variables are asked for by name in the request's
        # own read): the journal is the one plan left.
        assert names == ["UrgentJournalPlan"]

    @pytest.mark.usefixtures("variables_plan_on")
    def test_the_variables_plan_is_built_when_the_registry_switches_it_on(self) -> None:
        from app.services.sync.source_round import enabled_plans

        names = [type(plan).__name__ for plan in enabled_plans()]

        assert names == ["RequestVariablesPlan", "UrgentJournalPlan"]

    def test_a_source_the_registry_switches_off_is_not_built_at_all(self) -> None:
        import dataclasses

        from app.services.sync.source_round import enabled_plans

        live = registry.get_registry()
        off = dataclasses.replace(live.source("first_response"), enabled=False)

        with registry.use_registry(first_response=off):
            names = [type(plan).__name__ for plan in enabled_plans()]

        assert names == []


class TestTheRoundStatus:
    def table(self, name: str, status: str = "succeeded", blockage: str | None = None) -> Any:
        return PlanTableResult(name, status=status, blockage=blockage)

    def result(self, *tables: Any) -> FeedRunResult:
        return FeedRunResult(started_at=NOW, tables=list(tables))

    def test_nothing_planned_is_idle(self) -> None:
        assert self.result().resolve_status() == feeds.STATUS_IDLE

    def test_every_plan_waiting_is_idle_not_a_success_and_not_a_failure(self) -> None:
        waiting = self.result(
            self.table("a", "failed", feeds.BASELINE_MISSING),
            self.table("b", "skipped", feeds.SLOT_CLAIMED),
            self.table("c", "skipped", feeds.DISABLED),
        )

        assert waiting.resolve_status() == feeds.STATUS_IDLE
        assert len(waiting.waiting) == 3 and waiting.blocked == []

    def test_a_waiting_plan_does_not_make_a_good_round_partial(self) -> None:
        mixed = self.result(self.table("a"), self.table("b", "failed", feeds.BASELINE_MISSING))

        assert mixed.resolve_status() == "succeeded"

    def test_a_blocked_table_among_good_ones_is_partial(self) -> None:
        mixed = self.result(self.table("a"), self.table("b", "failed", BLOCKED_CAPACITY))

        assert mixed.resolve_status() == "partial"
        assert [t.table for t in mixed.blocked] == ["b"]

    def test_only_failures_is_failed(self) -> None:
        broken = self.result(self.table("a", "failed", BLOCKED_CAPACITY), self.table("b", "failed"))

        assert broken.resolve_status() == "failed"

    def test_requests_and_fetched_count_what_left_not_what_was_planned(self) -> None:
        one = self.table("a")
        one.requests = 1
        quiet = self.table("b")

        result = self.result(one, quiet)

        assert result.planned == 2 and result.fetched == 1 and result.requests == 1


class TestTheRegistry:
    def test_a_table_has_one_owner(self) -> None:
        tables = [spec.table for spec in FEEDS]

        assert len(tables) == len(set(tables))

    def test_no_feed_table_is_one_the_mirror_or_the_children_job_reads(self) -> None:
        """Two jobs reading one table is the duplicate this exists to remove: the tables the
        mirror cycle and the activity-children job read have their own owners, never a feed."""
        from app.services.activity_children.mapping import STREAM_ATTACHMENTS

        mirror = {
            "change_request",
            "incident",
            "problem",
            "cmdb_ci_service",
            "sys_user_group",
            "sc_req_item",
        }
        owned = {spec.table for spec in FEEDS}
        assert not owned & mirror
        assert STREAM_ATTACHMENTS not in owned
        assert not any(table.startswith("u_") for table in owned)

    def test_every_feed_has_a_consumer_among_the_record_facts_steps(self) -> None:
        steps = {"sla_matches"}

        assert all(set(spec.consumers) <= steps and spec.consumers for spec in FEEDS)

    def test_the_two_kinds_are_the_known_two(self) -> None:
        assert {spec.kind for spec in FEEDS} == {feeds.KIND_EVENT, feeds.KIND_DIMENSION}

    def test_the_staged_feeds_are_off_for_the_company_and_say_why(self) -> None:
        company = registry.load_registry(profile=registry.PROFILE_COMPANY)

        for spec in FEEDS:
            source = company.source(spec.table)
            assert source.enabled is False
            assert source.plan("reason_disabled")

    def test_the_demonstration_reads_them(self) -> None:
        demo = registry.load_registry(profile=registry.PROFILE_PDI)

        assert all(demo.source(spec.table).enabled for spec in FEEDS)

    def test_every_planned_table_is_a_registry_source_with_a_budget_of_one(self) -> None:
        live = registry.get_registry()

        tables = {source.table: source for source in live.sources.values()}
        for table in (*[spec.table for spec in FEEDS], MTOM, JOURNAL):
            assert tables[table].request_budget == 1

    def test_baselines_are_listed(self, factory: sessionmaker[Session]) -> None:
        feeds.bootstrap(factory, TASK_SLA, since=START)

        with factory() as session:
            held = feeds.baselines(session)

        assert set(held) == {TASK_SLA}
        assert isinstance(held[TASK_SLA], ServiceNowFeedBaseline)
