"""The OLD-versus-NEW lifecycle engine, including the binding precedence order."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models.servicenow import (
    CHANGE_U_STATE_AWAITING_APPROVAL,
    CHANGE_U_STATE_CANCELED,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_IMPLEMENT,
)
from app.services.changeforge.lifecycle import (
    ChangeDerived,
    ChangeSource,
    compute_flags,
    derive_change,
)

PLAN = timedelta(hours=10)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 6, 1, hour, minute, tzinfo=UTC)


def source(**kwargs: object) -> ChangeSource:
    base = {
        "sys_updated_on": at(9),
        "u_state": CHANGE_U_STATE_AWAITING_APPROVAL,
        "start_date": at(8),
        "end_date": at(18),
        "u_duration": PLAN,
        "short_description": "Patch the database",
        "description": "Apply 16.2",
    }
    base.update(kwargs)
    return ChangeSource(**base)  # type: ignore[arg-type]


class TestStateConstantsAreIntegers:
    """A string constant against an Integer column silently never matches."""

    def test_the_three_lifecycle_codes_are_integers(self) -> None:
        assert CHANGE_U_STATE_IMPLEMENT == -1
        assert CHANGE_U_STATE_CLOSED == 3
        assert CHANGE_U_STATE_CANCELED == 4
        for value in (CHANGE_U_STATE_IMPLEMENT, CHANGE_U_STATE_CLOSED, CHANGE_U_STATE_CANCELED):
            assert isinstance(value, int)
            assert not isinstance(value, str)


class TestFlags:
    def test_an_insert_is_flagged_as_one(self) -> None:
        assert compute_flags(None, source()).is_insert

    def test_an_identical_refetch_changes_nothing(self) -> None:
        row = source()
        assert not compute_flags(row, row).any_changed

    def test_sys_updated_on_alone_is_not_a_lifecycle_trigger(self) -> None:
        """It says which row to inspect, never which field moved."""
        old = source()
        new = source(sys_updated_on=at(11))
        assert not compute_flags(old, new).any_changed

    def test_only_the_two_text_fields_count_as_a_text_change(self) -> None:
        old = source()
        assert compute_flags(old, source(short_description="Other")).text_changed
        assert compute_flags(old, source(description="Other")).text_changed
        assert not compute_flags(old, source(u_state=CHANGE_U_STATE_IMPLEMENT)).text_changed


class TestIdenticalRefetch:
    """The overlap window replays these every cycle; none may have an effect."""

    def test_nothing_moves(self) -> None:
        row = source(u_state=CHANGE_U_STATE_IMPLEMENT)
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(9),
        )
        result = derive_change(row, stored, row)
        assert result.derived == stored
        assert not result.entered_implement

    def test_a_later_sys_updated_on_alone_does_not_move_the_actual_start(self) -> None:
        old = source(u_state=CHANGE_U_STATE_IMPLEMENT)
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(9))
        result = derive_change(old, stored, source(u_state=CHANGE_U_STATE_IMPLEMENT))
        assert result.derived.db_actual_start_date == at(9)


class TestImplement:
    def test_entering_implement_sets_actual_start_from_sys_updated_on(self) -> None:
        result = derive_change(
            source(),
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(10)),
        )
        assert result.entered_implement
        assert result.derived.db_actual_start_date == at(10)

    def test_a_first_sighting_already_in_implement_starts_the_cycle(self) -> None:
        result = derive_change(
            None, ChangeDerived(), source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(10))
        )
        assert result.derived.db_actual_start_date == at(10)

    def test_entering_implement_clears_the_previous_cycles_outcomes(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(1),
            db_actual_end_date=at(5),
            db_actual_duration=timedelta(hours=4),
            db_actual_unused_percents=Decimal("60.000"),
            db_actual_percents_exceeded=Decimal("0.000"),
            db_delay_duration=timedelta(0),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(10)),
        )
        assert result.derived.db_actual_start_date == at(10)
        assert result.derived.db_actual_end_date is None
        assert result.derived.db_actual_duration is None
        assert result.derived.db_actual_unused_percents is None
        assert result.derived.db_actual_percents_exceeded is None
        assert result.derived.db_delay_duration is None


class TestClosed:
    def test_entering_closed_sets_the_actual_end_and_computes_the_metrics(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16)),
        )
        assert result.entered_closed
        assert result.derived.db_actual_end_date == at(16)
        assert result.derived.db_actual_duration == timedelta(hours=8)
        assert result.derived.db_actual_unused_percents == Decimal("20.000")
        assert result.derived.db_actual_percents_exceeded == Decimal("0.000")
        assert result.derived.db_delay_duration == timedelta(0)

    def test_a_missing_actual_start_falls_back_to_start_date(self) -> None:
        result = derive_change(
            source(),
            ChangeDerived(db_duration=PLAN),
            source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16)),
        )
        assert result.derived.db_actual_start_date == at(8)

    def test_an_existing_actual_start_is_kept(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(9))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16)),
        )
        assert result.derived.db_actual_start_date == at(9)

    def test_a_first_sighting_already_closed_uses_the_closed_handler(self) -> None:
        result = derive_change(
            None,
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16)),
        )
        assert result.derived.db_actual_end_date == at(16)
        assert result.derived.db_actual_start_date == at(8)

    def test_late_completion_produces_a_positive_delay(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(20)),
        )
        assert result.derived.db_delay_duration == timedelta(hours=2)


class TestLeavingClosed:
    def test_going_back_to_scheduled_clears_the_completion_outcomes(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(8),
            db_actual_end_date=at(16),
            db_actual_duration=timedelta(hours=8),
            db_actual_unused_percents=Decimal("20.000"),
            db_actual_percents_exceeded=Decimal("0.000"),
            db_delay_duration=timedelta(0),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, sys_updated_on=at(17)),
        )
        assert result.left_closed
        assert result.derived.db_actual_end_date is None
        assert result.derived.db_actual_duration is None
        assert result.derived.db_delay_duration is None

    def test_the_actual_start_survives_the_generic_rule(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN, db_actual_start_date=at(8), db_actual_end_date=at(16)
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, sys_updated_on=at(17)),
        )
        assert result.derived.db_actual_start_date == at(8)

    def test_closed_to_implement_clears_outcomes_and_takes_a_fresh_start(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN, db_actual_start_date=at(8), db_actual_end_date=at(16)
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(17)),
        )
        assert result.derived.db_actual_start_date == at(17)
        assert result.derived.db_actual_end_date is None

    def test_closed_to_canceled_follows_the_leaving_closed_rule(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(8),
            db_actual_end_date=at(16),
            db_delay_duration=timedelta(0),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_CANCELED, sys_updated_on=at(17)),
        )
        assert result.left_closed
        assert result.derived.db_actual_end_date is None
        assert result.derived.db_delay_duration is None


class TestCanceled:
    def test_implement_to_canceled_retains_the_stored_evidence(self) -> None:
        """No delete flow is invented. Analytics excludes the row instead."""
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_CANCELED, sys_updated_on=at(12)),
        )
        assert result.derived.db_actual_start_date == at(8)
        assert not result.left_closed


class TestStartDateOverride:
    """The binding business rule, with final precedence."""

    def test_a_start_date_change_overwrites_the_actual_start(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(10, 15))
        result = derive_change(source(), stored, source(start_date=at(11), sys_updated_on=at(12)))
        assert result.derived.db_actual_start_date == at(11)

    def test_it_wins_over_an_implement_timestamp_in_the_same_update(self) -> None:
        """Both fire; the override is last, and that ordering is the contract."""
        result = derive_change(
            source(),
            ChangeDerived(db_duration=PLAN),
            source(u_state=CHANGE_U_STATE_IMPLEMENT, start_date=at(11), sys_updated_on=at(10)),
        )
        assert result.entered_implement
        assert result.derived.db_actual_start_date == at(11)

    def test_it_overrides_a_value_that_originally_came_from_implement(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(10, 15))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_IMPLEMENT, start_date=at(11), sys_updated_on=at(12)),
        )
        assert result.derived.db_actual_start_date == at(11)

    def test_with_an_actual_end_present_the_metrics_recalculate(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(8),
            db_actual_end_date=at(16),
            db_actual_duration=timedelta(hours=8),
            db_actual_unused_percents=Decimal("20.000"),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, start_date=at(11), sys_updated_on=at(17)),
        )
        assert result.derived.db_actual_duration == timedelta(hours=5)
        assert result.derived.db_actual_unused_percents == Decimal("50.000")

    def test_a_new_start_after_the_actual_end_yields_null_duration(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(8),
            db_actual_end_date=at(16),
            db_actual_duration=timedelta(hours=8),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, start_date=at(20), sys_updated_on=at(21)),
        )
        assert result.derived.db_actual_duration is None
        assert result.derived.db_actual_unused_percents is None
        assert result.derived.db_actual_percents_exceeded is None


class TestPlannedDurationDependency:
    def test_a_u_duration_change_recomputes_db_duration(self) -> None:
        stored = ChangeDerived(db_duration=PLAN)
        result = derive_change(
            source(), stored, source(u_duration=timedelta(hours=5), sys_updated_on=at(12))
        )
        assert result.derived.db_duration == timedelta(hours=5)

    def test_a_u_duration_change_recomputes_the_percentages(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN,
            db_actual_start_date=at(8),
            db_actual_end_date=at(16),
            db_actual_duration=timedelta(hours=8),
            db_actual_unused_percents=Decimal("20.000"),
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(
                u_state=CHANGE_U_STATE_CLOSED, u_duration=timedelta(hours=4), sys_updated_on=at(17)
            ),
        )
        assert result.derived.db_duration == timedelta(hours=4)
        assert result.derived.db_actual_percents_exceeded == Decimal("100.000")
        assert result.derived.db_actual_unused_percents == Decimal("0.000")

    def test_the_incoming_end_date_is_used_for_delay(self) -> None:
        """ServiceNow recalculates end_date; CloudVision never writes it back."""
        stored = ChangeDerived(
            db_duration=PLAN, db_actual_start_date=at(8), db_actual_end_date=at(16)
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, end_date=at(14), sys_updated_on=at(17)),
        )
        assert result.derived.db_delay_duration == timedelta(hours=2)

    def test_a_non_positive_u_duration_leaves_percentages_null(self) -> None:
        result = derive_change(
            None,
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_CLOSED, u_duration=timedelta(0), sys_updated_on=at(16)),
        )
        assert result.derived.db_duration is None
        assert result.derived.db_actual_unused_percents is None
        assert result.derived.db_actual_percents_exceeded is None


class TestMultiFieldPrecedence:
    """The eight combinations one ServiceNow update can present at once."""

    def test_implement_plus_start_date(self) -> None:
        result = derive_change(
            source(),
            ChangeDerived(db_duration=PLAN),
            source(u_state=CHANGE_U_STATE_IMPLEMENT, start_date=at(11), sys_updated_on=at(10)),
        )
        assert result.derived.db_actual_start_date == at(11)

    def test_implement_plus_u_duration(self) -> None:
        result = derive_change(
            source(),
            ChangeDerived(db_duration=PLAN),
            source(
                u_state=CHANGE_U_STATE_IMPLEMENT,
                u_duration=timedelta(hours=6),
                sys_updated_on=at(10),
            ),
        )
        assert result.derived.db_actual_start_date == at(10)
        assert result.derived.db_duration == timedelta(hours=6)

    def test_implement_plus_start_date_plus_u_duration(self) -> None:
        result = derive_change(
            source(),
            ChangeDerived(db_duration=PLAN),
            source(
                u_state=CHANGE_U_STATE_IMPLEMENT,
                start_date=at(11),
                u_duration=timedelta(hours=6),
                sys_updated_on=at(10),
            ),
        )
        assert result.derived.db_actual_start_date == at(11)
        assert result.derived.db_duration == timedelta(hours=6)

    def test_closed_plus_start_date(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(u_state=CHANGE_U_STATE_CLOSED, start_date=at(9), sys_updated_on=at(16)),
        )
        assert result.derived.db_actual_start_date == at(9)
        assert result.derived.db_actual_end_date == at(16)
        assert result.derived.db_actual_duration == timedelta(hours=7)

    def test_closed_plus_u_duration(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(
                u_state=CHANGE_U_STATE_CLOSED, u_duration=timedelta(hours=4), sys_updated_on=at(16)
            ),
        )
        assert result.derived.db_duration == timedelta(hours=4)
        assert result.derived.db_actual_percents_exceeded == Decimal("100.000")

    def test_closed_plus_start_date_plus_u_duration(self) -> None:
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        result = derive_change(
            source(u_state=CHANGE_U_STATE_IMPLEMENT),
            stored,
            source(
                u_state=CHANGE_U_STATE_CLOSED,
                start_date=at(12),
                u_duration=timedelta(hours=4),
                sys_updated_on=at(16),
            ),
        )
        assert result.derived.db_actual_start_date == at(12)
        assert result.derived.db_actual_duration == timedelta(hours=4)
        assert result.derived.db_actual_unused_percents == Decimal("0.000")
        assert result.derived.db_actual_percents_exceeded == Decimal("0.000")

    def test_closed_to_implement(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN, db_actual_start_date=at(8), db_actual_end_date=at(16)
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(17)),
        )
        assert result.derived.db_actual_start_date == at(17)
        assert result.derived.db_actual_end_date is None

    def test_closed_to_canceled(self) -> None:
        stored = ChangeDerived(
            db_duration=PLAN, db_actual_start_date=at(8), db_actual_end_date=at(16)
        )
        result = derive_change(
            source(u_state=CHANGE_U_STATE_CLOSED),
            stored,
            source(u_state=CHANGE_U_STATE_CANCELED, sys_updated_on=at(17)),
        )
        assert result.derived.db_actual_start_date == at(8)
        assert result.derived.db_actual_end_date is None


class TestRetainedBaselineIsNeverBackfilled:
    """CV-CF-IMPL-004. A baseline row's NULL db_* is a decision, not a gap.

    Bootstrap deliberately leaves every derived value NULL: CloudVision did not
    observe those lifecycle events and will not pretend it did. The subtle way
    to break that is not a backfill job - it is deriving a value because the
    source fact happens to be sitting there, one row at a time, the first time
    anything unrelated touches the record.

    Each test below starts from exactly that state - real source facts, all
    db_* NULL - and applies an update that says nothing about duration.
    """

    def baseline(self) -> ChangeSource:
        """A retained historical Change: source present, nothing derived."""
        return source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, sys_updated_on=at(9))

    def test_a_description_only_update_does_not_derive_a_planned_duration(self) -> None:
        old = self.baseline()
        result = derive_change(
            old,
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, description="rewritten"),
        )
        assert result.derived.db_duration is None
        assert result.flags.text_changed

    def test_a_short_description_only_update_does_not_derive_one(self) -> None:
        old = self.baseline()
        result = derive_change(
            old,
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, short_description="New title"),
        )
        assert result.derived.db_duration is None

    def test_an_end_date_only_update_does_not_derive_one(self) -> None:
        old = self.baseline()
        result = derive_change(
            old, ChangeDerived(), source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, end_date=at(20))
        )
        assert result.derived.db_duration is None

    def test_a_state_only_update_does_not_derive_one(self) -> None:
        """Entering Implement starts actual timing; it says nothing of plan."""
        old = self.baseline()
        result = derive_change(
            old, ChangeDerived(), source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(10))
        )
        assert result.derived.db_actual_start_date == at(10)
        assert result.derived.db_duration is None

    def test_closing_a_baseline_row_leaves_the_percentages_null(self) -> None:
        """The honest consequence, asserted rather than left implicit.

        Without a planned duration there is no divisor, so a baseline row that
        completes reports an actual duration and no percentages. That is a
        truthful "not available for this change", and the metric eligibility
        rules already exclude it - which is the whole reason the amendment
        refuses to invent the missing input.
        """
        old = source(u_state=CHANGE_U_STATE_IMPLEMENT, sys_updated_on=at(9))
        stored = ChangeDerived(db_actual_start_date=at(8))
        result = derive_change(
            old, stored, source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16))
        )
        assert result.derived.db_actual_duration == timedelta(hours=8)
        assert result.derived.db_duration is None
        assert result.derived.db_actual_unused_percents is None
        assert result.derived.db_actual_percents_exceeded is None

    def test_a_real_u_duration_edit_still_derives(self) -> None:
        """The fix must not disable the one trigger that is supposed to fire."""
        old = self.baseline()
        result = derive_change(
            old,
            ChangeDerived(),
            source(u_state=CHANGE_U_STATE_AWAITING_APPROVAL, u_duration=timedelta(hours=6)),
        )
        assert result.derived.db_duration == timedelta(hours=6)

    def test_a_live_insert_still_derives(self) -> None:
        """A first sighting has no persisted duration to preserve."""
        result = derive_change(None, ChangeDerived(), source())
        assert result.derived.db_duration == PLAN


class TestDeterminism:
    def test_deriving_the_same_inputs_repeatedly_gives_the_same_answer(self) -> None:
        old = source(u_state=CHANGE_U_STATE_IMPLEMENT)
        new = source(u_state=CHANGE_U_STATE_CLOSED, sys_updated_on=at(16))
        stored = ChangeDerived(db_duration=PLAN, db_actual_start_date=at(8))
        results = {derive_change(old, stored, new).derived for _ in range(25)}
        assert len(results) == 1
