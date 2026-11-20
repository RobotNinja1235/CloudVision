"""What the instance's own answers say about its clock - read, never asked.

Two questions decide whether the time in ServiceNow and the time here are the same, and the hourly
rounds already put both to the instance:

* **How does the instance show an instant?** With ``sysparm_display_value=all`` every date-time
  arrives twice: ``value`` (UTC) and ``display_value`` (the API account's zone, written the way the
  ServiceNow screen writes it). :func:`check_display` renders each ``value`` in the zone the
  configuration says the account has and compares it with the text the instance sent. Equal for
  every date-time of every answer means the screen of ServiceNow and this application show the
  same hour for the same instant - which is the whole point of the two systems sharing a zone.
* **How does the instance read the time written in a query?** A window is written as
  ``sys_updated_on>=A^sys_updated_on<=B``, each bound plain text (read as UTC) or a
  ``gs.dateGenerate`` expression (read in the account's zone, the literal zone). Read the way the
  configuration says, every row that comes back has its own ``sys_updated_on`` - the ``value`` side,
  UTC - between ``A`` and ``B``. :func:`check_window` counts the rows that do not. A single row
  outside is the instance reading the time in another zone, found at no cost: the round asked the
  question anyway.

Nothing here contacts the instance or writes anything: it reads answers that were already kept
(:func:`app.services.sync.servicenow_queries.kept_answers`) or already received (the canary). That
is what makes it safe to run in any hour, as often as someone wants to look.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.services.servicenow import timebase

#: How many examples of a disagreement are kept: enough to see the pattern, never a page of them.
MAX_EXAMPLES = 5

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
#: One condition of a query on a time, in either form of a literal (plain text or gs.dateGenerate).
_TERM = re.compile(
    r"(?P<field>[A-Za-z_][\w.]*)(?P<op>>=|<=|>|<|=)(?P<text>" + timebase.LITERAL_PATTERN + ")"
)
_LOWER_OPS = frozenset({">=", ">", "="})
_UPPER_OPS = frozenset({"<=", "<", "="})


def _stamp(text: object) -> datetime | None:
    """A ``YYYY-MM-DD HH:MM:SS`` text as a naive datetime, or None when it is not one."""
    if not isinstance(text, str) or not _STAMP.fullmatch(text):
        return None
    try:
        return datetime.strptime(text, timebase.LITERAL_FORMAT)
    except ValueError:
        return None


def date_times(rows: Iterable[object]) -> Iterator[tuple[str, datetime, str | None]]:
    """Every date-time of the rows: ``(field, instant in UTC, the text the instance showed)``.

    The text is None when the answer carried only the raw side (``display_value=false``). A field
    is a date-time when its raw side reads ``YYYY-MM-DD HH:MM:SS``; a duration also reads that way
    but is shown as words, so :func:`check_display` skips it by what it is shown as.
    """
    for row in rows:
        if not isinstance(row, dict):
            continue
        for name, cell in row.items():
            if isinstance(cell, dict):
                raw, shown = cell.get("value"), cell.get("display_value")
            else:
                raw, shown = cell, None
            naive = _stamp(raw)
            if naive is None:
                continue
            yield name, naive.replace(tzinfo=UTC), shown if isinstance(shown, str) else None


@dataclass(frozen=True)
class Disagreement:
    """One date-time the instance showed differently from what the configured zone makes of it."""

    field: str
    #: The UTC text the instance sent as the value.
    value: str
    #: The text the instance showed.
    shown: str
    #: What the configured zone makes of the value.
    expected: str


@dataclass
class DisplayEvidence:
    """The zone the instance showed instants in, against the zone the configuration says."""

    zone: str
    checked: int = 0
    disagreed: int = 0
    examples: list[Disagreement] = field(default_factory=list)
    #: Every offset seen (shown minus value, seconds): one in winter, another across a clock change.
    offsets: set[int] = field(default_factory=set)

    @property
    def agrees(self) -> bool | None:
        """None when nothing could be compared; otherwise whether every date-time agreed."""
        return None if self.checked == 0 else self.disagreed == 0

    def merge(self, other: DisplayEvidence) -> None:
        self.checked += other.checked
        self.disagreed += other.disagreed
        self.offsets |= other.offsets
        room = MAX_EXAMPLES - len(self.examples)
        if room > 0:
            self.examples.extend(other.examples[:room])


def check_display(rows: Iterable[object], zone_name: str) -> DisplayEvidence:
    """Compare what the instance showed for each date-time with its value in ``zone_name``."""
    zone = ZoneInfo(zone_name)
    evidence = DisplayEvidence(zone=zone_name)
    for name, instant, shown in date_times(rows):
        shown_naive = _stamp(shown)
        if shown is None or shown_naive is None:
            continue  # raw side only, or a duration / a preference format this check does not read
        expected = instant.astimezone(zone).strftime(timebase.LITERAL_FORMAT)
        evidence.checked += 1
        evidence.offsets.add(int((shown_naive - instant.replace(tzinfo=None)).total_seconds()))
        if shown != expected:
            evidence.disagreed += 1
            if len(evidence.examples) < MAX_EXAMPLES:
                evidence.examples.append(
                    Disagreement(
                        field=name,
                        value=instant.strftime(timebase.LITERAL_FORMAT),
                        shown=shown,
                        expected=expected,
                    )
                )
    return evidence


@dataclass
class WindowEvidence:
    """The rows one field's window let through, against the window the text names."""

    field: str
    #: The window, read the way the configuration reads a literal (UTC instants); None = open.
    low: datetime | None
    high: datetime | None
    inside: int = 0
    before: int = 0
    after: int = 0

    @property
    def outside(self) -> int:
        return self.before + self.after


