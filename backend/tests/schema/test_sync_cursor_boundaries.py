"""Rows that share a second, and the crashes that happen around them.

The matrix Phase 15.7 exists for. Every case here is a real shape of a real
incident: a bulk update stamping four rows with one second, a page that fails
after four others committed, a process killed between the commit and the
derived work, a record deleted from ServiceNow after it became someone's
cursor.

The mirror is idempotent, so replay is cheap. Skipping is not: a row that the
sync steps over is not retried, not logged and not missed by anything - the
counts look ordinary and the record is simply absent for ever. Every assertion
below is ultimately about that one failure.

Real PostgreSQL, because the property under test is transactional: the mirror
rows and the position that describes them commit together or not at all.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.cursor import SyncCursor
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import get_watermark, require_cursor, set_watermark
from tests.schema.test_incremental_sync import (
    change_record,
    cursor_sys_id,
    incident_record,
    sys_id,
)

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"
INCIDENT_TABLE = "incident"

BASE = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)
SYNC_TO = datetime(2026, 8, 19, 12, 30, tzinfo=UTC)

#: The second four records share. The whole point of the phase.
CROWDED = "2026-08-19 12:05:00"
NEXT_SECOND = "2026-08-19 12:06:00"
CROWDED_MOMENT = datetime(2026, 8, 19, 12, 5, tzinfo=UTC)
#: Where a window that ends at SYNC_TO is closed: the second it falls in, and the skew, stay open.
CLOSED = datetime(2026, 8, 19, 12, 29, 58, tzinfo=UTC)

TABLES = (
    "change_state_history",
    "source_records",
    "sync_state",
    "change_request",
    "incident",
    "sync_runs",
    "changeforge_cutover",
)


# The payload builders and the record shape come from the Phase 05 suite. A
# second, hand-written copy would be a second thing to keep in step with the
# instance's actual response - and the first time they drifted, these tests
# would be exercising a ServiceNow that does not exist.
A, B, C, D = (sys_id(letter) for letter in "abcd")


@pytest.fixture
def sync_schema(discovery: dict[str, Any]) -> Any:
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Real connections and real commits, with the tables emptied around each.

    The property under test is that a page's rows and its cursor commit
    together, so the sync has to be allowed to actually commit.
    """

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


