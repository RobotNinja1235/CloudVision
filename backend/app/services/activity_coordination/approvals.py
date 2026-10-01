"""The coordination meeting's approvals: who is approved now, and for which plan.

An approval is a fact about the meeting, kept in CloudVision's own
``activity_approval_events`` table (see ``app.models.activity_coordination``).
ServiceNow is not involved: it has nowhere to put it and is read-only here.

**Current state is the latest event.** The table is append-only; one row is one
approval or one withdrawal, so "is this Change approved" is whether its most
recent row is an approval. Reading it for a whole window is one statement - the
latest row per Change among the Changes asked about - not a query per card.

**An approval belongs to the plan it was given for.** Approving stores the
mirror's planned window. When the mirror's window later differs, the approval is
still reported - the meeting did approve something - but with ``plan_changed``
set, because "approved" for a schedule nobody agreed to is the quiet kind of
wrong. Approving again, for the new plan, is a new event; approving an activity
already approved for its *current* plan is a no-op, so pressing the button twice
does not move the original stamp.

**Nothing here commits.** The caller owns the transaction, as everywhere else in
the application.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.activity_coordination import (
    ACTION_APPROVED,
    ACTION_REVOKED,
    ActivityApprovalEvent,
)
from app.models.servicenow import ChangeRequest

#: A Change's planned window as the mirror holds it: ``(start, end)``.
Plan = tuple[datetime | None, datetime | None]


@dataclass(frozen=True)
class Approval:
    """An activity the meeting has approved, and for what."""

    #: When the approval was given.
    approved_at: datetime
    #: The planned window it was given for.
    planned_start: datetime | None
    planned_end: datetime | None
    #: Whether the mirror's planned window now differs from that one.
    plan_changed: bool


def _approval(event: ActivityApprovalEvent, current: Plan) -> Approval:
    return Approval(
        approved_at=event.occurred_at,
        planned_start=event.planned_start,
        planned_end=event.planned_end,
        plan_changed=(event.planned_start, event.planned_end) != current,
    )


def current_approvals(session: Session, plans: Mapping[str, Plan]) -> dict[str, Approval]:
    """The Changes among ``plans`` that are approved now, with their stamp.

    ``plans`` maps each Change's ``sys_id`` to its current planned window, which
    is what an approval is compared against. A Change that was never approved, or
    whose latest event is a withdrawal, is simply absent from the result.
    """
    if not plans:
        return {}
    latest = session.execute(
        select(ActivityApprovalEvent)
        .where(ActivityApprovalEvent.change_sys_id.in_(list(plans)))
        # One row per Change - its newest. `DISTINCT ON` takes the first row of
        # each group in the order given, which is why `id DESC` follows the key.
        .distinct(ActivityApprovalEvent.change_sys_id)
        .order_by(ActivityApprovalEvent.change_sys_id, ActivityApprovalEvent.id.desc())
    ).scalars()
    return {
        event.change_sys_id: _approval(event, plans[event.change_sys_id])
        for event in latest
        if event.action == ACTION_APPROVED
    }


def _mirror_plan(session: Session, sys_id: str) -> Plan | None:
    """A Change's planned window, or ``None`` when the mirror has no such Change."""
    row = session.execute(
        select(ChangeRequest.start_date, ChangeRequest.end_date).where(
            ChangeRequest.sys_id == sys_id
        )
    ).one_or_none()
    return None if row is None else (row.start_date, row.end_date)


def approve(session: Session, sys_id: str) -> Approval | None:
    """Approve a Change for its current plan, and return the approval.

    ``None`` when the mirror has no such Change: an approval for a record that
    does not exist is not something to store. The planned window recorded is the
    mirror's own, never a value the caller supplies - the browser says *which*
    activity, and the server says what that activity's plan is.

    Idempotent for the plan it is approved for: an activity already approved for
    its current plan keeps its original stamp and no event is written. One whose
    plan has changed since is approved again, as a new event.
    """
    plan = _mirror_plan(session, sys_id)
    if plan is None:
        return None
    existing = current_approvals(session, {sys_id: plan}).get(sys_id)
    if existing is not None and not existing.plan_changed:
        return existing

    event = ActivityApprovalEvent(
        change_sys_id=sys_id,
        action=ACTION_APPROVED,
        planned_start=plan[0],
        planned_end=plan[1],
    )
    session.add(event)
    # Flushed and refreshed so the stamp is the database clock's, as stored, and
    # not a client-side guess at it.
    session.flush()
    session.refresh(event)
    return _approval(event, plan)


def revoke(session: Session, sys_id: str) -> bool:
    """Take a Change's approval back. Returns whether there was one to take.

    Writes a withdrawal event rather than removing anything, and only when the
    Change is approved now: withdrawing what is not approved would pad the
    history with events that changed nothing. Needs no mirror row - an approval
    for a Change the mirror has since lost must still be withdrawable.
    """
    latest = session.execute(
        select(ActivityApprovalEvent)
        .where(ActivityApprovalEvent.change_sys_id == sys_id)
        .order_by(ActivityApprovalEvent.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None or latest.action != ACTION_APPROVED:
        return False
    session.add(ActivityApprovalEvent(change_sys_id=sys_id, action=ACTION_REVOKED))
    session.flush()
    return True


__all__ = [
    "Approval",
    "Plan",
    "approve",
    "current_approvals",
    "revoke",
]