def query_of(url: str) -> str:
    """The ``sysparm_query`` of a request address, decoded (empty when it has none)."""
    from app.services.servicenow.request_url import readable_url

    for pair in urlsplit(readable_url(url)).query.split("&"):
        name, _, value = pair.partition("=")
        if name == "sysparm_query":
            return value
    return ""


def _bounds(query: str) -> dict[str, tuple[datetime | None, datetime | None]]:
    """The lowest lower bound and the highest upper bound each field is given, per the literal zone.

    A term whose text names no single instant in the literal zone (a clock change) is left out,
    and so is a dotted field (``request_item.sys_created_on``): it is a condition on another
    table, not a column of the rows that come back.
    """
    lows: dict[str, datetime] = {}
    highs: dict[str, datetime] = {}
    for segment in query.split("^"):
        segment = re.sub(r"^(NQ|OR)", "", segment)
        match = _TERM.fullmatch(segment)
        if match is None or "." in match["field"]:
            continue
        try:
            instant = timebase.read_literal(match["text"])
        except (timebase.TimebaseError, ValueError):
            continue
        name = match["field"]
        if match["op"] in _LOWER_OPS:
            lows[name] = min(instant, lows.get(name, instant))
        if match["op"] in _UPPER_OPS:
            highs[name] = max(instant, highs.get(name, instant))
    return {name: (lows.get(name), highs.get(name)) for name in lows.keys() | highs.keys()}


def check_window(query: str, rows: list[object]) -> list[WindowEvidence]:
    """Count, per windowed field, the rows inside the window the query's text names.

    Only a field the rows carry is checked, and only on the side the query bounds. An answer with
    no row proves nothing and yields no evidence for the field.
    """
    found: list[WindowEvidence] = []
    for name, (low, high) in sorted(_bounds(query).items()):
        evidence = WindowEvidence(field=name, low=low, high=high)
        for row_field, instant, _shown in date_times(rows):
            if row_field != name:
                continue
            if low is not None and instant < low:
                evidence.before += 1
            elif high is not None and instant > high:
                evidence.after += 1
            else:
                evidence.inside += 1
        if evidence.inside + evidence.outside:
            found.append(evidence)
    return found


@dataclass
class TableEvidence:
    table: str
    display: DisplayEvidence
    windows: list[WindowEvidence] = field(default_factory=list)


def examine(table: str, url: str, answer: str, account_zone: str) -> TableEvidence | None:
    """The evidence one kept answer holds, or None when it is not a readable list of rows."""
    try:
        payload: Any = json.loads(answer)
    except ValueError:
        return None
    rows = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    return TableEvidence(
        table=table,
        display=check_display(rows, account_zone),
        windows=check_window(query_of(url), rows),
    )


