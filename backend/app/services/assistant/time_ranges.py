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

**Days of the week** ("ביום שלישי", "משלישי שעבר עד היום", "של שבוע שעבר עד יום שלישי") are placed
by :func:`_weekday_window`: ``שעבר``/``האחרון`` is the nearest one before today, ``הקרוב``/``הבא``
the nearest after it, and with a calendar week in the sentence the weekdays are that week's. A
weekday that cannot be placed ("עד יום שלישי" with no direction) is refused, never guessed.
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
_TWO_MONTHS = _phrase("חודשיים האחרונים", "חודשיים")
_TWO_YEARS = _phrase("שנתיים האחרונות", "שנתיים")

#: Hebrew counts these periods in words at least as often as in digits, and the
#: dual (``יומיים``, ``שבועיים``) has no digit form at all. Without these,
#: "בשבעת הימים האחרונים" - which the product's own users write - resolves to
#: nothing and the window is lost.
_WORDED_DAYS: tuple[tuple[re.Pattern[str], int], ...] = (
    (_phrase("יומיים"), 2),
    (_phrase("שבועיים"), 14),
)

#: Numbers written as Hebrew words, in both genders and in the construct state that
#: precedes a counted noun ("שלושת החודשים", "שלוש שעות", "שלושה שבועות").
#: Without these, "בשלושת החודשים האחרונים" - how a person actually writes a quarter -
#: had no window and the question was refused as a time phrase nobody could read.
_COUNT_WORDS: dict[str, int] = {
    "שני": 2, "שתי": 2, "שניים": 2, "שתיים": 2,
    "שלושה": 3, "שלושת": 3, "שלוש": 3,
    "ארבעה": 4, "ארבעת": 4, "ארבע": 4,
    "חמישה": 5, "חמשה": 5, "חמשת": 5, "חמש": 5,
    "שישה": 6, "ששה": 6, "ששת": 6, "שש": 6,
    "שבעה": 7, "שבעת": 7, "שבע": 7,
    "שמונה": 8, "שמונת": 8,
    "תשעה": 9, "תשעת": 9, "תשע": 9,
    "עשרה": 10, "עשרת": 10, "עשר": 10,
    "עשרים": 20, "שלושים": 30, "ארבעים": 40, "חמישים": 50,
    "שישים": 60, "ששים": 60, "שבעים": 70, "שמונים": 80, "תשעים": 90, "מאה": 100,
}  # fmt: skip
_HEBREW_LETTERS = chr(0x0590) + "-" + chr(0x05FF)
_COUNT_WORD = "|".join(sorted(_COUNT_WORDS, key=len, reverse=True))
#: "<number word> <period>" with an optional "the last" / "the coming" after it.
#: Direction is carried by the adjective: אחרונים/אחרונות look back, קרובים/הבאים look
#: ahead, and a bare "שלושה חודשים" looks back like every other trailing window.
_WORDED_PERIOD = re.compile(
    f"(?:^|[^\\w{_HEBREW_LETTERS}])(?:[בלכמו]|וב|ול)?ה?({_COUNT_WORD})\\s+ה?(ימים|חודשים|שבועות|שעות|שנים)"
    f"(?:\\s+ה?(אחרונים|אחרונות|קרובים|קרובות|הבאים|הבאות))?(?![\\w{_HEBREW_LETTERS}])"
)
_DIGIT_AHEAD = re.compile(
    r"(\d{1,3})\s*(?:-)?\s*ה?(ימים|חודשים|שבועות|שעות)\s+ה?(?:קרובים|קרובות|הבאים|הבאות)"
)
_AHEAD_ADJECTIVES = frozenset({"קרובים", "קרובות", "הבאים", "הבאות"})
_UNIT_LABELS = {"ימים": "הימים", "חודשים": "החודשים", "שבועות": "השבועות", "שעות": "השעות"}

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
_MONTH_ALTERNATION = "|".join(sorted(_MONTH_NAMES, key=len, reverse=True))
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
_LOCAL_DATE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
_SHORT_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?!/|\d)")

