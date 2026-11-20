"""Incremental synchronisation against real PostgreSQL with a mocked source.

No live ServiceNow instance is required: the HTTP layer is a mock transport.
The database is real, because everything under test here - watermark handoff,
idempotent upsert, transition uniqueness, the advisory lock - is database
behaviour that SQLite would either fake or fail to express.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.change_analysis import DEFAULT_CHANGE_TYPE
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.locking import SERVICENOW_SYNC_LOCK_KEY, servicenow_sync_lock
from app.services.sync.results import (
    STATUS_ALREADY_RUNNING,
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_SKIPPED,
    STATUS_SUCCEEDED,
)
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import get_watermark, set_watermark

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"
INCIDENT_TABLE = "incident"

#: The baseline every test resumes from. Deliberately not "now": the whole
#: point is that the window comes from here rather than from the clock.
WATERMARK = datetime(2026, 8, 19, 12, 0, 0, tzinfo=UTC)
SYNC_TO = datetime(2026, 8, 19, 12, 30, 0, tzinfo=UTC)
OVERLAP_SECONDS = 300

#: The newest closed second of a window that ends at SYNC_TO: the second SYNC_TO falls in and the
#: one-second clock-skew allowance stay open (`closed_through`). A table whose window was read to
#: its end is left here, whatever its rows were - a position describes what the source has said,
#: and it said nothing more was written into the seconds before this one.
CLOSED = datetime(2026, 8, 19, 12, 29, 58, tzinfo=UTC)


def minutes_after(stamp: str, minutes: int = 5) -> datetime:
    """The moment of a cycle that runs a little after the row stamped ``stamp``."""
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC) + timedelta(
        minutes=minutes
    )


#: The second a fixture record sits in. Seeding the watermark here gives a
#: cursor that names that second without a tie-breaker, which is what makes
#: the boundary re-read - the migrated shape, and the only replay left.
RECORD_MOMENT = datetime(2026, 8, 19, 12, 1, 0, tzinfo=UTC)


def sys_id(seed: str) -> str:
    return seed * (32 // len(seed)) + seed[: 32 % len(seed)]


def change_record(
    seed: str,
    *,
    updated: str,
    number: str,
    u_state: str = "-1",
    u_duration: str = "",
    start_date: str = "2026-01-05 09:00:00",
) -> dict[str, Any]:
    """A raw ServiceNow payload in the exact shape the instance returns."""
    return {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": number,
        "u_state": u_state,
        "active": "true",
        "short_description": "fake activity",
        "description": "",
        "assignment_group": {"link": "https://x.invalid/g/1", "value": sys_id("b")},
        "assigned_to": "",
        "start_date": start_date,
        "end_date": "2026-01-05 17:00:00",
        "u_duration": u_duration,
        "business_service": "",
        "company": "",
        "type": "normal",
    }


def incident_record(seed: str, *, updated: str, number: str) -> dict[str, Any]:
    return {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-01-01 08:00:00",
        "number": number,
        "u_state": "1",
        "active": "true",
        "short_description": "fake incident",
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "caller_id": "",
        "business_service": "",
        "company": "",
        "opened_at": "2026-01-05 09:00:00",
        "resolved_at": "",
        "priority": "3",
        "impact": "3",
        "urgency": "3",
        "comments": "",
        "work_notes": "",
    }


@pytest.fixture
def sync_schema(discovery: dict[str, Any]):
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    """The sync commits, so state is cleaned around each test."""

    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM change_state_history"))
            connection.execute(text("DELETE FROM source_records"))
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM source_imports"))
            for table in ("change_request", "incident", "problem", "sc_req_item"):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


def raw_value(value: Any) -> str:
    """The side of a field ServiceNow filters and orders on.

    A table read with ``sysparm_display_value=all`` returns each field as
    ``{"value": ..., "display_value": ...}``, and the instance still compares
    the raw ``value``. `change_request` is read that way, so without this a
    boundary would be compared against the string form of a dictionary and
    match nothing - which is exactly what happened the first time this double
    started honouring the query instead of serving pages by offset.
    """
    if isinstance(value, dict):
        return str(value.get("value", ""))
    return "" if value is None else str(value)


class PagedInstance:
    """A table the sync can walk by position, and a record of every request.

    Phase 15.7 made this model the instance rather than the transport. The
    previous version served pre-cut pages by ``sysparm_offset``, which was
    faithful to how the sync used to page and is now actively misleading: the
    sync asks for "everything after this row" and offset means nothing to that
    question, so an offset-shaped double would return page one for ever.

    So the constructor still takes pages - every call site reads better for it -
    and they are flattened into one corpus per table, sorted the way ServiceNow
    sorts, and served back through the same boundary the encoded query states.
    That is what makes these tests able to fail: a boundary bug in the sync now
    produces a wrong answer here rather than being absorbed by a double that
    ignored the query.
    """

    def __init__(self, pages: dict[str, list[list[dict[str, Any]]]]) -> None:
        self.corpus: dict[str, list[dict[str, Any]]] = {
            table: sorted(
                (record for page in table_pages for record in page),
                # `.get`, because some cases deliberately serve a record with a
                # field missing: schema drift is the sync's to detect loudly,
                # and a double that crashed first would hide the behaviour
                # under test.
                key=lambda record: (
                    raw_value(record.get("sys_updated_on")),
                    raw_value(record.get("sys_id")),
                ),
            )
            for table, table_pages in pages.items()
        }
        self.requests: list[httpx.Request] = []
        #: (table, request index) -> HTTP status to return instead of data.
        self.fail_on: dict[tuple[str, int], int] = {}
        self._seen: dict[str, int] = {}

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
        result = self._select(table, query)[:limit]
        return httpx.Response(
            200,
            content=json.dumps({"result": result}).encode(),
            headers={"Content-Type": "application/json"},
        )

    def _select(self, table: str, query: str) -> list[dict[str, Any]]:
        """The rows the encoded query names, in the instance's order.

        A record with no ``sys_updated_on`` cannot be placed in that order, so
        it is served unconditionally rather than filtered away. Schema drift is
        the sync's to detect loudly, and a double that quietly dropped the
        malformed row would be testing itself.
        """
        rows = self.corpus.get(table, [])
        undated = [row for row in rows if "sys_updated_on" not in row]
        rows = [row for row in rows if "sys_updated_on" in row]

        # ``^NQ`` starts a new query: the answer is the union of its branches, each an ordinary
        # conjunction. The corpus is in the instance's order, so filtering it keeps that order.
        branches = [
            [part for part in branch.split("^") if part and not part.startswith("ORDERBY")]
            for branch in query.split("^NQ")
        ]
        if not any(branches):
            raise AssertionError(f"unrecognised encoded query: {query!r}")
        return undated + [
            row
            for row in rows
            if any(all(self._holds(row, clause) for clause in parts) for parts in branches)
        ]

    @staticmethod
    def _holds(row: dict[str, Any], clause: str) -> bool:
        for operator in (">=", "<=", ">", "<", "="):
            if operator in clause:
                field, value = clause.split(operator, 1)
                actual = raw_value(row.get(field))
                return {
                    ">=": actual >= value,
                    "<=": actual <= value,
                    ">": actual > value,
                    "<": actual < value,
                    "=": actual == value,
                }[operator]
        raise AssertionError(f"unrecognised clause: {clause!r}")

    def queries_for(self, table: str) -> list[str]:
        return [
            request.url.params.get("sysparm_query", "")
            for request in self.requests
            if request.url.path.endswith(f"/{table}")
        ]

    @property
    def methods(self) -> set[str]:
        return {request.method for request in self.requests}


def make_service(
    instance: PagedInstance,
    session_factory: sessionmaker[Session],
    sync_schema: Any,
    *,
    engine: Engine | None = None,
    page_size: int = 2,
    now: datetime = SYNC_TO,
    overlap_seconds: int = OVERLAP_SECONDS,
) -> ServiceNowSyncService:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    client = ServiceNowClient(
        config, transport=httpx.MockTransport(instance), sleep=lambda _s: None
    )
    return ServiceNowSyncService(
        client,
        session_factory,
        sync_schema,
        engine=engine,
        page_size=page_size,
        overlap_seconds=overlap_seconds,
        clock=lambda: now,
    )


def seed_watermark(
    session_factory: sessionmaker[Session],
    *tables: str,
    moment: datetime = WATERMARK,
    sys_id_value: str | None = None,
) -> None:
    """Put the cursor exactly here, tie-breaker included.

    Written straight to the row rather than through `set_cursor`, which
    refuses to move backwards - correct for the sync, useless for a fixture
    that needs to place a starting position anywhere it likes.

    The tie-breaker defaults to `NULL`, which is the shape a fresh baseline and
    a migrated pre-15.7 watermark both have: the second is a boundary that has
    not been drained.
    """
    with session_factory() as session:
        for table in tables:
            set_watermark(session, source_table=table, watermark=moment)
            session.execute(
                text(
                    "UPDATE sync_state SET last_successful_watermark = :m, "
                    "watermark_sys_id = :s WHERE source_table = :t"
                ),
                {"m": moment, "s": sys_id_value, "t": table},
            )
        session.commit()


def cursor_sys_id(db: Session, table: str) -> str | None:
    """The tie-breaker half of the persisted position."""
    db.expire_all()
    return db.execute(
        text("SELECT watermark_sys_id FROM sync_state WHERE source_table = :t"),
        {"t": table},
    ).scalar_one_or_none()


def by_status(result: Any) -> dict[str, str]:
    """Table status keyed by source table, for multi-dataset cycles."""
    return {table.source_table: table.status for table in result.tables}


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


def stored_state(db: Session, seed: str) -> int | None:
    return db.execute(
        text("SELECT u_state FROM change_request WHERE sys_id = :sys_id"),
        {"sys_id": sys_id(seed)},
    ).scalar_one()


class TestWindowResolution:
    def test_the_query_starts_at_the_watermark_minus_the_overlap(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]]})
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES])

        table = result.tables[0]
        assert table.watermark_from == WATERMARK
        assert table.query_from == WATERMARK - timedelta(seconds=OVERLAP_SECONDS)
        assert instance.queries_for(CHANGE_TABLE) == [
            "sys_updated_on>=2026-08-19 11:55:00"
            "^sys_updated_on<=2026-08-19 12:30:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        ]

    def test_a_long_outage_is_covered_in_one_cycle(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The regression the watermark design exists to prevent.

        The process was down for six hours. A ``now - 30 minutes`` window
        would start at 17:30 and abandon everything between; the watermark
        window still starts at 11:55.
        """
        much_later = WATERMARK + timedelta(hours=6)
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]]})
        service = make_service(instance, session_factory, sync_schema, now=much_later)

        service.sync_all(datasets=[LogicalDataset.CHANGES])

        query = instance.queries_for(CHANGE_TABLE)[0]
        assert query.startswith("sys_updated_on>=2026-08-19 11:55:00")
        assert "sys_updated_on<=2026-08-19 18:00:00" in query

    def test_every_table_shares_one_upper_boundary(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        # A per-table "now" would make the cycle describe a smear rather than
        # one moment, and two tables could disagree about what was current.
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]], INCIDENT_TABLE: [[]]})
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert {table.sync_to for table in result.tables} == {SYNC_TO}
        for table_name in (CHANGE_TABLE, INCIDENT_TABLE):
            assert "sys_updated_on<=2026-08-19 12:30:00" in instance.queries_for(table_name)[0]

    def test_a_table_without_a_watermark_fails_instead_of_defaulting(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """Neither "now" nor the epoch is an acceptable fallback.

        "Now" would silently skip everything since the last real sync; the
        epoch would re-read the entire instance. Both hide the real problem,
        which is that the historical import never ran for this table.
        """
        instance = PagedInstance({CHANGE_TABLE: [[]]})
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.status == STATUS_FAILED
        assert "initial_servicenow_import" in (result.tables[0].error_summary or "")
        # Nothing was requested from the source at all.
        assert instance.requests == []


class TestWatermarkHandoff:
    def test_a_successful_table_advances_to_the_newest_closed_second_of_its_window(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """A window read to its end is closed: the position is the second the source stopped at.

        Not the row it ended on - that would make a quiet table answer every round with the rows
        it already holds - and not the time the run started: ``SYNC_TO`` itself may still gain
        rows, so the position stops at the newest second before it.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:10:00", number="CHG1")]]}
        )
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].watermark_advanced_to == CLOSED
        assert get_watermark(db, source_table=CHANGE_TABLE) == CLOSED
        # A closed second names no row: the next read reaches back by the overlap from it.
        assert cursor_sys_id(db, CHANGE_TABLE) is None

    def test_the_watermark_is_never_the_cycles_upper_bound(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Phase 15.7 stopped it advancing to the cycle's upper bound, and that still holds.

        A run that reached 12:01 and recorded 12:30 claimed that everything up to half past had
        been processed, on the strength of the clock rather than the data. The position is now
        written down page by page, as far as the rows really read; only a walk that reached the
        end of its window closes it, and only to the newest *closed* second - the second the upper
        bound falls in, and the clock-skew allowance, stay open.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        )

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == CLOSED
        assert get_watermark(db, source_table=CHANGE_TABLE) != SYNC_TO

    def test_an_empty_window_closes_it_so_the_next_one_is_empty_too(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Nothing changed: the position moves to the closed second, and the next window is bare.

        Left where it was, a quiet table's window would start at its old newest row for ever and
        every round would hand that row back (counted unchanged, but a non-empty answer to the
        same question asked of an idle source). The source said nothing was written into the
        window, so the window is closed.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]]})

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == CLOSED

    def test_a_quiet_table_asks_for_nothing_it_already_holds(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The owner's check: fetch a round's URL after a round and nothing has changed - empty.

        The row was edited long before the first round, which read it. The second round's window
        starts a few minutes before the first one's close, not at the row, so the instance has
        nothing to answer.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:10:00", number="CHG1")]]}
        first = make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )
        assert first.tables[0].counts.seen == 1

        later = PagedInstance(pages)
        second = make_service(
            later, session_factory, sync_schema, now=SYNC_TO + timedelta(hours=1)
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert second.tables[0].counts.seen == 0
        assert "sys_updated_on>=2026-08-19 12:24:58" in later.queries_for(CHANGE_TABLE)[0]

    def test_a_failed_page_keeps_the_pages_that_committed(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Per-page advancement, which the position makes safe.

        Under the old clock-reading watermark this was impossible: advancing
        per page meant claiming the window was processed up to the cycle bound,
        so the rows on the failed page became unreachable. A position claims
        only what it names, so the committed pages keep their progress and
        everything after the boundary is still owed.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [
                        change_record("1", updated="2026-08-19 12:01:00", number="CHG1"),
                        change_record("2", updated="2026-08-19 12:02:00", number="CHG2"),
                    ],
                    [
                        change_record("3", updated="2026-08-19 12:03:00", number="CHG3"),
                        change_record("4", updated="2026-08-19 12:04:00", number="CHG4"),
                    ],
                ]
            }
        )
        instance.fail_on[(CHANGE_TABLE, 1)] = 500
        service = make_service(instance, session_factory, sync_schema, page_size=2)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].status == STATUS_FAILED
        assert count(db, CHANGE_TABLE) == 2  # page one committed
        # And its position with it, so page two is re-read and pages one is not.
        assert get_watermark(db, source_table=CHANGE_TABLE) == datetime(
            2026, 8, 19, 12, 2, tzinfo=UTC
        )
        assert cursor_sys_id(db, CHANGE_TABLE) == sys_id("2")

    def test_the_retry_after_a_failure_is_idempotent(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        pages = {
            CHANGE_TABLE: [
                [
                    change_record("1", updated="2026-08-19 12:01:00", number="CHG1"),
                    change_record("2", updated="2026-08-19 12:02:00", number="CHG2"),
                ],
                [change_record("3", updated="2026-08-19 12:03:00", number="CHG3")],
            ]
        }
        failing = PagedInstance(pages)
        failing.fail_on[(CHANGE_TABLE, 1)] = 500
        make_service(failing, session_factory, sync_schema, page_size=2).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        recovered = make_service(
            PagedInstance(pages), session_factory, sync_schema, page_size=2
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert recovered.status == STATUS_SUCCEEDED
        assert count(db, CHANGE_TABLE) == 3  # re-read rows did not duplicate
        # The retry resumed from where the first run committed rather than replaying it, and
        # having read the window to its end it closed it.
        assert get_watermark(db, source_table=CHANGE_TABLE) == CLOSED
        assert cursor_sys_id(db, CHANGE_TABLE) is None

    def test_the_watermark_never_moves_backwards(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        ahead = SYNC_TO + timedelta(hours=1)
        seed_watermark(session_factory, CHANGE_TABLE, moment=ahead)
        instance = PagedInstance({CHANGE_TABLE: [[]]})

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == ahead


class TestRecordClassification:
    def test_new_records_are_counted_as_inserted(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [
                        change_record("1", updated="2026-08-19 12:01:00", number="CHG1"),
                        change_record("2", updated="2026-08-19 12:02:00", number="CHG2"),
                    ]
                ]
            }
        )

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        counts = result.tables[0].counts
        assert (counts.seen, counts.inserted, counts.updated, counts.unchanged) == (2, 2, 0, 0)
        assert count(db, "source_records") == 2

    def test_a_replayed_boundary_row_is_unchanged_not_updated(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """A re-read row must not be counted as a write.

        Counting them as updates would make every run look busy and hide a
        genuine change in write volume.

        The replay is driven from a cursor with no tie-breaker - the shape a
        pre-15.7 watermark migrates into - because that is where re-reading
        still happens by design: the second is a boundary whose members cannot
        be told apart, so it is read whole exactly once and then becomes exact.
        """
        seed_watermark(session_factory, CHANGE_TABLE, moment=RECORD_MOMENT)
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        first = make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )
        assert first.tables[0].counts.seen == 1

        # Put the cursor back to the inexact shape and read again.
        seed_watermark(session_factory, CHANGE_TABLE, moment=RECORD_MOMENT)
        second = make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        counts = second.tables[0].counts
        assert (counts.seen, counts.inserted, counts.updated, counts.unchanged) == (1, 0, 0, 1)

    def test_an_exact_cursor_still_reads_the_overlap_and_absorbs_it_as_unchanged(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """An exact position says which rows were read, not that nothing can appear behind it.

        Phase 15.7 stopped re-reading the overlap once a position was exact, on the argument that
        there is no edge left to protect. A row that becomes visible late, at or before the
        position, is that edge (see the next test). So the second run reads the overlap again; the
        row it already holds is unchanged - not a write, not a duplicate.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        # Stamped inside the last five minutes of the first window - the part the overlap re-reads.
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:27:00", number="CHG1")]]}
        make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        second = make_service(
            PagedInstance(pages), session_factory, sync_schema, now=SYNC_TO + timedelta(minutes=1)
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        counts = second.tables[0].counts
        assert (counts.seen, counts.inserted, counts.updated, counts.unchanged) == (1, 0, 0, 1)
        assert count(db, "change_request") == 1

    def test_with_no_overlap_an_exact_cursor_asks_only_for_what_follows_the_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        make_service(
            PagedInstance(pages), session_factory, sync_schema, overlap_seconds=0
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        second = make_service(
            PagedInstance(pages), session_factory, sync_schema, overlap_seconds=0
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        counts = second.tables[0].counts
        assert (counts.seen, counts.inserted, counts.updated, counts.unchanged) == (0, 0, 0, 0)

    def test_a_row_that_becomes_visible_late_behind_the_cursor_is_recovered(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The counterexample: a transaction commits after the sync read its second.

        The first run stores the exact position ``(12:01:00, id of row 2)``. Another row stamped
        in the same second, with a lower id, becomes visible afterwards. A query for what follows
        the position strictly never asks for it - it is behind the cursor the moment it appears -
        and before the overlap was applied to exact positions it was lost for good.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        first_pages = {
            CHANGE_TABLE: [[change_record("2", updated="2026-08-19 12:27:00", number="CHG2")]]
        }
        make_service(PagedInstance(first_pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        late_pages = {
            CHANGE_TABLE: [
                [
                    change_record("2", updated="2026-08-19 12:27:00", number="CHG2"),
                    change_record("1", updated="2026-08-19 12:27:00", number="CHG1"),
                ]
            ]
        }
        second = make_service(
            PagedInstance(late_pages),
            session_factory,
            sync_schema,
            now=SYNC_TO + timedelta(minutes=1),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        counts = second.tables[0].counts
        assert (counts.inserted, counts.unchanged) == (1, 1)
        assert count(db, "change_request") == 2

    def test_an_advanced_source_version_is_counted_as_updated(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        second = make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1", updated="2026-08-19 12:40:00", number="CHG1", u_state="-2"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
            now=SYNC_TO + timedelta(minutes=15),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert second.tables[0].counts.updated == 1
        assert stored_state(db, "1") == -2

    def test_an_older_version_is_ignored_rather_than_written(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Writing it would move the mirror backwards.

        Worse, it would record a reversed state transition that never
        happened in ServiceNow.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1", updated="2026-08-19 12:20:00", number="CHG1", u_state="-2"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        # Re-reading a second the sync has already passed is what a migrated
        # cursor does, so the boundary is put back before the stale payload is
        # served. An exact cursor would - correctly - never ask for it again.
        seed_watermark(
            session_factory, CHANGE_TABLE, moment=datetime(2026, 8, 19, 12, 5, tzinfo=UTC)
        )
        stale_cycle = make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1", updated="2026-08-19 12:05:00", number="CHG1", u_state="-1"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert stale_cycle.tables[0].counts.stale == 1
        assert stale_cycle.tables[0].counts.updated == 0
        assert stored_state(db, "1") == -2
        assert count(db, "change_state_history") == 0

    def test_the_classification_column_survives_a_resync(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """`db_change_type` belongs to Phase 07 and is never a source column.

        The timing `*_db` columns are different: Phase 06 owns them and
        rewrites them from observed history on every accepted update. This
        test guards the columns the sync must not touch at all.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        with session_factory() as session:
            session.execute(
                text("UPDATE change_request SET db_change_type = 'תחזוקה' WHERE sys_id = :sys_id"),
                {"sys_id": sys_id("1")},
            )
            session.commit()

        make_service(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:25:00", number="CHG1")]]}
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        stored = db.execute(
            text("SELECT db_change_type FROM change_request WHERE sys_id = :sys_id"),
            {"sys_id": sys_id("1")},
        ).scalar_one()
        assert stored == "תחזוקה"


class TestStateTransitions:
    def test_a_state_change_is_recorded(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1", updated="2026-08-19 12:01:00", number="CHG1", u_state="-1"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        second = make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1", updated="2026-08-19 12:40:00", number="CHG1", u_state="-2"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
            now=SYNC_TO + timedelta(minutes=15),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert second.tables[0].transitions_recorded == 1
        row = db.execute(
            text(
                "SELECT previous_state, new_state, source_sys_updated_on, sync_run_id "
                "FROM change_state_history"
            )
        ).one()
        assert (row.previous_state, row.new_state) == (-1, -2)
        assert row.source_sys_updated_on == datetime(2026, 8, 19, 12, 40, tzinfo=UTC)
        assert row.sync_run_id is not None

    def test_a_first_observation_invents_no_transition(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        # The previous state is genuinely unknown. "NULL -> -1" would be a
        # fabricated observation of a change CloudVision never saw.
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert count(db, "change_state_history") == 0

    def test_replaying_the_same_transition_does_not_duplicate_it(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        first = {
            CHANGE_TABLE: [
                [change_record("1", updated="2026-08-19 12:01:00", number="CHG1", u_state="-1")]
            ]
        }
        second = {
            CHANGE_TABLE: [
                [change_record("1", updated="2026-08-19 12:40:00", number="CHG1", u_state="-2")]
            ]
        }
        for pages, now in (
            (first, SYNC_TO),
            (second, SYNC_TO + timedelta(minutes=15)),
            (second, SYNC_TO + timedelta(minutes=15)),
            (second, SYNC_TO + timedelta(minutes=16)),
        ):
            make_service(PagedInstance(pages), session_factory, sync_schema, now=now).sync_all(
                datasets=[LogicalDataset.CHANGES]
            )

        assert count(db, "change_state_history") == 1

    def test_successive_states_each_produce_one_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        for updated, u_state in (
            ("2026-08-19 12:01:00", "-1"),
            ("2026-08-19 12:10:00", "-2"),
            ("2026-08-19 12:20:00", "3"),
        ):
            make_service(
                PagedInstance(
                    {
                        CHANGE_TABLE: [
                            [change_record("1", updated=updated, number="CHG1", u_state=u_state)]
                        ]
                    }
                ),
                session_factory,
                sync_schema,
                now=minutes_after(updated),
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        rows = db.execute(
            text(
                "SELECT previous_state, new_state FROM change_state_history "
                "ORDER BY source_sys_updated_on"
            )
        ).all()
        assert [(row.previous_state, row.new_state) for row in rows] == [(-1, -2), (-2, 3)]

    def test_an_update_that_leaves_the_state_alone_records_nothing(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        for updated in ("2026-08-19 12:01:00", "2026-08-19 12:20:00"):
            make_service(
                PagedInstance(
                    {CHANGE_TABLE: [[change_record("1", updated=updated, number="CHG1")]]}
                ),
                session_factory,
                sync_schema,
                now=minutes_after(updated),
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert count(db, "change_state_history") == 0

    def test_a_state_transition_does_not_move_the_classification(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """A state transition drives timing, never a reclassification.

        Under ChangeForge the sync does write `db_change_type` once - the live
        default, at activation - because eligibility is a property of the
        record rather than of whether a model answered. What it must never do
        is *move* that value for a lifecycle event: a change entering Implement
        is not a change of what it is for.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        for updated, u_state in (("2026-08-19 12:01:00", "-1"), ("2026-08-19 12:20:00", "3")):
            make_service(
                PagedInstance(
                    {
                        CHANGE_TABLE: [
                            [change_record("1", updated=updated, number="CHG1", u_state=u_state)]
                        ]
                    }
                ),
                session_factory,
                sync_schema,
                now=minutes_after(updated),
            ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert (
            db.execute(
                text("SELECT db_change_type FROM change_request WHERE sys_id = :sys_id"),
                {"sys_id": sys_id("1")},
            ).scalar_one()
            == DEFAULT_CHANGE_TYPE
        )


class TestFailureIsolation:
    def test_one_broken_table_does_not_stop_the_others(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance(
            {
                CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]],
                INCIDENT_TABLE: [
                    [incident_record("2", updated="2026-08-19 12:02:00", number="INC1")]
                ],
            }
        )
        instance.fail_on[(CHANGE_TABLE, 0)] = 404
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert result.status == STATUS_PARTIAL
        by_table = {table.source_table: table for table in result.tables}
        assert by_table[CHANGE_TABLE].status == STATUS_FAILED
        assert by_table[INCIDENT_TABLE].status == STATUS_SUCCEEDED
        assert get_watermark(db, source_table=CHANGE_TABLE) == WATERMARK
        # The incident table read its window to the end and closed it; the failing change table
        # did not move at all. Two datasets, two positions - a failure closes nothing.
        assert get_watermark(db, source_table=INCIDENT_TABLE) == CLOSED

    def test_a_rejected_credential_stops_the_whole_cycle(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Every remaining table would be rejected identically.

        Continuing would add nothing and would keep hammering an account that
        may be one attempt away from being locked.
        """
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]], INCIDENT_TABLE: [[]]})
        instance.fail_on[(CHANGE_TABLE, 0)] = 401
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert result.status == STATUS_FAILED
        statuses = {table.source_table: table.status for table in result.tables}
        assert statuses == {CHANGE_TABLE: STATUS_FAILED, INCIDENT_TABLE: STATUS_SKIPPED}
        # The second table was never contacted.
        assert instance.queries_for(INCIDENT_TABLE) == []
        assert get_watermark(db, source_table=INCIDENT_TABLE) == WATERMARK

    def test_throttling_stops_the_cycle_rather_than_pressing_on(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]], INCIDENT_TABLE: [[]]})
        instance.fail_on[(CHANGE_TABLE, 0)] = 429
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert result.status == STATUS_FAILED
        assert instance.queries_for(INCIDENT_TABLE) == []

    def test_a_forbidden_table_does_not_abort_the_cycle(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        # Read access is granted per table, so 403 is table-specific.
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]], INCIDENT_TABLE: [[]]})
        instance.fail_on[(CHANGE_TABLE, 0)] = 403
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert result.status == STATUS_PARTIAL
        # The incident window held nothing and was read to its end, so it is closed; the
        # forbidden table's position did not move.
        assert get_watermark(db, source_table=INCIDENT_TABLE) == CLOSED
        assert get_watermark(db, source_table=CHANGE_TABLE) == WATERMARK
        assert by_status(result)[INCIDENT_TABLE] == STATUS_SUCCEEDED

    def test_schema_drift_fails_the_table_loudly(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """A response missing sys_updated_on cannot be classified at all."""
        seed_watermark(session_factory, CHANGE_TABLE)
        broken = change_record("1", updated="2026-08-19 12:01:00", number="CHG1")
        del broken["sys_updated_on"]
        instance = PagedInstance({CHANGE_TABLE: [[broken]]})

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert result.tables[0].status == STATUS_FAILED
        assert "servicenow_discover" in (result.tables[0].error_summary or "")
        assert count(db, CHANGE_TABLE) == 0
        assert get_watermark(db, source_table=CHANGE_TABLE) == WATERMARK


class TestAuditTrail:
    def test_a_cycle_records_a_parent_run_and_one_child_per_table(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance(
            {
                CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]],
                INCIDENT_TABLE: [[]],
            }
        )

        result = make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        rows = db.execute(
            text(
                "SELECT source_table, status, parent_run_id, run_type, "
                "watermark_from, watermark_to, records_seen "
                "FROM sync_runs ORDER BY id"
            )
        ).all()
        assert rows[0].source_table is None
        assert rows[0].run_type == "incremental_sync"
        assert rows[0].status == STATUS_SUCCEEDED
        assert rows[0].records_seen == 1
        children = rows[1:]
        assert len(children) == 2
        assert all(child.parent_run_id == result.run_id for child in children)
        assert all(child.watermark_from == WATERMARK for child in children)
        assert all(child.watermark_to == SYNC_TO for child in children)

    def test_the_recorded_query_is_the_one_that_was_sent(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]]})

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        recorded = db.execute(
            text("SELECT metadata->>'query' AS query FROM sync_runs WHERE source_table = :table"),
            {"table": CHANGE_TABLE},
        ).scalar_one()
        assert recorded == instance.queries_for(CHANGE_TABLE)[0]

    def test_the_source_is_only_ever_read(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE, INCIDENT_TABLE)
        instance = PagedInstance(
            {
                CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]],
                INCIDENT_TABLE: [
                    [incident_record("2", updated="2026-08-19 12:02:00", number="INC1")]
                ],
            }
        )

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS]
        )

        assert instance.methods == {"GET"}


class TestAdvisoryLock:
    def test_a_second_holder_is_refused_while_the_first_holds_it(
        self, schema_engine: Engine
    ) -> None:
        """Two connections, because a Python flag would only guard one process."""
        with servicenow_sync_lock(schema_engine) as first:
            assert first is True
            with servicenow_sync_lock(schema_engine) as second:
                assert second is False

    def test_the_lock_is_released_when_the_block_exits(self, schema_engine: Engine) -> None:
        with servicenow_sync_lock(schema_engine) as acquired:
            assert acquired is True
        with servicenow_sync_lock(schema_engine) as again:
            assert again is True

    def test_the_lock_is_released_even_when_the_cycle_raises(self, schema_engine: Engine) -> None:
        with (
            pytest.raises(RuntimeError, match="cycle exploded"),
            servicenow_sync_lock(schema_engine) as acquired,
        ):
            assert acquired is True
            raise RuntimeError("cycle exploded")

        with servicenow_sync_lock(schema_engine) as again:
            assert again is True

    def test_the_lock_key_is_the_shared_constant(self, schema_engine: Engine) -> None:
        with servicenow_sync_lock(schema_engine):
            held = schema_engine.connect()
            try:
                keys = held.execute(
                    text("SELECT objid, classid FROM pg_locks WHERE locktype = 'advisory'")
                ).all()
            finally:
                held.close()
        # The key is split across two 32-bit columns for a bigint advisory lock.
        expected_high = (SERVICENOW_SYNC_LOCK_KEY >> 32) & 0xFFFFFFFF
        expected_low = SERVICENOW_SYNC_LOCK_KEY & 0xFFFFFFFF
        assert (expected_low, expected_high) in [(row.objid, row.classid) for row in keys]

    def test_a_cycle_that_cannot_take_the_lock_does_nothing(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        db: Session,
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        )
        service = make_service(instance, session_factory, sync_schema, engine=schema_engine)

        with servicenow_sync_lock(schema_engine) as held:
            assert held is True
            result = service.run_cycle(datasets=[LogicalDataset.CHANGES])

        assert result.status == STATUS_ALREADY_RUNNING
        assert result.succeeded is True  # not a failure - another run is covering it
        assert instance.requests == []
        assert count(db, CHANGE_TABLE) == 0
        assert get_watermark(db, source_table=CHANGE_TABLE) == WATERMARK

    def test_a_dry_run_is_not_blocked_by_a_held_lock(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        db: Session,
    ) -> None:
        # It writes nothing, so it cannot conflict - and it is exactly the
        # diagnostic an operator reaches for while a cycle is stuck.
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        )
        service = make_service(instance, session_factory, sync_schema, engine=schema_engine)

        with servicenow_sync_lock(schema_engine):
            result = service.run_cycle(datasets=[LogicalDataset.CHANGES], dry_run=True)

        assert result.status == STATUS_SUCCEEDED
        assert result.dry_run is True
        assert count(db, CHANGE_TABLE) == 0
        assert count(db, "sync_runs") == 0


class TestTemporalConversionReuse:
    """The sync must reuse the Phase 04 converters, not reimplement them.

    A second parser is the classic way these two paths drift: the import
    would store a real INTERVAL while the sync quietly stored text, and the
    difference would only surface later, in Phase 06 arithmetic.
    """

    def test_the_sync_calls_the_phase_04_converter(self) -> None:
        from app.services.servicenow import conversion
        from app.services.sync import servicenow_sync as service_module

        assert service_module.convert_record is conversion.convert_record

    def test_the_sync_module_contains_no_parsing_of_its_own(self) -> None:
        import inspect

        from app.services.sync import servicenow_sync as service_module

        source = inspect.getsource(service_module)
        for primitive in ("strptime", "fromisoformat", "SERVICENOW_DATETIME_FORMAT"):
            assert primitive not in source, f"{primitive} suggests a duplicate parser"

    def test_a_glide_duration_is_stored_as_a_real_interval(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """1970-01-08 06:55:44 is an offset from the epoch, not a timestamp.

        Read literally it is a date in 1970; read correctly it is 7 days,
        6 hours, 55 minutes and 44 seconds.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1",
                                updated="2026-08-19 12:01:00",
                                number="CHG1",
                                u_duration="1970-01-08 06:55:44",
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        stored = db.execute(
            text("SELECT u_duration FROM change_request WHERE sys_id = :sys_id"),
            {"sys_id": sys_id("1")},
        ).scalar_one()
        assert stored == timedelta(days=7, hours=6, minutes=55, seconds=44)
        assert stored.total_seconds() == 629744

    def test_the_column_really_is_an_interval(self, db: Session) -> None:
        # The value assertion above would also pass against a text column
        # holding something Python happened to coerce; this pins the type.
        data_type = db.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name = 'change_request' AND column_name = 'u_duration'"
            )
        ).scalar_one()
        assert data_type == "interval"

    def test_a_glide_date_time_is_stored_as_utc_without_a_local_shift(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Raw ServiceNow timestamps are UTC - verified against the instance.

        APP_TIMEZONE is Asia/Jerusalem, so a local-time shift would move this
        by two or three hours and still look like a plausible timestamp.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record(
                                "1",
                                updated="2026-08-19 12:01:00",
                                number="CHG1",
                                start_date="2026-06-13 02:38:20",
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        row = db.execute(
            text(
                "SELECT start_date, "
                "to_char(start_date AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS utc_text "
                "FROM change_request WHERE sys_id = :sys_id"
            ),
            {"sys_id": sys_id("1")},
        ).one()

        assert row.start_date == datetime(2026, 6, 13, 2, 38, 20, tzinfo=UTC)
        # The wall clock stored in UTC is the raw value, unshifted.
        assert row.utc_text == "2026-06-13 02:38:20"

    def test_sys_updated_on_is_also_utc_aware(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        # The watermark comparison depends on this one being right.
        seed_watermark(session_factory, CHANGE_TABLE)
        make_service(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        stored = db.execute(
            text("SELECT sys_updated_on FROM change_request WHERE sys_id = :sys_id"),
            {"sys_id": sys_id("1")},
        ).scalar_one()
        assert stored == datetime(2026, 8, 19, 12, 1, 0, tzinfo=UTC)
        assert stored.utcoffset() == timedelta(0)


class TestAcceptedStateTransition:
    """The acceptance scenario: Implement (-1) to Closed (3), then a replay."""

    IMPLEMENT = "-1"
    CLOSED = "3"
    FIRST_SEEN = "2026-08-19 12:01:00"
    CLOSED_AT = "2026-08-19 12:20:00"

    def _cycle(
        self,
        session_factory: sessionmaker[Session],
        sync_schema: Any,
        *,
        updated: str,
        u_state: str,
    ) -> Any:
        return make_service(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [change_record("1", updated=updated, number="CHG1", u_state=u_state)]
                    ]
                }
            ),
            session_factory,
            sync_schema,
            # A cycle that runs a little after the row it reads, as a real one does.
            now=minutes_after(updated),
        ).sync_all(datasets=[LogicalDataset.CHANGES])

    def test_the_transition_is_recorded_exactly_once(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        self._cycle(session_factory, sync_schema, updated=self.FIRST_SEEN, u_state=self.IMPLEMENT)
        assert stored_state(db, "1") == -1
        assert count(db, "change_state_history") == 0  # first sighting invents nothing

        result = self._cycle(
            session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED
        )

        assert result.tables[0].counts.updated == 1
        assert result.tables[0].transitions_recorded == 1
        rows = db.execute(
            text(
                "SELECT previous_state, new_state, source_sys_updated_on FROM change_state_history"
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].previous_state == -1
        assert rows[0].new_state == 3
        assert rows[0].source_sys_updated_on == datetime(2026, 8, 19, 12, 20, 0, tzinfo=UTC)
        assert stored_state(db, "1") == 3

    def test_a_replayed_boundary_creates_no_second_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """A re-read record must not record its transition twice.

        The replay is arranged rather than assumed: after Phase 15.7 an exact
        cursor does not ask for a second it has already drained, so the
        boundary is put back to the inexact shape - what a migrated watermark
        looks like - and the same payload is served again.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        self._cycle(session_factory, sync_schema, updated=self.FIRST_SEEN, u_state=self.IMPLEMENT)
        self._cycle(session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED)

        seed_watermark(
            session_factory,
            CHANGE_TABLE,
            moment=datetime.strptime(self.CLOSED_AT, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC),
        )
        replay = self._cycle(
            session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED
        )

        assert replay.tables[0].counts.unchanged == 1
        assert replay.tables[0].counts.updated == 0
        assert replay.tables[0].transitions_recorded == 0
        assert count(db, "change_state_history") == 1

    def test_many_replays_still_leave_one_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        self._cycle(session_factory, sync_schema, updated=self.FIRST_SEEN, u_state=self.IMPLEMENT)
        for _ in range(4):
            self._cycle(session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED)

        assert count(db, "change_state_history") == 1

    def test_the_transition_drives_timing_but_not_classification(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The sync records that it happened; ChangeForge says what it means.

        The rule that applies here changed with the amendment. Phase 06 derived
        timing from observed transitions and deliberately recorded none for a
        first sighting, so a change inserted at Implement fell back to its
        planned start.

        ChangeForge compares the persisted row against the incoming one
        instead, and a live change first observed in Implement gets the
        Implement-entry behaviour: its actual start is when ServiceNow recorded
        that state, not a planned time nobody observed it start at.

        `db_change_type` carries the live default and is moved by neither
        transition.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        self._cycle(session_factory, sync_schema, updated=self.FIRST_SEEN, u_state=self.IMPLEMENT)
        self._cycle(session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED)

        row = db.execute(
            text(
                "SELECT db_actual_start_date, db_actual_end_date, db_actual_duration, "
                "db_change_type FROM change_request WHERE sys_id = :sys_id"
            ),
            {"sys_id": sys_id("1")},
        ).one()
        implemented_at = datetime(2026, 8, 19, 12, 1, tzinfo=UTC)
        closed_at = datetime(2026, 8, 19, 12, 20, tzinfo=UTC)
        assert row.db_actual_start_date == implemented_at
        assert row.db_actual_end_date == closed_at
        assert row.db_actual_duration == closed_at - implemented_at
        assert row.db_change_type == DEFAULT_CHANGE_TYPE


# --------------------------------------------------------------------------------------------
# The owner's updated incident, problem and request-item fields, through a whole cycle.
#
# ``tests/servicenow/test_updated_fields.py`` pins the pieces. These pin what they add up to: one
# cycle over the three tables makes one GET per table and nothing else, the field list and the
# display-value mode of those reads carry the new fields, what comes back is stored as what it is,
# and a field that is not returned is told from one that is returned empty.
# --------------------------------------------------------------------------------------------

OWNER_PROJECT = sys_id("p")
OWNER_TABLES = ("incident", "problem", "sc_req_item")
OWNER_DATASETS = [
    LogicalDataset.INCIDENTS,
    LogicalDataset.PROBLEMS,
    LogicalDataset.REQUEST_ITEMS,
]


def pair_value(value: str, display: str) -> dict[str, str]:
    return {"value": value, "display_value": display}


def owner_record(seed: str, number: str, updated: str, **fields: Any) -> dict[str, Any]:
    """The fields all three tables carry, as a ``sysparm_display_value=all`` read returns them.

    ``fields`` add to them and replace them; a field set to ``None`` is left out, as a response that
    did not return it would.
    """
    record: dict[str, Any] = {
        "sys_id": pair_value(sys_id(seed), sys_id(seed)),
        "sys_updated_on": pair_value(updated, updated),
        "sys_created_on": pair_value("2026-01-01 08:00:00", "2026-01-01 11:00:00"),
        "number": pair_value(number, number),
        "short_description": pair_value("x", "x"),
        "description": pair_value("", ""),
        "assignment_group": pair_value(sys_id("b"), "Network"),
        "opened_at": pair_value("2026-01-05 09:00:00", "2026-01-05 12:00:00"),
        "active": pair_value("true", "true"),
    }
    record.update(fields)
    return {key: value for key, value in record.items() if value is not None}


def owner_incident(**fields: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "impact": pair_value("3", "3 - Low"),
        "business_service": pair_value(sys_id("s"), "DNS"),
        "u_project": pair_value(OWNER_PROJECT, "Atlas"),
        "u_first_response_at": pair_value("2026-01-05 09:20:00", "2026-01-05 12:20:00"),
    }
    return owner_record("1", "INC1", "2026-08-19 12:01:00", **{**defaults, **fields})


def owner_problem(**fields: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "resolved_at": pair_value("2026-01-06 09:00:00", "2026-01-06 12:00:00"),
        "closed_at": pair_value("", ""),
    }
    return owner_record("2", "PRB1", "2026-08-19 12:02:00", **{**defaults, **fields})


def owner_request_item(**fields: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        # The request's project is its catalogue variable (the owner, 2026-11-07).
        "variables.u_project": pair_value(OWNER_PROJECT, "Atlas"),
        "variables.is_an_urgent_production_issue": pair_value("false", "false"),
    }
    return owner_record("3", "RITM1", "2026-08-19 12:03:00", **{**defaults, **fields})


def owner_world(**records: dict[str, Any]) -> dict[str, list[list[dict[str, Any]]]]:
    return {
        "incident": [[records.get("incident", owner_incident())]],
        "problem": [[records.get("problem", owner_problem())]],
        "sc_req_item": [[records.get("request_item", owner_request_item())]],
    }


def owner_cycle(
    instance: PagedInstance, session_factory: sessionmaker[Session], sync_schema: Any
) -> None:
    seed_watermark(session_factory, *OWNER_TABLES)
    make_service(instance, session_factory, sync_schema).sync_all(datasets=OWNER_DATASETS)


def owner_row(db: Session, table: str, columns: str) -> Any:
    db.expire_all()
    return db.execute(text(f"SELECT {columns} FROM {table}")).one()  # noqa: S608 - fixed names


class TestOneCycleMakesOneReadPerTable:
    def test_three_tables_are_three_get_requests_and_nothing_else(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        owner_cycle(instance, session_factory, sync_schema)

        assert instance.methods == {"GET"}
        paths = [request.url.path.rsplit("/", 1)[-1] for request in instance.requests]
        # One read per table: no read per record, per project, per service or per variable, and no
        # link a reference carries is followed.
        assert sorted(paths) == sorted(OWNER_TABLES)

    def test_the_new_fields_ride_on_those_reads(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        instance = PagedInstance(owner_world())

        owner_cycle(instance, session_factory, sync_schema)

        asked = {
            request.url.path.rsplit("/", 1)[-1]: (
                set(request.url.params["sysparm_fields"].split(",")),
                request.url.params.get("sysparm_display_value"),
            )
            for request in instance.requests
        }
        incident_fields, incident_display = asked["incident"]
        problem_fields, _ = asked["problem"]
        request_fields, request_display = asked["sc_req_item"]
        assert {"u_project", "u_first_response_at", "state", "business_service"} <= (
            incident_fields
        )
        assert "closed_at" in problem_fields
        assert "variables.u_project" in request_fields
        # A request's project is its variable: it is no longer asked for as a column.
        assert "u_project" not in request_fields
        # The retired budget columns are not asked for: the answers come from the variables plan.
        assert not {"u_cpu", "u_memory", "u_object", "u_block"} & request_fields
        assert "variables.is_an_urgent_production_issue" in request_fields
        # Never the column the owner did not create, and never a companion that is not a field.
        assert not any("u_cloudvision_project" in field for field in incident_fields)
        assert "u_project_name" not in incident_fields | request_fields
        # A reference's identity and display text in the same response.
        assert incident_display == "all" and request_display == "all"


class TestWhatTheOwnersFieldsStore:
    def test_each_value_is_stored_as_what_it_is(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)

        stored = owner_row(
            db, "incident", "u_project, u_project_name, u_first_response_at, business_service"
        )
        assert (stored.u_project, stored.u_project_name) == (OWNER_PROJECT, "Atlas")
        # The raw UTC instant, not the display time already moved to a user's zone.
        assert stored.u_first_response_at.isoformat() == "2026-01-05T09:20:00+00:00"
        assert stored.business_service == sys_id("s")

        item = owner_row(
            db,
            "sc_req_item",
            "u_project, u_cpu, u_memory, u_object, u_block, urgent_production_issue_raw",
        )
        # The retired columns are never filled from this read.
        assert (item.u_cpu, item.u_memory, item.u_object, item.u_block) == (None,) * 4
        # The project comes from the variable: identity and display text from one answer.
        project = owner_row(db, "sc_req_item", "u_project, u_project_name")
        assert (project.u_project, project.u_project_name) == (OWNER_PROJECT, "Atlas")
        # An explicit false is the text "false" - not an absent answer.
        assert item.urgent_production_issue_raw == "false"

    def test_a_resolved_problem_with_no_closing_time_stays_without_one(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)

        stored = owner_row(db, "problem", "resolved_at, closed_at")

        assert stored.resolved_at is not None
        assert stored.closed_at is None

    def test_the_same_cycle_twice_changes_nothing(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        columns = "u_project, urgent_production_issue_raw"
        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)
        first = owner_row(db, "sc_req_item", columns)

        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)
        second = owner_row(db, "sc_req_item", columns)

        assert first == second
        assert db.execute(text("SELECT count(*) FROM sc_req_item")).scalar_one() == 1

    def test_a_field_the_response_did_not_return_does_not_wipe_what_is_stored(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)
        later = owner_request_item(
            sys_updated_on=pair_value("2026-08-19 12:04:00", "2026-08-19 12:04:00"),
            **{"variables.u_project": None, "variables.is_an_urgent_production_issue": None},
        )

        owner_cycle(PagedInstance(owner_world(request_item=later)), session_factory, sync_schema)

        stored = owner_row(db, "sc_req_item", "u_project, urgent_production_issue_raw")
        assert stored.u_project == OWNER_PROJECT
        assert stored.urgent_production_issue_raw == "false"

    def test_a_page_where_one_row_omits_a_field_still_updates_it_for_the_others(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """An access rule on one record must not freeze the field for the rest of its page."""
        other = owner_record(
            "9",
            "INC2",
            "2026-08-19 12:01:30",
            impact=pair_value("3", "3 - Low"),
            business_service=pair_value(sys_id("s"), "DNS"),
            u_project=pair_value(OWNER_PROJECT, "Atlas"),
            u_first_response_at=pair_value("", ""),
        )
        first_cycle = PagedInstance({**owner_world(), "incident": [[owner_incident(), other]]})
        owner_cycle(first_cycle, session_factory, sync_schema)
        moved = owner_incident(
            sys_updated_on=pair_value("2026-08-19 12:04:00", "2026-08-19 12:04:00"),
            u_project=pair_value(sys_id("q"), "Borealis"),
        )
        omitted = owner_record(
            "9",
            "INC2",
            "2026-08-19 12:04:30",
            impact=pair_value("3", "3 - Low"),
            business_service=pair_value(sys_id("s"), "DNS"),
            u_project=None,  # this record's response did not carry the field at all
            u_first_response_at=pair_value("", ""),
        )

        second = PagedInstance({**owner_world(), "incident": [[moved, omitted]]})
        owner_cycle(second, session_factory, sync_schema)

        db.expire_all()
        projects = dict(
            db.execute(text("SELECT number, u_project FROM incident ORDER BY number")).all()
        )
        assert projects == {"INC1": sys_id("q"), "INC2": OWNER_PROJECT}

    def test_a_field_returned_empty_clears_what_is_stored(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        owner_cycle(PagedInstance(owner_world()), session_factory, sync_schema)
        cleared = owner_request_item(
            sys_updated_on=pair_value("2026-08-19 12:04:00", "2026-08-19 12:04:00"),
            **{"variables.u_project": pair_value("", "")},
        )

        owner_cycle(PagedInstance(owner_world(request_item=cleared)), session_factory, sync_schema)

        stored = owner_row(db, "sc_req_item", "u_project, urgent_production_issue_raw")
        assert stored.u_project is None
        assert stored.urgent_production_issue_raw == "false"

    def test_two_projects_with_one_name_stay_two_projects(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        other = owner_record(
            "9",
            "INC2",
            "2026-08-19 12:01:30",
            impact=pair_value("3", "3 - Low"),
            business_service=pair_value(sys_id("s"), "DNS"),
            u_project=pair_value(sys_id("q"), "Atlas"),
            u_first_response_at=pair_value("", ""),
        )
        instance = PagedInstance({**owner_world(), "incident": [[owner_incident(), other]]})

        owner_cycle(instance, session_factory, sync_schema)

        db.expire_all()
        rows = db.execute(
            text("SELECT u_project, u_project_name FROM incident ORDER BY u_project")
        ).all()
        assert len(rows) == 2
        assert {identity for identity, _ in rows} == {OWNER_PROJECT, sys_id("q")}
        assert {name for _, name in rows} == {"Atlas"}


class TestAFirstLoadPageIsProjectedLikeADeltaPage:
    """The first load writes the rows and derives what the hourly round derives."""

    def test_a_loaded_change_has_its_planned_duration_and_no_position_moved(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE, moment=WATERMARK)
        before = get_watermark(db, source_table=CHANGE_TABLE)
        service = make_service(PagedInstance({}), session_factory, sync_schema)
        resolved = sync_schema.table(LogicalDataset.CHANGES)

        counts = service.load_page(
            resolved,
            [
                change_record(
                    "1",
                    updated="2026-08-19 12:01:00",
                    number="CHG1",
                    u_duration="1970-01-01 04:00:00",
                )
            ],
        )

        assert counts.inserted == 1
        planned = db.execute(
            text("SELECT db_duration FROM change_request WHERE sys_id = :s"), {"s": sys_id("1")}
        ).scalar_one()
        assert planned == timedelta(hours=4)
        db.expire_all()
        assert get_watermark(db, source_table=CHANGE_TABLE) == before

    def test_rows_loaded_without_the_projection_are_derived_once(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        with session_factory() as writer:
            writer.execute(
                text(
                    "INSERT INTO change_request (sys_id, sys_updated_on, number, u_state, "
                    "u_duration, start_date, end_date) VALUES (:s, :u, 'CHG9', '-1', '4 hours', "
                    "'2026-01-05 09:00+00', '2026-01-05 17:00+00')"
                ),
                {"s": sys_id("9"), "u": RECORD_MOMENT},
            )
            writer.commit()
        service = make_service(PagedInstance({}), session_factory, sync_schema)

        first = service.reproject_changes()
        second = service.reproject_changes()

        assert first == 1
        assert second == 0
        assert db.execute(
            text("SELECT db_duration FROM change_request WHERE sys_id = :s"), {"s": sys_id("9")}
        ).scalar_one() == timedelta(hours=4)
