"""The window of the general sync, and how a table's rows are read out of it, page by page.

**The window.** ``anchor`` is the moment the run began, in whole seconds - the upper bound of
everything it reads - and ``lower`` is the anchor less ``months`` calendar months (29 February has
no counterpart in a year without one, so a day that does not exist clamps to the last day of the
month). Every table of a run shares them, so a run describes one coherent moment of the source.

**The clock is ``sys_created_on``.** The hourly sync asks "what changed since a position" and so
reads by ``sys_updated_on``. The first sync asks "what was opened in the last twelve months", which
a row's creation time answers and its update time cannot: an incident opened three years ago and
edited last week is not part of the last twelve months. (The Change mirror's historical baseline has
been defined this way since ChangeForge; this makes it the rule of every table.) A reference table -
a category, a definition - is the exception: it is read whole, because a category created three
years ago is still the answer to what a service's team is.

**Pages.** The rows come in the order ``(sys_created_on, sys_id)``, a total order that no later edit
can move: a row's creation time never changes, so the position of the last row read is a place that
stays put, unlike an offset. A page continues *after the last row of the page before*, exactly the
keyset the hourly sync walks (:func:`app.services.sync.cursor.build_single_query`). Every request,
whatever page it is, names both ends of the window - the continuation replaces the lower end for the
instance, but the lower end is written beside it, so an address copied out of the window always says
what was asked for.

**The end.** A page ends the read when it is empty, or when the instance's own count of what matches
the request says nothing is left. A short page is *not* an end: row-level access rules drop rows
after the query, so a page can come back shorter than asked while more is waiting. A read that does
not move (the instance ignored the position and answered the same page) or does not end is an error,
never a loop.
"""

from __future__ import annotations

import calendar
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import format_servicenow_timestamp
from app.services.sync.cursor import SYS_ID_FIELD, SyncCursor, build_single_query, cursor_of

#: The one clock the window is on.
GENERAL_DATE_FIELD = "sys_created_on"


class WindowReadError(RuntimeError):
    """A table's read cannot go on: it does not move, or it does not end."""


def subtract_months(moment: datetime, months: int) -> datetime:
    """``moment`` ``months`` calendar months earlier; a day the month lacks becomes its last day."""
    if months < 1:
        raise ValueError("a window reaches back at least one month")
    index = moment.year * 12 + (moment.month - 1) - months
    year, zero_based = divmod(index, 12)
    month = zero_based + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


@dataclass(frozen=True)
class GeneralWindow:
    """What every table of one run reads: everything created in ``[lower, anchor]``."""

    months: int
    lower: datetime
    anchor: datetime

    @classmethod
    def at(cls, moment: datetime, months: int) -> GeneralWindow:
        if moment.tzinfo is None:
            raise ValueError("a window needs a timezone-aware moment")
        anchor = moment.astimezone(UTC).replace(microsecond=0)
        return cls(months=months, lower=subtract_months(anchor, months), anchor=anchor)


def page_query(
    window: GeneralWindow,
    cursor: SyncCursor | None,
    *,
    windowed: bool = True,
    scope: str = "",
    date_field: str = GENERAL_DATE_FIELD,
) -> str:
    """The query of one page: the rows after ``cursor`` (None: the first page) up to the anchor.

    ``windowed=False`` is a reference table: no lower end, the whole table up to the anchor.
    ``scope`` is the table's own condition (a journal's ``name=incident``), written on every branch.
    """
    lower = f"{date_field}>={format_servicenow_timestamp(window.lower)}"
    if cursor is None:
        if windowed:
            return build_single_query(
                date_field,
                SyncCursor(updated_at=window.lower, sys_id=None),
                window.anchor,
                scope=scope,
            )
        upper = f"{date_field}<={format_servicenow_timestamp(window.anchor)}"
        tail = f"^{scope}" if scope else ""
        return f"{upper}{tail}^ORDERBY{date_field}^ORDERBY{SYS_ID_FIELD}"
    carried = "^".join(part for part in (scope, lower if windowed else "") if part)
    return build_single_query(date_field, cursor, window.anchor, scope=carried)


@dataclass(frozen=True)
class Page:
    """One answer: the rows, what the instance said about the rest, and where the page ended."""

    rows: list[dict[str, Any]]
    #: The instance's count of what matches the request (not the page); None when it sent none.
    total: int | None
    query: str
    #: The position of the last row; None for an empty page.
    position: SyncCursor | None
    #: Rows the instance still holds after this page, when it said; None: it did not say.
    remaining: int | None


def read_pages(
    client: ServiceNowClient,
    *,
    table: str,
    fields: Sequence[str],
    display_value: bool | str,
    window: GeneralWindow,
    page_limit: int,
    windowed: bool = True,
    scope: str = "",
    date_field: str = GENERAL_DATE_FIELD,
    resume: SyncCursor | None = None,
    pause_seconds: float = 0.0,
    max_pages: int = 5000,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[Page]:
    """The pages of ``table`` inside the window, in order. Nothing is written here.

    The caller writes each page *before* asking for the next (a generator: the next request leaves
    when the caller comes back for it), so a page that could not be written stops the read where it
    is and what was written stays a place to resume from.
    """
    cursor = resume
    for _ in range(max_pages):
        query = page_query(window, cursor, windowed=windowed, scope=scope, date_field=date_field)
        answer = client.get_records_envelope(
            table, query=query, fields=list(fields), limit=page_limit, display_value=display_value
        )
        rows = answer.rows
        position: SyncCursor | None = None
        if rows:
            moment, sys_id = cursor_of(rows[-1], date_field)
            position = SyncCursor(updated_at=moment, sys_id=sys_id)
            moved = cursor is None or cursor.sys_id is None
            moved = moved or cursor.precedes(position.updated_at, str(position.sys_id))
            if not moved:
                raise WindowReadError(
                    f"{table}: the instance answered a page that does not come after the "
                    "last one read (it may have ignored the position); nothing more was read"
                )
        remaining = None if answer.total is None else max(answer.total - len(rows), 0)
        yield Page(
            rows=rows, total=answer.total, query=query, position=position, remaining=remaining
        )
        if not rows or remaining == 0:
            return
        cursor = position
        if pause_seconds > 0:
            sleep(pause_seconds)
    raise WindowReadError(
        f"{table}: {max_pages} pages were read and the window still has rows; "
        "raise SERVICENOW_GENERAL_SYNC_MAX_PAGES if the table is really that large"
    )


__all__ = [
    "GENERAL_DATE_FIELD",
    "GeneralWindow",
    "Page",
    "WindowReadError",
    "page_query",
    "read_pages",
    "subtract_months",
]