#: ``DD.MM`` written with dots is a date only when a word that introduces a date comes right
#: before it ("בין 1.10 ל-10.10", "מ-1.11 עד 5.11", "ב-3.5"). A bare "3.5" is a quantity -
#: "3.5 TB" - and reading it as the third of May would be a window nobody asked for.
_DOT_DATE_INTRODUCED = re.compile(
    r"(?:^|[\s(,])(?:בין|מאז|עד|ועד|מיום|מתאריך|ביום|בתאריך|מה-?|מ-?|ב-?|ל-?"
    r"|until|since|from|to|and|on)\s*"
    r"(\d{1,2})\.(\d{1,2})(?![\d./:])",
    re.IGNORECASE,
)

#: A day and a month name: "ב-20 באוקטובר", "20 באוקטובר 2026", "1 בנובמבר". The preposition
#: ב / ל / מ attaches to the month ("באוקטובר"). The year is the caller's clock's unless written.
#: Two days of one month: "בין 1 ל-10 באוקטובר".
_DAY_MONTH = re.compile(
    rf"(?<![\d/.:])(\d{{1,2}})\s*[בלמ]?-?\s*({_MONTH_ALTERNATION})(?![\w{_HEBREW_LETTERS}])"
    r"(?:\s+(\d{4}))?",
    re.IGNORECASE,
)
_DAY_SPAN_IN_MONTH = re.compile(
    rf"(?:בין|מ-?)\s*(\d{{1,2}})\s*(?:ל-?|ועד|עד|-|–)\s*(\d{{1,2}})\s*[בלמ]?-?\s*"
    rf"({_MONTH_ALTERNATION})(?![\w{_HEBREW_LETTERS}])(?:\s+(\d{{4}}))?",
    re.IGNORECASE,
)

#: Hours of a day: "בין 08:00 ל-10:00", "22:00 עד 02:00". The end may be earlier than the start,
#: which means the window crosses midnight into the next day.
_CLOCK_RANGE = re.compile(
    r"(?:בין\s+)?(?:השעות\s+)?(?<![\d:])(\d{1,2}):(\d{2})\s*(?:ל-?|ועד|עד|-|–|until|to|and)\s*"
    r"(\d{1,2}):(\d{2})(?![\d:])",
    re.IGNORECASE,
)
#: A clock time that is not part of such a range ("בשעה 14:00"): a point, not a window.
_CLOCK_TOKEN = re.compile(r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])")

#: Directional operators. These carry the *shape* of the window, and reading one
#: as a bare date silently answers about a single day instead of a span:
#: "מאז 2026-09-01" became 1 September alone rather than the seventeen days
#: since, and "עד 2026-09-10" became 10 September rather than everything before
#: it. Both looked like well-formed answers to a different question.
_SINCE = _phrase("מאז", "החל מ", "from", "since")
_UNTIL = _phrase("עד", "לפני ה", "until", "before")

#: "From <date>" written the short way, with the prefix attached to the date itself: "מ17.10",
#: "מ-17/10/2026", "מה-1.10", "מיום 17.10", "החל מ-17 באוקטובר". It is the commonest way to ask for
#: a span ("מה מצב הטיקטים מ17.10?" means from the seventeenth until now), and read as a bare date
#: it answered about the one day. Only when what follows the prefix *is* a date - "מ-3 צוותים" and
#: "מה מצב" are not - so the prefix never turns another sentence into a window.
_FROM_DATE = re.compile(
    r"(?:^|[\s(,])(?:החל\s+)?(?:מיום|מתאריך|מה-?|מ-?)\s*"
    r"(?=\d{1,2}\s*[./]\s*\d{1,2}(?!\d)"
    r"|\d{4}-\d{1,2}-\d{1,2}"
    rf"|\d{{1,2}}\s*[בלמ]?-?\s*(?:{_MONTH_ALTERNATION})(?![\w{_HEBREW_LETTERS}]))",
    re.IGNORECASE,
)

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
#: Still refused: a whole year ahead is not a window this product reasons about.
_NEXT_PERIOD = _phrase("שנה הבאה", "next year")

