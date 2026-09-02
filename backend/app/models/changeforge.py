"""ChangeForge cutover state - the one row that governs the maintenance window.

The cutover is destructive: it removes out-of-baseline Change rows, resets
derived values, demotes legacy classifications and drops columns. Nothing in
the existing control tables can say *how far it got*, and that distinction
matters more than it looks - "stopped during population cleanup" and "stopped
during re-embedding" need different resume behaviour, and
``bootstrap_completed_at`` alone cannot tell them apart because it is written
at the very end.

So this is the explicit persisted stage metadata the amendment requires when
the existing control tables cannot represent restart-safe progress. It is one
singleton row, not a subsystem.

The division of labour between this table and the advisory lock is the point:

``the lock``
    session-scoped, released the instant the process dies. That is what makes
    a crashed cutover unable to block synchronisation forever.
``this row``
    survives the crash. Which is what stops the scheduler from resuming as
    though the cutover had finished.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, metadata_column, utc_now_column

#: The maintenance states, in the only order they may be traversed.
CUTOVER_NOT_STARTED = "NOT_STARTED"
CUTOVER_IN_PROGRESS = "IN_PROGRESS"
CUTOVER_COMPLETED = "COMPLETED"

CUTOVER_STATES: tuple[str, ...] = (
    CUTOVER_NOT_STARTED,
    CUTOVER_IN_PROGRESS,
    CUTOVER_COMPLETED,
)

#: Restart-safe stages, in execution order. A resume continues from the first
#: one not recorded as complete.
#:
#: ``BASELINE_RESET`` is the one-time stage: once it is durably recorded, a
#: repair rerun must never repeat it, because doing so would wipe every derived
#: value produced after cutover. That is a defect, not a reset - which is
#: precisely why the stage is persisted rather than inferred from the data.
#:
#: ``SCHEMA_PREPARED`` records that the ChangeForge schema was *verified*
#: present, not that this job ran Alembic. Migration stays an external
#: prerequisite - ``0013``/``0014`` are applied by an operator before the
#: cutover starts - and the stage is the cutover's assertion that it checked,
#: because every destructive stage after it assumes the amended columns exist.
#: A stage that is declared and never written is worse than no stage at all:
#: it makes the recorded list look complete while one of its members is
#: unreachable, which is exactly how this contract went wrong.
STAGE_MAINTENANCE_ENTERED = "maintenance_entered"
STAGE_SCHEMA_PREPARED = "schema_prepared"
STAGE_POPULATION_SYNCHRONIZED = "population_synchronized"
STAGE_OUT_OF_BASELINE_REMOVED = "out_of_baseline_removed"
STAGE_BASELINE_RESET = "baseline_reset"
STAGE_LEGACY_CLASSIFICATIONS_RETIRED = "legacy_classifications_retired"
STAGE_SEARCH_RECONCILED = "search_reconciled"

#: The canonical required-stage set. Declared once, and the only authority:
#: :func:`app.services.changeforge.cutover.complete` refuses to leave
#: ``IN_PROGRESS`` until every one of these is durably recorded. There is no
#: second list to drift away from it, and no optional member - a stage that
#: may be skipped is not a requirement, it is a comment.
CUTOVER_STAGES: tuple[str, ...] = (
    STAGE_MAINTENANCE_ENTERED,
    STAGE_SCHEMA_PREPARED,
    STAGE_POPULATION_SYNCHRONIZED,
    STAGE_OUT_OF_BASELINE_REMOVED,
    STAGE_BASELINE_RESET,
    STAGE_LEGACY_CLASSIFICATIONS_RETIRED,
    STAGE_SEARCH_RECONCILED,
)

#: The singleton key. One cutover exists for one CloudVision database, and a
#: fixed primary key makes that structural rather than a convention someone
#: has to remember.
CUTOVER_SINGLETON_ID = 1


class ChangeForgeCutover(Base):
    """The single row describing the ChangeForge cutover.

    ``cutover_at`` and ``baseline_cutoff_at`` are frozen before the first
    destructive step and never move afterwards. A sliding cutoff would quietly
    make the baseline mean something different every day, and would let a
    Change that was legitimately removed re-enter a week later.
    """

    __tablename__ = "changeforge_cutover"
    __table_args__ = (
        CheckConstraint(
            "state IN ('" + "', '".join(CUTOVER_STATES) + "')",
            name="changeforge_cutover_state_allowed",
        ),
        CheckConstraint(
            f"id = {CUTOVER_SINGLETON_ID}",
            name="changeforge_cutover_singleton",
        ),
        # The window is fixed at entry, so an inverted one is not a transient
        # state to tolerate - it is a corrupted boundary.
        CheckConstraint(
            "baseline_cutoff_at IS NULL OR cutover_at IS NULL OR baseline_cutoff_at < cutover_at",
            name="changeforge_cutover_window_ordered",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=CUTOVER_NOT_STARTED
    )
    #: Frozen at maintenance entry. The upper bound of the baseline population.
    cutover_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: ``cutover_at - 1 year``, selected on ``sys_created_on``. Fixed, never sliding.
    baseline_cutoff_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Written only at a successful end. Not a progress marker - see the stage list.
    bootstrap_completed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    updated_at: Mapped[datetime] = utc_now_column(onupdate=None)
    #: ``{"stages": {"<stage>": "<iso timestamp>"}, ...}`` - which stages are
    #: durably done, and any per-stage counters worth keeping for the report.
    extra: Mapped[dict[str, Any]] = metadata_column()


__all__ = [
    "CUTOVER_COMPLETED",
    "CUTOVER_IN_PROGRESS",
    "CUTOVER_NOT_STARTED",
    "CUTOVER_SINGLETON_ID",
    "CUTOVER_STAGES",
    "CUTOVER_STATES",
    "STAGE_BASELINE_RESET",
    "STAGE_LEGACY_CLASSIFICATIONS_RETIRED",
    "STAGE_MAINTENANCE_ENTERED",
    "STAGE_OUT_OF_BASELINE_REMOVED",
    "STAGE_POPULATION_SYNCHRONIZED",
    "STAGE_SCHEMA_PREPARED",
    "STAGE_SEARCH_RECONCILED",
    "ChangeForgeCutover",
]
