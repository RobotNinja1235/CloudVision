"""The mirror's cycle asks each table once, and says so when once is not enough.

STRICT_SINGLE_REQUEST, measured at the HTTP transport with a mock instance:

* a table gets exactly one request in a cycle however many rows its window holds, and a failure is
  not repeated;
* an answer that may be cut off - it fills the limit, or the instance counts more rows than came -
  blocks the table: nothing is written, the table's position does not move, and no second request
  is made to "get the rest";
* the window's upper bound is on **both** branches of the ``^NQ`` query, so neither branch can
  return a row from after the cycle's moment.

Real PostgreSQL, because the property under test is transactional: nothing of a blocked window may
be in the mirror, and the position must be where it was.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.sync import SyncRun
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.cursor import SyncCursor
from app.services.sync.results import BLOCKED_CAPACITY, INCOMPLETE_RESPONSE
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import require_cursor
from tests.schema.test_incremental_sync import change_record, incident_record, sys_id
from tests.schema.test_sync_cursor_boundaries import (
    BASE,
    CHANGE_TABLE,
    INCIDENT_TABLE,
    SYNC_TO,
    TABLES,
    Instance,
    place_cursor,
    stored_numbers,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Real commits, with the mirror tables emptied around each test."""

    def wipe() -> None:
        with schema_engine.begin() as connection:
            for table in TABLES:
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list

    wipe()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    wipe()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    session = session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


class CountingInstance(Instance):
    """An instance that also says how many rows matched, as ``X-Total-Count`` does.

    ``send_count=False`` makes it say nothing about the count (an instance behind a proxy that
    strips the header), and ``next_link`` makes it name a next page whatever the count says.
    """

    def __init__(
        self,
        corpus: dict[str, list[dict[str, Any]]],
        *,
        claim: int | None = None,
        send_count: bool = True,
        next_link: bool = False,
    ) -> None:
        super().__init__(corpus)
        self.claim = claim
        self.send_count = send_count
        self.next_link = next_link

    def __call__(self, request: httpx.Request) -> httpx.Response:
        response = super().__call__(request)
        if response.status_code != 200:
            return response
        table = request.url.path.rsplit("/", 1)[-1]
        matched = self._select(table, request.url.params.get("sysparm_query", ""))
        total = self.claim if self.claim is not None else len(matched)
        headers = {"Content-Type": "application/json"}
        if self.send_count:
            headers["X-Total-Count"] = str(total)
        if self.next_link:
            headers["Link"] = '<https://cloudvision-demo.invalid/next>; rel="next"'
        return httpx.Response(200, content=response.content, headers=headers)


def strict_service(
    instance: Instance,
    session_factory: sessionmaker[Session],
    sync_schema: Any,
    *,
    limit: int = 100,
    retries: int = 2,
    require_total: bool = True,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=retries,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        session_factory,
        sync_schema,
        page_size=500,
        overlap_seconds=0,
        clock=lambda: SYNC_TO,
        strict_single_request=True,
        strict_page_limit=limit,
        require_total_count=require_total,
    )


def records(count: int) -> list[dict[str, Any]]:
    return [
        change_record(
            letter, updated=f"2026-08-19 12:0{index + 1}:00", number=f"CHG-{letter.upper()}"
        )
        for index, letter in enumerate("abcdefgh"[:count])
    ]


