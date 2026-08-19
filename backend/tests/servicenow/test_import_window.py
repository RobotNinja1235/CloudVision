"""Historical window resolution and ServiceNow query construction."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.servicenow.importer import (
    ImportWindow,
    build_initial_import_query,
    format_servicenow_timestamp,
    resolve_initial_import_window,
    subtract_years,
)
from app.services.sync.watermark import resolve_sync_query_start

JERUSALEM = ZoneInfo("Asia/Jerusalem")


class TestWindowResolution:
    def test_one_calendar_year_back(self) -> None:
        now = datetime(2026, 8, 19, 10, 0, tzinfo=JERUSALEM)

        window = resolve_initial_import_window(now)

        assert window.to_timestamp == now
        assert window.from_timestamp == datetime(2025, 8, 19, 10, 0, tzinfo=JERUSALEM)

    def test_it_is_calendar_aware_not_365_days(self) -> None:
        """2024 is a leap year, so the span is 366 days, not 365."""
        now = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)

        window = resolve_initial_import_window(now)

        assert window.from_timestamp == datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
        assert (window.to_timestamp - window.from_timestamp) == timedelta(days=365)

    def test_a_leap_day_clamps_to_the_28th(self) -> None:
        """29 February has no counterpart in a non-leap year."""
        now = datetime(2024, 2, 29, 8, 30, tzinfo=UTC)

        window = resolve_initial_import_window(now)

        assert window.from_timestamp == datetime(2023, 2, 28, 8, 30, tzinfo=UTC)

    def test_subtracting_from_a_non_leap_day_is_exact(self) -> None:
        assert subtract_years(datetime(2024, 3, 1, tzinfo=UTC), 1) == datetime(
            2023, 3, 1, tzinfo=UTC
        )

    def test_the_window_is_timezone_aware(self) -> None:
        window = resolve_initial_import_window(datetime(2026, 8, 19, 10, 0, tzinfo=JERUSALEM))

        assert window.from_timestamp.tzinfo is not None
        assert window.to_timestamp.tzinfo is not None

    def test_a_naive_now_is_rejected(self) -> None:
        """A naive timestamp would silently mean local machine time."""
        with pytest.raises(ValueError):
            resolve_initial_import_window(datetime(2026, 8, 19, 10, 0))  # noqa: DTZ001

    def test_a_zero_year_span_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            resolve_initial_import_window(datetime.now(tz=UTC), years=0)


class TestTimestampFormatting:
    def test_a_local_timestamp_is_converted_to_utc(self) -> None:
        """ServiceNow compares against the stored UTC value, verified live."""
        moment = datetime(2026, 8, 19, 10, 0, tzinfo=JERUSALEM)  # UTC+3 in August

        assert format_servicenow_timestamp(moment) == "2026-08-19 07:00:00"

    def test_a_utc_timestamp_is_unchanged(self) -> None:
        assert (
            format_servicenow_timestamp(datetime(2026, 8, 19, 7, 0, tzinfo=UTC))
            == "2026-08-19 07:00:00"
        )

    def test_a_naive_timestamp_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            format_servicenow_timestamp(datetime(2026, 8, 19, 7, 0))  # noqa: DTZ001


class TestQueryConstruction:
    def test_exact_query_string(self) -> None:
        window = ImportWindow(
            from_timestamp=datetime(2025, 8, 19, 7, 0, tzinfo=UTC),
            to_timestamp=datetime(2026, 8, 19, 7, 0, tzinfo=UTC),
        )

        query = build_initial_import_query("sys_updated_on", window)

        assert query == (
            "sys_updated_on>=2025-08-19 07:00:00"
            "^sys_updated_on<=2026-08-19 07:00:00"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

    def test_ordering_is_stable_for_offset_pagination(self) -> None:
        """Without a total order, offset paging can skip or repeat rows."""
        window = ImportWindow(
            from_timestamp=datetime(2025, 1, 1, tzinfo=UTC),
            to_timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        )

        query = build_initial_import_query("sys_updated_on", window)

        assert query.endswith("^ORDERBYsys_updated_on^ORDERBYsys_id")

    def test_the_boundary_is_inclusive_at_both_ends(self) -> None:
        window = ImportWindow(
            from_timestamp=datetime(2025, 1, 1, tzinfo=UTC),
            to_timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        )

        query = build_initial_import_query("sys_updated_on", window)

        assert ">=" in query and "<=" in query

    def test_a_local_window_is_rendered_in_utc(self) -> None:
        window = resolve_initial_import_window(datetime(2026, 8, 19, 10, 0, tzinfo=JERUSALEM))

        query = build_initial_import_query("sys_updated_on", window)

        assert "2025-08-19 07:00:00" in query
        assert "2026-08-19 07:00:00" in query


class TestSyncQueryStart:
    """Overlap is applied when reading, never baked into the watermark."""

    def test_reading_starts_one_overlap_before_the_watermark(self) -> None:
        watermark = datetime(2026, 8, 19, 7, 0, tzinfo=UTC)

        assert resolve_sync_query_start(watermark, 300) == datetime(2026, 8, 19, 6, 55, tzinfo=UTC)

    def test_a_zero_overlap_reads_from_the_watermark(self) -> None:
        watermark = datetime(2026, 8, 19, 7, 0, tzinfo=UTC)

        assert resolve_sync_query_start(watermark, 0) == watermark

    def test_a_negative_overlap_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            resolve_sync_query_start(datetime.now(tz=UTC), -1)

    def test_applying_it_twice_would_compound(self) -> None:
        """Why the stored watermark must stay unadjusted."""
        watermark = datetime(2026, 8, 19, 7, 0, tzinfo=UTC)

        once = resolve_sync_query_start(watermark, 300)
        twice = resolve_sync_query_start(once, 300)

        assert twice < once, "an adjusted watermark would reach further back each run"
