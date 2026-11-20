"""What the hourly feeds read from ServiceNow, held until the local jobs have used it.

Some of what CloudVision derives is not in the mirrored tables. Each such source table is read
**once per round** (``app.services.sync.feeds``) and what came back goes to the one place its plan
names:

* the request variables go to the projection ``request_variables`` (one read of
  ``sc_item_option_mtom`` with the answer and the question dot-walked; no copy of either table);
* the first answer to an Urgent ticket is found by reading its journal once and is kept as a result
  (``incident_first_responses``); no journal is stored;
* the SLAs a ticket carries (``task_sla`` and ``contract_sla``) are **staged here**, as ServiceNow
  returned them, only the fields the local jobs need. Those pulls are switched off in the registry
  (the owner cancelled them); the staging area is kept for when they are switched on.

``servicenow_feed_rows``
    One row per (source table, ``sys_id``), replaced when the source row is read again. Nothing is
    deleted because a later answer did not contain it: a row the source removed is simply not
    mentioned again, and CloudVision does not mirror deletions. Event tables are pruned by age
    (``prune``), which is housekeeping of this staging area and not a statement about the source.
``servicenow_feed_baselines``
    Where a plan's coverage starts, and who said so. A plan that reads by time has no baseline
    until one is written: "everything after now" and "everything" are both guesses, and the one
    that is wrong loses data silently. The baseline is written by the explicit bootstrap command,
    never by the schedule. (``sc_item_option_mtom`` keeps its baseline here although its rows are
    not staged: the variables plan reads by it.)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH
from app.models.common import TimestampTZ, utc_now_column


class ServiceNowFeedRow(Base):
    """One source row, as a feed read it."""

    __tablename__ = "servicenow_feed_rows"
    __table_args__ = (
        Index("ix_servicenow_feed_rows_table_updated", "source_table", "sys_updated_on"),
        # The lookups the local jobs make. Partial and expression indexes: each is for one feed.
        Index(
            "ix_feed_rows_task_sla_task",
            text("(payload ->> 'task')"),
            postgresql_where=text("source_table = 'task_sla'"),
        ),
    )

    source_table: Mapped[str] = mapped_column(String(128), primary_key=True)
    sys_id: Mapped[str] = mapped_column(String(SYS_ID_LENGTH), primary_key=True)
    #: The source's own timestamps for the row; the feed's position is read from these.
    sys_created_on: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    sys_updated_on: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The fields the local jobs asked the feed to carry, with reference fields reduced to their
    #: ``sys_id``. Nothing the feed was not asked for.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    #: The run (``sync_runs.id``) that last wrote it.
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sync_runs.id", ondelete="SET NULL"), nullable=True
    )
    read_at: Mapped[datetime] = utc_now_column()


class ServiceNowFeedBaseline(Base):
    """Where a feed's coverage starts, and who established it."""

    __tablename__ = "servicenow_feed_baselines"

    source_table: Mapped[str] = mapped_column(String(128), primary_key=True)
    #: Everything the source changed from this moment on is in the feed (once it has been read).
    #: Rows older than this may or may not be: the feed does not claim them.
    baseline_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: ``from_now`` (history is deliberately not covered) or ``since`` (the operator named a start).
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    established_at: Mapped[datetime] = utc_now_column()
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = ["ServiceNowFeedBaseline", "ServiceNowFeedRow"]
