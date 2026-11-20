"""The general sync: one pass over the last twelve months, then the hourly sync takes over.

The hourly sync reads what *changed* since a position, and it never reads what was there before it.
A database that starts empty has no position, so the system's first sync is a different job (the
owner, 2026-11-10): instead of the ``sys_updated_on`` windows the hourly rounds use, it reads
**every record created in the last twelve months** of every table the system reads, once, in pages.
When that is done the hourly sync carries on from the moment the pass read up to (its anchor) -
never from the moment the pass ended, because what changed while it was reading would be lost.

Two tables keep it:

``servicenow_general_syncs``
    One row per run: its window (``window_from`` .. ``anchor_at``), the position the hourly sync was
    handed (``handover_at``), when it started and finished, and how it ended.
``servicenow_general_sync_tables``
    One row per table of a run: where it stands, the position of its last page (``continuation``,
    which makes a run resumable after the last page that committed), and its counters.

The states of a table, in the order it normally walks them::

    pending -> running -> loaded -> handed_over
                  |
                  +-> failed | skipped

``loaded`` is the table's rows read and written up to the anchor; ``handed_over`` is its hourly
position placed at the anchor - a recorded act, table by table, so a table that failed does not keep
the others from the hourly sync.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, utc_now_column

RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_PARTIAL = "partial"
RUN_FAILED = "failed"

RUN_STATES: tuple[str, ...] = (RUN_RUNNING, RUN_SUCCEEDED, RUN_PARTIAL, RUN_FAILED)

TABLE_PENDING = "pending"
TABLE_RUNNING = "running"
TABLE_LOADED = "loaded"
TABLE_HANDED_OVER = "handed_over"
TABLE_FAILED = "failed"
TABLE_SKIPPED = "skipped"

TABLE_STATES: tuple[str, ...] = (
    TABLE_PENDING,
    TABLE_RUNNING,
    TABLE_LOADED,
    TABLE_HANDED_OVER,
    TABLE_FAILED,
    TABLE_SKIPPED,
)

#: What a table is to the general sync: how its rows are written and its position handed over.
FAMILY_MIRROR = "mirror"
FAMILY_FEED = "feed"
FAMILY_CHILDREN = "children"
FAMILY_FILES = "files"
FAMILY_JOURNAL = "journal"

FAMILIES: tuple[str, ...] = (
    FAMILY_MIRROR,
    FAMILY_FEED,
    FAMILY_CHILDREN,
    FAMILY_FILES,
    FAMILY_JOURNAL,
)


class ServiceNowGeneralSync(Base):
    """One run of the general sync against one instance."""

    __tablename__ = "servicenow_general_syncs"
    __table_args__ = (
        CheckConstraint("status IN ('" + "', '".join(RUN_STATES) + "')", name="status_allowed"),
        CheckConstraint("months >= 1", name="months_positive"),
        Index("ix_servicenow_general_syncs_instance", "source_instance", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_instance: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=RUN_RUNNING)
    #: How many calendar months back the window reaches from the anchor.
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The oldest creation time the run reads: the anchor less ``months`` calendar months.
    window_from: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The upper bound of everything the run reads - the moment it began, in whole seconds. Rows
    #: created or changed after it are the hourly sync's.
    anchor_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    #: The position the hourly sync was handed: the newest second of the anchor that is closed (the
    #: anchor less the clock-skew allowance). NULL until a table was handed over.
    handover_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    started_at: Mapped[datetime] = utc_now_column()
    #: When the run stopped: every table done or the run ended with some failed.
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    updated_at: Mapped[datetime] = utc_now_column()
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class ServiceNowGeneralSyncTable(Base):
    """One table of a run: its state, its position and its counters."""

    __tablename__ = "servicenow_general_sync_tables"
    __table_args__ = (
        CheckConstraint("status IN ('" + "', '".join(TABLE_STATES) + "')", name="status_allowed"),
        CheckConstraint("family IN ('" + "', '".join(FAMILIES) + "')", name="family_allowed"),
    )

    run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("servicenow_general_syncs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_table: Mapped[str] = mapped_column(String(128), primary_key=True)
    family: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=TABLE_PENDING)
    #: The clock the window is on (``sys_created_on``).
    date_field: Mapped[str] = mapped_column(String(48), nullable=False)
    #: The oldest value of ``date_field`` the table reads; NULL for a reference table, which is
    #: read whole (a category created three years ago is still the answer to a service's team).
    window_from: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The extra condition every request of the table carries beside the window.
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ``{"updated_at": iso, "sys_id": id}`` of the last row of the last page that committed: the
    #: next page continues after it. NULL = nothing read yet.
    continuation: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    #: The instance's own count of the table's window at the first page.
    expected_rows: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    requests: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rows_received: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    rows_written: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    rows_failed: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    handed_over_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    updated_at: Mapped[datetime] = utc_now_column()
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What a family wants to say beyond the counters (the cohort of the journal, the sections of
    #: the children, the reason a table was skipped ...).
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )


__all__ = [
    "FAMILIES",
    "FAMILY_CHILDREN",
    "FAMILY_FEED",
    "FAMILY_FILES",
    "FAMILY_JOURNAL",
    "FAMILY_MIRROR",
    "RUN_FAILED",
    "RUN_PARTIAL",
    "RUN_RUNNING",
    "RUN_STATES",
    "RUN_SUCCEEDED",
    "TABLE_FAILED",
    "TABLE_HANDED_OVER",
    "TABLE_LOADED",
    "TABLE_PENDING",
    "TABLE_RUNNING",
    "TABLE_SKIPPED",
    "TABLE_STATES",
    "ServiceNowGeneralSync",
    "ServiceNowGeneralSyncTable",
]
