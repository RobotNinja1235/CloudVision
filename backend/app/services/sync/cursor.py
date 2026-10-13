"""Where a dataset's synchronisation resumes from, and how it asks for the rest.

A cursor is a *position in the source*, not a moment in CloudVision's day. It
names the greatest row already committed for one dataset, and the next run asks
ServiceNow for everything after it.

**Why a timestamp alone is not a position.** ``sys_updated_on`` has one-second
resolution and is not unique: a bulk update, a workflow, or an integration can
stamp fifty rows with the same second. A cursor that remembers only the second
cannot say which of those fifty have been processed, so it has two choices and
both are wrong - re-read the whole second on every run for ever, or move past it
and skip whatever was not reached. Pairing the timestamp with ``sys_id`` gives a
strict total order over rows, and a position in a total order is a thing you can
resume from exactly.

**Why ``sys_id`` is a safe tie-breaker.** It is the record's primary key: unique
within the table, assigned once, never edited. The comparison is lexical on the
32-character hexadecimal form, which is a total order over values of equal
length, and ServiceNow orders it the same way - the same ``ORDERBYsys_id`` the
query already used to make pagination stable.

**Why the cursor is a value and not a reference.** It records what a row's
position *was*, not which row it is. The record named by a stored cursor can be
deleted in ServiceNow between one run and the next, and nothing breaks: the next
query asks for rows after a timestamp and an id, and a boundary made of values
does not care whether anything still sits on it.

**One query, two branches.** "After the cursor" is
``sys_updated_on > T  OR  (sys_updated_on = T AND sys_id > S)``, bounded above by
``sys_updated_on <= to``. ServiceNow's encoded-query grammar has no parenthesised ``OR``
across different fields, but it has ``^NQ`` - a *new query*, whose results are the union
of the two - and each side of it is an ordinary conjunction:

.. code-block:: text

    sys_updated_on>T ^ sys_updated_on<=to ^<scope>
    ^NQ sys_updated_on=T ^ sys_id>S ^ sys_updated_on<=to ^<scope>
    ^ORDERBYsys_updated_on ^ORDERBYsys_id

**The upper bound and the scope are written on both branches.** ``^NQ`` splits the
query: a condition on one side does not apply to the other, so a bound written once would
let the second branch read past the cycle's moment, and a scope written once would let it
read rows of other tables' kinds (an attachment of another table). The ordering is global.

**Why this is now used.** Before, the same set was read as *two* requests - drain the
second, then move past it - and every idle cycle paid both. The union form was verified
against the development instance before it replaced them: for ``incident``,
``change_request`` and ``sys_attachment`` it returned exactly the rows of the pair, in the
same order, and for small limits its first page was the first rows of the pair - so a
page that ends inside a shared second resumes from the exact row, as before. (A
misparse in the narrowing direction would be a silent skip, which is why it was measured
rather than assumed; ``tests/services/sync`` pins the shape, and the walk still checks every
row it receives against the cursor locally.)

An inexact cursor (a second not yet drained) needs no ``OR`` at all - ``>=`` covers it - and
stays the one-branch query it always was.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.services.servicenow.conversion import (
    format_servicenow_timestamp,
    parse_servicenow_datetime,
)

#: The column every mirrored dataset is keyed on. Verified present on all five
#: by the discovery contract, which requires it in every response.
SYS_ID_FIELD = "sys_id"

#: The resolution of `sys_updated_on`, and therefore the width of the window in
#: which a row can still appear carrying a timestamp the sync has already read.
SOURCE_PRECISION = timedelta(seconds=1)


def closed_through(upper_bound: datetime, skew_allowance: timedelta) -> datetime:
    """The newest source second whose membership can no longer change.

    A second is closed once the source has stopped writing into it. The source
    does not say when that happened, so this derives it from the one thing that
    is known: `sys_updated_on` has one-second resolution, so the second an
    instant falls inside is still open at that instant. Everything strictly
    before it is closed.

    `skew_allowance` widens that by however far CloudVision's clock may run
    ahead of the instance's. It is a real quantity, not a fudge factor: if this
    machine's clock is two seconds fast, the second it believes is current is
    two seconds in the source's future, and two seconds of genuinely open
    history would be treated as settled.

    Returned as the last closed second, so a row is in closed history exactly
    when `row.sys_updated_on <= closed_through(...)`.
    """
    if skew_allowance < timedelta(0):
        raise ValueError("the clock skew allowance must not be negative")
    sealed = upper_bound.replace(microsecond=0) - SOURCE_PRECISION - skew_allowance
    return sealed


@dataclass(frozen=True, order=False)
class SyncCursor:
    """The greatest source position already committed for one dataset.

    ``sys_id`` is ``None`` for a cursor that names only a second - the state a
    timestamp-only watermark migrates into, and the one place this class is
    deliberately imprecise. It means "everything at this second is still
    unprocessed", so the next query re-reads that second whole. Replaying a
    second is cheap and idempotent; skipping one is neither.
    """

    updated_at: datetime
    sys_id: str | None = None

    def __post_init__(self) -> None:
        if self.updated_at.tzinfo is None:
            raise ValueError("a sync cursor must carry a timezone-aware timestamp")

    @property
    def is_exact(self) -> bool:
        """Whether this names a row rather than a whole second."""
        return self.sys_id is not None

    def precedes(self, updated_at: datetime, sys_id: str) -> bool:
        """Whether that row comes strictly after this position.

        The one comparator. The query asks the instance for the same set, and
        this decides it again locally on what comes back - so a page that is
        broader than asked for (a re-read, a retry, an inclusive boundary)
        cannot reprocess rows the cursor already covers.
        """
        if updated_at > self.updated_at:
            return True
        if updated_at < self.updated_at:
            return False
        # Same second. Without an id the whole second is unprocessed.
        return self.sys_id is None or sys_id > self.sys_id

    def sealed_below(self, closed_after: datetime) -> SyncCursor:
        """This position, with its tie-breaker dropped if its second is open.

        A cursor naming a row inside a second that can still gain members is a
        claim the source has not made. Reduced to the second itself, it becomes
        the boundary the model already understands: nothing at this timestamp
        is claimed, and the next run reads the whole second again.

        The exact position is kept whenever the second is closed, which is the
        ordinary case - a run whose upper bound is minutes past the newest row
        seals every second it read.
        """
        if self.sys_id is None or self.updated_at <= closed_after:
            return self
        return SyncCursor(updated_at=self.updated_at, sys_id=None)

    def advanced_to(self, updated_at: datetime, sys_id: str) -> SyncCursor:
        """This position moved onto that row, or unchanged if that is older.

        Never moves backwards. A retried page, a re-read boundary or a row that
        arrived out of order must not drag the cursor back over ground already
        committed.
        """
        if not self.precedes(updated_at, sys_id):
            return self
        return SyncCursor(updated_at=updated_at, sys_id=sys_id)


def source_value(field: Any) -> Any:
    """The raw side of one response field, whatever shape it arrived in.

    A table read with ``sysparm_display_value=all`` returns every field as
    ``{"value": ..., "display_value": ...}``; a table read raw returns the
    value itself. `change_request` is read the first way, and the cursor is
    taken from the page *before* `convert_record` flattens it - so this is the
    one place that has to understand both.

    Taking the display side instead would be worse than crashing:
    ``sys_updated_on`` renders in the caller's session timezone, so the
    boundary would move silently by the instance's offset and the walk would
    skip or replay hours of history without anything looking wrong.
    """
    if isinstance(field, dict):
        return field.get("value")
    return field


def cursor_of(record: dict[str, Any], date_field: str) -> tuple[datetime, str]:
    """The position of one source row, parsed.

    Raises rather than defaulting. A row with no ``sys_id`` or an unreadable
    ``sys_updated_on`` cannot be ordered, and a cursor derived from one would
    be a boundary nobody can resume from.
    """
    sys_id = source_value(record.get(SYS_ID_FIELD))
    if not isinstance(sys_id, str) or not sys_id:
        raise ValueError(f"source row has no usable {SYS_ID_FIELD}")
    updated_at = parse_servicenow_datetime(source_value(record.get(date_field)))
    if updated_at is None:
        raise ValueError(f"source row {sys_id} has no usable {date_field}")
    return updated_at, sys_id


def build_boundary_query(date_field: str, cursor: SyncCursor) -> str:
    """The rest of the second the cursor sits inside.

    Only the rows sharing the cursor's exact timestamp whose id sorts after it.
    Ordered by id alone, because within one second that is the whole ordering.
    """
    if cursor.sys_id is None:  # pragma: no cover - guarded by the caller
        raise ValueError("a boundary query needs an exact cursor")
    return (
        f"{date_field}={format_servicenow_timestamp(cursor.updated_at)}"
        f"^{SYS_ID_FIELD}>{cursor.sys_id}"
        f"^ORDERBY{SYS_ID_FIELD}"
    )


def build_first_query(date_field: str, cursor: SyncCursor, sync_to: datetime) -> str:
    """The query a walk from ``cursor`` opens with: the single query for that position.

    It exists so the query recorded on the run is the request that was really
    sent. A run that claims to have asked one thing and asked another is worse
    than one that records nothing: an operator reading
    ``metadata->>'query'`` to reproduce a failure would be reproducing the
    wrong request.
    """
    return build_single_query(date_field, cursor, sync_to)


def build_single_query(
    date_field: str, cursor: SyncCursor, sync_to: datetime, *, scope: str = ""
) -> str:
    """Everything after the cursor, up to the cycle's upper bound, in **one** query.

    An exact cursor: the rest of its second *or* anything later - two branches joined with
    ``^NQ``, the upper bound and the ``scope`` condition (an extra encoded-query condition,
    e.g. a table filter) on **both**. An inexact one: its own second is still owed, so a
    single inclusive ``>=`` branch. Ordered by ``sys_updated_on`` then ``sys_id``, a total
    order, so a page that ends mid-second resumes from the exact row.
    """
    upper = f"{date_field}<={format_servicenow_timestamp(sync_to)}"
    tail = f"^{scope}" if scope else ""
    order = f"^ORDERBY{date_field}^ORDERBY{SYS_ID_FIELD}"
    at = format_servicenow_timestamp(cursor.updated_at)
    if cursor.sys_id is None:
        return f"{date_field}>={at}^{upper}{tail}{order}"
    return (
        f"{date_field}>{at}^{upper}{tail}"
        f"^NQ{date_field}={at}^{SYS_ID_FIELD}>{cursor.sys_id}^{upper}{tail}"
        f"{order}"
    )


def build_forward_query(
    date_field: str, cursor: SyncCursor, sync_to: datetime, *, inclusive: bool
) -> str:
    """Everything after the cursor's second, up to the cycle's upper bound.

    ``inclusive`` is for the cursor that names only a second: its own second has
    not been processed, so the boundary has to include it. An exact cursor has
    already had its second drained by :func:`build_boundary_query`, so it moves
    strictly past.

    The upper bound is what makes the cycle describe one coherent moment of the
    source rather than a smear across however long the run takes. The ordering
    is what makes the paging deterministic.
    """
    operator = ">=" if inclusive else ">"
    return (
        f"{date_field}{operator}{format_servicenow_timestamp(cursor.updated_at)}"
        f"^{date_field}<={format_servicenow_timestamp(sync_to)}"
        f"^ORDERBY{date_field}^ORDERBY{SYS_ID_FIELD}"
    )


__all__ = [
    "SOURCE_PRECISION",
    "SYS_ID_FIELD",
    "SyncCursor",
    "closed_through",
    "build_boundary_query",
    "build_first_query",
    "build_forward_query",
    "build_single_query",
    "cursor_of",
    "source_value",
]