@dataclass
class Summary:
    """All the kept answers together, and what they say."""

    account_zone: str
    literal_zone: str
    #: Tables whose kept answer held rows (an empty answer says nothing about a clock).
    tables: list[str] = field(default_factory=list)
    display: DisplayEvidence = field(default_factory=lambda: DisplayEvidence(zone=""))
    rows_inside: int = 0
    rows_outside: int = 0
    outside_examples: list[str] = field(default_factory=list)

    @property
    def literal_as_configured(self) -> bool | None:
        """None when no windowed row was seen; otherwise whether every row sat inside its window."""
        return None if self.rows_inside + self.rows_outside == 0 else self.rows_outside == 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "account_zone": self.account_zone,
            "literal_zone": self.literal_zone,
            "tables_with_rows": self.tables,
            "display": {
                "zone": self.display.zone,
                "date_times_compared": self.display.checked,
                "disagreed": self.display.disagreed,
                "agrees": self.display.agrees,
                "offsets": sorted(offset_text(seconds) for seconds in self.display.offsets),
                "examples": [item.__dict__ for item in self.display.examples],
            },
            "literal": {
                "zone": self.literal_zone,
                "rows_inside_their_window": self.rows_inside,
                "rows_outside_their_window": self.rows_outside,
                "as_configured": self.literal_as_configured,
                "examples": self.outside_examples,
            },
        }


def offset_text(seconds: int) -> str:
    """An offset from UTC the way a clock writes it: ``+02:00``, ``-07:00``."""
    sign = "+" if seconds >= 0 else "-"
    minutes = abs(seconds) // 60
    return f"{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def summarise(
    answers: Iterable[tuple[str, str, str]], *, account_zone: str, literal_zone: str
) -> Summary:
    """``(table, address, answer)`` of every kept answer, folded into one statement."""
    summary = Summary(
        account_zone=account_zone,
        literal_zone=literal_zone,
        display=DisplayEvidence(zone=account_zone),
    )
    for table, url, answer in answers:
        found = examine(table, url, answer, account_zone)
        if found is None:
            continue
        summary.tables.append(table)
        summary.display.merge(found.display)
        for window in found.windows:
            summary.rows_inside += window.inside
            summary.rows_outside += window.outside
            if window.outside and len(summary.outside_examples) < MAX_EXAMPLES:
                summary.outside_examples.append(
                    f"{table}.{window.field}: {window.before} before and {window.after} after "
                    f"{_stamp_of(window.low)} .. {_stamp_of(window.high)} UTC"
                )
    return summary


def _stamp_of(moment: datetime | None) -> str:
    return "open" if moment is None else moment.astimezone(UTC).strftime(timebase.LITERAL_FORMAT)


# --- the window each request asked for ---------------------------------------------------------
#
# The owner's rule (2026-11-03): every table is read for what changed on ServiceNow's clock in the
# last hour and 5 minutes - the hour between two rounds plus the overlap. The window of a request is
# written in its own address, so what each round asked for can be read back from what was kept,
# without asking the instance anything.

#: How far a window may differ from the hour and the overlap before it is called anything else:
#: rounds start on a slot but their moment is read when they begin, so two differ by seconds.
WINDOW_TOLERANCE_MINUTES = 3.0

#: The verdicts of :func:`judge_window`.
WINDOW_AS_RULED = "hour_and_overlap"
WINDOW_LONGER = "longer"
#: Longer on purpose: a related table whose read waited for its parent (the quiet rule) asks the
#: whole gap from its stored position, so its window is more than the hour - not a missed round.
WINDOW_WAITED = "waited"
WINDOW_SHORTER = "shorter"
#: Shorter on purpose: the first read after the general sync's hand-over asks from the anchor (less
#: the overlap), not from an hour ago - the hourly sync never reads what the first sync read.
WINDOW_AFTER_HANDOVER = "after_handover"
WINDOW_NONE = "none"


@dataclass(frozen=True)
class RequestWindow:
    """The window one kept request asked for, on the clock of the instance (UTC instants)."""

    table: str
    purpose: str | None
    requested_at: datetime | None
    #: Of the table's own ``sys_updated_on``; None when the request bounds nothing on it.
    low: datetime | None
    high: datetime | None
    rows: int | None

    @property
    def minutes(self) -> float | None:
        if self.low is None or self.high is None:
            return None
        return (self.high - self.low).total_seconds() / 60


