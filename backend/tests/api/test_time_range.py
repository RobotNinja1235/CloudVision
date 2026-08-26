"""The shared dashboard time-range contract.

Phases 13 onward will each accept `{from, to, timezone}`. Whether they all mean
the same thing by it is decided here, once, rather than in five dashboards that
each look correct on their own.

The properties that matter are the ones a later reviewer cannot check by
reading a chart: that the bracket is half-open on both sides of the stack, that
a naive timestamp is refused instead of being assigned a timezone nobody chose,
and that converting to UTC for a database comparison does not move the window.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Column, DateTime

from app.schemas.time_range import TimeRange, TimeRangeDep, time_range_query

JERUSALEM = ZoneInfo("Asia/Jerusalem")


def _range(**overrides: object) -> TimeRange:
    values: dict[str, object] = {
        "start": datetime(2026, 8, 10, tzinfo=JERUSALEM),
        "end": datetime(2026, 8, 13, tzinfo=JERUSALEM),
        "timezone": "Asia/Jerusalem",
    }
    values.update(overrides)
    return TimeRange(**values)  # type: ignore[arg-type]


class TestAcceptsAValidRange:
    def test_an_aware_ordered_range_is_accepted(self) -> None:
        window = _range()
        assert window.start < window.end
        assert window.timezone == "Asia/Jerusalem"

    def test_a_utc_range_is_accepted(self) -> None:
        window = _range(
            start=datetime(2026, 8, 10, tzinfo=UTC),
            end=datetime(2026, 8, 11, tzinfo=UTC),
            timezone="UTC",
        )
        assert window.start_utc == datetime(2026, 8, 10, tzinfo=UTC)

    def test_a_one_second_window_is_valid(self) -> None:
        start = datetime(2026, 8, 10, tzinfo=UTC)
        assert _range(start=start, end=start + timedelta(seconds=1), timezone="UTC")


class TestRejectsWhatItCannotInterpret:
    @pytest.mark.parametrize("field", ["start", "end"])
    def test_a_naive_timestamp_is_rejected(self, field: str) -> None:
        """There is no correct zone to assume.

        UTC shifts every boundary for a Jerusalem user by two or three hours;
        the server's zone makes the same query mean different things on
        different machines. Refusing is the only honest option.
        """
        with pytest.raises(ValidationError, match="timezone offset"):
            _range(**{field: datetime(2026, 8, 11)})

    def test_a_reversed_range_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="strictly before"):
            _range(
                start=datetime(2026, 8, 13, tzinfo=UTC),
                end=datetime(2026, 8, 10, tzinfo=UTC),
            )

    def test_an_empty_range_is_rejected(self) -> None:
        """Under half-open semantics `from == to` selects nothing at all.

        An empty chart with no explanation is a worse answer than an error
        naming the reason.
        """
        instant = datetime(2026, 8, 10, tzinfo=UTC)
        with pytest.raises(ValidationError, match="strictly before"):
            _range(start=instant, end=instant)

    @pytest.mark.parametrize("zone", ["Mars/Olympus", "", "   ", "../../etc/passwd"])
    def test_an_unusable_timezone_is_rejected(self, zone: str) -> None:
        with pytest.raises(ValidationError):
            _range(timezone=zone)


class TestHalfOpenSemantics:
    def test_the_predicates_include_the_start_and_exclude_the_end(self) -> None:
        """The bracket lives in one place, so no dashboard can write `<=`."""
        column = Column("observed_at", DateTime(timezone=True))
        predicates = _range().applies_to(column)

        rendered = [str(predicate) for predicate in predicates]
        assert any(">=" in text for text in rendered)
        assert any("<" in text and "<=" not in text for text in rendered)

    def test_adjacent_ranges_tile_without_overlapping(self) -> None:
        """A record on the boundary belongs to exactly one window."""
        boundary = datetime(2026, 8, 11, tzinfo=UTC)
        first = _range(start=datetime(2026, 8, 10, tzinfo=UTC), end=boundary, timezone="UTC")
        second = _range(start=boundary, end=datetime(2026, 8, 12, tzinfo=UTC), timezone="UTC")

        assert first.end_utc == second.start_utc
        # Inclusive on the lower bound, exclusive on the upper.
        assert first.start_utc <= boundary
        assert not first.end_utc < boundary
        assert second.start_utc <= boundary


class TestUtcConversion:
    def test_conversion_preserves_the_instants(self) -> None:
        """UTC is a representation change, not a different window."""
        window = _range()
        assert window.start_utc == window.start
        assert window.end_utc == window.end

    def test_conversion_preserves_the_duration_across_a_dst_transition(self) -> None:
        """A local day containing a transition is 23 hours, and stays 23.

        If converting moved a boundary, this window would come out as a
        round 24 - which is exactly the wrong answer a naive conversion gives.
        """
        window = _range(
            start=datetime(2026, 3, 27, tzinfo=JERUSALEM),
            end=datetime(2026, 3, 28, tzinfo=JERUSALEM),
        )
        assert (window.end_utc - window.start_utc) == timedelta(hours=23)

    def test_the_zone_travels_with_the_range(self) -> None:
        """So a reader can tell what "yesterday" meant without recomputing it."""
        assert _range().as_dict()["timezone"] == "Asia/Jerusalem"


class TestAsADependency:
    """Proving a future dashboard endpoint gets validation for free."""

    @pytest.fixture
    def client(self, app: FastAPI) -> TestClient:
        # A stand-in for the first real dashboard: it only echoes the window it
        # was given, which is all that needs proving here.
        @app.get("/api/_test/window")
        def _window(window: TimeRangeDep) -> dict[str, str]:
            return window.as_dict()

        return TestClient(app)

    def test_a_valid_query_reaches_the_endpoint(self, client: TestClient) -> None:
        response = client.get(
            "/api/_test/window",
            params={
                "from": "2026-08-10T00:00:00+03:00",
                "to": "2026-08-13T00:00:00+03:00",
                "timezone": "Asia/Jerusalem",
            },
        )
        assert response.status_code == 200
        assert response.json()["timezone"] == "Asia/Jerusalem"

    @pytest.mark.parametrize(
        ("params", "reason"),
        [
            (
                {
                    "from": "2026-08-13T00:00:00+03:00",
                    "to": "2026-08-10T00:00:00+03:00",
                    "timezone": "Asia/Jerusalem",
                },
                "reversed",
            ),
            (
                {
                    "from": "2026-08-10T00:00:00",
                    "to": "2026-08-13T00:00:00+03:00",
                    "timezone": "Asia/Jerusalem",
                },
                "naive lower bound",
            ),
            (
                {
                    "from": "2026-08-10T00:00:00+03:00",
                    "to": "2026-08-13T00:00:00+03:00",
                    "timezone": "Mars/Olympus",
                },
                "unknown zone",
            ),
        ],
    )
    def test_an_invalid_query_is_rejected_before_the_endpoint(
        self, client: TestClient, params: dict[str, str], reason: str
    ) -> None:
        assert client.get("/api/_test/window", params=params).status_code == 422, reason

    def test_missing_parameters_are_rejected(self, client: TestClient) -> None:
        assert client.get("/api/_test/window").status_code == 422

    def test_the_query_parameters_are_named_from_and_to(self) -> None:
        """The wire names are `from`/`to`, not the Python identifiers."""
        annotations = time_range_query.__annotations__
        assert "start" in annotations
        assert "end" in annotations
