"""Date phrases, resolved in code rather than by a model.

These are the tests that make the determinism claim real. Every case fixes
``now`` explicitly, so a suite run in December asserts the same thing a suite
run in July does - a time-window test that depends on the wall clock is a test
that passes until it embarrasses you.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfoNotFoundError

import pytest

from app.services.assistant import time_ranges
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

        ``האחרון`` is *rolling* by the product owner's definition - the trailing
        seven days, not the previous calendar week. The calendar reading now
        belongs to ``הקודם``/``שעבר``, which is tested below.
        """
        window = _resolve("כמה שינויים היו השבוע האחרון?")
        assert window is not None
        assert window.label == "7 הימים האחרונים"

    def test_last_month_is_not_read_as_this_month(self) -> None:
        window = _resolve("מה קרה החודש האחרון?")
        assert window is not None
        assert window.label == "30 הימים האחרונים"

    def test_previous_is_the_calendar_period_and_last_is_rolling(self) -> None:
        """The distinction Hebrew leaves to context, made explicit.

        Both readings are legitimate and they select different records, so each
        gets its own word rather than one silently standing for both.
        """
        rolling = _resolve("מה קרה בחודש האחרון?")
        calendar = _resolve("מה קרה בחודש הקודם?")
        assert rolling is not None and calendar is not None
        assert rolling.label == "30 הימים האחרונים"
        assert calendar.label == "החודש הקודם"
        assert calendar.start.day == 1, "a calendar month starts on the first"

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


class TestDirectionalOperators:
    """ "Since X" and "until X" are spans, and both were read as a single day.

    An independent review reproduced both: "מאז 2026-09-01" came back as
    1 September alone rather than the seventeen days since, and "עד 2026-09-10"
    as 10 September rather than everything before it. Each was a well-formed
    answer to a question nobody had asked.
    """

    def test_since_runs_from_the_date_to_now(self) -> None:
        # Before the frozen clock, so "since" has something to span.
        window = _resolve("מה קרה מאז 2026-08-01?")
        assert window is not None
        assert window.start.date().isoformat() == "2026-08-01"
        assert window.end == NOW.astimezone(window.end.tzinfo)
        assert (window.end - window.start).days > 1, "a span collapsed to one day"

    def test_until_runs_up_to_and_includes_the_date(self) -> None:
        window = _resolve("מה קרה עד 2026-08-10?")
        assert window is not None
        assert window.end.date().isoformat() == "2026-08-11", "the named day was excluded"
        assert window.start.year < 2000, "the left side was not opened"

    def test_a_bare_date_is_still_that_single_day(self) -> None:
        """The operators change the shape; without one, nothing changes."""
        window = _resolve("מה קרה ב-2026-03-04?")
        assert window is not None
        assert (window.end - window.start).days == 1