#: The clock a table's window is on: its own ``sys_updated_on``, except the journal, which has no
#: such column (its entries are written once) and is windowed on ``sys_created_on``. A condition on
#: a column a table does not have is ignored by the instance, so the clock must be the right one.
WINDOW_CLOCK = "sys_updated_on"
_TABLE_CLOCKS = {"sys_journal_field": "sys_created_on"}


def clock_of(table: str) -> str:
    """The column a request for ``table`` bounds its window with."""
    return _TABLE_CLOCKS.get(table, WINDOW_CLOCK)


def window_of(query: str, clock: str = WINDOW_CLOCK) -> tuple[datetime | None, datetime | None]:
    """The window the query bounds the table's own ``clock`` with: ``(low, high)``.

    Both ends or neither: a half-open window is not one (the wire rules refuse it, see
    :mod:`app.services.servicenow.request_rules`). A dotted field is another table's column and is
    not this table's window; a union is the widest of its branches.
    """
    low, high = _bounds(query).get(clock, (None, None))
    if low is None or high is None:
        return None, None
    return low, high


def judge_window(
    minutes: float | None,
    *,
    interval_minutes: float,
    overlap_seconds: float,
    tolerance_minutes: float = WINDOW_TOLERANCE_MINUTES,
    waited_up_to_minutes: float | None = None,
    low: datetime | None = None,
    handover_at: datetime | None = None,
) -> str:
    """Is this window the hour between two rounds and the overlap? Said in one word.

    ``hour_and_overlap``: yes, within the tolerance. ``longer``: a round was missed or failed and
    the next one caught up (the position never moves past what was not read). ``waited``: longer,
    but by the rule - ``waited_up_to_minutes`` is the longest window a read that waited for its
    parent may ask (None: this read never waits, so a longer one is a missed round). ``shorter``:
    less than the hour - a second round in the same hour, or a first read after a baseline.
    ``none``: the request bounds nothing on ``sys_updated_on`` (a cohort read, named as an
    exception). ``after_handover``: a ``shorter`` window that begins at or before the moment the
    general sync handed the hourly sync its position (``handover_at``): the first read after the
    first sync asks from that moment, less the overlap, so it is shorter by design (2026-11-19).
    """
    if minutes is None:
        return WINDOW_NONE
    expected = interval_minutes + overlap_seconds / 60
    if minutes > expected + tolerance_minutes:
        if waited_up_to_minutes is not None and minutes <= waited_up_to_minutes + tolerance_minutes:
            return WINDOW_WAITED
        return WINDOW_LONGER
    if minutes < expected - tolerance_minutes:
        if (
            low is not None
            and handover_at is not None
            and low <= handover_at + timedelta(minutes=tolerance_minutes)
        ):
            return WINDOW_AFTER_HANDOVER
        return WINDOW_SHORTER
    return WINDOW_AS_RULED


def request_windows(
    requests: Iterable[tuple[str, str | None, datetime | None, str | None, int | None]],
) -> list[RequestWindow]:
    """``(table, purpose, left at, address, rows)`` of every kept request, as windows."""
    found: list[RequestWindow] = []
    for table, purpose, requested_at, url, rows in requests:
        low, high = window_of(query_of(url), clock_of(table)) if url else (None, None)
        found.append(
            RequestWindow(
                table=table,
                purpose=purpose,
                requested_at=requested_at,
                low=low,
                high=high,
                rows=rows,
            )
        )
    return found


__all__ = [
    "MAX_EXAMPLES",
    "WINDOW_AFTER_HANDOVER",
    "WINDOW_AS_RULED",
    "WINDOW_CLOCK",
    "WINDOW_LONGER",
    "WINDOW_NONE",
    "WINDOW_SHORTER",
    "WINDOW_TOLERANCE_MINUTES",
    "WINDOW_WAITED",
    "Disagreement",
    "DisplayEvidence",
    "RequestWindow",
    "Summary",
    "TableEvidence",
    "WindowEvidence",
    "check_display",
    "check_window",
    "clock_of",
    "date_times",
    "examine",
    "judge_window",
    "offset_text",
    "query_of",
    "request_windows",
    "summarise",
    "window_of",
]
