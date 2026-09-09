"""How the incremental sync decides what to read.

These are the decisions that go wrong quietly: a window computed from the
clock instead of the watermark loses records permanently, and nothing about
the run looks unhealthy afterwards.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.servicenow.models import LogicalDataset
from app.services.sync.cursor import SyncCursor, build_forward_query
from app.services.sync.freshness import (
    DELAYED,
    FRESH,
    NEVER_SYNCED,
    STALE,
    FreshnessThresholds,
    classify_freshness,
    lag_seconds,
)
from app.services.sync.locking import (
    SERVICENOW_SYNC_LOCK_KEY,
    SERVICENOW_SYNC_LOCK_NAME,
    advisory_lock_key,
)
from app.services.sync.results import (
    STATUS_ALREADY_RUNNING,
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_SKIPPED,
    STATUS_SUCCEEDED,
    RecordCounts,
    SyncResult,
    TableSyncResult,
)
from app.services.sync.watermark import resolve_sync_query_start

WATERMARK = datetime(2026, 8, 19, 12, 0, 0, tzinfo=UTC)


def forward(query_from: datetime, sync_to: datetime) -> str:
    """The query the sync sends from a boundary that names no row.

    `build_sync_query` used to live in `servicenow_sync` and build this string
    by hand. Phase 15.7 replaced it: there is one query builder now, in
    `app.services.sync.cursor`, and a second one would only be a second thing
    to keep in step.
    """
    return build_forward_query("sys_updated_on", SyncCursor(query_from), sync_to, inclusive=True)


class TestQueryWindow:
    def test_query_starts_at_the_watermark_minus_the_overlap(self) -> None:
        assert resolve_sync_query_start(WATERMARK, 300) == datetime(
            2026, 8, 19, 11, 55, 0, tzinfo=UTC
        )

    def test_a_zero_overlap_reads_from_the_watermark_itself(self) -> None:
        assert resolve_sync_query_start(WATERMARK, 0) == WATERMARK

    def test_a_negative_overlap_is_rejected(self) -> None:
        # It would move the window *forwards*, skipping records.
        with pytest.raises(ValueError, match="must not be negative"):
            resolve_sync_query_start(WATERMARK, -60)

    def test_the_window_is_never_derived_from_the_clock(self) -> None:
        """The regression this whole design exists to prevent.

        A window of ``now - interval`` would start at 12:30 after a two-hour
        outage and silently abandon everything updated in between.
        """
        now = WATERMARK + timedelta(hours=2)
        query_from = resolve_sync_query_start(WATERMARK, 300)

        assert query_from < now - timedelta(minutes=30)
        assert query_from == WATERMARK - timedelta(seconds=300)

    def test_the_query_is_bounded_at_both_ends_and_ordered(self) -> None:
        query = forward(
            datetime(2026, 8, 19, 11, 55, 0, tzinfo=UTC),
            datetime(2026, 8, 19, 12, 30, 0, tzinfo=UTC),
        )
        assert query == (
            "sys_updated_on>=2026-08-19 11:55:00"
            "^sys_updated_on<=2026-08-19 12:30:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

    def test_boundaries_are_converted_to_utc(self) -> None:
        """ServiceNow compares sysparm_query against the stored UTC value."""
        israel = datetime(2026, 8, 19, 15, 0, 0, tzinfo=UTC).astimezone(ZoneInfo("Asia/Jerusalem"))
        query = forward(israel, israel + timedelta(minutes=30))
        assert "sys_updated_on>=2026-08-19 15:00:00" in query

    def test_a_naive_boundary_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            forward(datetime(2026, 8, 19, 12, 0), WATERMARK)


class TestFreshness:
    THRESHOLDS = FreshnessThresholds(delayed_after_minutes=45, stale_after_minutes=90)

    def test_a_table_that_was_never_imported_is_not_merely_stale(self) -> None:
        # It needs the historical import, not the scheduler. Collapsing the
        # two would send an operator to the wrong place.
        assert classify_freshness(None, WATERMARK, self.THRESHOLDS) == NEVER_SYNCED
        assert lag_seconds(None, WATERMARK) is None

    @pytest.mark.parametrize(
        ("minutes", "expected"),
        [(0, FRESH), (44, FRESH), (45, FRESH), (46, DELAYED), (90, DELAYED), (91, STALE)],
    )
    def test_lag_is_classified_at_the_configured_boundaries(
        self, minutes: int, expected: str
    ) -> None:
        now = WATERMARK + timedelta(minutes=minutes)
        assert classify_freshness(WATERMARK, now, self.THRESHOLDS) == expected

    def test_a_watermark_ahead_of_the_clock_reports_zero_lag(self) -> None:
        # Clock skew between CloudVision and the source, not future data.
        assert lag_seconds(WATERMARK, WATERMARK - timedelta(minutes=5)) == 0.0

    def test_thresholds_must_be_ordered(self) -> None:
        with pytest.raises(ValueError, match="not be earlier"):
            FreshnessThresholds(delayed_after_minutes=90, stale_after_minutes=45)


class TestAdvisoryLockKey:
    def test_the_key_is_stable_across_processes(self) -> None:
        """Must not depend on PYTHONHASHSEED.

        With the built-in ``hash`` two processes would derive different keys,
        each acquire "the" lock, and run overlapping cycles.
        """
        assert advisory_lock_key(SERVICENOW_SYNC_LOCK_NAME) == SERVICENOW_SYNC_LOCK_KEY
        assert advisory_lock_key("cloudvision:servicenow:incremental_sync") == (
            SERVICENOW_SYNC_LOCK_KEY
        )

    def test_the_key_fits_a_postgresql_signed_bigint(self) -> None:
        assert -(2**63) <= SERVICENOW_SYNC_LOCK_KEY < 2**63

    def test_different_names_get_different_keys(self) -> None:
        assert advisory_lock_key("cloudvision:other") != SERVICENOW_SYNC_LOCK_KEY


def table(status: str, **counts: int) -> TableSyncResult:
    return TableSyncResult(
        dataset=LogicalDataset.CHANGES,
        source_table="change_request",
        status=status,
        counts=RecordCounts(**counts),
    )


class TestResultStatus:
    def test_every_table_succeeding_makes_the_cycle_succeed(self) -> None:
        result = SyncResult(started_at=WATERMARK, tables=[table(STATUS_SUCCEEDED)] * 2)
        assert result.resolve_status() == STATUS_SUCCEEDED

    def test_one_failure_alongside_a_success_is_partial(self) -> None:
        result = SyncResult(
            started_at=WATERMARK, tables=[table(STATUS_SUCCEEDED), table(STATUS_FAILED)]
        )
        assert result.resolve_status() == STATUS_PARTIAL

    def test_a_skipped_table_still_counts_against_the_cycle(self) -> None:
        # Its window was not covered, so "succeeded" would overstate things.
        result = SyncResult(
            started_at=WATERMARK, tables=[table(STATUS_SUCCEEDED), table(STATUS_SKIPPED)]
        )
        assert result.resolve_status() == STATUS_PARTIAL

    def test_no_table_succeeding_fails_the_cycle(self) -> None:
        result = SyncResult(
            started_at=WATERMARK, tables=[table(STATUS_FAILED), table(STATUS_SKIPPED)]
        )
        assert result.resolve_status() == STATUS_FAILED

    def test_a_cycle_that_could_not_take_the_lock_is_not_a_failure(self) -> None:
        result = SyncResult.already_running(WATERMARK)
        assert result.status == STATUS_ALREADY_RUNNING
        assert result.succeeded is True
        assert result.tables == []

    def test_counts_roll_up_across_tables(self) -> None:
        result = SyncResult(
            started_at=WATERMARK,
            tables=[
                table(STATUS_SUCCEEDED, seen=10, inserted=3, updated=2, unchanged=5),
                table(STATUS_SUCCEEDED, seen=4, inserted=1, updated=0, unchanged=2, stale=1),
            ],
        )
        assert result.counts.seen == 14
        assert result.counts.inserted == 4
        assert result.counts.updated == 2
        assert result.counts.unchanged == 7
        assert result.counts.stale == 1
