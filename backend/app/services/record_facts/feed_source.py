"""Reading what the hourly feeds hold, for the record-facts steps.

The steps no longer ask ServiceNow for anything: the feeds (:mod:`app.services.sync.feeds`) read
each source table once per round and keep it in ``servicenow_feed_rows``. This module is the few
questions every step puts to that:

* **Is the feed there?** A feed with no baseline has not been read at all, and a step that needs it
  says so (``feed_baseline_missing``) instead of writing a conclusion drawn from nothing.
* **Where does its coverage start, and how far has it read?** A ticket opened before the baseline
  may have had answers the feed never saw, so it is not decided from the feed; and a ticket newer
  than what the feed has read yet is not decided either - "nothing found" is only a fact once the
  feed has reached the ticket's time.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.servicenow_feed import ServiceNowFeedBaseline
from app.services.sync import watermark
from app.services.sync.feeds import FEED_SOURCE

REASON_BASELINE_MISSING = "feed_baseline_missing"


@dataclass(frozen=True)
class FeedCoverage:
    """One feed's coverage as the steps need it."""

    table: str
    #: Where coverage starts. Everything the source changed from here on is (or will be) in it.
    baseline: datetime
    #: The newest second the feed has read through (its position). A moment after this is not
    #: known yet.
    read_through: datetime


def coverage(session: Session, table: str) -> FeedCoverage | None:
    """The coverage of one feed, or None when it has no baseline (it is not read)."""
    baseline = session.get(ServiceNowFeedBaseline, table)
    if baseline is None:
        return None
    try:
        cursor = watermark.require_cursor(session, source_table=table, source_name=FEED_SOURCE)
    except watermark.SyncWatermarkMissingError:
        return None
    return FeedCoverage(table=table, baseline=baseline.baseline_at, read_through=cursor.updated_at)


def missing_baselines(session: Session, tables: Sequence[str]) -> list[str]:
    """The feeds among ``tables`` that have no baseline."""
    return [table for table in tables if coverage(session, table) is None]


def rows_where(session: Session, sql: str, **params: Any) -> list[Any]:
    """A read-only query against the feed, as text (the feed's JSON lookups have no ORM form)."""
    return list(session.execute(text(sql), params).all())


def baseline_row(session: Session, table: str) -> ServiceNowFeedBaseline | None:
    return session.execute(
        select(ServiceNowFeedBaseline).where(ServiceNowFeedBaseline.source_table == table)
    ).scalar_one_or_none()


__all__ = [
    "REASON_BASELINE_MISSING",
    "FeedCoverage",
    "baseline_row",
    "coverage",
    "missing_baselines",
    "rows_where",
]
