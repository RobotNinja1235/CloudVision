"""Turning "החודש האחרון" into two timestamps and a named axis.

Deterministic on purpose. A model asked to interpret a date phrase will produce
something plausible every time, including when it is wrong, and a time window
that is quietly off by a week turns every count in the answer into a confident
lie. So the common expressions are resolved here, in code, against the
configured application timezone.

Three decisions this module refuses to make silently.

**Which axis.** "נפתחו החודש" and "עודכנו החודש" select different records, and
neither is more natural than the other. The axis travels with the range rather
than being assumed by whatever executes it - see :class:`TimeAxis`.

**What a vague phrase means.** "לאחרונה" has no defined boundary, so it uses a
configured window and the range it resolved to is carried in ``label`` and
surfaced in the answer. An assumption the user can see is a different thing
from one they cannot.

**A phrase it does not understand.** Returning "no window" for a question that
plainly asked for one is the worst available outcome: the query then answers a
*broader* question than the one asked, and nothing in the response says so. An
independent review reproduced exactly that - "צוות Software בשבוע האחרון"
counted every Software change ever recorded and reported 13 as though it were
last week's number. So :func:`resolve` reports an unrecognised time phrase as
:attr:`TimeResolution.unresolved`, and the planner refuses rather than widening.

Boundaries are half-open at the end - ``start <= t < end`` - because a range
ending at midnight and a range starting at midnight must not both contain the
same record.

**Rolling versus calendar** is the distinction the vocabulary turns on, and it
is worth stating because Hebrew leaves it to context:

``האחרון`` / ``האחרונים`` (last, trailing)
    Rolling, counted back from *now*. "השבוע האחרון" is the last seven days,
    not the previous calendar week.
``הקודם`` / ``שעבר`` (previous)
    The whole calendar period before this one. "החודש שעבר" is that month,
    first to last.
bare ``השבוע`` / ``החודש``
    The calendar period in progress, from its start until now.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.assistant.plans import TimeAxis, TimeRange

#: Hebrew attaches its prepositions and article to the following word, and the
#: article is *absorbed* when a preposition precedes it: ``ב + ה + שבוע`` is
#: written ``בשבוע``, not ``בהשבוע``. Substring matching therefore misses the
#: most ordinary way to write these phrases - which is precisely the defect that
#: made "בשבוע האחרון" unparseable while "מהחודש האחרון" (where the ``ה``
#: survives) worked. Every phrase below is matched with an optional clitic
#: prefix and an optional article, so all four spellings resolve identically.
_CLITIC = r"(?:[בלכמ]ה?|ה|מ)?"

#: A word boundary that also treats Hebrew letters as word characters. Python's
#: ``\b`` works on Hebrew, but an explicit class keeps the intent readable.
_EDGE = r"(?:^|[^\w֐-׿])"


def _phrase(*alternatives: str) -> re.Pattern[str]:
    """A matcher for one time expression, prefix-tolerant and anchored.

    Anchored at *both* edges, so ``החודש`` cannot match inside another word, and
    prefix-tolerant so the same expression is recognised however it was written.

    The right edge matters as much as the left, because Hebrew inflects by
    suffix: without it ``חודש`` matches inside ``חודשים`` and "3 החודשים
    האחרונים" resolves to the calendar month in progress - a different window,
    reported as the one asked for.
    """
    body = "|".join(alternatives)
    return re.compile(f"{_EDGE}{_CLITIC}(?:{body})(?![\\w֐-׿])", re.IGNORECASE)


# -- rolling windows, counted back from now ---------------------------------
_ROLLING_WEEK = _phrase("שבוע האחרון", "שבוע אחרון", "last week", "past week")
_ROLLING_MONTH = _phrase("חודש האחרון", "חודש אחרון", "last month", "past month")
#: "N הימים האחרונים" / "N days". The number carries the window.
_ROLLING_DAYS = re.compile(
    r"(\d{1,4})\s*(?:-|־)?\s*(?:ה?ימים\s+ה?אחרונים|ה?ימים|days?)", re.IGNORECASE
)
_ROLLING_HOURS = re.compile(
    r"(\d{1,3})\s*(?:-|־)?\s*(?:ה?שעות\s+ה?אחרונות|ה?שעות|hours?)", re.IGNORECASE
)
#: "3 החודשים האחרונים" / "6 חודשים" - counted in months rather than in days,
#: because a month is not thirty days and an operations question about a quarter
#: means three calendar months back from today, not ninety days.
_ROLLING_MONTHS = re.compile(
    r"(\d{1,3})\s*(?:-|־)?\s*(?:ה?חודשים\s+ה?אחרונים|ה?חודשים|months?)", re.IGNORECASE
)
_ROLLING_WEEKS = re.compile(
    r"(\d{1,3})\s*(?:-|־)?\s*(?:ה?שבועות\s+ה?אחרונים|ה?שבועות|weeks?)", re.IGNORECASE
)
#: "בשעתיים האחרונות" - Hebrew's dual, which is not a digit anywhere.
_TWO_HOURS = _phrase("שעתיים האחרונות", "שעתיים")
_ROLLING_YEAR = _phrase("שנה האחרונה", "שנה אחרונה", "last year", "past year")

#: Hebrew counts these periods in words at least as often as in digits, and the
#: dual (``יומיים``, ``שבועיים``) has no digit form at all. Without these,
#: "בשבעת הימים האחרונים" - which the product's own users write - resolves to
#: nothing and the window is lost.
_WORDED_DAYS: tuple[tuple[re.Pattern[str], int], ...] = (
    (_phrase("יומיים"), 2),
    (_phrase("שלושה ימים", "שלושת הימים"), 3),
    (_phrase("ארבעה ימים", "ארבעת הימים"), 4),
    (_phrase("חמישה ימים", "חמשת הימים"), 5),
    (_phrase("שישה ימים", "ששת הימים"), 6),
    (_phrase("שבעה ימים", "שבעת הימים"), 7),
    (_phrase("עשרה ימים", "עשרת הימים"), 10),
    (_phrase("שבועיים"), 14),
    (_phrase("שלושים הימים", "שלושים ימים"), 30),
    (_phrase("חודשיים"), 60),
)

# -- calendar periods --------------------------------------------------------
_PREVIOUS_MONTH = _phrase("חודש הקודם", "חודש שעבר", "previous month")
_PREVIOUS_WEEK = _phrase("שבוע הקודם", "שבוע שעבר", "previous week")
_THIS_MONTH = _phrase("חודש", "this month")
_THIS_WEEK = _phrase("שבוע", "this week")
_MONTH_TO_DATE = _phrase("תחילת החודש", "תחילת חודש")
_WEEK_TO_DATE = _phrase("תחילת השבוע", "תחילת שבוע")

# -- days --------------------------------------------------------------------
_TODAY = _phrase("יום", "today")
_YESTERDAY = _phrase("אתמול", "yesterday")
_RECENTLY = _phrase("לאחרונה", "recently")

#: Hebrew month names as the product writes them, mapped to their number.
_MONTH_NAMES: dict[str, int] = {
    "ינואר": 1,
    "פברואר": 2,
    "מרץ": 3,
    "מרס": 3,
    "אפריל": 4,
    "מאי": 5,
    "יוני": 6,
    "יולי": 7,
    "אוגוסט": 8,
    "ספטמבר": 9,
    "אוקטובר": 10,
    "נובמבר": 11,
    "דצמבר": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
#: A month name, and **the year when one was written**.
#:
#: The year used to be discarded outright: "בספטמבר 2025" resolved to September
#: 2026, because the pattern stopped at the name and the resolver assumed the
#: most recent occurrence. The window was a year out, correctly labelled "חודש
#: ספטמבר", and nothing in the answer could reveal it.
_MONTH_NAME = re.compile(
    f"{_EDGE}{_CLITIC}(?:חודש\\s+)?({'|'.join(_MONTH_NAMES)})(?![\\w֐-׿])"
    r"(?:\s+(\d{4}))?",
    re.IGNORECASE,
)

#: ``YYYY-MM-DD``, ``DD/MM/YYYY`` and the bare ``DD/MM`` people write in chat.
#: The last is resolved against the year of the *caller's* clock, never the real
#: one - see :func:`_explicit_range`.
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_LOCAL_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_SHORT_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?!/|\d)")

#: Directional operators. These carry the *shape* of the window, and reading one
#: as a bare date silently answers about a single day instead of a span:
#: "מאז 2026-09-01" became 1 September alone rather than the seventeen days
#: since, and "עד 2026-09-10" became 10 September rather than everything before
#: it. Both looked like well-formed answers to a different question.
_SINCE = _phrase("מאז", "החל מ", "from", "since")
_UNTIL = _phrase("עד", "לפני ה", "until", "before")

#: "between X and Y". Matched so a range with one unreadable endpoint can be
#: refused rather than quietly collapsing to the endpoint that did parse.
_BETWEEN = _phrase("בין", "between")

#: Words that point at a period this module has no defined semantics for.
#:
#: "לפני שבוע" is a point in the past, not a span, and "בחודש הבא" is the
#: future. Both used to fall through to the bare calendar matcher and come back
#: as *this* week and *this* month - the opposite of what was asked, labelled
#: confidently. Recognised here so the caller refuses instead.
_RELATIVE_POINT = _phrase("לפני")
_NEXT_PERIOD = _phrase("חודש הבא", "שבוע הבא", "שנה הבאה", "next month", "next week", "next year")

#: Everything before the earliest record this product can hold, for the
#: left-open side of "עד X". CloudVision has no unbounded range - a
#: :class:`TimeRange` carries two instants - so the floor is stated once, here,
#: rather than guessed at each call site. The oldest mirrored record on this
#: deployment is from 2018.
_UNBOUNDED_PAST = datetime(1970, 1, 1, tzinfo=UTC)

#: Anything that looks like a request for a window. Used only to tell "asked
#: about no time at all" from "asked about a time I could not read".
#:
#: **Closed on the right as well as the left.** Without the trailing boundary,
#: "עדיפות" contains "עד" and every question about priority was refused as a
#: time phrase this module could not read - a refusal with no time question
#: anywhere in it. Hebrew inflects by suffix, so each word that has a plural or
#: dual form is listed in full rather than left to a prefix match: "חודשיים" is
#: not "חודש" plus noise.
_TIME_SHAPED = re.compile(
    f"{_EDGE}{_CLITIC}(?:"
    r"יום|יומיים|אתמול|שבוע|שבועיים|שבועות|חודש|חודשיים|חודשים|שנה|שנתיים|שנים|"
    r"שעה|שעות|שעתיים|ימים|לאחרונה|תחילת|מאז|בין|עד|היום|"
    r"today|yesterday|week|weeks|month|months|year|years|hours?|days?|since|between|recent"
    r")(?![\w֐-׿])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TimeResolution:
    """What the question said about time, including "something I cannot read".

    Three states, and the third is the one that exists for correctness rather
    than convenience:

    * ``window`` set - the question named a period and it resolved;
    * both empty - the question named no period, which is the common case and a
      perfectly good answer;
    * ``unresolved`` set - the question named a period and this module does not
      understand it. The planner must refuse, because executing the query
      without the filter answers a broader question than the one asked.
    """

    window: TimeRange | None = None
    unresolved: str = ""

    @property
    def is_unresolved(self) -> bool:
        return bool(self.unresolved)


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


def _months_before(moment: datetime, count: int) -> datetime:
    """The same day-of-month, ``count`` months back, clamped to a real date.

    31 March minus one month has no 31 February to land on, so it lands on the
    28th or 29th. Subtracting ``count * 30`` days instead would drift by two
    days a quarter and put the boundary somewhere nobody asked for.
    """
    month_index = (moment.year * 12 + moment.month - 1) - count
    year, month = divmod(month_index, 12)
    month += 1
    day = min(moment.day, monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _previous_month(moment: datetime) -> tuple[datetime, datetime]:
    start_of_this = _month_start(moment)
    return (start_of_this - timedelta(days=1)).replace(day=1), start_of_this


def _named_month(moment: datetime, month: int) -> tuple[datetime, datetime]:
    """That month, most recently completed or in progress.

    "בחודש אוגוסט" asked in September means this year's August; asked in July it
    means last year's, because a month that has not happened yet cannot be the
    one being asked about.
    """
    year = moment.year if month <= moment.month else moment.year - 1
    start = moment.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=32)).replace(day=1)
    return start, _day_start(end)


@dataclass(frozen=True)
class _Dates:
    """Every date-shaped token in a question, and whether all of them parsed.

    ``malformed`` is the field that matters. "בין 2026-09-01 ל-99/99" used to
    return one date and a perfectly good single-day window, having silently
    dropped the endpoint it could not read - so a question about a span was
    answered about its first day.
    """

    parsed: tuple[datetime, ...] = ()
    malformed: tuple[str, ...] = ()


def _make_date(year: int, month: int, day: int, zone: ZoneInfo) -> datetime | None:
    """A calendar date, or ``None`` when those numbers are not one.

    ``2026-02-30`` parses as three integers and is not a date. Constructing it
    raised ``ValueError`` out of the planner and into the request, which turned
    a typo into a failed turn rather than a question worth asking back.
    """
    try:
        return datetime(year, month, day, tzinfo=zone)
    except ValueError:
        return None


def _collect_dates(question: str, zone: ZoneInfo, moment: datetime) -> _Dates:
    """Date tokens, keeping the ones that failed rather than discarding them."""
    parsed: list[datetime] = []
    malformed: list[str] = []

    for year, month, day in _ISO_DATE.findall(question):
        value = _make_date(int(year), int(month), int(day), zone)
        (parsed.append(value) if value else malformed.append(f"{year}-{month}-{day}"))
    for day, month, year in _LOCAL_DATE.findall(question):
        value = _make_date(int(year), int(month), int(day), zone)
        (parsed.append(value) if value else malformed.append(f"{day}/{month}/{year}"))

    # Only when no fully-qualified date was given, so "1/9/2026" is never also
    # read as the bare "1/9" of some other year.
    if not parsed and not malformed:
        # **The caller's clock**, never the wall clock. A test that freezes time
        # and a question that says "1/9" have to agree about which year that is.
        for day, month in _SHORT_DATE.findall(question):
            value = _make_date(moment.year, int(month), int(day), zone)
            (parsed.append(value) if value else malformed.append(f"{day}/{month}"))

    return _Dates(parsed=tuple(sorted(parsed)), malformed=tuple(malformed))


def _explicit_range(
    question: str, zone: ZoneInfo, axis: TimeAxis, moment: datetime
) -> TimeResolution | None:
    """A range the question stated outright, in any supported format.

    Returns ``None`` when the question named no date at all - which is the
    common case and not a failure - and a resolution otherwise, because a date
    that did not parse is something the caller must refuse rather than ignore.
    """
    dates = _collect_dates(question, zone, moment)
    if dates.malformed:
        return TimeResolution(unresolved=dates.malformed[0])
    if not dates.parsed:
        return None

    since = _SINCE.search(question) is not None
    until = _UNTIL.search(question) is not None
    between = _BETWEEN.search(question) is not None

    if between and len(dates.parsed) < 2:
        # The sentence promised two endpoints and only one arrived. Answering
        # about the one that parsed is answering a different question.
        return TimeResolution(unresolved=question.strip())

    if len(dates.parsed) == 1:
        only = dates.parsed[0]
        if since:
            # "since X" - X through now, not the single day X.
            return TimeResolution(
                window=TimeRange(only, moment, axis, label=f"מאז {only.date().isoformat()}")
            )
        if until:
            # "until X" - everything CloudVision holds, up to and including X.
            end = only + timedelta(days=1)
            return TimeResolution(
                window=TimeRange(
                    _UNBOUNDED_PAST.astimezone(zone),
                    end,
                    axis,
                    label=f"עד {only.date().isoformat()}",
                )
            )
        return TimeResolution(
            window=TimeRange(only, only + timedelta(days=1), axis, label=only.date().isoformat())
        )

    start, last = dates.parsed[0], dates.parsed[-1]
    # Inclusive of the named end day: "בין 1/9 ל-10/9" includes the tenth.
    return TimeResolution(
        window=TimeRange(
            start,
            last + timedelta(days=1),
            axis,
            label=f"{start.date().isoformat()}..{last.date().isoformat()}",
        )
    )


def _elapsed_before(moment: datetime, delta: timedelta) -> datetime:
    """``moment`` minus a real elapsed duration, computed in UTC.

    Subtracting from a zone-aware datetime is *wall-clock* arithmetic: Python
    takes the naive local time back by the delta and reattaches the zone, so on
    the night Israel leaves daylight saving "the last 2 hours" spans three real
    ones, and on the night it enters, one. The window is off by an hour exactly
    when an operator is most likely to be looking at it.

    Calendar periods deliberately do **not** go through here. "This month"
    starts at local midnight on the first, whatever the offset was then; only
    elapsed durations are physics rather than calendar.
    """
    return (moment.astimezone(UTC) - delta).astimezone(moment.tzinfo)


def _rolling(moment: datetime, days: int, axis: TimeAxis, label: str) -> TimeRange:
    """A trailing window ending *now*, not at midnight.

    Ending at ``moment`` rather than at the end of today is what makes it
    rolling: "the last 24 hours" must not include eleven hours that have not
    happened.
    """
    return TimeRange(_elapsed_before(moment, timedelta(days=days)), moment, axis, label=label)


def resolve_window(
    question: str,
    *,
    timezone: str,
    axis: TimeAxis = TimeAxis.CREATED,
    now: datetime | None = None,
    default_recent_days: int = 30,
) -> TimeResolution:
    """What this question asks about time.

    Ordered most specific first. "השבוע האחרון" contains "השבוע", and matching
    the shorter phrase would silently answer about a different period - the
    calendar week in progress instead of the trailing seven days.
    """
    zone = _zone(timezone)
    # **One clock for the whole parse.** Captured once and threaded through
    # everything below, including the short-date year, so a caller that freezes
    # time gets a parse that agrees with itself.
    moment = (now or datetime.now(UTC)).astimezone(zone)
    found = TimeResolution

    explicit = _explicit_range(question, zone, axis, moment)
    if explicit is not None:
        return explicit

    # -- directions this module has no semantics for ------------------------
    #
    # Refused rather than approximated. Both of these used to fall through to
    # the bare calendar matcher below and come back as the *current* period:
    # "לפני שבוע" as this week, "בחודש הבא" as this month. Each was the wrong
    # period, confidently labelled, with nothing in the answer to show it.
    if _NEXT_PERIOD.search(question):
        return found(unresolved=_NEXT_PERIOD.search(question).group(0).strip())  # type: ignore[union-attr]
    if _RELATIVE_POINT.search(question) and _TIME_SHAPED.search(question):
        return found(unresolved=_RELATIVE_POINT.search(question).group(0).strip())  # type: ignore[union-attr]

    # -- explicit counts, which carry their own size ------------------------
    hours = _ROLLING_HOURS.search(question)
    if hours is not None:
        count = int(hours.group(1))
        return found(
            window=TimeRange(
                _elapsed_before(moment, timedelta(hours=count)),
                moment,
                axis,
                label=f"{count} השעות האחרונות",
            )
        )
    if _TWO_HOURS.search(question):
        return found(
            window=TimeRange(
                _elapsed_before(moment, timedelta(hours=2)),
                moment,
                axis,
                label="שעתיים האחרונות",
            )
        )
    months = _ROLLING_MONTHS.search(question)
    if months is not None:
        count = int(months.group(1))
        return found(
            window=TimeRange(
                _months_before(moment, count), moment, axis, label=f"{count} החודשים האחרונים"
            )
        )
    weeks = _ROLLING_WEEKS.search(question)
    if weeks is not None:
        count = int(weeks.group(1))
        return found(window=_rolling(moment, count * 7, axis, f"{count} השבועות האחרונים"))
    days = _ROLLING_DAYS.search(question)
    if days is not None:
        count = int(days.group(1))
        return found(window=_rolling(moment, count, axis, f"{count} הימים האחרונים"))
    # Written out rather than in digits. Checked before the bare calendar
    # periods so "שבועיים" is fourteen days and not "this week".
    for pattern, count in _WORDED_DAYS:
        if pattern.search(question):
            return found(window=_rolling(moment, count, axis, f"{count} הימים האחרונים"))

    # -- calendar periods, which must beat the bare forms below -------------
    if _PREVIOUS_MONTH.search(question):
        start, end = _previous_month(moment)
        return found(window=TimeRange(start, end, axis, label="החודש הקודם"))
    if _PREVIOUS_WEEK.search(question):
        end = _week_start(moment)
        return found(window=TimeRange(end - timedelta(days=7), end, axis, label="השבוע הקודם"))

    # -- rolling named windows ----------------------------------------------
    if _ROLLING_MONTH.search(question):
        return found(window=_rolling(moment, 30, axis, "30 הימים האחרונים"))
    if _ROLLING_WEEK.search(question):
        return found(window=_rolling(moment, 7, axis, "7 הימים האחרונים"))
    if _ROLLING_YEAR.search(question):
        return found(window=_rolling(moment, 365, axis, "365 הימים האחרונים"))

    # -- period-to-date ------------------------------------------------------
    if _MONTH_TO_DATE.search(question):
        return found(window=TimeRange(_month_start(moment), moment, axis, label="מתחילת החודש"))
    if _WEEK_TO_DATE.search(question):
        return found(window=TimeRange(_week_start(moment), moment, axis, label="מתחילת השבוע"))

    # -- days ----------------------------------------------------------------
    if _YESTERDAY.search(question):
        start = _day_start(moment) - timedelta(days=1)
        return found(window=TimeRange(start, start + timedelta(days=1), axis, label="אתמול"))
    if _TODAY.search(question):
        start = _day_start(moment)
        return found(window=TimeRange(start, start + timedelta(days=1), axis, label="היום"))

    # -- a named month -------------------------------------------------------
    named = _MONTH_NAME.search(question)
    if named is not None:
        month = _MONTH_NAMES[named.group(1).lower()]
        stated_year = named.group(2)
        if stated_year:
            # **The year the question gave.** Discarding it put "בספטמבר 2025"
            # a full year out, labelled "חודש ספטמבר" so the substitution was
            # invisible.
            start = _make_date(int(stated_year), month, 1, zone)
            if start is None:
                return found(unresolved=f"{named.group(1)} {stated_year}")
            end = _day_start((start + timedelta(days=32)).replace(day=1))
            return found(
                window=TimeRange(start, end, axis, label=f"חודש {named.group(1)} {stated_year}")
            )
        start, end = _named_month(moment, month)
        return found(window=TimeRange(start, end, axis, label=f"חודש {named.group(1)}"))

    # -- bare calendar periods ----------------------------------------------
    if _THIS_MONTH.search(question):
        return found(window=TimeRange(_month_start(moment), moment, axis, label="החודש"))
    if _THIS_WEEK.search(question):
        return found(window=TimeRange(_week_start(moment), moment, axis, label="השבוע"))

    if _RECENTLY.search(question):
        return found(
            window=_rolling(
                moment,
                default_recent_days,
                axis,
                f"לאחרונה ({default_recent_days} ימים אחרונים)",
            )
        )

    # Nothing matched. If the question was shaped like a time question, say so
    # rather than letting the caller run without the filter.
    shaped = _TIME_SHAPED.search(question)
    if shaped is not None:
        return found(unresolved=shaped.group(0).strip())
    return found()


def resolve(
    question: str,
    *,
    timezone: str,
    axis: TimeAxis = TimeAxis.CREATED,
    now: datetime | None = None,
    default_recent_days: int = 30,
) -> TimeRange | None:
    """The window only, for callers that cannot act on an unresolved phrase.

    Kept because several call sites genuinely only want the range. Anything that
    *executes a filtered query* must use :func:`resolve_window` instead: the
    difference between "no window" and "a window I could not read" is the whole
    point, and this signature cannot express it.
    """
    return resolve_window(
        question,
        timezone=timezone,
        axis=axis,
        now=now,
        default_recent_days=default_recent_days,
    ).window


__all__ = ["TimeResolution", "resolve", "resolve_window"]