class TestFromADateWrittenTheShortWay:
    """ "מה מצב הטיקטים של הלקוחות מ17.10?" is *from* the seventeenth *until now*.

    The prefix מ- attached to the date is how a person writes "from", far more often than "מאז".
    Read as a bare date it answered about the seventeenth alone: a one-day list for a question
    about a span, and the answer said "ב-17/10/2026" - which looked like an answer.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "מה מצב הטיקטים של הלקוחות מ17.7?",
            "מה מצב הטיקטים מ-17.7",
            "אילו תקלות נפתחו מ 17/7",
            "אילו תקלות נפתחו מה-17.7",
            "אילו תקלות נפתחו מה-17.7.2026",
            "אילו תקלות נפתחו מ-17/7/2026",
            "אילו תקלות נפתחו מ-2026-07-17",
            "אילו תקלות נפתחו מיום 17.7",
            "אילו תקלות נפתחו מתאריך 17.7",
            "אילו תקלות נפתחו החל מ-17.7",
            "אילו תקלות נפתחו החל מ-17 ביולי",
            "אילו תקלות נפתחו מ-17 ביולי 2026",
            "אילו תקלות נפתחו מ-17.7 ועד היום",
            "אילו תקלות נפתחו מיום 17.7 ועד היום",
        ],
    )
    def test_from_a_date_is_that_day_through_now(self, question: str) -> None:
        window = _resolve(question)

        assert window is not None, question
        assert window.start.date().isoformat() == "2026-07-17", question
        assert window.end == NOW.astimezone(window.end.tzinfo), question
        assert window.label == "מאז 2026-07-17", question

    def test_a_date_with_a_preposition_that_is_not_from_is_still_that_one_day(self) -> None:
        for question in ("אילו תקלות נפתחו ב-17.7", "אילו תקלות נפתחו ביום 17.7"):
            window = _resolve(question)
            assert window is not None
            assert (window.end - window.start).days == 1, question
            assert window.label == "2026-07-17", question

    def test_from_one_date_to_another_is_the_span_between_them(self) -> None:
        for question in ("אילו תקלות נפתחו מ-17.7 עד 20.7", "אילו תקלות נפתחו בין 17.7 ל-20.7"):
            window = _resolve(question)
            assert window is not None
            assert window.label == "2026-07-17..2026-07-20", question
            assert window.end.date().isoformat() == "2026-07-21", "the named last day is included"

    @pytest.mark.parametrize(
        "question",
        ["אילו תקלות יש מ-3 צוותים", "מה מצב הטיקטים", "מה 17 הטיקטים הפתוחים"],
    )
    def test_the_prefix_does_not_turn_another_sentence_into_a_window(self, question: str) -> None:
        assert _resolve(question) is None


class TestAnExplicitYearIsKept:
    def test_a_named_month_with_a_year_resolves_to_that_year(self) -> None:
        """ "בספטמבר 2025" resolved to September *2026* - a full year out, and
        labelled "חודש ספטמבר" so the substitution was invisible."""
        window = _resolve("מה קרה בספטמבר 2025?")
        assert window is not None
        assert window.start.year == 2025
        assert window.start.month == 9
        assert "2025" in window.label

    def test_a_named_month_without_a_year_still_means_the_recent_one(self) -> None:
        window = _resolve("מה קרה בחודש אוגוסט?")
        assert window is not None
        assert (window.start.year, window.start.month) == (2026, 8)


class TestMalformedTimeIsRefused:
    """A date-shaped token that is not a date must never be dropped in silence."""

    def test_an_impossible_date_does_not_raise(self) -> None:
        """``2026-02-30`` parses as three integers and is not a date. It used to
        raise ``ValueError`` out of the planner and into the request."""
        resolution = time_ranges.resolve_window("מה קרה ב-2026-02-30?", timezone=TZ, now=NOW)
        assert resolution.is_unresolved

    def test_a_range_with_one_unreadable_endpoint_is_refused(self) -> None:
        """It used to drop the endpoint it could not read and answer about the
        first day of the range."""
        resolution = time_ranges.resolve_window(
            "מה קרה בין 2026-09-01 ל-99/99?", timezone=TZ, now=NOW
        )
        assert resolution.is_unresolved

    @pytest.mark.parametrize("question", ["מה קרה לפני שבוע?", "מה קרה בשנה הבאה?"])
    def test_a_direction_with_no_defined_semantics_is_refused(self, question: str) -> None:
        """Both fell through to the bare calendar matcher and came back as the
        *current* period - the opposite of what was asked."""
        resolution = time_ranges.resolve_window(question, timezone=TZ, now=NOW)
        assert resolution.is_unresolved, f"{question} was answered as something else"


class TestTheFuture:
    """Planned activities are about the future, so a window ahead of now resolves."""

    def test_next_month_is_the_following_calendar_month(self) -> None:
        window = _resolve("מה מתוכנן בחודש הבא?")
        assert window is not None
        assert (window.start.month, window.start.day) == ((NOW.month % 12) + 1, 1)

    def test_the_coming_week_runs_from_now(self) -> None:
        window = _resolve("אילו פעילויות מתוכננות בשבוע הקרוב?")
        assert window is not None
        assert (window.end - window.start).days == 7
        assert window.start.astimezone(UTC) == NOW

    def test_tomorrow_is_the_next_day(self) -> None:
        window = _resolve("מה מתוכנן מחר?")
        assert window is not None
        assert (window.end - window.start).days == 1
        assert window.start.date() > NOW.astimezone(window.start.tzinfo).date()


class TestNumbersWrittenAsWords:
    """A quarter is "שלושת החודשים האחרונים", and nobody types a digit for it."""

    @pytest.mark.parametrize(
        ("question", "months"),
        [
            ("אילו פעילויות היו בשלושת החודשים האחרונים?", 3),
            ("מה קרה בשלושה חודשים האחרונים?", 3),
            ("מה קרה בחודשיים האחרונים?", 2),
            ("מה קרה בשישה החודשים האחרונים?", 6),
        ],
    )
    def test_a_worded_count_of_months_is_a_calendar_window(
        self, question: str, months: int
    ) -> None:
        window = _resolve(question)
        assert window is not None
        assert window.label == f"{months} החודשים האחרונים"

    def test_worded_hours_and_days_look_back(self) -> None:
        hours = _resolve("מה קרה בשלוש השעות האחרונות?")
        days = _resolve("מה קרה בארבעת הימים האחרונים?")
        assert hours is not None and days is not None
        assert (hours.end - hours.start).total_seconds() == 3 * 3600
        assert (days.end - days.start).days == 4

    def test_a_comparison_is_not_a_time_phrase(self) -> None:
        """ "בין" opens a time range only beside something date-like."""
        resolution = time_ranges.resolve_window(
            "מה ההבדל בין RDB ל-AOF ב-Redis?", timezone=TZ, now=NOW
        )
        assert not resolution.is_unresolved
        assert resolution.window is None


class TestMonthSpans:
    def test_a_span_of_named_months_covers_both_ends(self) -> None:
        window = _resolve("כמה פעילויות בוטלו בין אוגוסט לנובמבר 2026?")
        assert window is not None
        assert (window.start.year, window.start.month, window.start.day) == (2026, 8, 1)
        assert (window.end.year, window.end.month, window.end.day) == (2026, 12, 1)

    def test_dotted_dates_are_dates(self) -> None:
        window = _resolve("כמה טיקטים נפתחו בין 1.9.2026 ל-30.9.2026?")
        assert window is not None
        assert window.start.date().isoformat() == "2026-09-01"
        assert (window.end - window.start).days == 30


class TestOneClock:
    def test_a_bare_day_month_uses_the_callers_year(self) -> None:
        """The short-date branch called ``datetime.now`` directly, so a frozen
        clock and the question disagreed about which year "1/9" meant."""
        past = datetime(2021, 5, 5, 12, 0, tzinfo=UTC)
        window = time_ranges.resolve(" מה קרה ב-1/9?", timezone=TZ, now=past)
        assert window is not None
        assert window.start.year == 2021


class TestDaylightSaving:
    """Elapsed durations are physics; calendar periods are calendar.

    Subtracting from a zone-aware datetime is wall-clock arithmetic, so on the
    night Israel leaves daylight saving "the last 2 hours" spanned three real
    ones - and the window was wrong exactly when an operator was most likely to
    be looking at it.
    """

    #: 03:00 local on the morning the clocks go back, so two hours earlier
    #: crosses the transition.
    AFTER_FALL_BACK = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)

    @pytest.mark.parametrize("hours", [2, 24])
    def test_a_rolling_window_spans_real_elapsed_time(self, hours: int) -> None:
        window = time_ranges.resolve(
            f"מה קרה ב-{hours} השעות האחרונות?", timezone=TZ, now=self.AFTER_FALL_BACK
        )
        assert window is not None
        elapsed = window.end.astimezone(UTC) - window.start.astimezone(UTC)
        assert elapsed == timedelta(hours=hours), "wall-clock arithmetic crossed a DST boundary"

    def test_the_dual_form_spans_real_elapsed_time_too(self) -> None:
        window = time_ranges.resolve(
            "מה קרה בשעתיים האחרונות?", timezone=TZ, now=self.AFTER_FALL_BACK
        )
        assert window is not None
        assert window.end.astimezone(UTC) - window.start.astimezone(UTC) == timedelta(hours=2)

    def test_a_calendar_month_still_starts_at_local_midnight(self) -> None:
        """Only elapsed durations moved to UTC. "This month" begins on the first
        at local midnight, whatever the offset was then."""
        window = time_ranges.resolve("מה קרה החודש?", timezone=TZ, now=self.AFTER_FALL_BACK)
        assert window is not None
        assert (window.start.hour, window.start.minute) == (0, 0)
        assert window.start.day == 1


class TestEnglish:
    @pytest.mark.parametrize(
        ("question", "label"),
        [
            ("what changed today?", "היום"),
            ("what changed yesterday?", "אתמול"),
            # English "last week"/"last month" are read as trailing windows, to
            # match the Hebrew they sit beside in the same conversation.
            ("what changed last week?", "7 הימים האחרונים"),
            ("what changed last month?", "30 הימים האחרונים"),
            ("what changed previous month?", "החודש הקודם"),
        ],
    )
    def test_english_phrases_resolve_to_the_same_windows(self, question: str, label: str) -> None:
        """Operational questions mix the two languages freely."""
        window = _resolve(question)
        assert window is not None
        assert window.label == label
