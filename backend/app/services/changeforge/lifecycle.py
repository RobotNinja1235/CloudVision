"""The Change lifecycle state machine: OLD row versus NEW row.

``sys_updated_on`` answers *which row should CloudVision inspect*. It does not
answer *which business field changed*, and treating it as though it did is how
an identical refetch resets an actual-start timestamp. So every derived side
effect here comes from comparing the persisted OLD source values against the
incoming NEW ones.

``change_state_history`` is deliberately **not** the authority for these
calculations. It remains for audit, but a table of observed transitions cannot
express "the planner moved ``start_date`` yesterday", which under this contract
overrides an observed Implement timestamp.

The order of operations in :func:`derive_change` is binding, not stylistic. A
single ServiceNow update can enter Implement *and* move ``start_date``, and the
answer depends on which wins - so the sequence is written out explicitly rather
than left to whichever attribute the ORM happens to assign last.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from app.models.servicenow import (
    CHANGE_U_STATE_CANCELED,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_IMPLEMENT,
)
from app.services.changeforge.calculations import (
    actual_duration,
    delay_duration,
    exceeded_percent,
    unused_percent,
)
from app.services.changeforge.duration import planned_duration_from_source

#: Re-exported so a caller comparing states never reaches for a string form.
#: The lifecycle values, read from ``u_state``. The built-in ``state`` column
#: is not consulted anywhere in this engine.
IMPLEMENT = CHANGE_U_STATE_IMPLEMENT
CLOSED = CHANGE_U_STATE_CLOSED
CANCELED = CHANGE_U_STATE_CANCELED


@dataclass(frozen=True)
class ChangeSource:
    """The ServiceNow source facts this engine reasons about."""

    sys_updated_on: datetime | None = None
    #: The custom Change lifecycle field. Named for the physical column on
    #: purpose: an attribute called `state` that carried `u_state` is exactly
    #: the ambiguity this realignment removed.
    u_state: int | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None
    u_duration: timedelta | None = None
    short_description: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class ChangeDerived:
    """The CloudVision-owned ``db_*`` values for one Change."""

    db_duration: timedelta | None = None
    db_actual_start_date: datetime | None = None
    db_actual_end_date: datetime | None = None
    db_actual_duration: timedelta | None = None
    db_actual_unused_percents: Decimal | None = None
    db_actual_percents_exceeded: Decimal | None = None
    db_delay_duration: timedelta | None = None

    def as_columns(self) -> dict[str, object]:
        """The derived values as a column mapping, for an UPDATE payload."""
        return {
            "db_duration": self.db_duration,
            "db_actual_start_date": self.db_actual_start_date,
            "db_actual_end_date": self.db_actual_end_date,
            "db_actual_duration": self.db_actual_duration,
            "db_actual_unused_percents": self.db_actual_unused_percents,
            "db_actual_percents_exceeded": self.db_actual_percents_exceeded,
            "db_delay_duration": self.db_delay_duration,
        }


@dataclass(frozen=True)
class ChangeFlags:
    """What actually changed between the persisted row and the incoming one."""

    is_insert: bool = False
    u_state_changed: bool = False
    start_date_changed: bool = False
    end_date_changed: bool = False
    u_duration_changed: bool = False
    short_description_changed: bool = False
    description_changed: bool = False

    @property
    def text_changed(self) -> bool:
        """Whether the classifier's only two inputs moved.

        Nothing else counts. An assignment-group edit is not a reason to call a
        model, and treating it as one is how a 20-minute sync turns into a
        20-minute inference bill.
        """
        return self.short_description_changed or self.description_changed

    @property
    def any_changed(self) -> bool:
        return (
            self.is_insert
            or self.u_state_changed
            or self.start_date_changed
            or self.end_date_changed
            or self.u_duration_changed
            or self.text_changed
        )


@dataclass(frozen=True)
class ChangeDerivation:
    """The outcome of one derivation pass."""

    derived: ChangeDerived
    flags: ChangeFlags
    #: True when this update entered Implement, so a caller can log the
    #: transition without re-deriving which handler fired.
    entered_implement: bool = False
    entered_closed: bool = False
    left_closed: bool = False


def compute_flags(old: ChangeSource | None, new: ChangeSource) -> ChangeFlags:
    """Compare the persisted source row with the incoming one.

    ``old is None`` means an insert: a live Change CloudVision is seeing for
    the first time. Every field is "changed" in the sense that matters, but the
    transition handlers below still ask *what state it arrived in* rather than
    inventing an intermediate transition it never observed.
    """
    if old is None:
        return ChangeFlags(is_insert=True)
    return ChangeFlags(
        u_state_changed=old.u_state != new.u_state,
        start_date_changed=old.start_date != new.start_date,
        end_date_changed=old.end_date != new.end_date,
        u_duration_changed=old.u_duration != new.u_duration,
        short_description_changed=old.short_description != new.short_description,
        description_changed=old.description != new.description,
    )


def _entering(old: ChangeSource | None, new: ChangeSource, u_state: int) -> bool:
    """Whether this update *enters* a state, rather than sitting in it.

    An insert observed already in the state counts as entering it: CloudVision
    has no earlier row to have observed the transition from, and refusing to
    act would leave a live record permanently underived. It does not invent the
    intermediate transitions it never saw - only the handler for the state the
    record actually arrived in runs.
    """
    if new.u_state != u_state:
        return False
    if old is None:
        return True
    return old.u_state != u_state


def derive_change(
    old_source: ChangeSource | None,
    old_derived: ChangeDerived,
    new_source: ChangeSource,
) -> ChangeDerivation:
    """Project one incoming Change row onto its derived values.

    The sequence below is the binding one from the amendment. Each step is
    numbered against it so a later reader can check the order against the
    contract rather than against intuition.
    """
    flags = compute_flags(old_source, new_source)

    # An identical refetch is a genuine no-op. The overlap window replays these
    # every cycle, and recomputing would be harmless but pointless; returning
    # early makes "nothing happened" observable rather than inferred.
    if not flags.any_changed:
        return ChangeDerivation(derived=old_derived, flags=flags)

    derived = old_derived

    # 5. Leaving Closed clears the previous cycle's completion outcomes. Not
    #    the actual start: the generic rule never touches it, and Closed ->
    #    Implement gets a fresh start from the Implement handler instead.
    left_closed = (
        old_source is not None and old_source.u_state == CLOSED and new_source.u_state != CLOSED
    )
    if left_closed:
        derived = replace(
            derived,
            db_actual_end_date=None,
            db_actual_duration=None,
            db_actual_unused_percents=None,
            db_actual_percents_exceeded=None,
            db_delay_duration=None,
        )

    # 6. Entering Implement starts a new execution cycle: the actual start is
    #    when ServiceNow recorded the transition, and any outcome from the
    #    previous cycle is no longer about the run now beginning.
    entered_implement = _entering(old_source, new_source, IMPLEMENT)
    if entered_implement:
        derived = replace(
            derived,
            db_actual_start_date=new_source.sys_updated_on,
            db_actual_end_date=None,
            db_actual_duration=None,
            db_actual_unused_percents=None,
            db_actual_percents_exceeded=None,
            db_delay_duration=None,
        )

    # 7. Entering Closed captures the actual end. The fallback to `start_date`
    #    is the only one permitted: not work_start, not sys_created_on, not the
    #    close timestamp itself - each would be a different, unstated claim
    #    about when the work began.
    entered_closed = _entering(old_source, new_source, CLOSED)
    if entered_closed:
        derived = replace(derived, db_actual_end_date=new_source.sys_updated_on)
        if derived.db_actual_start_date is None:
            derived = replace(derived, db_actual_start_date=new_source.start_date)

    # 8. db_duration follows u_duration, and *only* a change to u_duration.
    #
    #    An earlier version derived it whenever the decoded value differed from
    #    the stored one, reasoning that this merely brought the output into line
    #    with its input. It did something worse: a retained baseline row starts
    #    with every db_* NULL deliberately, so the first unrelated update - a
    #    description edit, a reassignment - would silently backfill a planned
    #    duration from pre-cutover source data. That is exactly the historical
    #    derived data the amendment refuses to invent, arriving one row at a
    #    time instead of in a batch.
    #
    #    An insert is the other legitimate case: a live Change seen for the
    #    first time has no persisted duration to preserve.
    if flags.is_insert or flags.u_duration_changed:
        derived = replace(derived, db_duration=planned_duration_from_source(new_source.u_duration))

    # 9. The start_date override has final precedence, deliberately above the
    #    Implement timestamp set in step 6. The business rule is that the
    #    planner's start is the operational start, even when CloudVision
    #    observed the transition itself.
    if flags.start_date_changed:
        derived = replace(derived, db_actual_start_date=new_source.start_date)

    # 10 & 11. Recompute the dependent metrics once, from the final values, and
    #    from the incoming end_date - which ServiceNow has already recalculated
    #    from start_date and u_duration, and which CloudVision never writes back.
    computed_actual = actual_duration(derived.db_actual_start_date, derived.db_actual_end_date)
    derived = replace(
        derived,
        db_actual_duration=computed_actual,
        db_actual_unused_percents=unused_percent(
            db_duration=derived.db_duration, actual=computed_actual
        ),
        db_actual_percents_exceeded=exceeded_percent(
            db_duration=derived.db_duration, actual=computed_actual
        ),
        db_delay_duration=delay_duration(
            end_date=new_source.end_date, actual_end=derived.db_actual_end_date
        ),
    )

    return ChangeDerivation(
        derived=derived,
        flags=flags,
        entered_implement=entered_implement,
        entered_closed=entered_closed,
        left_closed=left_closed,
    )


__all__ = [
    "CANCELED",
    "CLOSED",
    "IMPLEMENT",
    "ChangeDerivation",
    "ChangeDerived",
    "ChangeFlags",
    "ChangeSource",
    "compute_flags",
    "derive_change",
]
