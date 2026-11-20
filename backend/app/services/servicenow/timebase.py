"""Time zones, in one place - and which of them decides what.

Five different things are called "the time zone" in this system, and confusing them moves a window
by hours without anything looking wrong:

* **Canonical time** is UTC. Every instant CloudVision stores, compares, counts or keys on is UTC
  (``TIMESTAMPTZ``). Nothing below changes that.
* **The query literal zone** (``SERVICENOW_QUERY_LITERAL_ZONE``, default ``Asia/Jerusalem``) is
  the zone the *time written in the address* of a request is in. The instance reads plain text such
  as ``2026-11-06 15:03:42`` as UTC whatever zone the account shows (measured on the demonstration
  instance, 2026-10-23 and 2026-11-06), so a window is written in another zone with the one thing
  the instance reads in the *account's* zone:
  ``javascript:gs.dateGenerate('2026-11-06','17:03:42')`` (measured the same day: it found the row
  stored at 17:34:28 UTC when given 19:34:28). With ``UTC`` the plain text is sent; with any other
  zone the address carries the wall clock of that zone, which must be the zone of the API account.
  :func:`render_literal` and :func:`read_literal` are the only conversion between an instant and a
  literal.
* **The instance zone** (``SERVICENOW_TIMEZONE``) is what the ServiceNow UI shows a user. It is used
  to *show* an instant the way that UI does (the request trace below, the doctor), never to decide
  what is asked or stored.
* **The API account zone** (``SERVICENOW_API_ACCOUNT_TIMEZONE``, empty = the instance zone) is the
  session zone of the reading account; the ``display_value`` side of a response is in it.
* **The viewer zone** (``APP_TIMEZONE``) is the zone this application shows people and cuts days in.

Changing the instance, account or viewer zone therefore changes how an instant is *shown*, and
nothing about which requests are made, which slot they belong to or what identity a record has.
Only the query literal zone changes the text sent. The one way it can go wrong silently - the
account's own zone differs from the literal zone, so a window is read hours away from where it was
written - is caught from the answers themselves (:mod:`app.services.servicenow.zone_guard`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import get_settings

#: The text of a date-time in ``sysparm_query``: ``YYYY-MM-DD HH:MM:SS``.
LITERAL_FORMAT = "%Y-%m-%d %H:%M:%S"
_PLAIN = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
_ZONED = r"javascript:gs\.dateGenerate\('\d{4}-\d{2}-\d{2}','\d{2}:\d{2}:\d{2}'\)"
#: Either form of a time in an address, as one pattern (for finding them in a query).
LITERAL_PATTERN = f"(?:{_ZONED}|{_PLAIN})"
_LITERAL = re.compile(LITERAL_PATTERN)
#: The only ``javascript:`` expression this system ever sends, whole: the instance reads its two
#: strings in the account's zone.
ZONED_LITERAL = re.compile(
    r"javascript:gs\.dateGenerate\('(?P<date>\d{4}-\d{2}-\d{2})','(?P<time>\d{2}:\d{2}:\d{2})'\)"
)

#: How many distinct literals one request's trace carries (a window has two, a keyset query a few).
MAX_TRACED = 6


class TimebaseError(ValueError):
    """A literal that does not name exactly one instant in its zone (a gap or a repeated hour)."""


@dataclass(frozen=True)
class Zones:
    """The five zones as the settings name them."""

    viewer: str
    instance: str
    account: str
    literal: str

    @property
    def canonical(self) -> str:
        return "UTC"


@lru_cache(maxsize=16)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def current_zones() -> Zones:
    """The configured zones. Read at call time, so a test (or a restart) can change them."""
    settings = get_settings()
    instance = settings.servicenow_timezone
    return Zones(
        viewer=settings.app_timezone,
        instance=instance,
        account=settings.servicenow_api_account_timezone or instance,
        literal=settings.servicenow_query_literal_zone,
    )


def literal_zone() -> ZoneInfo:
    return _zone(current_zones().literal)


def _is_unambiguous(naive: datetime, zone: ZoneInfo) -> bool:
    """Whether this wall-clock reading names exactly one instant in ``zone``.

    False inside the hour a clock repeats (two instants) and inside the hour it skips (none).
    """
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    if first.utcoffset() != second.utcoffset():
        return False  # repeated hour
    round_trip = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    return round_trip == naive  # skipped hour: the reading does not survive the round trip


def render_literal(moment: datetime, zone: ZoneInfo | None = None) -> str:
    """An instant as the time written in the address of a request, in the literal zone.

    Two forms, and the form says which clock the time is on:

    * ``2026-11-06 15:03:42`` - plain text, which the instance reads as UTC. Written for the zone
      ``UTC``, and for the one hour a year in which another zone's wall clock names two instants
      (the hour a clock repeats): there the UTC text is exact where a wall-clock reading is not.
    * ``javascript:gs.dateGenerate('2026-11-06','17:03:42')`` - the instance evaluates it and reads
      the two strings in the account's zone. Written for every other zone, so the address shows the
      hour on the wall. Built from digits only; the wire rules accept this one expression and no
      other.
    """
    if moment.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    target = zone or literal_zone()
    if target.key == "UTC":
        return moment.astimezone(UTC).strftime(LITERAL_FORMAT)
    local = moment.astimezone(target).replace(tzinfo=None)
    if not _is_unambiguous(local, target):
        return moment.astimezone(UTC).strftime(LITERAL_FORMAT)
    return f"javascript:gs.dateGenerate('{local:%Y-%m-%d}','{local:%H:%M:%S}')"


def read_literal(text: str, zone: ZoneInfo | None = None) -> datetime:
    """The instant a time written in an address names (a UTC datetime).

    Plain text is UTC. A ``gs.dateGenerate`` expression is read in ``zone`` (the literal zone by
    default), and refused when that wall-clock reading names no single instant there.
    """
    zoned = ZONED_LITERAL.fullmatch(text)
    if zoned is None:
        return datetime.strptime(text, LITERAL_FORMAT).replace(tzinfo=UTC)
    target = zone or literal_zone()
    naive = datetime.strptime(f"{zoned['date']} {zoned['time']}", LITERAL_FORMAT)
    if target.key != "UTC" and not _is_unambiguous(naive, target):
        raise TimebaseError(f"{text} is not one instant in {target.key} (a clock change)")
    return naive.replace(tzinfo=target).astimezone(UTC)


def show(moment: datetime, zone_name: str) -> str:
    """An instant shown in a zone, with its offset: ``2026-10-19T18:06:11+03:00``."""
    return moment.astimezone(_zone(zone_name)).isoformat(timespec="seconds")


def trace_of(query: object) -> list[dict[str, str]] | None:
    """The time literals of one query, each read as the instant it names and shown in every zone.

    It is the answer to "what window did that request really ask for": for every distinct literal,
    the text sent, the UTC instant it names under the configured literal zone, and the same instant
    in the viewer, instance and account zones. Timestamps only - no identity, no value of a record.
    """
    if not isinstance(query, str) or not query:
        return None
    zones = current_zones()
    seen: dict[str, dict[str, str]] = {}
    for found in _LITERAL.findall(query):
        if found in seen or len(seen) >= MAX_TRACED:
            continue
        try:
            instant = read_literal(found)
        except (TimebaseError, ValueError) as exc:
            seen[found] = {"literal": found, "unreadable": type(exc).__name__}
            continue
        seen[found] = {
            "literal": found,
            "utc": show(instant, "UTC"),
            "viewer": show(instant, zones.viewer),
            "instance": show(instant, zones.instance),
            "account": show(instant, zones.account),
        }
    return list(seen.values()) or None


def describe() -> dict[str, Any]:
    """The configured zones and what each one decides - for the doctor and the report."""
    zones = current_zones()
    now = datetime.now(UTC)
    return {
        "canonical": "UTC (every stored, compared, counted or keyed instant)",
        "query_literal_zone": zones.literal,
        "instance_zone": zones.instance,
        "api_account_zone": zones.account,
        "viewer_zone": zones.viewer,
        "same_instant_now": {
            "UTC": show(now, "UTC"),
            "query_literal": show(now, zones.literal),
            "instance": show(now, zones.instance),
            "api_account": show(now, zones.account),
            "viewer": show(now, zones.viewer),
        },
    }
