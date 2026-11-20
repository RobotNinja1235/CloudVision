"""Whether one answer can be taken for the whole window.

A synchronisation that reads each table once has exactly one chance to learn what changed, so the
answer must *prove* it is the whole of it before anything is written or any position moves. A
status 200 proves nothing: the instance may cap the limit, hide rows an access rule removes, send a
``Link`` to a next page, or send no count at all. What counts as proof is written down here, once,
for every reader (the mirror, the child tables, the hourly plans):

* the answer carries a usable ``X-Total-Count`` - **no count is not "no more rows"**: without one
  nothing says the rows received are all the rows there are;
* the count equals the rows received - a count above them says rows are missing, a count below
  them says the count and the rows disagree and neither can be trusted;
* the rows received are fewer than the limit asked for - an answer that fills the limit may have
  stopped there, and a count equal to it is the exact fit that is indistinguishable from a cap
  until the limit is raised;
* the answer names no next page.

Whatever fails is *incomplete*, and the caller writes nothing and moves no position. The reason is
specific, because the remedy differs: a limit to raise, an instance that does not send counts, or
an instance that contradicts itself.

An instance that really cannot send a count (``sysparm_suppress_pagination_header``, a proxy that
strips it) is a decision for the deployment, not for the code: ``require_total=False`` accepts a
short answer without one, and says in its ``caveat`` that it did.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.servicenow.client import (
    TOTAL_ABSENT,
    TOTAL_MALFORMED,
    RecordsPage,
)

REASON_NEXT_LINK = "next_link"
REASON_AT_LIMIT = "at_limit"
REASON_COUNT_EXCEEDS_ROWS = "count_exceeds_rows"
REASON_COUNT_BELOW_ROWS = "count_below_rows"
REASON_COUNT_MISSING = "count_missing"
REASON_COUNT_MALFORMED = "count_malformed"

#: Said when a short answer was accepted without a count because the deployment allows it.
CAVEAT_NO_COUNT = "accepted without the instance's count of matching rows"

#: What the Table API answers with when a request names no ``sysparm_limit``: its own default page.
#: The hourly pull sends no limit (the owner's rule, 2026-11-06), so this is the number an answer
#: is held against - a request for "everything of the window" that comes back with this many rows
#: may have been cut by the instance, and is blocked instead of being written.
SERVER_DEFAULT_LIMIT = 10_000


@dataclass(frozen=True)
class Verdict:
    """The judgement of one answer."""

    complete: bool
    #: Why it is not complete (one of the ``REASON_*``); None when it is.
    reason: str | None = None
    #: A sentence for the operator, without any data.
    detail: str = ""
    #: A complete answer that rests on less than the full proof, and says so.
    caveat: str | None = None


def judge(page: RecordsPage, *, limit: int | None, require_total: bool = True) -> Verdict:
    """Whether ``page``, the one answer to a request for ``limit`` rows, holds the whole window.

    ``limit`` None is a request that named none: the instance's own default applies.
    """
    if limit is None:
        limit = SERVER_DEFAULT_LIMIT
    received = len(page.rows)
    if page.has_next:
        return Verdict(
            False,
            REASON_NEXT_LINK,
            f"the instance names a next page (received {received}, limit {limit})",
        )
    if received >= limit:
        counted = f"; the instance counts {page.total} matching row(s)" if page.total else ""
        return Verdict(
            False,
            REASON_AT_LIMIT,
            f"the answer fills the limit (limit {limit}, received {received}{counted})",
        )
    if page.total is None:
        if page.total_state == TOTAL_MALFORMED:
            if require_total:
                return Verdict(
                    False,
                    REASON_COUNT_MALFORMED,
                    f"the instance's count of matching rows is not a number (received {received})",
                )
        elif page.total_state == TOTAL_ABSENT and require_total:
            return Verdict(
                False,
                REASON_COUNT_MISSING,
                f"the instance sent no count of matching rows (received {received}): a short "
                "answer without one does not show that nothing is missing",
            )
        return Verdict(True, caveat=CAVEAT_NO_COUNT)
    if page.total > received:
        return Verdict(
            False,
            REASON_COUNT_EXCEEDS_ROWS,
            f"the instance counts {page.total} matching row(s) and sent {received}",
        )
    if page.total < received:
        return Verdict(
            False,
            REASON_COUNT_BELOW_ROWS,
            f"the instance counts {page.total} matching row(s) and sent {received}: the count and "
            "the rows disagree",
        )
    return Verdict(True)


__all__ = [
    "CAVEAT_NO_COUNT",
    "SERVER_DEFAULT_LIMIT",
    "REASON_AT_LIMIT",
    "REASON_COUNT_BELOW_ROWS",
    "REASON_COUNT_EXCEEDS_ROWS",
    "REASON_COUNT_MALFORMED",
    "REASON_COUNT_MISSING",
    "REASON_NEXT_LINK",
    "Verdict",
    "judge",
]
