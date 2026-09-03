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


class PagedInstance:
    """Serves fixed pages per table and records every request."""

    def __init__(self, pages: dict[str, list[list[dict[str, Any]]]]) -> None:
        self.pages = pages
        self.requests: list[httpx.Request] = []
        #: (table, page index) -> HTTP status to return instead of data.
        self.fail_on: dict[tuple[str, int], int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        table = request.url.path.rsplit("/", 1)[-1]
        offset = int(request.url.params.get("sysparm_offset", 0) or 0)
        limit = int(request.url.params.get("sysparm_limit", 100))
        index = offset // limit if limit else 0

        status = self.fail_on.get((table, index))
        if status:
            return httpx.Response(status, json={"error": {"message": "boom"}})

        table_pages = self.pages.get(table, [])
        result = table_pages[index] if index < len(table_pages) else []
        return httpx.Response(
            200,
            content=json.dumps({"result": result}).encode(),
            headers={"Content-Type": "application/json"},
        )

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
        overlap_seconds=OVERLAP_SECONDS,
        clock=lambda: now,
    )


def seed_watermark(
    session_factory: sessionmaker[Session],
    *tables: str,
    moment: datetime = WATERMARK,
) -> None:
    with session_factory() as session:
        for table in tables:
            set_watermark(session, source_table=table, watermark=moment)
        session.commit()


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
    def test_a_successful_table_advances_to_the_cycle_boundary(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:10:00", number="CHG1")]]}
        )
        service = make_service(instance, session_factory, sync_schema)

        result = service.sync_all(datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].watermark_advanced_to == SYNC_TO
        assert get_watermark(db, source_table=CHANGE_TABLE) == SYNC_TO

    def test_the_watermark_is_the_cycle_boundary_not_the_newest_record(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        # Using the newest record would stall the watermark forever on a
        # table whose window happened to be empty.
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        )

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == SYNC_TO

    def test_an_empty_window_still_advances_the_watermark(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        seed_watermark(session_factory, CHANGE_TABLE)
        instance = PagedInstance({CHANGE_TABLE: [[]]})

        make_service(instance, session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == SYNC_TO

    def test_a_failed_page_leaves_the_watermark_untouched(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """Committed pages stay; the window is simply re-read next time.

        Advancing per page would be the alternative, and it would make the
        records on the failed page unreachable forever.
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
        assert get_watermark(db, source_table=CHANGE_TABLE) == WATERMARK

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
        assert get_watermark(db, source_table=CHANGE_TABLE) == SYNC_TO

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

    def test_a_record_replayed_by_the_overlap_is_unchanged_not_updated(
        self, session_factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The overlap window re-serves the same rows every cycle.

        Counting them as updates would make every run look busy and hide a
        genuine change in write volume.
        """
        seed_watermark(session_factory, CHANGE_TABLE)
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-08-19 12:01:00", number="CHG1")]]}
        make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        second = make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
            datasets=[LogicalDataset.CHANGES]
        )

        counts = second.tables[0].counts
        assert (counts.seen, counts.inserted, counts.updated, counts.unchanged) == (1, 0, 0, 1)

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
                                "1", updated="2026-08-19 12:20:00", number="CHG1", u_state="-2"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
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
                                "1", updated="2026-08-19 12:20:00", number="CHG1", u_state="-2"
                            )
                        ]
                    ]
                }
            ),
            session_factory,
            sync_schema,
        ).sync_all(datasets=[LogicalDataset.CHANGES])

        assert second.tables[0].transitions_recorded == 1
        row = db.execute(
            text(
                "SELECT previous_state, new_state, source_sys_updated_on, sync_run_id "
                "FROM change_state_history"
            )
        ).one()
        assert (row.previous_state, row.new_state) == (-1, -2)
        assert row.source_sys_updated_on == datetime(2026, 8, 19, 12, 20, tzinfo=UTC)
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
                [change_record("1", updated="2026-08-19 12:20:00", number="CHG1", u_state="-2")]
            ]
        }
        for pages in (first, second, second, second):
            make_service(PagedInstance(pages), session_factory, sync_schema).sync_all(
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
        assert get_watermark(db, source_table=INCIDENT_TABLE) == SYNC_TO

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
        assert get_watermark(db, source_table=INCIDENT_TABLE) == SYNC_TO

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

    def test_the_overlap_replay_creates_no_second_row(
        self, session_factory: sessionmaker[Session], sync_schema: Any, db: Session
    ) -> None:
        """The same source record comes back every cycle inside the overlap."""
        seed_watermark(session_factory, CHANGE_TABLE)
        self._cycle(session_factory, sync_schema, updated=self.FIRST_SEEN, u_state=self.IMPLEMENT)
        self._cycle(session_factory, sync_schema, updated=self.CLOSED_AT, u_state=self.CLOSED)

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