#: Windows ahead of now. Planned activities are about the future by nature - "מה
#: מתוכנן בשבוע הקרוב?" is among the commonest operational questions - so these
#: resolve instead of being refused. "הקרוב" (coming) is a rolling window from now;
#: "הבא" (next) is the following calendar period.
_COMING_WEEK = _phrase("שבוע הקרוב", "coming week", "next 7 days")
_COMING_MONTH = _phrase("חודש הקרוב", "coming month", "next 30 days")
_NEXT_WEEK = _phrase("שבוע הבא", "next week")
_NEXT_MONTH = _phrase("חודש הבא", "next month")
_TOMORROW = _phrase("מחר", "tomorrow")
_DAY_AFTER_TOMORROW = _phrase("מחרתיים")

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
    r"שעה|שעות|שעתיים|ימים|לאחרונה|תחילת|מאז|היום|"
    r"today|yesterday|week|weeks|month|months|year|years|hours?|days?|since|recent"
    r")(?![\w֐-׿])",
    re.IGNORECASE,
)


# -- weekdays ----------------------------------------------------------------

#: Weekday names, Sunday first because that is the working week of this product; the number is
#: the days after Sunday. "ראשון" and "שני" are also the words for "first" and "two", so a weekday
#: is read only where it is written as one: with "יום" before it, a preposition attached to it, or
#: a qualifier after it ("שלישי שעבר"). A bare "שלישי" in a sentence about something else stays
#: what it was.
_WEEKDAYS: dict[str, int] = {
    "ראשון": 0, "שני": 1, "שלישי": 2, "רביעי": 3, "חמישי": 4, "שישי": 5, "שבת": 6,
}  # fmt: skip
_WEEKDAY_ENGLISH: dict[str, int] = {
    "sunday": 0, "monday": 1, "tuesday": 2, "wednesday": 3,
    "thursday": 4, "friday": 5, "saturday": 6,
}  # fmt: skip
_WEEKDAY_SPOKEN = tuple(_WEEKDAYS)  # in Sunday-first order, as the dict is written
_WEEKDAY_NAMES = "|".join(_WEEKDAYS)
#: Without "יום" in front, only the names that are not also an ordinary number.
_WEEKDAY_BARE_NAMES = "שלישי|רביעי|חמישי|שישי|שבת"
#: After a weekday: which one. "שעבר" is the one that passed, "הקרוב" the one that comes.
_PAST_QUALIFIERS = ("שעברה", "שעבר", "הקודמת", "הקודם", "האחרונה", "האחרון", "שחלפה", "שחלף")
_FUTURE_QUALIFIERS = ("הבאה", "הבא", "הקרובה", "הקרוב")
_WEEKDAY_QUALIFIER = "|".join((*_PAST_QUALIFIERS, *_FUTURE_QUALIFIERS))
_AFTER_NAME = (
    rf"(?![\w{_HEBREW_LETTERS}])(?:\s+(?P<q>{_WEEKDAY_QUALIFIER})(?![\w{_HEBREW_LETTERS}]))?"
)
_WEEKDAY_LEAD = r"(?P<lead>(?:החל\s+מ|מאז|עד|ועד|בין)\s+)?"
_WEEKDAY_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "ביום שלישי", "מיום שלישי שעבר", "עד יום שלישי", "ליום ראשון"
    re.compile(
        rf"{_EDGE}{_WEEKDAY_LEAD}(?P<pre>[בלמו]|וב|ול|ומ)?יום\s+(?P<name>{_WEEKDAY_NAMES}){_AFTER_NAME}"
    ),
    # "משלישי שעבר", "בחמישי": the preposition attached, the word "יום" left out
    re.compile(
        rf"{_EDGE}(?P<lead>)(?P<pre>[בלמ]|וב|ול|ומ)(?P<name>{_WEEKDAY_BARE_NAMES}){_AFTER_NAME}"
    ),
    # "עד שישי", "בין שלישי לחמישי": a word that introduces a span, then the name
    re.compile(
        rf"{_EDGE}(?P<lead>(?:החל\s+מ|מאז|עד|ועד|בין)\s+)(?P<pre>[בלמ]|וב|ול|ומ)?"
        rf"(?P<name>{_WEEKDAY_BARE_NAMES}){_AFTER_NAME}"
    ),
    # "ראשון האחרון", "שני שעבר": any name, but only with its qualifier
    re.compile(
        rf"{_EDGE}{_WEEKDAY_LEAD}(?P<pre>)(?P<name>{_WEEKDAY_NAMES})\s+"
        rf"(?P<q>{_WEEKDAY_QUALIFIER})(?![\w{_HEBREW_LETTERS}])"
    ),
    # "since tuesday", "until next friday", "last monday"
    re.compile(
        r"(?:^|[^\w])(?P<lead>(?:since|from|until|till|to|between)\s+)?"
        r"(?:(?P<q>last|previous|next|coming)\s+)?(?P<name>" + "|".join(_WEEKDAY_ENGLISH) + r")\b",
        re.IGNORECASE,
    ),
)
_ENGLISH_PAST = frozenset({"last", "previous"})