class TestOneRequestPerTable:
    def test_a_window_with_many_rows_is_one_request(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(5)})

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "succeeded"
        assert instance.requests_for(CHANGE_TABLE) == 1
        assert result.tables[0].requests == 1
        assert len(stored_numbers(db, CHANGE_TABLE)) == 5

    def test_every_table_of_the_cycle_is_asked_once_and_only_once(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        place_cursor(session_factory, INCIDENT_TABLE, BASE)
        instance = CountingInstance(
            {
                CHANGE_TABLE: records(3),
                INCIDENT_TABLE: [incident_record("a", updated="2026-08-19 12:05:00", number="I-A")],
            }
        )

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        assert [t.status for t in result.tables] == ["succeeded", "succeeded"]
        assert {
            table: instance.requests_for(table) for table in (CHANGE_TABLE, INCIDENT_TABLE)
        } == {CHANGE_TABLE: 1, INCIDENT_TABLE: 1}
        assert len(instance.requests) == 2

    def test_a_quiet_table_costs_one_request_and_closes_its_window(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: []})

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "succeeded"
        assert len(instance.requests) == 1
        # The one answer was the whole window and it was empty: the source said nothing was written
        # into it, so the position is the newest closed second of it - the second the window ends
        # in and the clock-skew allowance stay open - and the next window starts there.
        with session_factory() as session:
            assert require_cursor(session, source_table=CHANGE_TABLE) == SyncCursor(
                SYNC_TO - timedelta(seconds=2), None
            )

    def test_a_failure_is_not_repeated_in_the_same_cycle(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(2)})
        instance.fail_on[(CHANGE_TABLE, 0)] = 503

        result = strict_service(instance, session_factory, sync_schema, retries=2).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "failed"
        assert instance.requests_for(CHANGE_TABLE) == 1
        with session_factory() as session:
            assert require_cursor(session, source_table=CHANGE_TABLE) == SyncCursor(BASE, None)

    def test_the_next_cycle_asks_again_from_the_same_position_and_takes_the_whole_gap(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        failing = CountingInstance({CHANGE_TABLE: records(4)})
        failing.fail_on[(CHANGE_TABLE, 0)] = 500
        strict_service(failing, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        healthy = CountingInstance({CHANGE_TABLE: records(4)})
        with access.synchronization(access.CONTEXT_SCHEDULED):  # the next round is a new run
            result = strict_service(healthy, session_factory, sync_schema).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert result.tables[0].status == "succeeded"
        assert len(stored_numbers(db, CHANGE_TABLE)) == 4
        assert healthy.requests_for(CHANGE_TABLE) == 1


class TestAnAnswerThatMayBeCutOffBlocksTheTable:
    def test_an_answer_that_fills_the_limit_is_blocked_and_nothing_is_written(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(5)})

        result = strict_service(instance, session_factory, sync_schema, limit=3).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        table = result.tables[0]
        assert table.status == "failed"
        assert table.blockage == BLOCKED_CAPACITY
        assert stored_numbers(db, CHANGE_TABLE) == set()
        with session_factory() as session:
            assert require_cursor(session, source_table=CHANGE_TABLE) == SyncCursor(BASE, None)

    def test_the_blocked_run_records_why_and_what_it_cost(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(5)})

        with access.synchronization(access.CONTEXT_SCHEDULED):
            strict_service(instance, session_factory, sync_schema, limit=3).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        with session_factory() as session:
            run = (
                session.execute(
                    select(SyncRun)
                    .where(SyncRun.source_table == CHANGE_TABLE)
                    .order_by(SyncRun.id.desc())
                )
                .scalars()
                .first()
            )
        assert run is not None and run.status == "failed"
        assert run.extra["blockage"] == BLOCKED_CAPACITY
        assert run.extra["http_requests"] == 1

    def test_no_second_request_is_made_to_get_the_rest(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(5)})

        strict_service(instance, session_factory, sync_schema, limit=3).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert instance.requests_for(CHANGE_TABLE) == 1

    def test_an_answer_the_instance_counts_as_larger_is_blocked_though_it_is_short(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """A limit can be applied before access rules remove rows: a short answer proves nothing."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(2)}, claim=40)

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].blockage == BLOCKED_CAPACITY
        assert stored_numbers(db, CHANGE_TABLE) == set()

    def test_a_blocked_table_does_not_stop_the_others(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        place_cursor(session_factory, INCIDENT_TABLE, BASE)
        instance = CountingInstance(
            {
                CHANGE_TABLE: records(5),
                INCIDENT_TABLE: [incident_record("a", updated="2026-08-19 12:05:00", number="I-A")],
            }
        )

        result = strict_service(instance, session_factory, sync_schema, limit=3).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        assert [t.status for t in result.tables] == ["failed", "succeeded"]
        assert result.status == "partial"
        assert stored_numbers(db, INCIDENT_TABLE) == {"I-A"}

    def test_raising_the_limit_clears_it_and_the_window_is_taken_whole(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        corpus = {CHANGE_TABLE: records(5)}
        strict_service(CountingInstance(corpus), session_factory, sync_schema, limit=3).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        with access.synchronization(access.CONTEXT_SCHEDULED):  # the next round is a new run
            result = strict_service(
                CountingInstance(corpus), session_factory, sync_schema, limit=50
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].status == "succeeded"
        assert len(stored_numbers(db, CHANGE_TABLE)) == 5


class TestAnAnswerThatDoesNotProveItIsTheWholeWindowBlocksTheTable:
    """A short answer is not proof: the instance's own evidence has to say the window fitted."""

    def test_an_answer_with_no_count_is_blocked_and_nothing_is_written(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(2)}, send_count=False)

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        table = result.tables[0]
        assert table.status == "failed"
        assert table.blockage == INCOMPLETE_RESPONSE
        assert "no count" in (table.error_summary or "")
        assert instance.requests_for(CHANGE_TABLE) == 1
        assert stored_numbers(db, CHANGE_TABLE) == set()
        with session_factory() as session:
            assert require_cursor(session, source_table=CHANGE_TABLE) == SyncCursor(BASE, None)

    def test_the_blocked_run_says_which_kind_of_block_it_is(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        with access.synchronization(access.CONTEXT_SCHEDULED):
            strict_service(
                CountingInstance({CHANGE_TABLE: records(2)}, send_count=False),
                session_factory,
                sync_schema,
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        with session_factory() as session:
            run = (
                session.execute(
                    select(SyncRun)
                    .where(SyncRun.source_table == CHANGE_TABLE)
                    .order_by(SyncRun.id.desc())
                )
                .scalars()
                .first()
            )
        assert run is not None and run.status == "failed"
        assert run.extra["blockage"] == INCOMPLETE_RESPONSE

    def test_a_deployment_that_cannot_send_counts_can_say_so(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(2)}, send_count=False)

        result = strict_service(
            instance, session_factory, sync_schema, require_total=False
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].status == "succeeded"
        assert len(stored_numbers(db, CHANGE_TABLE)) == 2

    def test_a_named_next_page_blocks_the_table_though_the_count_matches_the_rows(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(2)}, next_link=True)

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "failed"
        assert result.tables[0].blockage == BLOCKED_CAPACITY
        assert instance.requests_for(CHANGE_TABLE) == 1  # the next page is not read
        assert stored_numbers(db, CHANGE_TABLE) == set()

    def test_a_count_below_the_rows_received_is_a_contradiction_not_a_pass(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = CountingInstance({CHANGE_TABLE: records(3)}, claim=1)

        result = strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].blockage == INCOMPLETE_RESPONSE
        assert stored_numbers(db, CHANGE_TABLE) == set()


