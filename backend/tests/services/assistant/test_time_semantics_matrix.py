"""The time phrases of the Hebrew questions, against one frozen clock and the Israeli zone.

Every case fixes ``now``: ``2026-10-16T06:18:12+03:00``, a Friday. A suite run in December
asserts what a suite run in July does. Boundaries are compared as UTC instants, because the
database is asked in UTC and the language is read in ``Asia/Jerusalem`` - and because the weeks
the clocks change are not 168 hours long.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.assistant import time_ranges
from app.services.assistant.plans import TimeAxis, TimeRange

TZ = "Asia/Jerusalem"
ZONE = ZoneInfo(TZ)
NOW = datetime(2026, 10, 16, 6, 18, 12, tzinfo=ZONE)


def window_of(
    question: str, *, now: datetime = NOW, axis: TimeAxis = TimeAxis.CREATED
) -> TimeRange:
    resolution = time_ranges.resolve_window(question, timezone=TZ, axis=axis, now=now)
    assert resolution.window is not None, (question, resolution)
    return resolution.window


def utc(window: TimeRange) -> tuple[str, str]:
    """The window's two instants in UTC, ``YYYY-MM-DDTHH:MM``."""
    return (
        window.start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M"),
        window.end.astimezone(UTC).strftime("%Y-%m-%dT%H:%M"),
    )


def hours(window: TimeRange) -> float:
    """Elapsed hours, from the UTC instants and not the clock faces."""
    return (window.end.astimezone(UTC) - window.start.astimezone(UTC)).total_seconds() / 3600


def refused(question: str, *, now: datetime = NOW) -> str:
    resolution = time_ranges.resolve_window(question, timezone=TZ, now=now)
    assert resolution.is_unresolved, (question, resolution)
    return resolution.unresolved


class TestTheDaysAroundNow:
    def test_tomorrow_is_the_local_calendar_day(self) -> None:
        assert utc(window_of("פעילויות מחר")) == ("2026-10-16T21:00", "2026-10-17T21:00")

    def test_the_day_after_tomorrow(self) -> None:
        assert utc(window_of("פעילויות מחרתיים")) == ("2026-10-17T21:00", "2026-10-18T21:00")

    def test_yesterday_and_today_meet_without_a_gap_or_an_overlap(self) -> None:
        yesterday, today = window_of("מה קרה אתמול"), window_of("מה קרה היום")

        assert yesterday.end == today.start

    def test_just_after_local_midnight_today_is_the_new_day_though_utc_is_still_the_old_one(
        self,
    ) -> None:
        """00:30 on the 17th in Israel is 21:30 on the 16th in UTC: the language wins."""
        late = datetime(2026, 10, 16, 21, 30, tzinfo=UTC)

        assert utc(window_of("מה קרה היום", now=late)) == ("2026-10-16T21:00", "2026-10-17T21:00")

    def test_one_second_before_local_midnight_tomorrow_is_still_the_next_day(self) -> None:
        late = datetime(2026, 10, 16, 23, 59, 59, tzinfo=ZONE)

        assert utc(window_of("פעילויות מחר", now=late)) == ("2026-10-16T21:00", "2026-10-17T21:00")

    def test_the_clock_is_the_callers_not_the_machines(self) -> None:
        other = datetime(2027, 2, 3, 12, 0, tzinfo=ZONE)

        assert window_of("פעילויות מחר", now=other).start.date().isoformat() == "2027-02-04"


class TestWeeks:
    def test_the_week_begins_on_sunday(self) -> None:
        week = window_of("מה קרה השבוע")

        assert week.start.isoformat() == "2026-10-11T00:00:00+03:00"
        assert week.start.isoweekday() == 7

    def test_a_saturday_is_still_in_the_week_that_began_the_sunday_before(self) -> None:
        saturday = datetime(2026, 10, 17, 22, 0, tzinfo=ZONE)

        assert window_of("מה קרה השבוע", now=saturday).start.isoformat().startswith("2026-10-11")

    def test_next_week_is_the_following_calendar_week(self) -> None:
        window = window_of("פעילויות שבוע הבא")

        assert window.start.isoformat() == "2026-10-18T00:00:00+03:00"
        assert window.end.isoformat() == "2026-10-25T00:00:00+03:00"
        assert window.label == "השבוע הבא"

    def test_last_week_is_the_calendar_week_before(self) -> None:
        window = window_of("פעילויות שבוע שעבר")

        assert window.start.isoformat() == "2026-10-04T00:00:00+03:00"
        assert window.end.isoformat() == "2026-10-11T00:00:00+03:00"

    def test_a_week_that_holds_the_clocks_going_back_is_169_hours(self) -> None:
        """25 October 2026: 02:00 becomes 01:00. The week of it is not 168 hours."""
        window = window_of("פעילויות שבוע הבא", now=datetime(2026, 10, 20, 10, 0, tzinfo=ZONE))

        assert utc(window) == ("2026-10-24T21:00", "2026-10-31T22:00")
        assert hours(window) == 169

    def test_an_ordinary_week_is_168_hours(self) -> None:
        assert hours(window_of("פעילויות שבוע הבא")) == 168