@dataclass(frozen=True)
class _Mention:
    """One weekday the question named, and what it is for."""

    text: str
    weekday: int
    #: ``start`` ("מיום שלישי"), ``end`` ("עד יום שלישי") or ``day`` ("ביום שלישי").
    role: str
    #: ``past`` (the one that passed), ``future`` (the one that comes), or empty: not said.
    direction: str


def _weekday_mentions(question: str) -> list[_Mention]:
    """Every weekday the question names, left to right, each with its role and direction."""
    kept: list[tuple[int, int, re.Match[str]]] = []
    for pattern in _WEEKDAY_PATTERNS:
        for found in pattern.finditer(question):
            span = (found.start("name"), found.end("name"))
            if any(
                span[0] < other_end and other_start < span[1] for other_start, other_end, _ in kept
            ):
                continue  # the same word, already read by a more specific pattern
            kept.append((*span, found))
    mentions: list[_Mention] = []
    for _start, _end, found in sorted(kept, key=lambda item: item[0]):
        name = found.group("name").lower()
        weekday = _WEEKDAYS[name] if name in _WEEKDAYS else _WEEKDAY_ENGLISH[name]
        lead = (found.group("lead") or "").split()
        lead_word = " ".join(lead)
        pre = found.groupdict().get("pre") or ""
        qualifier = found.group("q") or ""
        if qualifier.lower() in _ENGLISH_PAST or qualifier in _PAST_QUALIFIERS:
            direction = "past"
        elif qualifier:
            direction = "future"
        else:
            direction = ""
        opened = any(item.role == "start" for item in mentions)
        if lead_word in ("עד", "ועד", "until", "till", "to"):
            role = "end"
        elif lead_word in ("החל מ", "מאז", "בין", "since", "from", "between") or pre.endswith("מ"):
            role = "start"
        elif pre.endswith("ל") and opened:
            role = "end"
        else:
            role = "day"
        mentions.append(_Mention(found.group(0).strip(), weekday, role, direction))
    return mentions


def _weekday_index(moment: datetime) -> int:
    """Days after Sunday: Sunday 0 .. Saturday 6."""
    return (moment.weekday() + 1) % 7


def _weekday_token(day: datetime) -> str:
    """A day as the planner's label writes it: ``יום שלישי 2026-10-27`` (``שבת 2026-10-31``)."""
    weekday = _weekday_index(day)
    word = _WEEKDAY_SPOKEN[weekday]
    return f"{'' if weekday == 6 else 'יום '}{word} {day.date().isoformat()}"