class TestTheWindowIsBoundedOnBothBranches:
    def test_the_upper_bound_is_written_on_each_side_of_the_union(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE, sys_id("a"))
        instance = CountingInstance({CHANGE_TABLE: records(3)})

        strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        query = instance.queries_for(CHANGE_TABLE)[0]
        first, second = query.split("^NQ")
        bound = "sys_updated_on<=2026-08-19 12:30:00"
        assert bound in first and bound in second

    def test_a_row_after_the_cycles_moment_is_not_returned_by_either_branch(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE, sys_id("a"))
        late = change_record("h", updated="2026-08-19 12:45:00", number="CHG-LATE")
        instance = CountingInstance({CHANGE_TABLE: [*records(3), late]})

        strict_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert "CHG-LATE" not in stored_numbers(db, CHANGE_TABLE)

    def test_rows_that_share_the_lower_boundary_second_are_not_dropped(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        crowded = "2026-08-19 12:05:00"
        corpus = {
            CHANGE_TABLE: [
                change_record("a", updated=crowded, number="CHG-A"),
                change_record("b", updated=crowded, number="CHG-B"),
                change_record("c", updated=crowded, number="CHG-C"),
            ]
        }
        place_cursor(session_factory, CHANGE_TABLE, datetime(2026, 8, 19, 12, 5, tzinfo=UTC), None)

        strict_service(CountingInstance(corpus), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-A", "CHG-B", "CHG-C"}


def test_the_default_of_the_class_is_still_the_paging_walk(
    session_factory: sessionmaker[Session], sync_schema: Any
) -> None:
    """Strict is what the scheduler turns on from the settings; nothing else changed under it."""
    place_cursor(session_factory, CHANGE_TABLE, BASE)
    instance = CountingInstance({CHANGE_TABLE: records(5)})
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid", username="u", password="p", max_retries=0
    )
    service = ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        session_factory,
        sync_schema,
        page_size=2,
        overlap_seconds=0,
        clock=lambda: SYNC_TO,
    )

    result = service.sync_all(datasets=[LogicalDataset.CHANGES])

    assert result.tables[0].status == "succeeded"
    assert instance.requests_for(CHANGE_TABLE) > 1
    assert json.loads(json.dumps(result.tables[0].pages)) >= 3