class TestMonths:
    def test_next_month_is_the_calendar_month_not_thirty_days(self) -> None:
        window = window_of("פעילויות החודש הבא")

        assert window.start.isoformat() == "2026-11-01T00:00:00+02:00"
        assert window.end.isoformat() == "2026-12-01T00:00:00+02:00"
        assert utc(window) == ("2026-10-31T22:00", "2026-11-30T22:00")

    def test_next_month_of_a_31_day_month_is_31_days(self) -> None:
        window = window_of("פעילויות בחודש הבא", now=datetime(2026, 11, 20, tzinfo=ZONE))

        assert (window.end.date() - window.start.date()).days == 31

    def test_the_month_that_holds_the_clocks_going_back_is_745_hours(self) -> None:
        window = window_of("פעילויות החודש שעבר", now=datetime(2026, 11, 5, tzinfo=ZONE))

        assert utc(window) == ("2026-09-30T21:00", "2026-10-31T22:00")
        assert hours(window) == 31 * 24 + 1

    def test_a_year_boundary(self) -> None:
        window = window_of("פעילויות החודש הבא", now=datetime(2026, 12, 15, tzinfo=ZONE))

        assert window.start.isoformat() == "2027-01-01T00:00:00+02:00"
        assert window.end.isoformat() == "2027-02-01T00:00:00+02:00"


class TestDaylightSavingDays:
    def test_the_day_the_clocks_go_back_is_25_hours(self) -> None:
        window = window_of("פעילויות ב-25/10")

        assert utc(window) == ("2026-10-24T21:00", "2026-10-25T22:00")
        assert hours(window) == 25

    def test_the_day_the_clocks_go_forward_is_23_hours(self) -> None:
        window = window_of("פעילויות ב-27/3")

        assert utc(window) == ("2026-03-26T22:00", "2026-03-27T21:00")
        assert hours(window) == 23

    def test_no_fixed_offset_is_used(self) -> None:
        summer = window_of("פעילויות ב-2026-07-01")
        winter = window_of("פעילויות ב-2026-01-01")

        assert summer.start.utcoffset().total_seconds() == 3 * 3600  # type: ignore[union-attr]
        assert winter.start.utcoffset().total_seconds() == 2 * 3600  # type: ignore[union-attr]


class TestHoursOfADay:
    def test_a_range_that_crosses_midnight_runs_into_the_next_day(self) -> None:
        window = window_of("פעילויות בין 22:00 ל-02:00")

        assert window.start.isoformat() == "2026-10-16T22:00:00+03:00"
        assert window.end.isoformat() == "2026-10-17T02:00:00+03:00"
        assert hours(window) == 4

    def test_hours_of_tomorrow(self) -> None:
        window = window_of("פעילויות מחר בין 08:00 ל-10:00")

        assert utc(window) == ("2026-10-17T05:00", "2026-10-17T07:00")
        assert window.label == "מחר 08:00–10:00"

    def test_hours_of_a_named_date(self) -> None:
        window = window_of("פעילויות ב-20 באוקטובר בין 13:30 ל-14:45")

        assert window.start.isoformat() == "2026-10-20T13:30:00+03:00"
        assert window.end.isoformat() == "2026-10-20T14:45:00+03:00"

    def test_the_hours_are_wall_clock_on_the_night_the_clocks_change(self) -> None:
        """22:00 to 02:00 that night is five real hours: 01:00 happens twice."""
        window = window_of("פעילויות ב-24/10 בין 22:00 ל-02:00")

        assert utc(window) == ("2026-10-24T19:00", "2026-10-25T00:00")
        assert hours(window) == 5

    def test_a_range_that_is_not_after_its_start_is_the_next_morning(self) -> None:
        assert hours(window_of("בין 10:00 ל-10:00")) == 24

    def test_the_end_is_exclusive(self) -> None:
        window = window_of("פעילויות מחר בין 08:00 ל-10:00")

        assert window.end.hour == 10 and window.end.minute == 0

    @pytest.mark.parametrize(
        "question",
        [
            "פעילויות בשעה 14:00",
            "מה היה מחר ב-14:00",
            "פעילויות בין 25:00 ל-26:00",
            "פעילויות בין 10:61 ל-11:00",
        ],
    )
    def test_a_clock_that_is_not_a_range_is_refused_not_widened_to_the_day(
        self, question: str
    ) -> None:
        assert refused(question)

    def test_hours_over_several_days_are_refused_not_answered_for_all_of_them(self) -> None:
        assert refused("פעילויות השבוע בין 08:00 ל-10:00")
        assert refused("פעילויות החודש הבא בין 08:00 ל-10:00")

    def test_a_date_with_a_time_on_it_is_refused_not_read_as_the_whole_day(self) -> None:
        assert refused("מה קרה ב-2026-10-15 14:00")


