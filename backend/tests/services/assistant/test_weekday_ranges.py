"""Days of the week in a question: "משלישי שעבר עד היום", "של שבוע שעבר עד יום שלישי".

The owner's two questions (2026-11-02, a Monday) were answered about the wrong days.
"ביום שלישי" was read as "יום" - today - so "משלישי שעבר עד היום" answered about today
alone, and "של שבוע שעבר עד יום שלישי" dropped its second half and answered about the
whole previous week. A weekday that cannot be placed is now refused, never guessed, and the
day that was found is in the label, so it is never silent. Every case fixes ``now``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.assistant import rendering, time_ranges
from app.services.assistant.plans import TimeAxis, TimeRange

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)

#: Monday 13:00 in Israel - the day the owner asked.
MONDAY = datetime(2026, 11, 2, 11, 0, tzinfo=UTC)
#: Tuesday 13:00 in Israel: the day itself is the weekday being asked about.
TUESDAY = datetime(2026, 11, 3, 11, 0, tzinfo=UTC)


def day(year: int, month: int, number: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, number, hour, minute, tzinfo=IL)


def window_of(
    question: str, now: datetime = MONDAY, axis: TimeAxis = TimeAxis.CREATED
) -> TimeRange:
    resolution = time_ranges.resolve_window(question, timezone=TZ, axis=axis, now=now)
    assert resolution.window is not None, resolution
    return resolution.window


def refused(question: str, now: datetime = MONDAY) -> str:
    resolution = time_ranges.resolve_window(question, timezone=TZ, now=now)
    assert resolution.is_unresolved and resolution.window is None, resolution
    return resolution.unresolved


class TestTheOwnersQuestions:
    def test_from_last_tuesday_until_today(self) -> None:
        window = window_of("תראה לי את כל הפעילויות משלישי שעבר עד היום")

        assert window.start == day(2026, 10, 27)
        assert window.end == MONDAY.astimezone(IL)  # through now, not through a whole day
        assert window.label == "מאז יום שלישי 2026-10-27"
        assert rendering._labelled_window(window.label) == "מיום שלישי 27/10/2026 ועד היום"

    def test_last_week_until_tuesday_is_that_week_up_to_the_end_of_that_tuesday(self) -> None:
        window = window_of("תראה לי את כל הפעילויות של שבוע שעבר עד יום שלישי")

        assert window.start == day(2026, 10, 25)  # the Sunday that began that week
        assert window.end == day(2026, 10, 28)  # Tuesday is included: it ends at Wednesday 00:00
        assert window.label == "יום ראשון 2026-10-25..יום שלישי 2026-10-27"
        assert (
            rendering._labelled_window(window.label)
            == "מיום ראשון 25/10/2026 ועד יום שלישי 27/10/2026"
        )

    def test_a_day_is_no_longer_read_as_today(self) -> None:
        assert window_of("מה קרה ביום שלישי").label == "יום שלישי 2026-10-27"


class TestWhichDay:
    def test_the_one_that_passed_is_before_today_even_on_that_weekday(self) -> None:
        assert window_of("ביום שלישי שעבר", now=MONDAY).start == day(2026, 10, 27)
        assert window_of("ביום שלישי שעבר", now=TUESDAY).start == day(2026, 10, 27)

    def test_the_one_that_comes_is_after_today_even_on_that_weekday(self) -> None:
        assert window_of("ביום שלישי הקרוב", now=MONDAY).start == day(2026, 11, 3)
        assert window_of("ביום שלישי הקרוב", now=TUESDAY).start == day(2026, 11, 10)

    @pytest.mark.parametrize("word", ["האחרון", "הקודם", "שעבר"])
    def test_the_words_for_the_one_that_passed(self, word: str) -> None:
        assert window_of(f"ביום ראשון {word}").start == day(2026, 11, 1)

    def test_unsaid_looks_back_for_what_was_created_and_forward_for_what_is_planned(self) -> None:
        assert window_of("ביום שלישי", now=MONDAY).start == day(2026, 10, 27)
        assert window_of("ביום שלישי", now=TUESDAY).start == day(2026, 11, 3)  # today
        planned = window_of("ביום שלישי", now=MONDAY, axis=TimeAxis.PLANNED_START)
        assert planned.start == day(2026, 11, 3)
        assert window_of("ביום שלישי", now=TUESDAY, axis=TimeAxis.PLANNED_START).start == day(
            2026, 11, 3
        )

    def test_every_name_is_read(self) -> None:
        names = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי"]
        # Tuesday 2026-11-03 looking back: Sunday 11-01, Monday 11-02, itself, then last week's.
        expected = [day(2026, 11, 1), day(2026, 11, 2), day(2026, 11, 3)]
        expected += [day(2026, 10, 28), day(2026, 10, 29), day(2026, 10, 30)]
        for name, start in zip(names, expected, strict=True):
            assert window_of(f"ביום {name}", now=TUESDAY).start == start
        assert window_of("בשבת", now=TUESDAY).start == day(2026, 10, 31)

    def test_the_preposition_may_be_attached_and_the_word_day_left_out(self) -> None:
        assert window_of("מה קרה בחמישי שעבר").start == day(2026, 10, 29)
        assert window_of("ליום רביעי הקרוב").start == day(2026, 11, 4)

    def test_english(self) -> None:
        assert window_of("what happened on friday").start == day(2026, 10, 30)
        assert window_of("tickets since last tuesday").label == "מאז יום שלישי 2026-10-27"
        assert window_of("changes until next wednesday").label == "עד יום רביעי 2026-11-04"


class TestSpans:
    def test_from_a_day_is_through_now(self) -> None:
        window = window_of("פעילויות מיום חמישי שעבר")

        assert (window.start, window.end) == (day(2026, 10, 29), MONDAY.astimezone(IL))

    def test_between_two_days_includes_the_second(self) -> None:
        window = window_of("פעילויות בין יום ראשון ליום שלישי")

        assert (window.start, window.end) == (day(2026, 10, 25), day(2026, 10, 28))

    def test_two_days_with_no_qualifier_are_the_span_that_ends_on_the_later(self) -> None:
        assert window_of("מיום ראשון עד יום שלישי", now=TUESDAY).start == day(2026, 11, 1)
        assert window_of("מיום חמישי עד יום שלישי", now=TUESDAY).start == day(2026, 10, 29)

    def test_a_qualified_start_finds_its_end_after_it(self) -> None:
        window = window_of("מיום חמישי שעבר עד יום שבת")

        assert (window.start, window.end) == (day(2026, 10, 29), day(2026, 11, 1))

    def test_a_qualified_end_finds_its_start_before_it(self) -> None:
        window = window_of("מיום ראשון עד יום שלישי הקרוב")

        assert (window.start, window.end) == (day(2026, 11, 1), day(2026, 11, 4))

    def test_until_a_coming_day_starts_now_and_until_a_past_day_starts_at_the_beginning(
        self,
    ) -> None:
        coming = window_of("עד יום שלישי הקרוב")
        past = window_of("עד יום שלישי שעבר")

        assert (coming.start, coming.end) == (MONDAY.astimezone(IL), day(2026, 11, 4))
        assert past.start.year == 1970 and past.end == day(2026, 10, 28)

    def test_the_clock_of_a_day_still_works(self) -> None:
        window = window_of("ביום שלישי שעבר בין 08:00 ל-10:00")

        assert (window.start, window.end) == (day(2026, 10, 27, 8), day(2026, 10, 27, 10))


class TestInsideACalendarWeek:
    def test_a_day_of_last_week(self) -> None:
        window = window_of("ביום חמישי של שבוע שעבר")

        assert (window.start, window.end) == (day(2026, 10, 29), day(2026, 10, 30))

    def test_from_a_day_to_the_end_of_that_week(self) -> None:
        window = window_of("בשבוע שעבר מיום שלישי")

        assert (window.start, window.end) == (day(2026, 10, 27), day(2026, 11, 1))
        assert window.label == "יום שלישי 2026-10-27..שבת 2026-10-31"

    def test_this_week_until_a_day(self) -> None:
        window = window_of("השבוע עד יום רביעי")

        assert (window.start, window.end) == (day(2026, 11, 1), day(2026, 11, 5))

    def test_next_week_on_a_day(self) -> None:
        assert window_of("בשבוע הבא ביום חמישי").start == day(2026, 11, 12)

    def test_two_days_of_a_week(self) -> None:
        window = window_of("בשבוע שעבר מיום ראשון עד יום רביעי")

        assert (window.start, window.end) == (day(2026, 10, 25), day(2026, 10, 29))

    def test_the_rolling_week_names_no_calendar_week(self) -> None:
        """The last seven days name no calendar week: the Tuesday found is the latest one."""
        assert window_of("בשבוע האחרון ביום שלישי").start == day(2026, 10, 27)


class TestWhatIsRefused:
    def test_until_a_day_with_no_direction_is_not_guessed(self) -> None:
        assert refused("פעילויות עד יום שלישי") == "עד יום שלישי"

    def test_two_separate_days_are_not_a_window(self) -> None:
        assert refused("ביום ראשון וביום שלישי") == "ביום ראשון"

    def test_from_a_day_that_has_not_come_has_no_end_to_read(self) -> None:
        assert refused("מיום שלישי הקרוב") == "מיום שלישי הקרוב"

    def test_a_span_that_runs_backwards_inside_a_week_is_refused(self) -> None:
        assert refused("בשבוע שעבר מיום רביעי עד יום ראשון") == "מיום רביעי"


class TestWordsThatAreNotDays:
    @pytest.mark.parametrize(
        "question",
        [
            "שני צוותים בשבוע האחרון",  # "two", not Monday
            "הטיקט השלישי החדש",
            "מי הראשון ברשימה",
            "כמה תקלות היו בשבוע האחרון",
        ],
    )
    def test_a_number_word_is_not_read_as_a_weekday(self, question: str) -> None:
        resolution = time_ranges.resolve_window(question, timezone=TZ, now=MONDAY)

        label = resolution.window.label if resolution.window else ""
        assert not label.startswith(("יום ", "מאז יום", "עד יום"))

    def test_a_question_with_no_weekday_is_untouched(self) -> None:
        assert window_of("מה קרה אתמול").label == "אתמול"
        assert window_of("מה קרה השבוע").label == "השבוע"


class TestAroundTheClockChange:
    def test_the_day_the_clocks_go_back_is_twenty_five_hours_long(self) -> None:
        # Monday 2026-10-26, the morning after Israel returned to winter time on Sunday the 25th.
        now = datetime(2026, 10, 26, 8, 0, tzinfo=UTC)

        window = window_of("ביום ראשון שעבר", now=now)

        assert window.start == day(2026, 10, 25) and window.end == day(2026, 10, 26)
        assert (
            window.end - window.start
        ).total_seconds() == 24 * 3600  # wall clock: midnight to midnight
        assert (
            window.end.astimezone(UTC) - window.start.astimezone(UTC)
        ).total_seconds() == 25 * 3600

    def test_a_span_across_the_change_ends_at_local_midnight(self) -> None:
        now = datetime(2026, 10, 27, 8, 0, tzinfo=UTC)

        window = window_of("מיום חמישי שעבר עד יום שלישי", now=now)

        assert window.start == day(2026, 10, 22) and window.end == day(2026, 10, 28)
        assert window.start.utcoffset().total_seconds() == 3 * 3600  # still summer time
        assert window.end.utcoffset().total_seconds() == 2 * 3600  # winter time


class TestTheWordsOfTheAnswer:
    @pytest.mark.parametrize(
        ("label", "said"),
        [
            ("יום שלישי 2026-10-27", "ביום שלישי 27/10/2026"),
            ("שבת 2026-10-31", "בשבת 31/10/2026"),
            ("מאז יום שלישי 2026-10-27", "מיום שלישי 27/10/2026 ועד היום"),
            ("מאז שבת 2026-10-31", "משבת 31/10/2026 ועד היום"),
            ("עד יום שלישי 2026-11-03", "עד יום שלישי 03/11/2026"),
            (
                "יום שלישי 2026-10-27..שבת 2026-10-31",
                "מיום שלישי 27/10/2026 ועד שבת 31/10/2026",
            ),
        ],
    )
    def test_each_label_is_said_the_way_a_person_says_it(self, label: str, said: str) -> None:
        assert rendering._labelled_window(label) == said

    def test_the_labels_that_existed_are_said_as_before(self) -> None:
        assert rendering._labelled_window("מאז 2026-10-17") == "מ-17/10/2026 ועד היום"
        assert rendering._labelled_window("2026-10-17") == "ב-17/10/2026"
        assert rendering._labelled_window("עד 2026-10-17") == "עד 17/10/2026"
