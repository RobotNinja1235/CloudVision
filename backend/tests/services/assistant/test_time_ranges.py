"""Date phrases, resolved in code rather than by a model.

These are the tests that make the determinism claim real. Every case fixes
``now`` explicitly, so a suite run in December asserts the same thing a suite
run in July does - a time-window test that depends on the wall clock is a test
that passes until it embarrasses you.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfoNotFoundError

import pytest

from app.services.assistant.plans import TimeAxis, TimeRange
from app.services.assistant.time_ranges import resolve

TZ = "Asia/Jerusalem"

#: A Wednesday, chosen so week boundaries are visible rather than degenerate.
NOW = datetime(2026, 8, 12, 15, 30, tzinfo=UTC)


def _resolve(question: str, **kwargs: Any) -> TimeRange | None:
    return resolve(question, timezone=TZ, now=NOW, **kwargs)


class TestNoWindow:
    def test_a_question_with_no_time_phrase_resolves_to_nothing(self) -> None:
        """``None`` is the common answer and must stay a real one.

        Defaulting to "the last 30 days" here would silently drop records the
        user never excluded, and the answer would look complete.
        """
        assert _resolve("כמה שינויים היו?") is None
        assert _resolve("what changed in the storage service?") is None


class TestLongestPhraseWins:
    def test_last_week_is_not_read_as_this_week(self) -> None:
        """The phrase for last week contains the phrase for this week.

        A shorter match here answers a different question than the one asked,
        and nothing in the output would show the substitution.
        """
        window = _resolve("כמה שינויים היו השבוע האחרון?")
        assert window is not None
        assert window.label == "השבוע שעבר"

    def test_last_month_is_not_read_as_this_month(self) -> None:
        window = _resolve("מה קרה החודש האחרון?")
        assert window is not None
        assert window.label == "החודש שעבר"

    def test_this_week_still_resolves_on_its_own(self) -> None:
        window = _resolve("כמה שינויים היו השבוע?")
        assert window is not None
        assert window.label == "השבוע"


class TestBoundaries:
    def test_a_day_range_is_half_open(self) -> None:
        """``start <= t < end``.

        Two adjacent days must not both contain midnight, or a record lands in
        both and every count that touches the boundary is off by one.
        """
        today = _resolve("מה קרה היום?")
        yesterday = _resolve("מה קרה אתמול?")
        assert today is not None and yesterday is not None
        assert yesterday.end == today.start
        assert (today.end - today.start).days == 1

    def test_the_week_starts_on_sunday(self) -> None:
        """The working week this product is used in, not Python's default."""
        window = _resolve("כמה שינויים היו השבוע?")
        assert window is not None
        # isoweekday: Sunday is 7.
        assert window.start.isoweekday() == 7
        assert (window.start.hour, window.start.minute, window.start.second) == (0, 0, 0)

    def test_last_month_ends_where_this_month_begins(self) -> None:
        previous = _resolve("מה קרה החודש שעבר?")
        current = _resolve("מה קרה החודש?")
        assert previous is not None and current is not None
        assert previous.end == current.start
        assert previous.start.day == 1


class TestExplicitDates:
    def test_an_iso_date_becomes_that_single_day(self) -> None:
        window = _resolve("מה קרה ב-2026-03-04?")
        assert window is not None
        assert window.label == "2026-03-04"
        assert (window.start.year, window.start.month, window.start.day) == (2026, 3, 4)
        assert (window.end - window.start).days == 1

    def test_a_local_date_is_read_day_first(self) -> None:
        """``04/03/2026`` is 4 March - the format the product displays."""
        window = _resolve("מה קרה ב-04/03/2026?")
        assert window is not None
        assert (window.start.month, window.start.day) == (3, 4)

    def test_two_dates_become_an_inclusive_span(self) -> None:
        """The end date the user named is inside the window they asked for."""
        window = _resolve("מה קרה בין 2026-03-04 ל-2026-03-06?")
        assert window is not None
        assert window.start.day == 4
        assert window.end.day == 7, "the last named day was excluded from its own range"
        assert window.label == "2026-03-04..2026-03-06"

    def test_an_explicit_date_beats_a_vague_phrase(self) -> None:
        """Stated beats inferred whenever a question carries both."""
        window = _resolve("מה קרה לאחרונה, נגיד ב-2026-03-04?")
        assert window is not None
        assert window.label == "2026-03-04"


class TestVaguePhrases:
    def test_recently_carries_its_assumption_in_the_label(self) -> None:
        """A vague phrase has no defined boundary, so the one used is shown.

        An assumption the reader can see is a different thing from one they
        cannot, and this label is what reaches the prompt and the answer.
        """
        window = _resolve("מה קרה לאחרונה?", default_recent_days=14)
        assert window is not None
        assert "14" in window.label
        assert (window.end - window.start).days == 14


class TestAxis:
    def test_the_axis_travels_with_the_range(self) -> None:
        """Opened-this-month and updated-this-month select different records.

        Neither reading is more natural, so the axis is carried explicitly
        rather than assumed by whatever executes the range.
        """
        window = _resolve("כמה שינויים היו החודש?", axis=TimeAxis.UPDATED)
        assert window is not None
        assert window.axis is TimeAxis.UPDATED


class TestTimezone:
    def test_the_window_is_anchored_to_the_configured_zone(self) -> None:
        """Midnight in Jerusalem, not midnight in UTC."""
        window = resolve("מה קרה היום?", timezone=TZ, now=NOW)
        assert window is not None
        offset = window.start.utcoffset()
        assert offset is not None
        assert offset.total_seconds() != 0, "the window was anchored to UTC, not the app timezone"

    def test_an_unknown_timezone_fails_loudly(self) -> None:
        """A misconfigured zone must not quietly become UTC."""
        with pytest.raises(ZoneInfoNotFoundError):
            resolve("מה קרה היום?", timezone="Mars/Olympus", now=NOW)


class TestEnglish:
    @pytest.mark.parametrize(
        ("question", "label"),
        [
            ("what changed today?", "היום"),
            ("what changed yesterday?", "אתמול"),
            ("what changed last week?", "השבוע שעבר"),
            ("what changed last month?", "החודש שעבר"),
        ],
    )
    def test_english_phrases_resolve_to_the_same_windows(self, question: str, label: str) -> None:
        """Operational questions mix the two languages freely."""
        window = _resolve(question)
        assert window is not None
        assert window.label == label
