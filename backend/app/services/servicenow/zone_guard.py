"""The zone of the API account, checked on the answer that depends on it.

A window written with ``gs.dateGenerate`` (see :mod:`app.services.servicenow.timebase`) is read by
the instance in the zone of the account that asks. If that zone is not the one the configuration
says, the window lies hours away from where it was written: rows changed in the gap are skipped,
and an empty answer looks like a quiet hour. Nothing about the request tells; the answer does.

With ``sysparm_display_value=all`` every date-time arrives twice - ``value`` (UTC) and
``display_value`` (the account's zone, written the way the screen writes it). So an answer that
holds a row can say what zone the account is in, at no cost: :func:`check` renders each row's
``sys_updated_on`` in the configured zone and compares it with the text the instance sent. A
difference raises :class:`~app.services.servicenow.exceptions.ServiceNowZoneMismatchError` before
any row is used, and the table is tried again by the next round from the position it still holds.

It looks at one field - the one the window is on - and only where the request depended on the
account's zone (a ``gs.dateGenerate`` in the query) and the answer is two-sided; an answer that
cannot say, or a request that did not depend on it, passes.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.servicenow import time_evidence, timebase
from app.services.servicenow.exceptions import ServiceNowZoneMismatchError

#: The field a window is on, and so the one whose display tells the account's zone.
WINDOW_FIELD = "sys_updated_on"


def depends_on_account_zone(query: str | None) -> bool:
    """Whether the query carries a time that the instance reads in the account's zone."""
    return bool(query) and "javascript:gs.dateGenerate(" in str(query)


def check(query: str | None, display_value: object, rows: Sequence[Any]) -> None:
    """Raise when the answer shows the account in another zone than the configured literal zone."""
    if display_value != "all" or not depends_on_account_zone(query):
        return
    zone = timebase.literal_zone()
    if zone.key == "UTC":
        return
    narrowed = [
        {WINDOW_FIELD: row[WINDOW_FIELD]}
        for row in rows
        if isinstance(row, dict) and WINDOW_FIELD in row
    ]
    evidence = time_evidence.check_display(narrowed, zone.key)
    if not evidence.disagreed:
        return
    example = evidence.examples[0]
    raise ServiceNowZoneMismatchError(
        f"the account shows ServiceNow's time in another zone than {zone.key}: a row stored at "
        f"{example.value} UTC was shown as {example.shown}, and {zone.key} writes "
        f"{example.expected}. The time written in this address is read in the account's zone, so "
        f"the window was read away from where it was written and the answer was not used. Set "
        f"the API account's time zone to {zone.key} in ServiceNow, or set "
        "SERVICENOW_QUERY_LITERAL_ZONE=UTC to send plain UTC text."
    )


__all__ = ["WINDOW_FIELD", "check", "depends_on_account_zone"]
