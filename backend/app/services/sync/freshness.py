"""How current a mirrored table is.

Freshness answers "is the mirror keeping up", which is a different question
from "is the application healthy". ``/api/health`` stays green while
ServiceNow is unreachable; the sync status endpoint is where lag shows up.

It is computed from the persisted watermark rather than from whether the last
run reported success: a run can succeed and still leave a table behind if it
was skipped, and a stale watermark is what actually matters to a reader.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

Freshness = Literal["fresh", "delayed", "stale", "never_synced"]

FRESH = "fresh"
DELAYED = "delayed"
STALE = "stale"
NEVER_SYNCED = "never_synced"


@dataclass(frozen=True)
class FreshnessThresholds:
    """Boundaries between the freshness states, in minutes."""

    delayed_after_minutes: int = 45
    stale_after_minutes: int = 90

    def __post_init__(self) -> None:
        if self.delayed_after_minutes < 1 or self.stale_after_minutes < 1:
            raise ValueError("freshness thresholds must be at least one minute")
        if self.stale_after_minutes < self.delayed_after_minutes:
            raise ValueError("stale threshold must not be earlier than the delayed one")


def classify_freshness(
    watermark: datetime | None,
    now: datetime,
    thresholds: FreshnessThresholds | None = None,
) -> Freshness:
    """Classify one table's lag.

    ``never_synced`` is distinct from ``stale`` on purpose: a table that has
    never been imported needs the historical import, while a stale one needs
    the scheduler looked at. Collapsing them would send an operator to the
    wrong place.
    """
    if watermark is None:
        return NEVER_SYNCED

    limits = thresholds or FreshnessThresholds()
    lag = now - watermark
    if lag <= timedelta(minutes=limits.delayed_after_minutes):
        return FRESH
    if lag <= timedelta(minutes=limits.stale_after_minutes):
        return DELAYED
    return STALE


def lag_seconds(watermark: datetime | None, now: datetime) -> float | None:
    """Seconds between the watermark and now; ``None`` if never synced.

    Negative lag is clamped to zero: a watermark slightly ahead of the local
    clock means clock skew, not future data.
    """
    if watermark is None:
        return None
    return max((now - watermark).total_seconds(), 0.0)


__all__ = [
    "DELAYED",
    "FRESH",
    "NEVER_SYNCED",
    "STALE",
    "Freshness",
    "FreshnessThresholds",
    "classify_freshness",
    "lag_seconds",
]
