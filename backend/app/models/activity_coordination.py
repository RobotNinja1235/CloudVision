"""What people decided on the coordination board.

The coordination meeting walks the week's activities and, for each, agrees that
it can go ahead. That agreement is a fact about the *meeting*, not about the
Change: ServiceNow has no field for it, ServiceNow is read-only here, and a
mirror column would be overwritten by the next synchronisation. So it lives in
its own table, keyed by the Change's ServiceNow ``sys_id``.

**Append-only.** One row is one thing somebody did - approved an activity, or
took the approval back - and rows are never updated or deleted. "Is it approved
now?" is the *latest* row for that Change. That makes the history a record rather
than a state: revoking is not erasing, and a later reader can see that an
activity was approved, withdrawn and approved again. It is the same rule the
conversations table follows (``deleted_at``, never ``DELETE``), applied here by
the shape of the table instead of by a column.

**No foreign key to the mirror, deliberately.** The mirror is a copy that a full
re-import rebuilds. A foreign key would make the approvals either block that
rebuild or be cascaded away by it, and an approval is something a person did
here - it must outlive the copy it was made against. The route checks the Change
exists when an approval is given, which is the only moment existence matters.

**The plan an approval was given for is stored with it.** An activity approved
for Tuesday 02:00 and later rescheduled to Thursday is no longer an approved
activity - nobody agreed to Thursday - and a stamp that kept saying "approved"
would be the quiet kind of wrong. ``planned_start``/``planned_end`` are the
mirror's planned window at the moment of approval; the read side compares them
with the current plan and says when they differ. They are written by the server
from the mirror, never taken from the caller.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, utc_now_column

#: Somebody approved the activity for the plan stored on the row.
ACTION_APPROVED = "approved"
#: Somebody took the approval back.
ACTION_REVOKED = "revoked"
APPROVAL_ACTIONS: tuple[str, ...] = (ACTION_APPROVED, ACTION_REVOKED)


class ActivityApprovalEvent(Base):
    """One approval or one withdrawal of an approval, for one Change."""

    __tablename__ = "activity_approval_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('" + "', '".join(APPROVAL_ACTIONS) + "')",
            name="activity_approval_action_allowed",
        ),
        # "The latest row for these Changes" in one index: the board asks for the
        # current approval of every activity in a window, and `id` orders the
        # events of one Change.
        Index("ix_activity_approval_events_change", "change_sys_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: The Change's ServiceNow identity - 32 hex characters, as in the mirror.
    change_sys_id: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    #: When it happened, by the database clock.
    occurred_at: Mapped[datetime] = utc_now_column()
    #: The mirror's planned window when the approval was given; empty on a
    #: withdrawal, which is not about any plan.
    planned_start: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    planned_end: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


__all__ = [
    "ACTION_APPROVED",
    "ACTION_REVOKED",
    "APPROVAL_ACTIONS",
    "ActivityApprovalEvent",
]
