"""Historical import against real PostgreSQL with a mocked ServiceNow.

No live instance is required. The HTTP layer is a mock transport; the
database is real, because the guarantees under test - upsert identity,
derived-field preservation, watermark handoff - are database behaviour.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.importer import (
    ImportWindow,
    InitialImportAlreadyCompletedError,
    InitialServiceNowImporter,
    ServiceNowSchemaMismatchError,
)
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync import audit
from app.services.sync.watermark import get_watermark

pytestmark = pytest.mark.integration

WINDOW = ImportWindow(
    from_timestamp=datetime(2025, 8, 19, 7, 0, tzinfo=UTC),
    to_timestamp=datetime(2026, 8, 19, 7, 0, tzinfo=UTC),
)
CHANGE_TABLE = "change_request"


def sys_id(seed: str) -> str:
    return seed * (32 // len(seed)) + seed[: 32 % len(seed)]


def change_record(seed: str, *, updated: str, number: str, state: str = "-1") -> dict[str, Any]:
    """A raw ServiceNow payload in the exact shape the instance returns."""
    return {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2025-09-01 08:00:00",
        "number": number,
        "state": state,
        "active": "true",
        "short_description": "fake activity",
        "description": "",
        "assignment_group": {"link": "https://x.invalid/g/1", "value": sys_id("b")},
        "assigned_to": "",
        "start_date": "2026-01-05 09:00:00",
        "end_date": "2026-01-05 17:00:00",
        "u_duration": "",
        "work_start": "",
        "work_end": "",
        "business_service": "",
        "company": "",
        "type": "normal",
    }


@pytest.fixture
def import_schema(discovery: dict[str, Any]):
    """Resolved mapping built from the sanitised discovery fixture."""
    from app.services.servicenow.models import ServiceNowDiscoveryResult

    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    """The importer commits, so state is cleaned around each test."""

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

    @property
    def methods(self) -> set[str]:
        return {r.method for r in self.requests}


def make_importer(
    instance: PagedInstance,
    session_factory: sessionmaker[Session],
    import_schema: Any,
    *,
    page_size: int = 2,
) -> InitialServiceNowImporter:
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
    return InitialServiceNowImporter(client, session_factory, import_schema, page_size=page_size)


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


ImporterFactory = Callable[..., InitialServiceNowImporter]


class TestPagination:
    def test_a_partial_final_page_ends_the_import(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [
                        change_record("1", updated="2026-01-01 10:00:00", number="CHG1"),
                        change_record("2", updated="2026-01-02 10:00:00", number="CHG2"),
                    ],
                    [change_record("3", updated="2026-01-03 10:00:00", number="CHG3")],
                ]
            }
        )
        importer = make_importer(instance, session_factory, import_schema, page_size=2)

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        table = result.tables[0]
        assert table.counts.seen == 3
        assert table.counts.inserted == 3
        assert table.pages == 2
        assert count(db, CHANGE_TABLE) == 3

    def test_an_exactly_full_page_triggers_one_more_request(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [
                        change_record("1", updated="2026-01-01 10:00:00", number="CHG1"),
                        change_record("2", updated="2026-01-02 10:00:00", number="CHG2"),
                    ],
                    [
                        change_record("3", updated="2026-01-03 10:00:00", number="CHG3"),
                        change_record("4", updated="2026-01-04 10:00:00", number="CHG4"),
                    ],
                    [],
                ]
            }
        )
        importer = make_importer(instance, session_factory, import_schema, page_size=2)

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].counts.seen == 4
        assert count(db, CHANGE_TABLE) == 4

    def test_offsets_advance_by_page_size(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [change_record("1", updated="2026-01-01 10:00:00", number="CHG1")],
                ]
            }
        )
        importer = make_importer(instance, session_factory, import_schema, page_size=1)

        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        offsets = [r.url.params.get("sysparm_offset") for r in instance.requests]
        assert offsets == [None, "1"]

    def test_every_request_is_a_get(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        instance = PagedInstance(
            {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
        )
        importer = make_importer(instance, session_factory, import_schema)

        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert instance.methods == {"GET"}


class TestUpsertSemantics:
    def test_a_rerun_of_identical_data_changes_nothing(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        pages = {
            CHANGE_TABLE: [
                [change_record("1", updated="2026-01-01 10:00:00", number="CHG1")],
                [],
            ]
        }
        importer = make_importer(PagedInstance(pages), session_factory, import_schema)
        first = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        importer = make_importer(PagedInstance(pages), session_factory, import_schema)
        second = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert first.tables[0].counts.inserted == 1
        assert second.tables[0].counts.inserted == 0
        assert second.tables[0].counts.updated == 0
        assert second.tables[0].counts.unchanged == 1
        assert count(db, CHANGE_TABLE) == 1, "a rerun must not duplicate a record"

    def test_a_newer_source_row_updates_exactly_once(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        newer = change_record("1", updated="2026-02-01 10:00:00", number="CHG1-renamed")
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[newer]]}), session_factory, import_schema
        )
        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.tables[0].counts.updated == 1
        assert count(db, CHANGE_TABLE) == 1
        stored = db.execute(
            text(f"SELECT number, sys_updated_on FROM {CHANGE_TABLE} WHERE sys_id = :sid"),
            {"sid": sys_id("1")},
        ).one()
        assert stored[0] == "CHG1-renamed"
        assert stored[1] == datetime(2026, 2, 1, 10, 0, tzinfo=UTC)

    def test_derived_fields_survive_a_reimport(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """The mandatory guarantee: an import never clobbers a local value."""
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        with session_factory() as setup:
            setup.execute(
                text(
                    f"UPDATE {CHANGE_TABLE} SET db_actual_start_date = :started, "
                    "db_change_type = 'מיגרציה', db_actual_unused_percents = 12.5 "
                    "WHERE sys_id = :sid"
                ),
                {"started": datetime(2026, 1, 5, 9, 30, tzinfo=UTC), "sid": sys_id("1")},
            )
            setup.commit()

        newer = change_record("1", updated="2026-03-01 10:00:00", number="CHG1-updated")
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[newer]]}), session_factory, import_schema
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        row = db.execute(
            text(
                f"SELECT number, db_actual_start_date, db_change_type, "
                f"db_actual_unused_percents FROM {CHANGE_TABLE} WHERE sys_id = :sid"
            ),
            {"sid": sys_id("1")},
        ).one()
        assert row[0] == "CHG1-updated", "the source field must be refreshed"
        assert row[1] == datetime(2026, 1, 5, 9, 30, tzinfo=UTC), "derived value was clobbered"
        assert row[2] == "מיגרציה"
        assert float(row[3]) == 12.5

    def test_a_new_row_starts_with_empty_derived_fields(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        row = db.execute(
            text(
                f"SELECT db_actual_start_date, db_actual_end_date, db_actual_duration, "
                f"db_change_type FROM {CHANGE_TABLE} WHERE sys_id = :sid"
            ),
            {"sid": sys_id("1")},
        ).one()
        assert all(value is None for value in row)

    def test_a_cancelled_record_is_still_imported(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """The importer mirrors source truth; the UI filters later."""
        cancelled = change_record("9", updated="2026-01-01 10:00:00", number="CHG9", state="4")
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[cancelled]]}), session_factory, import_schema
        )

        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        state = db.execute(
            text(f"SELECT state FROM {CHANGE_TABLE} WHERE sys_id = :sid"), {"sid": sys_id("9")}
        ).scalar_one()
        assert state == 4


class TestSourceRecords:
    def test_identities_are_registered_for_every_row(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {
                    CHANGE_TABLE: [
                        [
                            change_record("1", updated="2026-01-01 10:00:00", number="CHG1"),
                            change_record("2", updated="2026-01-02 10:00:00", number="CHG2"),
                        ]
                    ]
                }
            ),
            session_factory,
            import_schema,
            page_size=2,
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        rows = db.execute(
            text(
                "SELECT source_name, source_table, source_record_id, source_record_number "
                "FROM source_records ORDER BY source_record_number"
            )
        ).all()
        assert [r[3] for r in rows] == ["CHG1", "CHG2"]
        assert {r[0] for r in rows} == {"servicenow"}
        assert {r[1] for r in rows} == {CHANGE_TABLE}

    def test_a_rerun_does_not_duplicate_identities(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        pages = {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
        for _ in range(2):
            importer = make_importer(PagedInstance(pages), session_factory, import_schema)
            importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert count(db, "source_records") == 1


class TestAuditAndWatermark:
    def test_a_successful_run_records_parent_and_child(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )
        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        rows = db.execute(
            text(
                "SELECT id, parent_run_id, source_table, status, records_seen, "
                "watermark_from, watermark_to FROM sync_runs ORDER BY id"
            )
        ).all()
        parent, child = rows
        assert parent[1] is None and parent[2] is None
        assert child[1] == parent[0]
        assert child[2] == CHANGE_TABLE
        assert parent[3] == child[3] == audit.STATUS_SUCCEEDED
        assert child[4] == 1
        assert parent[5] == WINDOW.from_timestamp
        assert parent[6] == WINDOW.to_timestamp
        assert result.status == audit.STATUS_SUCCEEDED

    def test_the_watermark_is_the_exact_import_boundary(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """No overlap subtraction is persisted.

        The watermark means "the upper boundary of the window that
        succeeded". Phase 05 applies overlap when it reads; baking it in here
        as well would compound, reaching further back on every run.
        """
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        stored = get_watermark(db, source_table=CHANGE_TABLE)
        assert stored == WINDOW.to_timestamp
        assert stored == datetime(2026, 8, 19, 7, 0, tzinfo=UTC)

    def test_the_watermark_never_moves_backwards(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """Re-running an older window must not undo covered ground."""
        pages = {CHANGE_TABLE: [[]]}
        make_importer(PagedInstance(pages), session_factory, import_schema).run(
            WINDOW, datasets=[LogicalDataset.CHANGES]
        )
        earlier = ImportWindow(
            from_timestamp=datetime(2024, 8, 19, 7, 0, tzinfo=UTC),
            to_timestamp=datetime(2025, 8, 19, 7, 0, tzinfo=UTC),
        )

        make_importer(PagedInstance(pages), session_factory, import_schema).run(
            earlier, datasets=[LogicalDataset.CHANGES]
        )

        assert get_watermark(db, source_table=CHANGE_TABLE) == WINDOW.to_timestamp

    def test_a_failed_table_does_not_set_a_watermark(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance({CHANGE_TABLE: [[]]})
        instance.fail_on[(CHANGE_TABLE, 0)] = 500
        importer = make_importer(instance, session_factory, import_schema)

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_FAILED
        assert get_watermark(db, source_table=CHANGE_TABLE) is None
        assert count(db, CHANGE_TABLE) == 0

    def test_a_partial_failure_is_visible_per_table(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """One failed table must not mark the whole run succeeded."""
        instance = PagedInstance(
            {
                "problem": [[]],
                CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]],
                "incident": [[]],
            }
        )
        instance.fail_on[("incident", 0)] = 500
        importer = make_importer(instance, session_factory, import_schema)

        result = importer.run(
            WINDOW,
            datasets=[LogicalDataset.PROBLEMS, LogicalDataset.CHANGES, LogicalDataset.INCIDENTS],
        )

        by_table = {t.internal_table: t.status for t in result.tables}
        assert by_table == {
            "problem": audit.STATUS_SUCCEEDED,
            CHANGE_TABLE: audit.STATUS_SUCCEEDED,
            "incident": audit.STATUS_FAILED,
        }
        assert result.status == audit.STATUS_PARTIAL
        # The committed table keeps its rows and its watermark.
        assert count(db, CHANGE_TABLE) == 1
        assert get_watermark(db, source_table=CHANGE_TABLE) is not None
        assert get_watermark(db, source_table="incident") is None

    def test_a_partial_run_does_not_write_a_success_marker(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance({CHANGE_TABLE: [[]], "incident": [[]]})
        instance.fail_on[("incident", 0)] = 500
        importer = make_importer(instance, session_factory, import_schema)

        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES, LogicalDataset.INCIDENTS])

        assert audit.find_successful_initial_import(db) is None

    def test_a_successful_run_writes_the_marker(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[]]}), session_factory, import_schema
        )

        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        marker = audit.find_successful_initial_import(db)
        assert marker is not None
        assert marker.source_identifier == "initial_historical_import"


class TestRerunProtection:
    def test_preflight_refuses_after_a_successful_import(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[]]}), session_factory, import_schema
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        with pytest.raises(InitialImportAlreadyCompletedError):
            importer.preflight(datasets=[LogicalDataset.CHANGES], allow_rerun=False)

    def test_the_override_permits_a_rerun(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[]]}), session_factory, import_schema
        )
        importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        importer.preflight(datasets=[LogicalDataset.CHANGES], allow_rerun=True)


class TestFailureModes:
    def test_authentication_failure_writes_nothing(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance({CHANGE_TABLE: [[]]})
        instance.fail_on[(CHANGE_TABLE, 0)] = 401
        importer = make_importer(instance, session_factory, import_schema)

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_FAILED
        assert count(db, CHANGE_TABLE) == 0
        assert "not-a-real-servicenow-password" not in (result.tables[0].error or "")

    def test_a_missing_required_field_raises_schema_mismatch(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        broken = change_record("1", updated="2026-01-01 10:00:00", number="CHG1")
        del broken["sys_updated_on"]
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[broken]]}), session_factory, import_schema
        )

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_FAILED
        assert "servicenow_discover" in (result.tables[0].error or "")
        assert count(db, CHANGE_TABLE) == 0, "no partial page may be committed"

    def test_a_malformed_value_fails_the_table(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """Correctness beats "mostly imported": a bad record fails the table."""
        broken = change_record("1", updated="not-a-timestamp", number="CHG1")
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[broken]]}), session_factory, import_schema
        )

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_FAILED
        assert count(db, CHANGE_TABLE) == 0

    def test_committed_pages_survive_a_later_page_failure(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        instance = PagedInstance(
            {
                CHANGE_TABLE: [
                    [
                        change_record("1", updated="2026-01-01 10:00:00", number="CHG1"),
                        change_record("2", updated="2026-01-02 10:00:00", number="CHG2"),
                    ],
                    [],
                ]
            }
        )
        instance.fail_on[(CHANGE_TABLE, 1)] = 503
        importer = make_importer(instance, session_factory, import_schema, page_size=2)

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_FAILED
        assert count(db, CHANGE_TABLE) == 2, "page 1 must stay committed"
        assert get_watermark(db, source_table=CHANGE_TABLE) is None

    def test_a_rerun_after_failure_completes(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        """Recovery needs no manual database cleanup."""
        pages = {
            CHANGE_TABLE: [
                [
                    change_record("1", updated="2026-01-01 10:00:00", number="CHG1"),
                    change_record("2", updated="2026-01-02 10:00:00", number="CHG2"),
                ],
                [change_record("3", updated="2026-01-03 10:00:00", number="CHG3")],
            ]
        }
        failing = PagedInstance(pages)
        failing.fail_on[(CHANGE_TABLE, 1)] = 503
        make_importer(failing, session_factory, import_schema, page_size=2).run(
            WINDOW, datasets=[LogicalDataset.CHANGES]
        )

        result = make_importer(
            PagedInstance(pages), session_factory, import_schema, page_size=2
        ).run(WINDOW, datasets=[LogicalDataset.CHANGES])

        assert result.status == audit.STATUS_SUCCEEDED
        assert count(db, CHANGE_TABLE) == 3
        assert result.tables[0].counts.inserted == 1
        assert result.tables[0].counts.unchanged == 2
        assert get_watermark(db, source_table=CHANGE_TABLE) is not None


class TestDryRun:
    def test_it_writes_nothing(
        self, session_factory: sessionmaker[Session], import_schema: Any, db: Session
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES], dry_run=True)

        assert result.dry_run is True
        assert count(db, CHANGE_TABLE) == 0
        assert count(db, "sync_runs") == 0
        assert count(db, "source_records") == 0
        assert get_watermark(db, source_table=CHANGE_TABLE) is None

    def test_it_reports_the_query_and_sample_size(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        importer = make_importer(
            PagedInstance(
                {CHANGE_TABLE: [[change_record("1", updated="2026-01-01 10:00:00", number="CHG1")]]}
            ),
            session_factory,
            import_schema,
        )

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES], dry_run=True)

        table = result.tables[0]
        assert table.counts.seen == 1
        # ChangeForge selects the Change baseline by creation time: a year of
        # Change *history*, not a year of Change *edits*. The other three
        # datasets are untouched and still use sys_updated_on.
        assert table.query.startswith("sys_created_on>=")
        assert table.date_field == "sys_created_on"

    def test_it_surfaces_a_conversion_problem(
        self, session_factory: sessionmaker[Session], import_schema: Any
    ) -> None:
        broken = change_record("1", updated="nonsense", number="CHG1")
        importer = make_importer(
            PagedInstance({CHANGE_TABLE: [[broken]]}), session_factory, import_schema
        )

        result = importer.run(WINDOW, datasets=[LogicalDataset.CHANGES], dry_run=True)

        assert result.tables[0].status == audit.STATUS_FAILED


class TestSchemaMismatchGuard:
    def test_the_message_points_at_rediscovery(self) -> None:
        with pytest.raises(ServiceNowSchemaMismatchError) as excinfo:
            InitialServiceNowImporter._validate_page("change_request", [{"sys_id": "x"}])

        assert "servicenow_discover" in str(excinfo.value)
