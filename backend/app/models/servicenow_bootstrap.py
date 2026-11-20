"""Where the first load of a ServiceNow table stands: one durable row per (instance, table).

The delta (the hourly round) reads what changed since a position; it never reads what was there
before it. The first load - everything in the chosen scope, however old - is a different job with a
different cost, and it is kept apart from the delta: its own state, its own position
(``continuation``), its own counters, and a hand-over to the delta that is a recorded act rather
than an assumption.

The states, in the order a load normally walks them::

    NOT_STARTED -> PLANNED -> RUNNING <-> PAUSED | BLOCKED
                                |
                                v
                         BASELINE_LOADED -> CATCHING_UP -> VERIFIED

``RUNNING`` is one pass over the scope up to ``anchor_at`` (the moment the pass began, which is the
upper bound of what it reads). A pass that ends is ``BASELINE_LOADED``; the hand-over then places
the delta's position at the anchor, and ``CATCHING_UP`` lasts until a delta round has read the
window since the anchor completely. ``VERIFIED`` is a statement with its evidence (``evidence``),
not a default.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, utc_now_column

STATE_NOT_STARTED = "NOT_STARTED"
STATE_PLANNED = "PLANNED"
STATE_RUNNING = "RUNNING"
STATE_PAUSED = "PAUSED"
STATE_BLOCKED = "BLOCKED"
STATE_BASELINE_LOADED = "BASELINE_LOADED"
STATE_CATCHING_UP = "CATCHING_UP"
STATE_VERIFIED = "VERIFIED"

BOOTSTRAP_STATES: tuple[str, ...] = (
    STATE_NOT_STARTED,
    STATE_PLANNED,
    STATE_RUNNING,
    STATE_PAUSED,
    STATE_BLOCKED,
    STATE_BASELINE_LOADED,
    STATE_CATCHING_UP,
    STATE_VERIFIED,
)

STRATEGY_OFFLINE_IMPORT = "offline_import"
STRATEGY_STAGED_API = "staged_api"
STRATEGY_API_EXCEPTION = "api_exception"

BOOTSTRAP_STRATEGIES: tuple[str, ...] = (
    STRATEGY_OFFLINE_IMPORT,
    STRATEGY_STAGED_API,
    STRATEGY_API_EXCEPTION,
)


class ServiceNowBootstrap(Base):
    """The first load of one table of one instance."""

    __tablename__ = "servicenow_bootstrap"
    __table_args__ = (
        UniqueConstraint("source_instance", "source_table", name="uq_servicenow_bootstrap_table"),
        CheckConstraint("state IN ('" + "', '".join(BOOTSTRAP_STATES) + "')", name="state_allowed"),
        CheckConstraint(
            "strategy IS NULL OR strategy IN ('" + "', '".join(BOOTSTRAP_STRATEGIES) + "')",
            name="strategy_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_instance: Mapped[str] = mapped_column(String(255), nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False, server_default=STATE_NOT_STARTED)
    strategy: Mapped[str | None] = mapped_column(String(24), nullable=True)
    #: What the load is *of*: table, date field, scope start, columns, contract version. A load
    #: that has begun is not silently given another scope.
    scope_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    field_projection: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )
    #: The plan's numbers (estimated rows, page limit, batches, hours): an estimate, labelled.
    plan: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    #: The oldest ``date_field`` the scope reads from; NULL = the whole table.
    lower_bound_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: The upper bound of the current pass: the moment it began (or the snapshot an export was
    #: taken at). Rows changed after it belong to the catch-up, not to this pass.
    anchor_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: ``{"updated_at": iso, "sys_id": id}`` of the last row of the last batch; or, for a file
    #: import, ``{"file": index, "row": offset}``. NULL = nothing read yet.
    continuation: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    pass_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    #: The instance's own count of the scope at the first batch, or an export manifest's.
    expected_rows: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    batches: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    rows_received: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    rows_written: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    rows_failed: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    bytes_received: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    #: Rows that could not be loaded, with why (capped): kept, not dropped, to be looked at.
    failures: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )
    blockage: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What a verification checked and found.
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )
    created_at: Mapped[datetime] = utc_now_column()
    updated_at: Mapped[datetime] = utc_now_column()
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    loaded_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


__all__ = [
    "BOOTSTRAP_STATES",
    "BOOTSTRAP_STRATEGIES",
    "STATE_BASELINE_LOADED",
    "STATE_BLOCKED",
    "STATE_CATCHING_UP",
    "STATE_NOT_STARTED",
    "STATE_PAUSED",
    "STATE_PLANNED",
    "STATE_RUNNING",
    "STATE_VERIFIED",
    "STRATEGY_API_EXCEPTION",
    "STRATEGY_OFFLINE_IMPORT",
    "STRATEGY_STAGED_API",
    "ServiceNowBootstrap",
]