class Instance:
    """Serves a corpus through whatever boundary the query states."""

    def __init__(self, corpus: dict[str, list[dict[str, Any]]]) -> None:
        self.corpus = {
            table: sorted(rows, key=lambda row: (row["sys_updated_on"], row["sys_id"]))
            for table, rows in corpus.items()
        }
        self.requests: list[httpx.Request] = []
        self.fail_on: dict[tuple[str, int], int] = {}
        self._seen: dict[str, int] = {}
        #: One entry per served page: which table, and how many rows went out.
        self.served: list[tuple[str, int]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        table = request.url.path.rsplit("/", 1)[-1]
        index = self._seen.get(table, 0)
        self._seen[table] = index + 1
        status = self.fail_on.get((table, index))
        if status:
            return httpx.Response(status, json={"error": {"message": "boom"}})

        query = request.url.params.get("sysparm_query", "")
        limit = int(request.url.params.get("sysparm_limit", 100))
        rows = self._select(table, query)[:limit]
        self.served.append((table, len(rows)))
        return httpx.Response(
            200,
            content=json.dumps({"result": rows}).encode(),
            headers={"Content-Type": "application/json"},
        )

    def _select(self, table: str, query: str) -> list[dict[str, Any]]:
        rows = self.corpus.get(table, [])
        # ``^NQ`` starts a new query and the answer is the union of the branches, each an ordinary
        # conjunction (a condition written on one branch does not apply to the other). The corpus
        # is in the instance's order, so filtering it keeps that order.
        branches = [
            [part for part in branch.split("^") if part and not part.startswith("ORDERBY")]
            for branch in query.split("^NQ")
        ]
        return [
            row
            for row in rows
            if any(all(_matches(row, part) for part in parts) for parts in branches)
        ]

    @property
    def methods(self) -> set[str]:
        return {request.method for request in self.requests}

    def rows_served(self, table: str) -> int:
        return sum(count for served, count in self.served if served == table)

    def requests_for(self, table: str) -> int:
        return sum(1 for request in self.requests if request.url.path.endswith(table))

    def queries_for(self, table: str) -> list[str]:
        return [
            request.url.params.get("sysparm_query", "")
            for request in self.requests
            if request.url.path.endswith(table)
        ]


def _matches(row: dict[str, Any], clause: str) -> bool:
    for operator in (">=", "<=", ">", "<", "="):
        if operator in clause:
            field, value = clause.split(operator, 1)
            actual = str(row.get(field, ""))
            if operator == ">=":
                return actual >= value
            if operator == "<=":
                return actual <= value
            if operator == ">":
                return actual > value
            if operator == "<":
                return actual < value
            return actual == value
    raise AssertionError(f"unrecognised clause: {clause!r}")


def make_service(
    instance: Instance,
    session_factory: sessionmaker[Session],
    sync_schema: Any,
    *,
    page_size: int = 2,
    now: datetime = SYNC_TO,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        session_factory,
        sync_schema,
        page_size=page_size,
        overlap_seconds=0,
        clock=lambda: now,
    )


def place_cursor(
    session_factory: sessionmaker[Session],
    table: str,
    moment: datetime,
    sys_id_value: str | None = None,
) -> None:
    with session_factory() as session:
        set_watermark(session, source_table=table, watermark=moment)
        session.execute(
            text(
                "UPDATE sync_state SET last_successful_watermark = :m, "
                "watermark_sys_id = :s WHERE source_table = :t"
            ),
            {"m": moment, "s": sys_id_value, "t": table},
        )
        session.commit()


def stored_numbers(db: Session, table: str) -> set[str]:
    db.expire_all()
    return {
        row
        for row in db.execute(text(f"SELECT number FROM {table}")).scalars()  # noqa: S608
    }


def crowded_corpus() -> dict[str, list[dict[str, Any]]]:
    """Three rows in one second, and one in the next."""
    return {
        CHANGE_TABLE: [
            change_record("a", updated=CROWDED, number="CHG-A"),
            change_record("b", updated=CROWDED, number="CHG-B"),
            change_record("c", updated=CROWDED, number="CHG-C"),
            change_record("d", updated=NEXT_SECOND, number="CHG-D"),
        ]
    }


class TestASharedSecondIsNeverSkipped:
    """The matrix the contract asks for: every cursor inside one crowded second."""

    @pytest.mark.parametrize(
        ("start_sys_id", "expected"),
        [
            pytest.param(None, {"CHG-A", "CHG-B", "CHG-C", "CHG-D"}, id="boundary-not-drained"),
            pytest.param(A, {"CHG-B", "CHG-C", "CHG-D"}, id="after-A"),
            pytest.param(B, {"CHG-C", "CHG-D"}, id="after-B"),
            pytest.param(C, {"CHG-D"}, id="after-C"),
        ],
    )
    def test_every_position_reads_exactly_what_follows_it(
        self,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        db: Session,
        start_sys_id: str | None,
        expected: set[str],
    ) -> None:
        """Nothing before the cursor is re-read; nothing after it is skipped.

        With a page size of two, the crowded second cannot be drained in one
        request - which is exactly the case a timestamp-only cursor could not
        express and offset paging could not survive.
        """
        crowded_moment = datetime(2026, 8, 19, 12, 5, tzinfo=UTC)
        place_cursor(session_factory, CHANGE_TABLE, crowded_moment, start_sys_id)
        instance = Instance(crowded_corpus())

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "succeeded"
        assert stored_numbers(db, CHANGE_TABLE) == expected

    def test_the_run_ends_on_the_last_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        make_service(Instance(crowded_corpus()), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        with session_factory() as session:
            cursor = require_cursor(session, source_table=CHANGE_TABLE)
        assert cursor == SyncCursor(datetime(2026, 8, 19, 12, 6, tzinfo=UTC), D)

    def test_a_second_run_reads_nothing(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The no-change run: one query, no rows."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        make_service(Instance(crowded_corpus()), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        instance = Instance(crowded_corpus())
        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].counts.seen == 0
        assert result.tables[0].counts.inserted == 0
        # One request: the rest of the cursor's second and everything after it are two branches
        # of the same query, so there is no second request to look past it.
        assert len(instance.requests) == 1

    def test_replaying_the_same_boundary_twice_changes_nothing(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Idempotent: the mirror is an upsert keyed on `sys_id`."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        for _ in range(2):
            place_cursor(session_factory, CHANGE_TABLE, BASE)
            make_service(Instance(crowded_corpus()), session_factory, sync_schema).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert len(stored_numbers(db, CHANGE_TABLE)) == 4


class TestCrashesAroundTheCommit:
    def test_a_failed_page_keeps_what_committed_and_owes_the_rest(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Crash during the walk: committed pages stay, the rest is still owed."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())
        instance.fail_on[(CHANGE_TABLE, 1)] = 500

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "failed"
        committed = stored_numbers(db, CHANGE_TABLE)
        assert committed == {"CHG-A", "CHG-B"}
        with session_factory() as session:
            cursor = require_cursor(session, source_table=CHANGE_TABLE)
        assert cursor == SyncCursor(datetime(2026, 8, 19, 12, 5, tzinfo=UTC), B)

    def test_the_next_run_finishes_the_job(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Restart: resume from the position, do not replay it."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        broken = Instance(crowded_corpus())
        broken.fail_on[(CHANGE_TABLE, 1)] = 500
        make_service(broken, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        recovered = make_service(Instance(crowded_corpus()), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert recovered.tables[0].status == "succeeded"
        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-A", "CHG-B", "CHG-C", "CHG-D"}

    def test_a_fetch_that_never_returns_a_page_changes_nothing(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Crash before the first commit: no rows, no movement."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())
        instance.fail_on[(CHANGE_TABLE, 0)] = 500

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert stored_numbers(db, CHANGE_TABLE) == set()
        assert get_watermark(db, source_table=CHANGE_TABLE) == BASE

    def test_the_position_and_its_rows_commit_together(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """An interrupted walk leaves a cursor the mirror can account for.

        Whatever the cursor names must be in the mirror. A cursor ahead of its
        rows is a permanent skip; rows ahead of their cursor are a harmless
        re-read.

        The interruption here is a fetch that fails, so what it proves is about
        the *walk*: the pages that committed keep their position and the page
        that never arrived moves nothing. It stops short of a commit, and so
        says nothing about one being refused - that claim belongs to
        ``test_sync_commit_atomicity.py``, which fails the commit in the
        database and reads the result back through a connection that took no
        part in it.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())
        instance.fail_on[(CHANGE_TABLE, 1)] = 500
        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        with session_factory() as session:
            cursor = require_cursor(session, source_table=CHANGE_TABLE)
        named = db.execute(
            text("SELECT count(*) FROM change_request WHERE sys_id = :s"),
            {"s": cursor.sys_id},
        ).scalar_one()
        assert named == 1


class TestDatasetsAreIndependent:
    def test_one_failing_dataset_does_not_move_another(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        place_cursor(session_factory, INCIDENT_TABLE, BASE)
        instance = Instance(
            {
                CHANGE_TABLE: [change_record("a", updated=CROWDED, number="CHG-A")],
                INCIDENT_TABLE: [incident_record("b", updated=CROWDED, number="INC-B")],
            }
        )
        # 403 is table-scoped: read access is granted per table, so the cycle
        # carries on. A 500 on the first request is treated as a connectivity
        # problem and aborts, which would test the abort rather than isolation.
        instance.fail_on[(CHANGE_TABLE, 0)] = 403

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        # The failed table did not move at all; the other read its window to the end and closed it.
        assert get_watermark(db, source_table=CHANGE_TABLE) == BASE
        assert get_watermark(db, source_table=INCIDENT_TABLE) == CLOSED

    def test_each_dataset_keeps_its_own_position(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        place_cursor(session_factory, INCIDENT_TABLE, BASE)
        instance = Instance(
            {
                CHANGE_TABLE: [change_record("a", updated=CROWDED, number="CHG-A")],
                INCIDENT_TABLE: [incident_record("b", updated=CROWDED, number="INC-B")],
            }
        )

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        # Each read its own window to the end: each position is the closed second of it, written
        # for that table alone (the crowded second the rows share is inside the window).
        with session_factory() as session:
            assert require_cursor(session, source_table=CHANGE_TABLE) == SyncCursor(CLOSED, None)
            assert require_cursor(session, source_table=INCIDENT_TABLE) == SyncCursor(CLOSED, None)


class TestWhatACycleCosts:
    """The read volume the optimisation is for, measured rather than asserted.

    Correctness is the subject of every other class here; this one is about
    price. The figures are small on purpose - the point is the *shape*: an
    idle cycle must not re-serve the overlap window, and a crowded second must
    not be re-read from its start on every page.
    """

    LAST = datetime(2026, 8, 19, 12, 6, tzinfo=UTC)

    def test_an_idle_cycle_fetches_no_rows_at_all(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The headline number: nothing changed, so nothing comes back.

        Before Phase 15.7 this cycle re-fetched every record updated inside
        `SERVICENOW_SYNC_OVERLAP_SECONDS`, every ten minutes, for ever - the
        overlap was applied unconditionally and there was no exact position to
        resume from. One empty page replaces all of it.
        """
        place_cursor(session_factory, CHANGE_TABLE, self.LAST, D)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert instance.rows_served(CHANGE_TABLE) == 0
        # One, and empty: the rest of the second the cursor sits in *and* everything after it,
        # in a single query. What makes a crash part-way through a shared second recoverable is
        # that the cursor names the exact row - the query asks for the rest of that second too.
        assert instance.requests_for(CHANGE_TABLE) == 1

    def test_one_changed_record_costs_one_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, datetime(2026, 8, 19, 12, 5, tzinfo=UTC), C)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert instance.rows_served(CHANGE_TABLE) == 1
        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-D"}

    def test_a_crowded_second_is_read_once_and_not_once_per_page(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Three rows in one second, two rows to a page.

        The walk is: one query from the start (A, B - full), the same query from B (C, D -
        full), and again from D (nothing - short, the window is done). Four rows served for
        four rows of corpus. A cursor that could only name the second would
        have re-read A and B on the second page, and one that stepped past the
        second would never have seen C at all.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert instance.rows_served(CHANGE_TABLE) == 4
        assert instance.requests_for(CHANGE_TABLE) == 3
        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-A", "CHG-B", "CHG-C", "CHG-D"}


class TestOneQueryPerPage:
    """ "After the cursor" is one request per page, whatever mix of rows follows it.

    The corpus holds a crowded second (A, B, C) and a later row (D). From every cursor inside
    the crowded second, and for every page size, the walk must serve exactly the rows that
    follow - none skipped, none twice - and ask once per page plus the short page that ends it.
    """

    @pytest.mark.parametrize("page_size", [1, 2, 3, 10])
    @pytest.mark.parametrize(
        ("start_sys_id", "expected"),
        [
            pytest.param(None, ["CHG-A", "CHG-B", "CHG-C", "CHG-D"], id="the-second-is-owed"),
            pytest.param(A, ["CHG-B", "CHG-C", "CHG-D"], id="same-second-and-later"),
            pytest.param(B, ["CHG-C", "CHG-D"], id="the-last-of-the-second-and-later"),
            pytest.param(C, ["CHG-D"], id="only-later"),
        ],
    )
    def test_no_row_is_skipped_or_read_twice(
        self,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        db: Session,
        page_size: int,
        start_sys_id: str | None,
        expected: list[str],
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, CROWDED_MOMENT, start_sys_id)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema, page_size=page_size).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert stored_numbers(db, CHANGE_TABLE) == set(expected)
        assert instance.rows_served(CHANGE_TABLE) == len(expected)  # none twice
        # A request per full page, and one more only when the last page was exactly full.
        assert instance.requests_for(CHANGE_TABLE) == len(expected) // page_size + 1

    def test_every_request_binds_both_branches_to_the_cycles_moment(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, CROWDED_MOMENT, A)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema, page_size=1).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        for query in instance.queries_for(CHANGE_TABLE):
            first, second = query.split("^NQ")
            assert "sys_updated_on<=2026-08-19 12:30:00" in first
            assert "sys_updated_on<=2026-08-19 12:30:00" in second
            assert query.endswith("^ORDERBYsys_updated_on^ORDERBYsys_id")

    def test_the_cursor_names_the_exact_row_each_page_ends_on(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, CROWDED_MOMENT, A)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema, page_size=1).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        # The first page asks after A; the next after B; then after C; then after D - the
        # exact row each page ended on, never the second as a whole.
        asked_after = [
            query.split("^NQ")[1].split("^sys_id>")[1].split("^")[0]
            for query in instance.queries_for(CHANGE_TABLE)
        ]
        assert asked_after == [A, B, C, D]


class TestTheCursorIsAValue:
    def test_a_deleted_cursor_record_still_resumes(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The row named by the cursor can vanish from ServiceNow.

        Nothing looks it up: the next query asks for rows after a timestamp and
        an id. A boundary made of values does not need anything to sit on it.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        make_service(Instance(crowded_corpus()), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        # `CHG-D` - the cursor row - is gone from the instance entirely, and a
        # newer record has appeared.
        without_cursor_row = {
            CHANGE_TABLE: [
                change_record("a", updated=CROWDED, number="CHG-A"),
                change_record("e", updated="2026-08-19 12:07:00", number="CHG-E"),
            ]
        }
        result = make_service(Instance(without_cursor_row), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "succeeded"
        assert "CHG-E" in stored_numbers(db, CHANGE_TABLE)


class TestAPageThatWritesNothingStillMoves:
    """The ChangeForge baseline filter, and the loop it could have caused.

    A Change created before the frozen cutoff never enters the population, so
    a page made entirely of such rows produces no writes at all. It was still
    read, and under Phase 15.7 the position comes from committed pages - so a
    page that returned early without committing one would leave the table
    reading the same rows on every cycle, for ever, making no progress. That
    could not happen before, because the whole table advanced to `sync_to` at
    the end regardless of what any page did.
    """

    def freeze_baseline(self, session_factory: sessionmaker[Session]) -> None:
        """A cutoff every record in `crowded_corpus` was created before."""
        with session_factory() as session:
            session.execute(
                text(
                    "INSERT INTO changeforge_cutover (id, state, cutover_at, "
                    "baseline_cutoff_at, updated_at, metadata) "
                    "VALUES (1, 'COMPLETED', :cutover, :cutoff, now(), '{}'::jsonb)"
                ),
                {
                    "cutover": datetime(2026, 7, 1, tzinfo=UTC),
                    "cutoff": datetime(2026, 6, 1, tzinfo=UTC),
                },
            )
            session.commit()

    def test_an_out_of_baseline_page_still_advances_the_position(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        self.freeze_baseline(session_factory)
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert stored_numbers(db, CHANGE_TABLE) == set()
        assert get_watermark(db, source_table=CHANGE_TABLE) == datetime(
            2026, 8, 19, 12, 6, tzinfo=UTC
        )
        assert cursor_sys_id(db, CHANGE_TABLE) == D

    def test_the_next_cycle_reads_nothing_instead_of_the_same_rows_again(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The loop, checked from the outside: the second run costs no rows."""
        self.freeze_baseline(session_factory)
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        service = make_service(Instance(crowded_corpus()), session_factory, sync_schema)
        service.sync_all(datasets=[LogicalDataset.CHANGES])

        second = Instance(crowded_corpus())
        make_service(second, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert second.rows_served(CHANGE_TABLE) == 0


class TestNoBaselineStillFailsClosed:
    def test_a_dataset_with_no_watermark_refuses_to_guess(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Unchanged from Phase 05, and still the right refusal.

        "Now" would skip every record since the last real sync; the epoch would
        re-read the instance. The historical import establishes a baseline.
        """
        instance = Instance(crowded_corpus())

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == "failed"
        assert "historical import" in (result.tables[0].error_summary or "")
        assert instance.requests == []
        assert stored_numbers(db, CHANGE_TABLE) == set()


class TestServiceNowStaysReadOnly:
    def test_the_whole_walk_is_gets(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        instance = Instance(crowded_corpus())

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert instance.methods == {"GET"}


class TestALateRowInASecondAlreadyWalked:
    """CV-15.7-CP-001: the second the run was reading is not closed yet.

    `sys_updated_on` has one-second resolution, so a row written at 12:05:00.9
    and a row written at 12:05:00.1 carry the same value. A cycle that reads
    the source *during* second T sees whichever of them has landed, and the rest
    arrive afterwards carrying that same T.

    An exact cursor `(T, ffff)` says "every row at T up to ffff is done". That
    claim is only true if T can no longer gain members. While T is still the
    current second at the source it can, and a late row whose `sys_id` sorts
    *below* ffff then sits behind the cursor for ever: the boundary query asks
    for `sys_id > ffff` and the forward query asks for `> T`, so nothing ever
    looks at it again.

    Nothing about the next run looks unhealthy - it reports success, zero rows,
    and a cursor that keeps moving.
    """

    #: The second the first cycle reads inside, and the row it finds there.
    OPEN_SECOND = "2026-08-19 12:05:00"
    EARLY = sys_id("f")
    #: Written a fraction of a second later, and therefore *lower* in the
    #: tie-break order than the row already committed.
    LATE = sys_id("a")

    def cycle(
        self,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        corpus: list[dict[str, Any]],
        now: datetime,
    ) -> Instance:
        """One full cycle from a fresh service, as a restart would run it."""
        instance = Instance({CHANGE_TABLE: corpus})
        make_service(instance, session_factory, sync_schema, now=now).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )
        return instance

    def test_a_late_lower_sys_id_row_is_not_skipped(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        # Cycle 1 runs while 12:05:00 is still the second the source is
        # writing into: `sync_to` falls part-way through it.
        early = change_record("f", updated=self.OPEN_SECOND, number="CHG-EARLY")
        self.cycle(
            session_factory,
            sync_schema,
            [early],
            now=datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC),
        )
        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-EARLY"}

        # The rest of that second lands after the run read it.
        late = change_record("a", updated=self.OPEN_SECOND, number="CHG-LATE")

        # Cycle 2, well past the second, from a fresh service and session.
        self.cycle(
            session_factory,
            sync_schema,
            [early, late],
            now=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        )

        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-EARLY", "CHG-LATE"}

    def test_a_late_higher_sys_id_row_is_not_skipped(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The direction that already worked, kept working."""
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        early = change_record("a", updated=self.OPEN_SECOND, number="CHG-EARLY")
        self.cycle(
            session_factory,
            sync_schema,
            [early],
            now=datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC),
        )

        late = change_record("f", updated=self.OPEN_SECOND, number="CHG-LATE")
        self.cycle(
            session_factory,
            sync_schema,
            [early, late],
            now=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        )

        assert stored_numbers(db, CHANGE_TABLE) == {"CHG-EARLY", "CHG-LATE"}

    def test_the_open_second_is_never_exactified(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The invariant, stated directly.

        A cursor may only name a row inside a second that can no longer gain
        members. While the run's own upper bound falls inside second T, T is
        open, and the position that survives the run has to be the second
        itself - not a row in it.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        self.cycle(
            session_factory,
            sync_schema,
            [change_record("f", updated=self.OPEN_SECOND, number="CHG-EARLY")],
            now=datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC),
        )

        assert cursor_sys_id(db, CHANGE_TABLE) is None

    def test_the_replay_writes_each_row_once(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Replaying an open second must not duplicate what it already held.

        The conservative boundary buys safety by re-reading; the upsert on
        `sys_id` is what makes that free. Counted as rows, not as a set of
        numbers, because a duplicate would satisfy the set.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        early = change_record("f", updated=self.OPEN_SECOND, number="CHG-EARLY")

        self.cycle(
            session_factory,
            sync_schema,
            [early],
            now=datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC),
        )
        late = change_record("a", updated=self.OPEN_SECOND, number="CHG-LATE")
        self.cycle(
            session_factory,
            sync_schema,
            [early, late],
            now=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        )
        # A third cycle over unchanged data: nothing new, nothing doubled.
        self.cycle(
            session_factory,
            sync_schema,
            [early, late],
            now=datetime(2026, 8, 19, 12, 31, tzinfo=UTC),
        )

        db.expire_all()
        rows = db.execute(text("SELECT count(*) FROM change_request")).scalar_one()
        assert rows == 2

    def test_the_next_cycle_re_reads_the_open_second_whole(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The production query, asserted as the instance receives it.

        An inexact boundary is read with `>=`, which is what puts the whole of
        the unsealed second back in range - including ids below the one already
        committed.
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)
        early = change_record("f", updated=self.OPEN_SECOND, number="CHG-EARLY")
        self.cycle(
            session_factory,
            sync_schema,
            [early],
            now=datetime(2026, 8, 19, 12, 5, 0, 400000, tzinfo=UTC),
        )

        second = self.cycle(
            session_factory,
            sync_schema,
            [early],
            now=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        )

        first_query = second.requests[0].url.params.get("sysparm_query")
        assert first_query == (
            "sys_updated_on>=2026-08-19 12:05:00"
            "^sys_updated_on<=2026-08-19 12:30:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )
        # Never the narrowing form, which is what lost the row.
        assert "sys_id>" not in first_query

    def test_a_closed_second_closes_the_window(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """And the conservative case does not become the only case.

        Once the run's upper bound is safely past T, T is closed, its membership is fixed, and
        the window is closed with it: the position is the newest closed second of the window,
        which is what keeps a quiet dataset from re-reading the same second for ever (an exact
        row would be handed back by every read that reaches back by the overlap).
        """
        place_cursor(session_factory, CHANGE_TABLE, BASE)

        self.cycle(
            session_factory,
            sync_schema,
            [change_record("f", updated=self.OPEN_SECOND, number="CHG-EARLY")],
            now=datetime(2026, 8, 19, 12, 30, tzinfo=UTC),
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == CLOSED
        assert cursor_sys_id(db, CHANGE_TABLE) is None
