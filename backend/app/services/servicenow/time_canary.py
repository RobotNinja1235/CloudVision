"""The one request that proves how this instance reads a time literal (brief #2, section 34).

The system sends ``sys_updated_on>=2026-10-18 01:30:09`` and assumes the instance reads that text as
UTC. That was measured on the demonstration instance. It is an assumption about *each* instance and
each API account: if the company's account read the same text in its own zone, every window would be
off by that zone's offset - hours of rows read twice, or never - and nothing would fail.

The canary asks a question whose answer does not depend on the assumption, in **one** read:

    sys_id=<A> ^ sys_updated_on >= <A - 1s> ^ sys_updated_on <= <A + 1s>      (as UTC text)
    ^NQ
    sys_id=<B>

``A`` and ``B`` are two rows the mirror already holds, with the ``sys_updated_on`` it stored for
each. ``B`` is always returned: it is the control, and with ``sysparm_display_value=all`` it shows
the account's own zone offset (display minus raw). ``A`` is returned **only** if the instance read
the two literals as UTC, because a window one second wide around a stored instant misses that
instant as soon as the literal is read in any other zone.

An optional third row ``C`` (the newest the mirror holds) is asked for in the same read, so the
answer also shows how the account writes an instant of *today*; every date-time of every returned
row is then compared with the configured account zone
(:mod:`app.services.servicenow.time_evidence`), not only the control's offset. Across a clock
change the offsets differ and each one must match its own date.

Nothing here writes to ServiceNow or to the mirror. The verdict is evidence, kept in a small file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.services.servicenow import time_evidence, timebase

VERDICT_UTC = "literal_is_utc"
VERDICT_NOT_UTC = "literal_is_not_utc"
VERDICT_INCONCLUSIVE = "inconclusive"

FIELDS = ("sys_id", "sys_created_on", "sys_updated_on")


@dataclass(frozen=True)
class Probe:
    """A mirror row the canary asks about: identity and the instant the mirror stored for it."""

    sys_id: str
    updated_at: datetime


@dataclass
class Verdict:
    verdict: str
    reason: str
    measured_account_offset_seconds: int | None = None
    configured_account_zone: str | None = None
    configured_offset_seconds: int | None = None
    account_zone_matches: bool | None = None
    notes: list[str] = field(default_factory=list)
    #: How many date-times of the answer were compared with the account zone, and how many differed.
    display_compared: int = 0
    display_disagreed: int = 0
    display_examples: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def build_query(subject: Probe, control: Probe, recent: Probe | None = None) -> str:
    """The canary's query. Its literals are UTC text: the hypothesis under test."""
    utc = ZoneInfo("UTC")
    low = timebase.render_literal(subject.updated_at - timedelta(seconds=1), utc)
    high = timebase.render_literal(subject.updated_at + timedelta(seconds=1), utc)
    query = (
        f"sys_id={subject.sys_id}^sys_updated_on>={low}^sys_updated_on<={high}"
        f"^NQsys_id={control.sys_id}"
    )
    if recent is not None:
        query += f"^NQsys_id={recent.sys_id}"
    return query


def _pair(value: Any) -> tuple[str | None, str | None]:
    if isinstance(value, dict):
        return value.get("value"), value.get("display_value")
    return value, None


def _by_id(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        identity, _ = _pair(row.get("sys_id"))
        if identity:
            found[identity] = row
    return found


def judge(
    rows: list[dict[str, Any]], subject: Probe, control: Probe, *, account_zone: str
) -> Verdict:
    """What the answer says about how the instance reads a literal, and the account's zone."""
    found = _by_id(rows)
    notes: list[str] = []
    if control.sys_id not in found:
        return Verdict(
            VERDICT_INCONCLUSIVE,
            "the control row did not come back (deleted at the source, or not readable for this "
            "account); nothing can be concluded from this answer",
        )
    raw_text, display_text = _pair(found[control.sys_id].get("sys_updated_on"))
    offset: int | None = None
    if raw_text and display_text:
        raw = datetime.strptime(raw_text, timebase.LITERAL_FORMAT)
        shown = datetime.strptime(display_text, timebase.LITERAL_FORMAT)
        offset = int((shown - raw).total_seconds())
        if raw.replace(tzinfo=UTC) != control.updated_at:
            notes.append(
                "the control row was changed at the source since the mirror stored it; its "
                "offset above is still valid"
            )
    else:
        notes.append("the answer did not carry the display side; the account offset is unknown")

    configured = control.updated_at.astimezone(ZoneInfo(account_zone)).utcoffset()
    configured_seconds = int(configured.total_seconds()) if configured is not None else None
    matches = None if offset is None else offset == configured_seconds
    # Every date-time of every returned row, each against its own date: a zone with a clock change
    # shows a different offset in summer and in winter, and the configuration must agree with both.
    display = time_evidence.check_display(rows, account_zone)
    if display.checked:
        matches = display.agrees
    shown = {
        "display_compared": display.checked,
        "display_disagreed": display.disagreed,
        "display_examples": [item.__dict__ for item in display.examples],
    }

    if subject.sys_id in found:
        return Verdict(
            VERDICT_UTC,
            "the one-second window written as UTC text found the row stored at that instant: "
            "the instance reads the literal as UTC for this account",
            offset,
            account_zone,
            configured_seconds,
            matches,
            notes,
            **shown,
        )
    return Verdict(
        VERDICT_NOT_UTC,
        "the one-second window written as UTC text did not find the row stored at that instant: "
        "either the instance reads the literal in another zone, or that row changed since the "
        "mirror stored it. Run the canary once more on another pair before changing anything",
        offset,
        account_zone,
        configured_seconds,
        matches,
        notes,
        **shown,
    )