def _anchored_weekday(moment: datetime, weekday: int, direction: str, axis: TimeAxis) -> datetime:
    """The day a weekday means when nothing else in the question anchors it.

    "שעבר" is the one that passed: the nearest one *before* today (a week ago when today is that
    day). "הקרוב" is the one that comes, *after* today. With neither, a question about what was
    created or updated means the nearest one on or before today, and a question about what is
    planned means the nearest on or after it. The day found is in the label, so it is never silent.
    """
    today = _day_start(moment)
    here = _weekday_index(today)
    if direction == "future":
        return today + timedelta(days=(weekday - here) % 7 or 7)
    if direction == "past":
        return today - timedelta(days=(here - weekday) % 7 or 7)
    if axis in (TimeAxis.PLANNED_START, TimeAxis.OVERLAP):
        return today + timedelta(days=(weekday - here) % 7)
    return today - timedelta(days=(here - weekday) % 7)


def _week_context(question: str, moment: datetime) -> datetime | None:
    """The Sunday that starts the calendar week the question is about, when it names one.

    "שבוע שעבר", "השבוע", "שבוע הבא". The rolling phrases ("השבוע האחרון", "השבוע הקרוב") are
    counted from now, not calendar weeks, and name no Sunday.
    """
    if (
        _ROLLING_WEEK.search(question)
        or _COMING_WEEK.search(question)
        or _WEEK_TO_DATE.search(question)
    ):
        return None
    this_week = _week_start(moment)
    if _PREVIOUS_WEEK.search(question):
        return this_week - timedelta(days=7)
    if _NEXT_WEEK.search(question):
        return this_week + timedelta(days=7)
    if _THIS_WEEK.search(question):
        return this_week
    return None


def _weekday_window(
    question: str, zone: ZoneInfo, axis: TimeAxis, moment: datetime
) -> TimeResolution | None:
    """A window named by weekdays: ``משלישי שעבר עד היום``, ``של שבוע שעבר עד יום שלישי``.

    ``None`` when the question names no weekday, so nothing else is affected. Otherwise a
    resolution: a weekday that cannot be placed ("עד יום שלישי" with nothing to say which) is
    refused, because a window quietly built on a guess is a count nobody can check. Before this
    existed "ביום שלישי" was read as "יום" - today - and "משלישי שעבר עד היום" answered about
    today alone.

    **With a calendar week in the question** the weekdays are that week's: "שבוע שעבר עד יום שלישי"
    is that Sunday through the end of that Tuesday. **Without one** each weekday is placed by
    :func:`_anchored_weekday`, and a span between two of them is the span that ends on the later.
    """
    mentions = _weekday_mentions(question)
    if not mentions:
        return None
    starts = [item for item in mentions if item.role == "start"]
    ends = [item for item in mentions if item.role == "end"]
    days = [item for item in mentions if item.role == "day"]
    if len(starts) > 1 or len(ends) > 1 or len(days) > 1 or (days and (starts or ends)):
        return TimeResolution(unresolved=mentions[0].text)
    week = _week_context(question, moment)
    day = timedelta(days=1)

    def window(start: datetime, end: datetime, label: str) -> TimeResolution:
        return TimeResolution(window=TimeRange(start, end, axis, label=label))

    if week is not None:
        if days:
            only = week + timedelta(days=days[0].weekday)
            return window(only, only + day, _weekday_token(only))
        first = week + timedelta(days=starts[0].weekday) if starts else week
        last = week + timedelta(days=ends[0].weekday) if ends else week + timedelta(days=6)
        if last < first:
            return TimeResolution(unresolved=mentions[0].text)
        return window(first, last + day, f"{_weekday_token(first)}..{_weekday_token(last)}")

    if days:
        only = _anchored_weekday(moment, days[0].weekday, days[0].direction, axis)
        return window(only, only + day, _weekday_token(only))

    if starts and ends:
        begin, finish = starts[0], ends[0]
        if finish.direction:
            last = _anchored_weekday(moment, finish.weekday, finish.direction, axis)
            first = (
                _anchored_weekday(moment, begin.weekday, begin.direction, axis)
                if begin.direction
                else last - timedelta(days=(_weekday_index(last) - begin.weekday) % 7)
            )
        else:
            first = _anchored_weekday(moment, begin.weekday, begin.direction, axis)
            if begin.direction:
                last = first + timedelta(days=(finish.weekday - _weekday_index(first)) % 7)
            else:
                last = _anchored_weekday(moment, finish.weekday, "", axis)
                first = last - timedelta(days=(_weekday_index(last) - begin.weekday) % 7)
        if last < first:
            return TimeResolution(unresolved=mentions[0].text)
        return window(first, last + day, f"{_weekday_token(first)}..{_weekday_token(last)}")

    if starts:
        first = _anchored_weekday(moment, starts[0].weekday, starts[0].direction, axis)
        if first > _day_start(moment):
            # "From a day that has not come" has no end to read: refused, not stretched.
            return TimeResolution(unresolved=starts[0].text)
        return window(first, moment, f"מאז {_weekday_token(first)}")

    # Only an end. Which way "עד יום שלישי" looks is not said unless a qualifier says it.
    if not ends[0].direction:
        return TimeResolution(unresolved=ends[0].text)
    last = _anchored_weekday(moment, ends[0].weekday, ends[0].direction, axis)
    begin_at = moment if last >= _day_start(moment) else _UNBOUNDED_PAST.astimezone(zone)
    return window(begin_at, last + day, f"עד {_weekday_token(last)}")