class TestDatesWrittenOutInHebrew:
    def test_a_day_and_a_month_name_is_that_day_not_the_month(self) -> None:
        window = window_of("פעילויות ב-20 באוקטובר")

        assert window.start.isoformat() == "2026-10-20T00:00:00+03:00"
        assert window.end.isoformat() == "2026-10-21T00:00:00+03:00"

    def test_the_year_is_the_one_written(self) -> None:
        window = window_of("פעילויות ב-20 באוקטובר 2025")

        assert window.start.date().isoformat() == "2025-10-20"

    def test_without_a_year_it_is_the_year_of_the_clock_asked(self) -> None:
        window = window_of("פעילויות ב-3 בינואר", now=datetime(2027, 6, 1, tzinfo=ZONE))

        assert window.start.date().isoformat() == "2027-01-03"

    def test_two_days_of_one_month(self) -> None:
        window = window_of("פעילויות בין 1 ל-10 באוקטובר")

        assert window.start.date().isoformat() == "2026-10-01"
        assert window.end.date().isoformat() == "2026-10-11"
        assert window.label == "2026-10-01..2026-10-10"

    def test_a_day_that_the_month_does_not_have_is_refused(self) -> None:
        assert refused("פעילויות ב-31 בנובמבר")

    def test_a_whole_named_month_is_still_the_month(self) -> None:
        window = window_of("פעילויות באוקטובר")

        assert window.start.date().isoformat() == "2026-10-01"
        assert window.end.date().isoformat() == "2026-11-01"


class TestDatesWrittenWithDots:
    def test_a_range_of_dotted_dates(self) -> None:
        window = window_of("פעילויות בין 1.10 ל-10.10")

        assert window.start.date().isoformat() == "2026-10-01"
        assert window.end.date().isoformat() == "2026-10-11"

    def test_from_until(self) -> None:
        window = window_of("פעילויות מ-1.11 עד 5.11")

        assert window.start.date().isoformat() == "2026-11-01"
        assert window.end.date().isoformat() == "2026-11-06"

    def test_one_dotted_date_after_a_preposition(self) -> None:
        window = window_of("פעילויות ב-3.5")

        assert window.start.date().isoformat() == "2026-05-03"
        assert window.end.date().isoformat() == "2026-05-04"

    def test_a_dotted_date_that_the_calendar_lacks_is_refused(self) -> None:
        assert refused("פעילויות ב-31.2")

    @pytest.mark.parametrize(
        "question",
        [
            "כמה נפח נשאר: 3.5 TB",
            "שדרוג ל-3.15",
            "גרסה 4.2 של השירות",
            "עדכון מגרסה 12.40",
        ],
    )
    def test_a_number_that_is_not_a_date_is_left_alone(self, question: str) -> None:
        resolution = time_ranges.resolve_window(question, timezone=TZ, now=NOW)

        assert resolution.window is None and not resolution.is_unresolved, question


class TestWhatIsNotATimeQuestion:
    def test_no_time_phrase_is_no_window_and_no_refusal(self) -> None:
        resolution = time_ranges.resolve_window("כמה טיקטים יש בשירות Redis", timezone=TZ, now=NOW)

        assert resolution.window is None and not resolution.is_unresolved

    def test_a_ticket_number_is_not_a_clock(self) -> None:
        resolution = time_ranges.resolve_window("הצג את INC0012345: 12", timezone=TZ, now=NOW)

        assert resolution.window is None and not resolution.is_unresolved
