"""The activity children's reads are on the hourly budget: one request per table per slot.

The mirror and the source round already claim a table's request in ``servicenow_request_claims``
before it is sent. The activity children - the related tables of an activity and the files window's
list - are read by their own job, and a start-up after a restart inside the same hour used to ask
them again. What is pinned here, measured at the HTTP transport of an in-memory instance:

* a detection stream is asked once per slot, whoever asks: a second cycle inside the slot (a
  restart, a second worker) sends nothing, and the next slot takes the whole gap from the cursor;
* a stream is one request - no second page, no retry - and an answer that may be cut off blocks
  that stream alone: nothing is marked and the cursor does not move;
* the files window's list is claimed too;
* an operator's catch-up (no budget, no strict mode) is as it always was.

Real PostgreSQL, because the claim is a row and the cursor a transaction.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityChildRow
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.sync.results import BLOCKED_CAPACITY, INCOMPLETE_RESPONSE, STATUS_SKIPPED
from app.services.sync.slots import SLOT_CLAIMED

from .activity_children_support import sys_id
from .attachment_world import EXECUTION, NOW, A, B, C, service, wipe, world
from .strict_cycle_world import (
    FILES,
    SECOND,
    budgeted,
    claims,
    client_that_alters_the_walk,
    cursor_of_stream,
    detections,
    run,
    step,
    stream,
    synced,
    wipe_budget,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe_all() -> None:
        wipe(schema_engine)
        wipe_budget(schema_engine)

    wipe_all()
    yield
    wipe_all()


class TestAStreamIsAskedOncePerSlot:
    def test_a_start_up_inside_the_slot_asks_nothing_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        first = run(budgeted(fake, session_factory))
        assert len(detections(fake, EXECUTION)) == 1
        assert stream(first, EXECUTION).status == "succeeded"

        # The process is restarted twenty minutes later and catches up: the same slot.
        restarted = run(budgeted(fake, session_factory, now=SECOND + timedelta(minutes=20)))

        assert len(detections(fake, EXECUTION)) == 1
        assert len(detections(fake, FILES)) == 1
        skipped = stream(restarted, EXECUTION)
        assert (skipped.status, skipped.blockage) == (STATUS_SKIPPED, SLOT_CLAIMED)
        # Not a failure: the cycle is as healthy as it was.
        assert restarted.status == "succeeded"

    def test_a_second_worker_is_refused_the_same_way(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory))
        asked = len(fake.data_requests())

        # Two more executions in the same slot, each with a service of its own.
        run(budgeted(fake, session_factory))
        run(budgeted(fake, session_factory))

        assert len(fake.data_requests()) == asked

    def test_the_next_slot_asks_again_and_takes_the_whole_gap_from_the_cursor(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory))
        fake.put(EXECUTION, step(3, B, "Cut over", updated="2026-10-06 12:55:00"))

        # Inside the slot: nothing is asked, so the change at 12:55 is not seen yet.
        run(budgeted(fake, session_factory, now=SECOND + timedelta(minutes=45)))
        assert len(detections(fake, EXECUTION)) == 1

        # The next slot reads everything after the cursor, less the overlap every walk reaches back
        # by (five minutes): the 12:06 row the first slot saw is read once more beside the new one,
        # and changes nothing (see test_a_replayed_row_changes_nothing).
        later = run(budgeted(fake, session_factory, now=SECOND + timedelta(minutes=75)))

        assert len(detections(fake, EXECUTION)) == 2
        assert stream(later, EXECUTION).rows_seen == 2
        assert {r.sys_id for r in _rows(session_factory)} >= {sys_id("e", 3)}

    def test_each_table_is_one_claim_and_it_ends_completed(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory))

        assert claims(schema_engine) == {EXECUTION: CLAIM_COMPLETED, FILES: CLAIM_COMPLETED}

    def test_the_first_cycle_has_no_cursor_to_walk_from_and_spends_nothing(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = world(session_factory)
        service(fake, session_factory).discover(accept=True)  # the operator's one-time step
        asked = len(fake.requests)

        result = run(budgeted(fake, session_factory, now=NOW))

        assert result.status == "succeeded"
        assert detections(fake, EXECUTION) == []
        assert claims(schema_engine) == {}
        assert len(fake.requests) == asked

    def test_a_budgeted_cycle_never_discovers_the_mapping_by_itself(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        """Discovery is dozens of metadata reads: the operator's, once, not an hourly cycle's."""
        fake = world(session_factory)

        result = run(budgeted(fake, session_factory, now=NOW))

        assert result.status == "failed"
        assert fake.requests == []
        assert claims(schema_engine) == {}

    def test_an_operators_catch_up_has_no_budget_and_pages_as_it_always_did(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        for n in range(3, 8):
            fake.put(EXECUTION, step(n, C, f"step {n}", updated=f"2026-10-06 12:0{n}:00"))

        # Strict off, a page of two: the walk pages, twice in a row, with no budget at all.
        run(budgeted(fake, session_factory, strict=False, activity_children_page_size=2))
        run(budgeted(fake, session_factory, strict=False, activity_children_page_size=2))

        assert len(detections(fake, EXECUTION)) >= 3


class TestAStreamIsOneRequest:
    def test_many_changed_rows_are_one_request_and_no_second_page(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        for n in range(2, 12):
            fake.put(EXECUTION, step(n, A, f"step {n}", updated="2026-10-06 12:06:00"))

        result = run(budgeted(fake, session_factory, limit=100))

        assert len(detections(fake, EXECUTION)) == 1
        assert stream(result, EXECUTION).rows_seen == 10
        assert stream(result, EXECUTION).pages == 1

    def test_an_answer_that_fills_the_limit_blocks_the_stream_and_marks_nothing(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory)
        before = cursor_of_stream(session_factory, EXECUTION)
        for n in range(2, 6):
            fake.put(EXECUTION, step(n, B, f"step {n}", updated="2026-10-06 12:06:00"))

        result = run(budgeted(fake, session_factory, limit=3))

        blocked = stream(result, EXECUTION)
        assert (blocked.status, blocked.blockage) == ("failed", BLOCKED_CAPACITY)
        assert len(detections(fake, EXECUTION)) == 1  # no second request "for the rest"
        assert cursor_of_stream(session_factory, EXECUTION) == before
        assert blocked.activities_marked == 0
        assert claims(schema_engine)[EXECUTION] == CLAIM_FAILED

    def test_an_answer_the_instance_counts_as_larger_blocks_though_it_is_short(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))

        def handler(request: httpx.Request) -> httpx.Response:
            response = fake.handle(request)
            if request.url.path == f"/api/now/table/{EXECUTION}" and "sys_updated_on<=" in str(
                request.url.params.get("sysparm_query")
            ):
                response.headers["X-Total-Count"] = "40"
            return response

        client = ServiceNowClient(
            ServiceNowConfig(
                base_url="https://fake.service-now.test",
                username="reader",
                password="secret",
                max_retries=0,
            ),
            transport=httpx.MockTransport(handler),
        )

        result = run(budgeted(fake, session_factory, client=client))

        assert stream(result, EXECUTION).blockage == BLOCKED_CAPACITY

    def test_an_answer_with_no_count_blocks_the_stream_and_marks_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """No count is not 'nothing more': a short answer without one proves nothing."""
        fake = synced(session_factory)
        before = cursor_of_stream(session_factory, EXECUTION)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        client = client_that_alters_the_walk(fake, lambda r: r.headers.pop("X-Total-Count", None))

        result = run(budgeted(fake, session_factory, client=client))

        blocked = stream(result, EXECUTION)
        assert (blocked.status, blocked.blockage) == ("failed", INCOMPLETE_RESPONSE)
        assert cursor_of_stream(session_factory, EXECUTION) == before
        assert blocked.activities_marked == 0

    def test_a_named_next_page_blocks_the_stream_though_the_count_matches(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        client = client_that_alters_the_walk(
            fake,
            lambda r: r.headers.update({"Link": '<https://fake.service-now.test/n>; rel="next"'}),
        )

        result = run(budgeted(fake, session_factory, client=client))

        assert stream(result, EXECUTION).blockage == BLOCKED_CAPACITY
        assert len(detections(fake, EXECUTION)) == 1

    def test_a_deployment_that_cannot_send_counts_can_say_so(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        client = client_that_alters_the_walk(fake, lambda r: r.headers.pop("X-Total-Count", None))

        result = run(budgeted(fake, session_factory, client=client, require_total=False))

        assert stream(result, EXECUTION).status == "succeeded"
        assert stream(result, EXECUTION).rows_seen == 1

    def test_a_blocked_stream_does_not_hold_back_the_others(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        for n in range(2, 6):
            fake.put(EXECUTION, step(n, B, f"step {n}", updated="2026-10-06 12:06:00"))
        asked = len(fake.calls_to(FILES))

        result = run(budgeted(fake, session_factory, limit=3))

        assert stream(result, EXECUTION).blockage == BLOCKED_CAPACITY
        # The files stream (the window is off here) was read in the same cycle.
        assert len(fake.calls_to(FILES)) > asked
        assert stream(result, FILES).status == "succeeded"
        assert result.status in {"partial", "failed"}

    def test_a_larger_limit_in_the_next_slot_takes_the_whole_gap(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = synced(session_factory)
        for n in range(2, 6):
            fake.put(EXECUTION, step(n, B, f"step {n}", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory, limit=3))

        later = run(budgeted(fake, session_factory, now=SECOND + timedelta(hours=1), limit=50))

        assert stream(later, EXECUTION).status == "succeeded"
        assert stream(later, EXECUTION).rows_seen == 4

    def test_a_failed_request_is_not_repeated_and_spends_the_slot(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory)
        fake.put(EXECUTION, step(2, A, "Verify", updated="2026-10-06 12:06:00"))
        fake.failing[EXECUTION] = 503
        client = ServiceNowClient(
            ServiceNowConfig(
                base_url="https://fake.service-now.test",
                username="reader",
                password="secret",
                max_retries=3,
                retry_backoff_seconds=0.0,
            ),
            transport=httpx.MockTransport(fake.handle),
            sleep=lambda _seconds: None,
        )

        result = run(budgeted(fake, session_factory, client=client))
        # A restart inside the same slot does not try again either.
        run(budgeted(fake, session_factory, now=SECOND + timedelta(minutes=5), client=client))

        assert stream(result, EXECUTION).status == "failed"
        assert len(detections(fake, EXECUTION)) == 1
        assert claims(schema_engine)[EXECUTION] == CLAIM_FAILED


class TestTheFilesWindowListIsClaimedToo:
    def test_a_start_up_inside_the_slot_does_not_list_the_files_again(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory)
        first = run(budgeted(fake, session_factory, activity_files_window_enabled=True))
        listed = len(fake.calls_to(FILES))
        assert first.files_window is not None
        assert claims(schema_engine)[FILES] == CLAIM_COMPLETED

        restarted = run(
            budgeted(
                fake,
                session_factory,
                now=SECOND + timedelta(minutes=20),
                activity_files_window_enabled=True,
            )
        )

        assert restarted.files_window is None
        assert len(fake.calls_to(FILES)) == listed

    def test_the_next_slot_lists_them_again(self, session_factory: sessionmaker[Session]) -> None:
        fake = synced(session_factory)
        run(budgeted(fake, session_factory, activity_files_window_enabled=True))
        listed = len(fake.calls_to(FILES))

        later = run(
            budgeted(
                fake,
                session_factory,
                now=SECOND + timedelta(hours=1),
                activity_files_window_enabled=True,
            )
        )

        assert later.files_window is not None
        assert len(fake.calls_to(FILES)) > listed


class TestTheRunRecordSaysWhy:
    def test_a_skipped_and_a_blocked_stream_carry_their_reason(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        fake = synced(session_factory)
        for n in range(2, 6):
            fake.put(EXECUTION, step(n, B, f"step {n}", updated="2026-10-06 12:06:00"))
        run(budgeted(fake, session_factory, limit=3))
        run(budgeted(fake, session_factory, now=SECOND + timedelta(minutes=20), limit=3))

        with schema_engine.connect() as connection:
            runs = connection.execute(
                text(
                    "SELECT metadata -> 'streams' FROM sync_runs "
                    "WHERE run_type = 'activity_children_sync' ORDER BY id DESC LIMIT 2"
                )
            ).all()
        newest, older = ({s["stream"]: s["blockage"] for s in streams[0]} for streams in runs)
        assert older[EXECUTION] == BLOCKED_CAPACITY
        assert newest[EXECUTION] == SLOT_CLAIMED


def _rows(session_factory: sessionmaker[Session]) -> list[ActivityChildRow]:
    with session_factory() as session:
        return list(session.execute(select(ActivityChildRow)).scalars())
