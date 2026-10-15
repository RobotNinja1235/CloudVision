"""The first answer against the SLA the support team set: yellow after one time, red after another.

Plain elapsed time throughout - the owner's table has no working hours in it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.dashboards.first_response_sla import THRESHOLDS, first_response_state

OPENED = datetime(2026, 8, 2, 10, 0, tzinfo=UTC)


def state(impact: str, delta: timedelta) -> str | None:
    return first_response_state(impact, OPENED, OPENED + delta)


class TestTheOwnersTable:
    def test_the_thresholds_are_the_owners_figures(self) -> None:
        assert THRESHOLDS == {
            "low": (24 * 3600, 48 * 3600),
            "normal": (12 * 3600, 24 * 3600),
            "high": (3600, 3 * 3600),
            "urgent": (15 * 60, 30 * 60),
        }

    @pytest.mark.parametrize(
        ("impact", "yellow", "red"),
        [
            ("low", timedelta(hours=24), timedelta(hours=48)),
            ("normal", timedelta(hours=12), timedelta(hours=24)),
            ("high", timedelta(hours=1), timedelta(hours=3)),
            ("urgent", timedelta(minutes=15), timedelta(minutes=30)),
        ],
    )
    def test_each_level_turns_yellow_after_its_first_time_and_red_after_its_second(
        self, impact: str, yellow: timedelta, red: timedelta
    ) -> None:
        assert state(impact, timedelta(0)) == "ok"
        # Exactly on a line is not past it.
        assert state(impact, yellow) == "ok"
        assert state(impact, yellow + timedelta(seconds=1)) == "warn"
        assert state(impact, red) == "warn"
        assert state(impact, red + timedelta(seconds=1)) == "late"

    def test_nights_and_weekends_are_counted(self) -> None:
        # Thursday evening to Sunday morning is a long wait for a High ticket, whatever the week.
        thursday = datetime(2026, 8, 6, 17, 30, tzinfo=UTC)
        sunday = datetime(2026, 8, 9, 9, 0, tzinfo=UTC)

        assert first_response_state("high", thursday, sunday) == "late"


class TestWhatCannotBeTold:
    def test_no_impact_no_answer_or_a_negative_interval_has_no_state(self) -> None:
        answered = OPENED + timedelta(hours=1)

        assert first_response_state(None, OPENED, answered) is None
        assert first_response_state("high", OPENED, None) is None
        assert first_response_state("high", None, answered) is None
        assert first_response_state("high", OPENED, OPENED - timedelta(minutes=1)) is None
        assert first_response_state("mystery", OPENED, answered) is None
