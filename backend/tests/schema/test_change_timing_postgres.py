"""Phase 06 timing against real PostgreSQL, through the real sync path.

No live ServiceNow: the HTTP layer is a mock transport. The database is real,
because what is under test is what actually lands in an INTERVAL, a
TIMESTAMPTZ and a NUMERIC - and because the projection runs inside the same
page transaction as the mirror write.

Transitions are produced the way production produces them: by feeding the
sync a changed record. Inserting history by hand would prove the calculator
works and nothing about the integration.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs.rebuild_change_timing_metrics import rebuild
from app.services.change_timing.semantics import resolve_change_state_semantics
from app.services.change_timing.service import ChangeTimingService
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import set_watermark

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"

SCHEDULED = "-2"
IMPLEMENT = "-1"
REVIEW = "0"
CLOSED = "3"
CANCELED = "4"

WATERMARK = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
OVERLAP_SECONDS = 300

#: Planned window used by most scenarios: 10 hours, 08:00 to 18:00.
PLANNED_START = "2026-06-05 08:00:00"
PLANNED_END = "2026-06-05 18:00:00"


def sys_id(seed: str) -> str:
    return seed * (32 // len(seed)) + seed[: 32 % len(seed)]


def at(hour: int, minute: int = 0, day: int = 5) -> datetime:
    return datetime(2026, 6, day, hour, minute, tzinfo=UTC)


def raw(hour: int, minute: int = 0, day: int = 5) -> str:
    return f"2026-06-{day:02d} {hour:02d}:{minute:02d}:00"


def change_record(
    *,
    updated: str,
    state: str,
    seed: str = "1",
    number: str = "CHG-TIMING",
    start_date: str | None = PLANNED_START,
    end_date: str | None = PLANNED_END,
    calendar_duration: str = "",
    work_start: str = "",
    work_end: str = "",
    short_description: str = "timing fixture",
) -> dict[str, Any]:
    """A raw ServiceNow payload in the exact shape the instance returns."""
    return {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-06-01 08:00:00",
        "number": number,
        "state": state,
        "active": "true",
        "short_description": short_description,
        "description": "",
        "assignment_group": "",
        "assigned_to": "",
        "start_date": start_date or "",
        "end_date": end_date or "",
        "calendar_duration": calendar_duration,
        "work_start": work_start,
        "work_end": work_end,
        "implementation_plan": "",
        "close_notes": "",
        "business_service": "",
        "company": "",
        "type": "normal",
    }


@pytest.fixture
def timing_schema(discovery: dict[str, Any]):
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM change_state_history"))
            connection.execute(text("DELETE FROM source_records"))
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM change_request"))
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


class SingleRecordInstance:
    """Serves one record per cycle and records every request."""

    def __init__(self) -> None:
        self.record: dict[str, Any] | None = None
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params.get("sysparm_offset", 0) or 0)
        result = [self.record] if (offset == 0 and self.record is not None) else []
        return httpx.Response(
            200,
            content=json.dumps({"result": result}).encode(),
            headers={"Content-Type": "application/json"},
        )

    @property
    def methods(self) -> set[str]:
        return {request.method for request in self.requests}


class SyncHarness:
    """Drives real sync cycles against a mocked instance."""

    def __init__(self, session_factory: sessionmaker[Session], schema: Any) -> None:
        self.instance = SingleRecordInstance()
        self._session_factory = session_factory
        self._schema = schema
        self._cycle = 0
        with session_factory() as session:
            set_watermark(session, source_table=CHANGE_TABLE, watermark=WATERMARK)
            session.commit()

    def push(self, record: dict[str, Any]) -> Any:
        """Run one cycle serving exactly this record."""
        self._cycle += 1
        self.instance.record = record
        config = ServiceNowConfig(
            base_url="https://cloudvision-demo.invalid",
            username="fake-user",
            password="not-a-real-servicenow-password",
            max_retries=0,
            retry_backoff_seconds=0.0,
        )
        client = ServiceNowClient(
            config, transport=httpx.MockTransport(self.instance), sleep=lambda _s: None
        )
        # The cycle boundary always moves forward, and always sits after any
        # timestamp a fixture uses, so nothing is filtered out by sync_to.
        now = datetime(2026, 9, 1, tzinfo=UTC) + timedelta(hours=self._cycle)
        service = ServiceNowSyncService(
            client,
            self._session_factory,
            self._schema,
            page_size=50,
            overlap_seconds=OVERLAP_SECONDS,
            clock=lambda: now,
        )
        return service.sync_all(datasets=[LogicalDataset.CHANGES])


@pytest.fixture
def sync(session_factory: sessionmaker[Session], timing_schema: Any) -> SyncHarness:
    return SyncHarness(session_factory, timing_schema)


def timing(db: Session, seed: str = "1") -> Any:
    return db.execute(
        text(
            "SELECT date_start_actual_db, date_end_actual_db, duration_actual_db, "
            "unused_percent_actual_db, exceeded_percent_actual_db, duration_delay_db, "
            "change_type_db, calendar_duration, work_start, work_end, start_date, end_date "
            "FROM change_request WHERE sys_id = :sys_id"
        ),
        {"sys_id": sys_id(seed)},
    ).one()


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


def all_timing_null(row: Any) -> bool:
    return all(
        getattr(row, name) is None
        for name in (
            "date_start_actual_db",
            "date_end_actual_db",
            "duration_actual_db",
            "unused_percent_actual_db",
            "exceeded_percent_actual_db",
            "duration_delay_db",
        )
    )


# --------------------------------------------------------------------------
# Database types
# --------------------------------------------------------------------------


class TestDatabaseTypes:
    """The derived columns must be real temporal and numeric types."""

    @pytest.mark.parametrize(
        ("column", "expected"),
        [
            ("date_start_actual_db", "timestamp with time zone"),
            ("date_end_actual_db", "timestamp with time zone"),
            ("duration_actual_db", "interval"),
            ("duration_delay_db", "interval"),
            ("calendar_duration", "interval"),
            ("unused_percent_actual_db", "numeric"),
            ("exceeded_percent_actual_db", "numeric"),
        ],
    )
    def test_the_column_type_is_native(self, db: Session, column: str, expected: str) -> None:
        data_type = db.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name = 'change_request' AND column_name = :column"
            ),
            {"column": column},
        ).scalar_one()
        assert data_type == expected

    def test_the_percentage_columns_can_hold_a_real_overrun(self, db: Session) -> None:
        """NUMERIC(7,3) rejected 19 100 %, which is an ordinary overrun.

        A 15-minute window that actually ran two days is not exotic, and the
        overflow would have aborted the sync page and stalled the watermark.
        """
        precision, scale = db.execute(
            text(
                "SELECT numeric_precision, numeric_scale FROM information_schema.columns "
                "WHERE table_name = 'change_request' "
                "AND column_name = 'exceeded_percent_actual_db'"
            )
        ).one()
        assert (precision, scale) == (12, 3)

    def test_a_stored_percentage_is_numeric_not_text_or_float(
        self, sync: SyncHarness, db: Session
    ) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))

        value, type_name = db.execute(
            text(
                "SELECT unused_percent_actual_db, "
                "pg_typeof(unused_percent_actual_db)::text FROM change_request "
                "WHERE sys_id = :sys_id"
            ),
            {"sys_id": sys_id("1")},
        ).one()
        assert type_name == "numeric"
        assert isinstance(value, Decimal)


# --------------------------------------------------------------------------
# Transition-driven derivation (matrix A - E)
# --------------------------------------------------------------------------


class TestImplementTransition:
    def test_an_observed_implement_sets_only_the_actual_start(
        self, sync: SyncHarness, db: Session
    ) -> None:
        # Scheduled first: Phase 05 records no transition for a first
        # sighting, so the Implement must be an observed *change* of state.
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))

        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db is None
        assert row.duration_actual_db is None
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None
        assert row.duration_delay_db is None

    def test_the_start_is_the_transition_time_not_the_sync_time(
        self, sync: SyncHarness, db: Session
    ) -> None:
        # The cycle clock is 2026-09-01+; the transition is 2026-06-05 08:00.
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        assert timing(db).date_start_actual_db == at(8)


class TestClosedTransition:
    def test_closing_completes_every_dependent_metric(self, sync: SyncHarness, db: Session) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))

        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db == at(16)
        assert row.duration_actual_db == timedelta(hours=8)
        # 10h planned, 8h actual.
        assert row.unused_percent_actual_db == Decimal("20.000")
        assert row.exceeded_percent_actual_db == Decimal("0.000")
        # Finished at 16:00 against a planned 18:00 end.
        assert row.duration_delay_db == timedelta(0)

    def test_a_close_without_an_observed_implement_uses_the_planned_start(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """The one documented fallback - and never `work_start`."""
        sync.push(change_record(updated=raw(7), state=SCHEDULED, work_start="2026-06-05 03:00:00"))
        sync.push(change_record(updated=raw(16), state=CLOSED, work_start="2026-06-05 03:00:00"))

        row = timing(db)
        assert row.date_start_actual_db == at(8)  # start_date, not work_start
        assert row.work_start == at(3)
        assert row.date_end_actual_db == at(16)
        assert row.duration_actual_db == timedelta(hours=8)

    def test_a_close_with_no_planned_start_leaves_the_start_unknown(
        self, sync: SyncHarness, db: Session
    ) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED, start_date=None))
        sync.push(change_record(updated=raw(20), state=CLOSED, start_date=None))

        row = timing(db)
        assert row.date_start_actual_db is None
        assert row.date_end_actual_db == at(20)
        assert row.duration_actual_db is None
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None
        # Delay needs only the actual end and the planned end.
        assert row.duration_delay_db == timedelta(hours=2)


class TestReopen:
    def _run_to_reopen(self, sync: SyncHarness) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))
        sync.push(change_record(updated=raw(17), state=REVIEW))
        sync.push(change_record(updated=raw(19), state=IMPLEMENT))

    def test_a_reopen_keeps_the_start_and_clears_the_end(
        self, sync: SyncHarness, db: Session
    ) -> None:
        self._run_to_reopen(sync)

        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db is None

    def test_no_stale_metric_survives_the_reopen(self, sync: SyncHarness, db: Session) -> None:
        """The values from the previous closure must not linger.

        Reporting a duration and a delay for an activity that is running
        again would be a confident statement about an unfinished event.
        """
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))
        assert timing(db).duration_actual_db == timedelta(hours=8)

        sync.push(change_record(updated=raw(19), state=IMPLEMENT))

        row = timing(db)
        assert row.duration_actual_db is None
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None
        assert row.duration_delay_db is None

    def test_closing_again_measures_from_the_original_start(
        self, sync: SyncHarness, db: Session
    ) -> None:
        self._run_to_reopen(sync)
        sync.push(change_record(updated=raw(21), state=CLOSED))

        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db == at(21)
        assert row.duration_actual_db == timedelta(hours=13)
        # 13h actual against a 10h plan.
        assert row.exceeded_percent_actual_db == Decimal("30.000")
        assert row.duration_delay_db == timedelta(hours=3)


class TestCanceled:
    def test_cancelling_does_not_end_the_activity(self, sync: SyncHarness, db: Session) -> None:
        # The project defines no automatic actual-end for Canceled.
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(12), state=CANCELED))

        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db is None
        assert row.duration_actual_db is None


# --------------------------------------------------------------------------
# Percentage and delay matrix (F - N)
# --------------------------------------------------------------------------


class TestPercentageMatrix:
    def _closed_run(
        self,
        sync: SyncHarness,
        *,
        planned_start: str | None,
        planned_end: str | None,
        started: str,
        ended: str,
    ) -> None:
        base = {"start_date": planned_start, "end_date": planned_end}
        sync.push(change_record(updated=raw(1), state=SCHEDULED, **base))
        sync.push(change_record(updated=started, state=IMPLEMENT, **base))
        sync.push(change_record(updated=ended, state=CLOSED, **base))

    def test_an_early_finish(self, sync: SyncHarness, db: Session) -> None:
        # planned 10h, actual 8h
        self._closed_run(
            sync,
            planned_start=raw(8),
            planned_end=raw(18),
            started=raw(8),
            ended=raw(16),
        )
        row = timing(db)
        assert row.unused_percent_actual_db == Decimal("20.000")
        assert row.exceeded_percent_actual_db == Decimal("0.000")
        assert row.duration_delay_db == timedelta(0)

    def test_an_exact_match(self, sync: SyncHarness, db: Session) -> None:
        self._closed_run(
            sync, planned_start=raw(8), planned_end=raw(18), started=raw(8), ended=raw(18)
        )
        row = timing(db)
        assert row.unused_percent_actual_db == Decimal("0.000")
        assert row.exceeded_percent_actual_db == Decimal("0.000")
        assert row.duration_delay_db == timedelta(0)

    def test_an_overrun(self, sync: SyncHarness, db: Session) -> None:
        # planned 4h (08:00-12:00), actual 6h (08:00-14:00)
        self._closed_run(
            sync, planned_start=raw(8), planned_end=raw(12), started=raw(8), ended=raw(14)
        )
        row = timing(db)
        assert row.unused_percent_actual_db == Decimal("0.000")
        assert row.exceeded_percent_actual_db == Decimal("50.000")
        assert row.duration_delay_db == timedelta(hours=2)

    def test_an_overrun_above_one_hundred_percent(self, sync: SyncHarness, db: Session) -> None:
        # planned 1h, actual 3h -> 200%, not capped.
        self._closed_run(
            sync, planned_start=raw(8), planned_end=raw(9), started=raw(8), ended=raw(11)
        )
        assert timing(db).exceeded_percent_actual_db == Decimal("200.000")

    def test_a_very_large_overrun_persists_intact(self, sync: SyncHarness, db: Session) -> None:
        """The case NUMERIC(7,3) rejected: 15 minutes planned, 2 days actual."""
        self._closed_run(
            sync,
            planned_start=raw(8),
            planned_end=raw(8, 15),
            started=raw(8),
            ended=raw(8, 0, day=7),
        )
        row = timing(db)
        assert row.duration_actual_db == timedelta(days=2)
        assert row.exceeded_percent_actual_db == Decimal("19100.000")

    def test_duration_deviation_and_finish_delay_are_separate_metrics(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """Started early, ran long, finished before the planned end.

        planned 10:00-20:00, actual 08:00-19:00: 10% over on duration, zero
        delay. A single "late" metric could not express this.
        """
        self._closed_run(
            sync, planned_start=raw(10), planned_end=raw(20), started=raw(8), ended=raw(19)
        )
        row = timing(db)
        assert row.duration_actual_db == timedelta(hours=11)
        assert row.exceeded_percent_actual_db == Decimal("10.000")
        assert row.duration_delay_db == timedelta(0)

    def test_missing_planned_dates_make_percentages_unknown(
        self, sync: SyncHarness, db: Session
    ) -> None:
        self._closed_run(sync, planned_start=None, planned_end=None, started=raw(8), ended=raw(16))
        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.duration_actual_db == timedelta(hours=8)
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None
        assert row.duration_delay_db is None

    def test_a_zero_length_plan_makes_percentages_unknown(
        self, sync: SyncHarness, db: Session
    ) -> None:
        # No divide-by-zero, and no substituted "one second" plan.
        self._closed_run(
            sync, planned_start=raw(8), planned_end=raw(8), started=raw(8), ended=raw(16)
        )
        row = timing(db)
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None
        # Delay is still computable: it needs only the planned end.
        assert row.duration_delay_db == timedelta(hours=8)

    def test_an_inverted_plan_makes_percentages_unknown(
        self, sync: SyncHarness, db: Session
    ) -> None:
        # Not silently absolute-valued into a 10-hour plan.
        self._closed_run(
            sync, planned_start=raw(18), planned_end=raw(8), started=raw(9), ended=raw(10)
        )
        row = timing(db)
        assert row.duration_actual_db == timedelta(hours=1)
        assert row.unused_percent_actual_db is None
        assert row.exceeded_percent_actual_db is None

    def test_zero_and_null_are_never_conflated(self, sync: SyncHarness, db: Session) -> None:
        """The distinction later averages depend on.

        Zero means "measured, no deviation". NULL means "not computable".
        """
        self._closed_run(
            sync, planned_start=raw(8), planned_end=raw(18), started=raw(8), ended=raw(18)
        )
        measured = timing(db)
        assert measured.unused_percent_actual_db == Decimal("0.000")
        assert measured.duration_delay_db == timedelta(0)

        sync.push(change_record(updated=raw(19), state=IMPLEMENT))
        unknown = timing(db)
        assert unknown.unused_percent_actual_db is None
        assert unknown.duration_delay_db is None


# --------------------------------------------------------------------------
# Source-field independence (O, P)
# --------------------------------------------------------------------------


class TestSourceFieldIndependence:
    def test_calendar_duration_does_not_drive_any_metric(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """A wildly different source duration changes nothing.

        `calendar_duration` says 7 days; the planned window says 10 hours and
        the observed run took 8. Every derived value must follow the dates.
        """
        seven_days = "1970-01-08 06:55:44"
        sync.push(change_record(updated=raw(7), state=SCHEDULED, calendar_duration=seven_days))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT, calendar_duration=seven_days))
        sync.push(change_record(updated=raw(16), state=CLOSED, calendar_duration=seven_days))

        row = timing(db)
        # The source fact is mirrored intact...
        assert row.calendar_duration == timedelta(days=7, hours=6, minutes=55, seconds=44)
        # ...and plays no part in any conclusion.
        assert row.duration_actual_db == timedelta(hours=8)
        assert row.unused_percent_actual_db == Decimal("20.000")
        assert row.duration_delay_db == timedelta(0)

    def test_work_start_and_work_end_do_not_control_actual_timing(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """Deliberately conflicting source timestamps are ignored.

        ServiceNow's own work_start/work_end are independent source facts.
        Letting them win would make CloudVision's actual timing a copy of a
        field whose semantics discovery never established.
        """
        conflicting = {"work_start": "2026-06-05 01:00:00", "work_end": "2026-06-05 23:00:00"}
        sync.push(change_record(updated=raw(7), state=SCHEDULED, **conflicting))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT, **conflicting))
        sync.push(change_record(updated=raw(16), state=CLOSED, **conflicting))

        row = timing(db)
        assert row.work_start == at(1)
        assert row.work_end == at(23)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db == at(16)
        assert row.duration_actual_db == timedelta(hours=8)

    def test_the_current_state_alone_derives_nothing(self, sync: SyncHarness, db: Session) -> None:
        """A record that arrives already Closed has no observed history.

        This is the historical import's situation for a year of records.
        Inferring a close time from `sys_updated_on` would put a confident,
        wrong timestamp on all of them.
        """
        sync.push(change_record(updated=raw(16), state=CLOSED))

        row = timing(db)
        assert count(db, "change_state_history") == 0
        assert all_timing_null(row)


# --------------------------------------------------------------------------
# Sync interaction (Q - T)
# --------------------------------------------------------------------------


class TestSyncInteraction:
    def _closed_run(self, sync: SyncHarness) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))

    def test_a_later_unrelated_update_does_not_move_the_actual_times(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """Actual timing follows the transition, not the newest update.

        Someone edits the description a day later; the change did not run
        again, so its timing must not move.
        """
        self._closed_run(sync)
        before = timing(db)

        sync.push(
            change_record(updated=raw(9, 0, day=6), state=CLOSED, short_description="edited later")
        )

        after = timing(db)
        assert after.date_start_actual_db == before.date_start_actual_db == at(8)
        assert after.date_end_actual_db == before.date_end_actual_db == at(16)
        assert count(db, "change_state_history") == 2

    def test_moving_the_planned_end_recalculates_without_a_transition(
        self, sync: SyncHarness, db: Session
    ) -> None:
        """A planned-date edit changes the plan, not the history.

        Recomputing only on state change would leave the percentages and the
        delay describing a plan that no longer exists.
        """
        self._closed_run(sync)
        assert timing(db).unused_percent_actual_db == Decimal("20.000")
        transitions_before = count(db, "change_state_history")

        # Planned end pulled in to 12:00: the 8-hour run now overruns.
        sync.push(
            change_record(updated=raw(9, 0, day=6), state=CLOSED, end_date="2026-06-05 12:00:00")
        )

        row = timing(db)
        assert row.end_date == at(12)
        assert row.unused_percent_actual_db == Decimal("0.000")
        assert row.exceeded_percent_actual_db == Decimal("100.000")  # 8h against 4h
        assert row.duration_delay_db == timedelta(hours=4)  # closed 16:00 vs planned 12:00
        # No transition was fabricated for a planned-date edit.
        assert count(db, "change_state_history") == transitions_before

    def test_replaying_the_overlap_window_changes_nothing(
        self, sync: SyncHarness, db: Session
    ) -> None:
        self._closed_run(sync)
        first = timing(db)

        for _ in range(3):
            sync.push(change_record(updated=raw(16), state=CLOSED))

        after = timing(db)
        assert after == first
        assert count(db, "change_state_history") == 2

    def test_a_stale_record_moves_nothing(self, sync: SyncHarness, db: Session) -> None:
        """Phase 05 rejects the row; Phase 06 must not act on it either."""
        self._closed_run(sync)
        before = timing(db)
        transitions_before = count(db, "change_state_history")

        # An older version of the record, claiming it is back in Implement.
        result = sync.push(change_record(updated=raw(9), state=IMPLEMENT))

        assert result.tables[0].counts.stale == 1
        after = timing(db)
        assert after == before
        assert after.date_end_actual_db == at(16)
        assert count(db, "change_state_history") == transitions_before

    def test_timing_and_the_mirror_commit_together(self, sync: SyncHarness, db: Session) -> None:
        # One page transaction: history can never describe a record whose
        # timing was not written in the same commit.
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))

        assert count(db, "change_state_history") == 1
        assert timing(db).date_start_actual_db == at(8)

    def test_the_source_is_only_ever_read(self, sync: SyncHarness) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        assert sync.instance.methods == {"GET"}

    def test_the_classification_column_is_never_written(
        self, sync: SyncHarness, db: Session
    ) -> None:
        self._closed_run(sync)
        assert timing(db).change_type_db is None


# --------------------------------------------------------------------------
# Rebuild (U, V)
# --------------------------------------------------------------------------


@pytest.fixture
def timing_service(timing_schema: Any) -> ChangeTimingService:
    return ChangeTimingService(
        resolve_change_state_semantics(timing_schema.table(LogicalDataset.CHANGES))
    )


def insert_legacy_history(
    session_factory: sessionmaker[Session],
    *,
    seed: str = "1",
    entries: tuple[tuple[int | None, int, datetime], ...],
) -> None:
    """Write transition rows directly, as if recorded before Phase 06."""
    with session_factory() as session:
        for previous_state, new_state, moment in entries:
            session.execute(
                text(
                    "INSERT INTO change_state_history "
                    "(change_sys_id, previous_state, new_state, source_sys_updated_on, "
                    " observed_at, metadata) "
                    "VALUES (:sys_id, :previous, :new, :moment, now(), '{}'::jsonb)"
                ),
                {
                    "sys_id": sys_id(seed),
                    "previous": previous_state,
                    "new": new_state,
                    "moment": moment,
                },
            )
        session.commit()


class TestRebuild:
    def _seed_change_without_timing(
        self, sync: SyncHarness, session_factory: sessionmaker[Session]
    ) -> None:
        """A mirrored change plus history that the sync never projected."""
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        insert_legacy_history(
            session_factory,
            entries=((-2, -1, at(8)), (-1, 3, at(16))),
        )
        # Clear whatever the seeding cycle derived, so the rebuild has work.
        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE change_request SET date_start_actual_db = NULL, "
                    "date_end_actual_db = NULL, duration_actual_db = NULL, "
                    "unused_percent_actual_db = NULL, exceeded_percent_actual_db = NULL, "
                    "duration_delay_db = NULL"
                )
            )
            session.commit()

    def test_it_derives_timing_from_pre_existing_history(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        self._seed_change_without_timing(sync, session_factory)
        assert all_timing_null(timing(db))

        outcome = rebuild(session_factory, timing_service, dry_run=False)

        assert outcome.scanned == 1
        assert outcome.changed == 1
        row = timing(db)
        assert row.date_start_actual_db == at(8)
        assert row.date_end_actual_db == at(16)
        assert row.duration_actual_db == timedelta(hours=8)
        assert row.unused_percent_actual_db == Decimal("20.000")

    def test_a_second_rebuild_is_a_no_op(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        self._seed_change_without_timing(sync, session_factory)
        rebuild(session_factory, timing_service, dry_run=False)
        before = timing(db)

        second = rebuild(session_factory, timing_service, dry_run=False)

        assert second.changed == 0
        assert second.unchanged == second.scanned == 1
        assert timing(db) == before

    def test_a_dry_run_reports_the_difference_and_writes_nothing(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        self._seed_change_without_timing(sync, session_factory)

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.scanned == 1
        assert outcome.changed == 1
        assert all_timing_null(timing(db))

    def test_a_dry_run_touches_no_synchronisation_state(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        # A rebuild is not a synchronisation run.
        self._seed_change_without_timing(sync, session_factory)
        runs_before = count(db, "sync_runs")
        watermark_before = db.execute(
            text("SELECT last_successful_watermark FROM sync_state")
        ).scalar_one()

        rebuild(session_factory, timing_service, dry_run=True)

        assert count(db, "sync_runs") == runs_before
        assert (
            db.execute(text("SELECT last_successful_watermark FROM sync_state")).scalar_one()
            == watermark_before
        )

    def test_a_real_rebuild_also_leaves_synchronisation_state_alone(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        self._seed_change_without_timing(sync, session_factory)
        runs_before = count(db, "sync_runs")
        history_before = count(db, "change_state_history")

        rebuild(session_factory, timing_service, dry_run=False)

        assert count(db, "sync_runs") == runs_before
        assert count(db, "change_state_history") == history_before

    def test_a_change_with_no_history_stays_null(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        """The historical-import limitation, stated as a test.

        Rebuilding cannot invent transitions CloudVision never observed.
        """
        sync.push(change_record(updated=raw(16), state=CLOSED))

        outcome = rebuild(session_factory, timing_service, dry_run=False)

        assert outcome.scanned == 1
        assert outcome.changed == 0
        assert all_timing_null(timing(db))

    def test_batching_covers_every_change_exactly_once(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        # Keyset paging with a batch smaller than the table.
        for seed in ("1", "2", "3", "4", "5"):
            sync.push(change_record(updated=raw(7), state=SCHEDULED, seed=seed))

        outcome = rebuild(session_factory, timing_service, dry_run=False, batch_size=2)

        assert outcome.scanned == 5

    def test_the_rebuild_and_the_sync_agree(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        """One implementation, so a rebuilt value equals a synced value."""
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))
        from_sync = timing(db)

        outcome = rebuild(session_factory, timing_service, dry_run=False)

        assert outcome.changed == 0  # the sync already stored the same values
        assert timing(db) == from_sync


class TestRebuildReporting:
    """Persistence and projection status are independent dimensions.

    The historical import is exactly the case that makes this matter: every
    imported change has no observed transitions, so NULL is the correct
    result, NULL is already stored, and nothing is written. Reporting only
    `unchanged: N` reads as "everything is up to date" while hiding that not
    one of those rows has derivable timing.
    """

    def test_an_unchanged_null_projection_is_still_not_computable(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        """The correction this class exists for.

        One historical change: no transitions, NULL stored, NULL expected.
        It is `unchanged` *and* `not_computable` - not one or the other.
        """
        sync.push(change_record(updated=raw(16), state=CLOSED))
        assert count(db, "change_state_history") == 0
        assert all_timing_null(timing(db))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.scanned == 1
        # Persistence: nothing to write.
        assert outcome.changed == 0
        assert outcome.unchanged == 1
        # Projection status: nothing could be derived.
        assert outcome.not_computable == 1
        assert outcome.computable == 0
        assert outcome.reasons["no_observed_history"] == 1

    def test_the_counters_are_not_mutually_exclusive(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        """Both dimensions independently account for every scanned row."""
        for seed in ("1", "2", "3"):
            sync.push(change_record(updated=raw(16), state=CLOSED, seed=seed))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.scanned == 3
        assert outcome.changed + outcome.unchanged == outcome.scanned
        assert outcome.computable + outcome.not_computable + outcome.invalid == outcome.scanned
        # The same three rows counted in both dimensions at once.
        assert outcome.unchanged == 3
        assert outcome.not_computable == 3

    def test_the_historical_limitation_is_derived_not_assumed(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        # The count comes from the projection results; nothing is hard-coded.
        seeds = ("1", "2", "3", "4", "5", "6", "7")
        for seed in seeds:
            sync.push(change_record(updated=raw(16), state=CLOSED, seed=seed))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.not_computable == len(seeds)
        assert outcome.reasons["no_observed_history"] == len(seeds)

    def test_a_derivable_change_is_reported_as_computable(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT))
        sync.push(change_record(updated=raw(16), state=CLOSED))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.computable == 1
        assert outcome.not_computable == 0
        # Already stored by the sync, so nothing to write.
        assert outcome.changed == 0
        assert outcome.unchanged == 1

    def test_a_running_change_is_distinguished_from_one_with_no_history(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        """Two very different situations, two different reasons.

        `awaiting_close` resolves itself; `no_observed_history` never will
        without a future transition. An operator needs to tell them apart.
        """
        sync.push(change_record(updated=raw(7), state=SCHEDULED, seed="1"))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT, seed="1"))
        sync.push(change_record(updated=raw(16), state=CLOSED, seed="2"))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.not_computable == 2
        assert outcome.reasons["awaiting_close"] == 1
        assert outcome.reasons["no_observed_history"] == 1

    def test_a_mixed_table_reports_both_dimensions_coherently(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        # One fully derived, one running, one never observed moving.
        sync.push(change_record(updated=raw(7), state=SCHEDULED, seed="1"))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT, seed="1"))
        sync.push(change_record(updated=raw(16), state=CLOSED, seed="1"))
        sync.push(change_record(updated=raw(7), state=SCHEDULED, seed="2"))
        sync.push(change_record(updated=raw(9), state=IMPLEMENT, seed="2"))
        sync.push(change_record(updated=raw(16), state=CLOSED, seed="3"))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.scanned == 3
        assert outcome.computable == 1
        assert outcome.not_computable == 2
        assert outcome.invalid == 0
        assert outcome.changed + outcome.unchanged == 3

    def test_an_anomalous_change_is_reported_as_invalid(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        """Closed at 16:00 against a planned start of 20:00.

        The fallback start lands after the observed close, so the derived
        values contradict each other. That is a data-quality problem, not a
        merely incomplete projection.
        """
        late_plan = {"start_date": raw(20), "end_date": raw(22)}
        sync.push(change_record(updated=raw(7), state=SCHEDULED, **late_plan))
        sync.push(change_record(updated=raw(16), state=CLOSED, **late_plan))

        outcome = rebuild(session_factory, timing_service, dry_run=True)

        assert outcome.invalid == 1
        assert outcome.not_computable == 0
        assert outcome.reasons["actual_end_before_actual_start"] == 1

    def test_the_status_survives_an_actual_write(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
        db: Session,
    ) -> None:
        """A changed row is also classified, not only counted as written."""
        sync.push(change_record(updated=raw(7), state=SCHEDULED))
        insert_legacy_history(session_factory, entries=((-2, -1, at(8)), (-1, 3, at(16))))
        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE change_request SET date_start_actual_db = NULL, "
                    "date_end_actual_db = NULL, duration_actual_db = NULL, "
                    "unused_percent_actual_db = NULL, exceeded_percent_actual_db = NULL, "
                    "duration_delay_db = NULL"
                )
            )
            session.commit()

        outcome = rebuild(session_factory, timing_service, dry_run=False)

        assert outcome.changed == 1
        assert outcome.computable == 1
        assert timing(db).duration_actual_db == timedelta(hours=8)

    def test_the_dry_run_reports_the_same_status_as_the_real_run(
        self,
        sync: SyncHarness,
        session_factory: sessionmaker[Session],
        timing_service: ChangeTimingService,
    ) -> None:
        sync.push(change_record(updated=raw(16), state=CLOSED, seed="1"))
        sync.push(change_record(updated=raw(7), state=SCHEDULED, seed="2"))
        sync.push(change_record(updated=raw(8), state=IMPLEMENT, seed="2"))

        preview = rebuild(session_factory, timing_service, dry_run=True)
        real = rebuild(session_factory, timing_service, dry_run=False)

        assert (preview.computable, preview.not_computable, preview.invalid) == (
            real.computable,
            real.not_computable,
            real.invalid,
        )
