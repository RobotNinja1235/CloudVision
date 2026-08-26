"""Turning "החודש האחרון" into two timestamps and a named axis.

Deterministic on purpose. A model asked to interpret a date phrase will produce
something plausible every time, including when it is wrong, and a time window
that is quietly off by a week turns every count in the answer into a confident
lie. So the common expressions are resolved here, in code, against the
configured application timezone.

Two decisions this module refuses to make silently.

**Which axis.** "נפתחו החודש" and "עודכנו החודש" select different records, and
neither is more natural than the other. The axis travels with the range rather
than being assumed by whatever executes it - see :class:`TimeAxis`.

**What a vague phrase means.** "לאחרונה" has no defined boundary, so it uses a
configured window and the range it resolved to is carried in ``label`` and
surfaced in the answer. An assumption the user can see is a different thing
from one they cannot.

Boundaries are half-open at the end - ``start <= t < end`` - because a range
ending at midnight and a range starting at midnight must not both contain the
same record.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.assistant.plans import TimeAxis, TimeRange

#: Phrases that name a window, mapped to how many days back it opens. Hebrew
#: first because that is what the product is used in; the English forms are
#: here because operational questions mix the two freely.
_TODAY = ("היום", "today")
_YESTERDAY = ("אתמול", "yesterday")
_THIS_WEEK = ("השבוע", "this week")
_LAST_WEEK = ("השבוע האחרון", "השבוע שעבר", "last week", "past week")
_THIS_MONTH = ("החודש", "this month")
_LAST_MONTH = ("החודש האחרון", "החודש שעבר", "last month", "past month")
_RECENTLY = ("לאחרונה", "recently")

#: ``YYYY-MM-DD`` and ``DD/MM/YYYY``. The second is the format the product
#: shows, so it is the one people paste back in.
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_LOCAL_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def _zone(timezone: str) -> ZoneInfo:
    return ZoneInfo(timezone)


def _day_start(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _week_start(moment: datetime) -> datetime:
    """Sunday, because that is the working week this product is used in.

    Python's ``weekday()`` calls Monday 0, so Sunday is 6 and the offset is
    ``(weekday + 1) % 7``.
    """
    return _day_start(moment) - timedelta(days=(moment.weekday() + 1) % 7)


def _month_start(moment: datetime) -> datetime:
    return _day_start(moment).replace(day=1)


def _previous_month(moment: datetime) -> tuple[datetime, datetime]:
    start_of_this = _month_start(moment)
    end = start_of_this
    start = (start_of_this - timedelta(days=1)).replace(day=1)
    return start, end


def _contains(question: str, phrases: tuple[str, ...]) -> bool:
    lowered = question.lower()
    return any(phrase.lower() in lowered for phrase in phrases)


def _explicit_range(question: str, zone: ZoneInfo, axis: TimeAxis) -> TimeRange | None:
    """A range the question stated outright, in either supported format."""
    dates: list[datetime] = []
    for year, month, day in _ISO_DATE.findall(question):
        dates.append(datetime(int(year), int(month), int(day), tzinfo=zone))
    for day, month, year in _LOCAL_DATE.findall(question):
        dates.append(datetime(int(year), int(month), int(day), tzinfo=zone))
    if not dates:
        return None
    dates.sort()
    if len(dates) == 1:
        start = dates[0]
        return TimeRange(start, start + timedelta(days=1), axis, label=start.date().isoformat())
    start, end = dates[0], dates[-1] + timedelta(days=1)
    return TimeRange(
        start, end, axis, label=f"{start.date().isoformat()}..{dates[-1].date().isoformat()}"
    )


def resolve(
    question: str,
    *,
    timezone: str,
    axis: TimeAxis = TimeAxis.CREATED,
    now: datetime | None = None,
    default_recent_days: int = 30,
) -> TimeRange | None:
    """The window this question asks about, or None when it asks about no window.

    ``None`` is a real answer and the common one. Most questions carry no time
    constraint at all, and inventing a default window for them would silently
    hide records the user never excluded.
    """
    zone = _zone(timezone)
    moment = (now or datetime.now(UTC)).astimezone(zone)

    explicit = _explicit_range(question, zone, axis)
    if explicit is not None:
        return explicit

    # Longest phrases first: "השבוע האחרון" contains "השבוע", and the shorter
    # match would silently answer a different question.
    if _contains(question, _LAST_MONTH):
        start, end = _previous_month(moment)
        return TimeRange(start, end, axis, label="החודש שעבר")
    if _contains(question, _LAST_WEEK):
        end = _week_start(moment)
        return TimeRange(end - timedelta(days=7), end, axis, label="השבוע שעבר")
    if _contains(question, _THIS_MONTH):
        return TimeRange(_month_start(moment), moment, axis, label="החודש")
    if _contains(question, _THIS_WEEK):
        return TimeRange(_week_start(moment), moment, axis, label="השבוע")
    if _contains(question, _YESTERDAY):
        start = _day_start(moment) - timedelta(days=1)
        return TimeRange(start, start + timedelta(days=1), axis, label="אתמול")
    if _contains(question, _TODAY):
        start = _day_start(moment)
        return TimeRange(start, start + timedelta(days=1), axis, label="היום")
    if _contains(question, _RECENTLY):
        start = _day_start(moment) - timedelta(days=default_recent_days)
        return TimeRange(start, moment, axis, label=f"לאחרונה ({default_recent_days} ימים אחרונים)")
    return None


__all__ = ["resolve"]
