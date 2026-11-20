"""A dependent read is not sent while its parent gave no output - however long that lasts.

The rule (:mod:`app.services.sync.quiet`) is the owner's: *if the parent table's output is empty,
the tables that hang on it are not asked for at all* - no longest age, no exception for a table
that returned rows last time or for an activity planned around now. It is pure, so it is pinned here
with no database. The promises that need a database and a counted transport (a skipped stream sends
nothing, keeps its position, and the next read asks for the whole gap) are in
``tests/schema/test_quiet_dependents_db.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services.sync import quiet

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
POLICY = quiet.Policy(enabled=True)


def decide(policy: quiet.Policy = POLICY, **overrides: object) -> quiet.Decision:
    """A dependent last read an hour ago, with nothing to make it worth reading again."""
    arguments: dict[str, object] = {
        "position": NOW - timedelta(hours=1),
        "parent_moved": False,
        "has_read": True,
    }
    arguments.update(overrides)
    return quiet.decide(policy, **arguments)  # type: ignore[arg-type]


class TestTheOneSituationInWhichAReadIsSkipped:
    def test_a_quiet_parent_and_a_read_on_record_skip_the_read(self) -> None:
        decision = decide()

        assert decision.skip and not decision.read
        assert decision.reason == quiet.SKIP_QUIET


class TestOnlyTheParentOrACorrectnessReasonSendsAread:
    def test_a_policy_that_is_off_reads(self) -> None:
        assert decide(quiet.Policy(enabled=False)) == quiet.Decision(False, quiet.READ_OFF)

    def test_a_dependent_with_no_position_is_read(self) -> None:
        assert decide(position=None) == quiet.Decision(False, quiet.READ_NEVER)

    def test_a_dependent_with_no_read_on_record_is_read(self) -> None:
        assert decide(has_read=False) == quiet.Decision(False, quiet.READ_NEVER)

    def test_a_parent_that_moved_since_the_position_sends_the_read(self) -> None:
        assert decide(parent_moved=True) == quiet.Decision(False, quiet.READ_PARENT_MOVED)

    def test_a_last_attempt_that_failed_is_tried_again_at_the_next_slot(self) -> None:
        assert decide(last_failed=True) == quiet.Decision(False, quiet.READ_RETRY)

    def test_a_failed_attempt_needs_no_read_on_record_to_be_retried(self) -> None:
        assert decide(has_read=False, last_failed=True) == quiet.Decision(False, quiet.READ_RETRY)

    def test_a_policy_that_is_off_or_a_position_that_is_missing_still_come_first(self) -> None:
        assert decide(quiet.Policy(enabled=False), last_failed=True).reason == quiet.READ_OFF
        assert decide(position=None, last_failed=True).reason == quiet.READ_NEVER

    def test_the_first_reason_that_applies_is_the_one_given(self) -> None:
        both = {"parent_moved": True, "last_failed": True}

        assert decide(**both).reason == quiet.READ_RETRY


class TestThereIsNoLongestAge:
    """What the owner took out: a quiet parent holds its children back as long as it is quiet."""

    @pytest.mark.parametrize("age", [timedelta(hours=1), timedelta(hours=3), timedelta(days=30)])
    def test_no_age_of_the_position_sends_the_read(self, age: timedelta) -> None:
        assert decide(position=NOW - age) == quiet.Decision(True, quiet.SKIP_QUIET)

    def test_a_dependent_that_returned_rows_last_time_waits_too(self) -> None:
        # The rule no longer looks at what the last read returned: the parent is the only signal.
        assert decide().skip

    def test_the_rule_knows_no_reason_but_the_four(self) -> None:
        assert {
            quiet.READ_OFF,
            quiet.READ_NEVER,
            quiet.READ_RETRY,
            quiet.READ_PARENT_MOVED,
        } == {value for name, value in vars(quiet).items() if name.startswith("READ_")}


class TestThePolicyOfTheSettings:
    @pytest.mark.parametrize("enabled", [True, False])
    def test_it_is_the_one_switch(self, enabled: bool) -> None:
        policy = quiet.policy_from(SimpleNamespace(dependent_quiet_enabled=enabled))

        assert policy.enabled is enabled and policy.active is enabled
