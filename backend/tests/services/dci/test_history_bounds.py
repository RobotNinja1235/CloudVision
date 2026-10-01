"""History ranges are bounded in local calendar days, not in elapsed hours.

The shared presets are built from the application zone's midnights. Across the
autumn clock change 93 local days last 93 days and one hour; refusing them for
that hour would make "the last three months" fail every winter.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.schemas.time_range import TimeRange
from app.services.dci.read import HOURLY_UP_TO, MAX_HISTORY_DAYS, within_local_days

ZONE = "Asia/Jerusalem"
JERUSALEM = ZoneInfo(ZONE)


def local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=JERUSALEM)


def span(start: datetime, end: datetime) -> TimeRange:
    return TimeRange(start=start, end=end, timezone=ZONE)


def test_93_local_days_across_the_autumn_change_are_allowed() -> None:
    # Israel leaves summer time on 25 October 2026.
    three_months = span(local(2026, 10, 1), local(2027, 1, 2))
    assert three_months.end_utc - three_months.start_utc == timedelta(days=93, hours=1)
    assert within_local_days(three_months, MAX_HISTORY_DAYS)


def test_one_minute_past_93_local_days_is_not() -> None:
    too_long = span(local(2026, 10, 1), local(2027, 1, 2, 0, 1))
    assert not within_local_days(too_long, MAX_HISTORY_DAYS)


def test_93_local_days_across_the_spring_change_are_allowed() -> None:
    # Israel enters summer time on 27 March 2026: the same days are shorter.
    spring = span(local(2026, 3, 1), local(2026, 6, 2))
    assert spring.end_utc - spring.start_utc == timedelta(days=93) - timedelta(hours=1)
    assert within_local_days(spring, MAX_HISTORY_DAYS)


def test_three_local_days_across_the_change_stay_hourly() -> None:
    change = span(local(2026, 10, 24), local(2026, 10, 27))
    assert change.end_utc - change.start_utc == timedelta(hours=73)
    assert within_local_days(change, HOURLY_UP_TO.days)