#: "בין אוגוסט לנובמבר 2026" - a span of whole months. Before this existed the first
#: month alone was read and the question was answered about one month of four: a
#: narrower population, labelled with a month name, and nothing to show it was wrong.
_MONTH_SPAN = re.compile(
    f"{_EDGE}(?:בין|between|from)\\s+(?:חודש\\s+)?({_MONTH_ALTERNATION})(?:\\s+(\\d{{4}}))?"
    f"\\s+(?:ל-?|ועד|עד|to|and)\\s*(?:חודש\\s+)?({_MONTH_ALTERNATION})(?![\\w{_HEBREW_LETTERS}])"
    f"(?:\\s+(\\d{{4}}))?",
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

    # Two days of one month ("בין 1 ל-10 באוקטובר") are read first, and taken out of the text the
    # single-day pattern below looks at, so the "10 באוקטובר" in it is not read twice.
    spans = _DAY_SPAN_IN_MONTH.search(question)
    if spans is not None:
        first, second, month_name, stated = spans.groups()
        year = int(stated) if stated else moment.year
        month = _MONTH_NAMES[month_name.lower()]
        for day in (first, second):
            value = _make_date(year, month, int(day), zone)
            (parsed.append(value) if value else malformed.append(f"{day} {month_name}"))
        question = f"{question[: spans.start()]} {question[spans.end() :]}"
    for day_text, month_name, stated in _DAY_MONTH.findall(question):
        year = int(stated) if stated else moment.year
        value = _make_date(year, _MONTH_NAMES[month_name.lower()], int(day_text), zone)
        (parsed.append(value) if value else malformed.append(f"{day_text} {month_name}"))

    for year, month, day in _ISO_DATE.findall(question):
        value = _make_date(int(year), int(month), int(day), zone)
        (parsed.append(value) if value else malformed.append(f"{year}-{month}-{day}"))
    for day, month, year in _LOCAL_DATE.findall(question):
        value = _make_date(int(year), int(month), int(day), zone)
        (parsed.append(value) if value else malformed.append(f"{day}/{month}/{year}"))

    # Only when no fully-qualified date was given, so "1/9/2026" is never also
    # read as the bare "1/9" of some other year. (A day and a month name is complete as written.)
    if not parsed and not malformed:
        # **The caller's clock**, never the wall clock. A test that freezes time
        # and a question that says "1/9" have to agree about which year that is.
        for day, month in _SHORT_DATE.findall(question):
            value = _make_date(moment.year, int(month), int(day), zone)
            (parsed.append(value) if value else malformed.append(f"{day}/{month}"))
        for day, month in _DOT_DATE_INTRODUCED.findall(question):
            if not (1 <= int(month) <= 12 and 1 <= int(day) <= 31):
                continue  # "ל-3.15" is a version or a quantity, not a date that failed to parse
            value = _make_date(moment.year, int(month), int(day), zone)
            (parsed.append(value) if value else malformed.append(f"{day}.{month}"))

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

    since = _SINCE.search(question) is not None or _FROM_DATE.search(question) is not None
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


def _is_one_calendar_day(window: TimeRange) -> bool:
    """Whether the window is exactly one local calendar day (a 23- or 25-hour one included)."""
    return (
        window.start == _day_start(window.start) and window.start + timedelta(days=1) == window.end
    )


def _clock_window(
    question: str,
    clock: re.Match[str],
    *,
    zone: ZoneInfo,
    axis: TimeAxis,
    moment: datetime,
    default_recent_days: int,
) -> TimeResolution:
    """Hours of one day: the day the question names (today when it names none), between two clocks.

    An end that is not after the start crosses midnight - "בין 22:00 ל-02:00" is the evening and
    the small hours after it, into the next day. The hours are wall-clock in the application's
    zone, so they mean the same on the night the clocks change. Hours need exactly one day: "השבוע
    בין 08:00 ל-10:00" is a different set of windows for every day of it, which one range cannot
    say, so it is refused rather than answered for the whole week.
    """
    first_hour, first_minute, last_hour, last_minute = (int(part) for part in clock.groups())
    if max(first_hour, last_hour) > 23 or max(first_minute, last_minute) > 59:
        return TimeResolution(unresolved=clock.group(0).strip())
    rest = f"{question[: clock.start()]} {question[clock.end() :]}"
    base = resolve_window(
        rest, timezone=str(zone), axis=axis, now=moment, default_recent_days=default_recent_days
    )
    if base.is_unresolved:
        return base
    if base.window is None:
        day, label = _day_start(moment), "היום"
    elif _is_one_calendar_day(base.window):
        day, label = base.window.start, base.window.label
    else:
        return TimeResolution(unresolved=clock.group(0).strip())
    start = day.replace(hour=first_hour, minute=first_minute)
    end = day.replace(hour=last_hour, minute=last_minute)
    if end <= start:
        end = end + timedelta(days=1)
    stated = f"{first_hour:02d}:{first_minute:02d}–{last_hour:02d}:{last_minute:02d}"
    return TimeResolution(window=TimeRange(start, end, axis, label=f"{label} {stated}"))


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


def _month_span(
    question: str, zone: ZoneInfo, axis: TimeAxis, moment: datetime
) -> TimeResolution | None:
    """Whole months from one named month to another, both ends included."""
    found = _MONTH_SPAN.search(question)
    if found is None:
        return None
    first_name, first_year, second_name, second_year = found.groups()
    first = _MONTH_NAMES[first_name.lower()]
    second = _MONTH_NAMES[second_name.lower()]
    wraps = first > second  # "נובמבר עד ינואר" crosses a year boundary
    if first_year:
        start_year = int(first_year)
    elif second_year:
        start_year = int(second_year) - (1 if wraps else 0)
    else:
        start_year = moment.year if first <= moment.month else moment.year - 1
    end_year = int(second_year) if second_year else start_year + (1 if wraps else 0)
    start = _make_date(start_year, first, 1, zone)
    last = _make_date(end_year, second, 1, zone)
    if start is None or last is None or last < start:
        return TimeResolution(unresolved=found.group(0).strip())
    end = _day_start((last + timedelta(days=32)).replace(day=1))
    label = f"{first_name} {start_year} עד {second_name} {end_year}"
    return TimeResolution(window=TimeRange(start, end, axis, label=label))


def _ahead_window(question: str, moment: datetime, axis: TimeAxis) -> TimeRange | None:
    """A window that starts now or in the future, or None when the question looks back."""
    digits = _DIGIT_AHEAD.search(question)
    if digits is not None:
        count, unit = int(digits.group(1)), digits.group(2)
        return _forward(moment, axis, count, unit)
    worded = _WORDED_PERIOD.search(question)
    if worded is not None and worded.group(3) in _AHEAD_ADJECTIVES:
        return _forward(moment, axis, _COUNT_WORDS[worded.group(1)], worded.group(2))
    if _COMING_WEEK.search(question):
        return _forward(moment, axis, 7, "ימים")
    if _COMING_MONTH.search(question):
        return _forward(moment, axis, 30, "ימים")
    if _NEXT_WEEK.search(question):
        start = _week_start(moment) + timedelta(days=7)
        return TimeRange(start, start + timedelta(days=7), axis, label="השבוע הבא")
    if _NEXT_MONTH.search(question):
        start = (_month_start(moment) + timedelta(days=32)).replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
        return TimeRange(start, end, axis, label="החודש הבא")
    if _DAY_AFTER_TOMORROW.search(question):
        start = _day_start(moment) + timedelta(days=2)
        return TimeRange(start, start + timedelta(days=1), axis, label="מחרתיים")
    if _TOMORROW.search(question):
        start = _day_start(moment) + timedelta(days=1)
        return TimeRange(start, start + timedelta(days=1), axis, label="מחר")
    return None


def _forward(moment: datetime, axis: TimeAxis, count: int, unit: str) -> TimeRange:
    """``count`` units from now, as elapsed time for days and hours, calendar for months."""
    label = f"{count} {_UNIT_LABELS[unit]} הקרובים"
    if unit == "שעות":
        return TimeRange(moment, moment + timedelta(hours=count), axis, label=label)
    if unit == "שבועות":
        return TimeRange(moment, moment + timedelta(days=7 * count), axis, label=label)
    if unit == "חודשים":
        return TimeRange(moment, _months_before(moment, -count), axis, label=label)
    return TimeRange(moment, moment + timedelta(days=count), axis, label=label)


def _backward(moment: datetime, axis: TimeAxis, count: int, unit: str) -> TimeRange:
    """The trailing window of ``count`` units, in the same vocabulary as the digit forms."""
    label = f"{count} {_UNIT_LABELS.get(unit, unit)} האחרונים"
    if unit == "שעות":
        return TimeRange(_elapsed_before(moment, timedelta(hours=count)), moment, axis, label=label)
    if unit == "חודשים":
        return TimeRange(_months_before(moment, count), moment, axis, label=label)
    if unit == "שנים":
        return TimeRange(
            _months_before(moment, 12 * count), moment, axis, label=f"{count} השנים האחרונות"
        )
    days = 7 * count if unit == "שבועות" else count
    return _rolling(moment, days, axis, label)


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

    # -- hours of a day ------------------------------------------------------
    clock = _CLOCK_RANGE.search(question)
    if clock is not None:
        return _clock_window(
            question,
            clock,
            zone=zone,
            axis=axis,
            moment=moment,
            default_recent_days=default_recent_days,
        )
    stray = _CLOCK_TOKEN.search(question)
    if stray is not None:
        # A clock time with no second end is a point, not a window: refused, never ignored.
        return found(unresolved=stray.group(0))

    explicit = _explicit_range(question, zone, axis, moment)
    if explicit is not None:
        return explicit

    # -- a span between two named months ------------------------------------
    span = _month_span(question, zone, axis, moment)
    if span is not None:
        return span

    # -- days of the week -----------------------------------------------------
    weekdays = _weekday_window(question, zone, axis, moment)
    if weekdays is not None:
        return weekdays

    # -- windows ahead of now -----------------------------------------------
    ahead = _ahead_window(question, moment, axis)
    if ahead is not None:
        return found(window=ahead)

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
    worded = _WORDED_PERIOD.search(question)
    if worded is not None and worded.group(3) not in _AHEAD_ADJECTIVES:
        return found(window=_backward(moment, axis, _COUNT_WORDS[worded.group(1)], worded.group(2)))
    if _TWO_MONTHS.search(question):
        return found(window=_backward(moment, axis, 2, "חודשים"))
    if _TWO_YEARS.search(question):
        return found(window=_backward(moment, axis, 2, "שנים"))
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
