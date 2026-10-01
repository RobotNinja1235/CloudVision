"""The health rule: every family combination, and freshness at its boundary."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.services.dci import contract as c
from app.services.dci.health import effective_line_state, family_state, pair_state
from tests.services.dci.builders import T0

UP, DOWN, PARTIAL, AT_RISK, UNKNOWN, ABSENT = (
    c.FAMILY_UP,
    c.FAMILY_DOWN,
    c.FAMILY_PARTIAL,
    c.FAMILY_AT_RISK,
    c.FAMILY_UNKNOWN,
    c.FAMILY_ABSENT,
)

#: The complete DATA x OOB matrix. PROJECT_SPEC §27.5.5 states it for the five
#: family states it knew; ``AT_RISK`` is a refinement of its ``PARTIAL`` - a
#: mixed family with exactly one line left - and sits between ``PARTIAL`` and
#: ``DOWN`` in every row: a confirmed last line outranks an unknown elsewhere, and
#: an outage outranks it.
MATRIX = {
    (UP, UP): c.PAIR_HEALTHY,
    (UP, PARTIAL): c.PAIR_PARTIAL,
    (UP, DOWN): c.PAIR_CRITICAL,
    (UP, UNKNOWN): c.PAIR_UNKNOWN,
    (UP, ABSENT): c.PAIR_HEALTHY,
    (PARTIAL, UP): c.PAIR_PARTIAL,
    (PARTIAL, PARTIAL): c.PAIR_PARTIAL,
    (PARTIAL, DOWN): c.PAIR_CRITICAL,
    (PARTIAL, UNKNOWN): c.PAIR_UNKNOWN,
    (PARTIAL, ABSENT): c.PAIR_PARTIAL,
    (DOWN, UP): c.PAIR_CRITICAL,
    (DOWN, PARTIAL): c.PAIR_CRITICAL,
    (DOWN, DOWN): c.PAIR_CRITICAL,
    (DOWN, UNKNOWN): c.PAIR_CRITICAL,
    (DOWN, ABSENT): c.PAIR_CRITICAL,
    (UNKNOWN, UP): c.PAIR_UNKNOWN,
    (UNKNOWN, PARTIAL): c.PAIR_UNKNOWN,
    (UNKNOWN, DOWN): c.PAIR_CRITICAL,
    (UNKNOWN, UNKNOWN): c.PAIR_UNKNOWN,
    (UNKNOWN, ABSENT): c.PAIR_UNKNOWN,
    (ABSENT, UP): c.PAIR_HEALTHY,
    (ABSENT, PARTIAL): c.PAIR_PARTIAL,
    (ABSENT, DOWN): c.PAIR_CRITICAL,
    (ABSENT, UNKNOWN): c.PAIR_UNKNOWN,
    (AT_RISK, UP): c.PAIR_AT_RISK,
    (AT_RISK, PARTIAL): c.PAIR_AT_RISK,
    (AT_RISK, AT_RISK): c.PAIR_AT_RISK,
    (AT_RISK, DOWN): c.PAIR_CRITICAL,
    (AT_RISK, UNKNOWN): c.PAIR_AT_RISK,
    (AT_RISK, ABSENT): c.PAIR_AT_RISK,
    (UP, AT_RISK): c.PAIR_AT_RISK,
    (PARTIAL, AT_RISK): c.PAIR_AT_RISK,
    (DOWN, AT_RISK): c.PAIR_CRITICAL,
    (UNKNOWN, AT_RISK): c.PAIR_AT_RISK,
    (ABSENT, AT_RISK): c.PAIR_AT_RISK,
}


class TestPairState:
    @pytest.mark.parametrize(("families", "expected"), sorted(MATRIX.items()))
    def test_every_family_combination(self, families: tuple[str, str], expected: str) -> None:
        state, _ = pair_state(*families)
        assert state == expected

    def test_the_matrix_is_complete(self) -> None:
        states = (UP, PARTIAL, AT_RISK, DOWN, UNKNOWN, ABSENT)
        assert set(MATRIX) == {(a, b) for a in states for b in states} - {(ABSENT, ABSENT)}

    def test_a_pair_with_no_lines_has_no_state(self) -> None:
        with pytest.raises(ValueError, match="does not exist"):
            pair_state(ABSENT, ABSENT)

    @pytest.mark.parametrize(
        ("data", "oob", "reason"),
        [
            (DOWN, UP, c.REASON_DATA_FAMILY_DOWN),
            (UP, DOWN, c.REASON_OOB_FAMILY_DOWN),
            (DOWN, DOWN, c.REASON_ALL_FAMILIES_DOWN),
            (DOWN, ABSENT, c.REASON_DATA_FAMILY_DOWN),
            (ABSENT, DOWN, c.REASON_OOB_FAMILY_DOWN),
            (UNKNOWN, UP, c.REASON_FAMILY_UNRESOLVED),
            (PARTIAL, UP, c.REASON_FAMILY_PARTIAL),
            (AT_RISK, UP, c.REASON_DATA_FAMILY_LAST_LINE),
            (UP, AT_RISK, c.REASON_OOB_FAMILY_LAST_LINE),
            (AT_RISK, AT_RISK, c.REASON_ALL_FAMILIES_LAST_LINE),
            (AT_RISK, ABSENT, c.REASON_DATA_FAMILY_LAST_LINE),
            (ABSENT, AT_RISK, c.REASON_OOB_FAMILY_LAST_LINE),
            # A confirmed last line is not softened by a family we cannot read.
            (AT_RISK, UNKNOWN, c.REASON_DATA_FAMILY_LAST_LINE),
            (UNKNOWN, AT_RISK, c.REASON_OOB_FAMILY_LAST_LINE),
            # ...and an outage outranks it, and says which family it is.
            (AT_RISK, DOWN, c.REASON_OOB_FAMILY_DOWN),
            (DOWN, AT_RISK, c.REASON_DATA_FAMILY_DOWN),
            (UP, ABSENT, c.REASON_ALL_UP),
        ],
    )
    def test_the_reason_names_the_family_that_decided(
        self, data: str, oob: str, reason: str
    ) -> None:
        assert pair_state(data, oob)[1] == reason


class TestFamilyState:
    @pytest.mark.parametrize(
        ("lines", "expected"),
        [
            ([], ABSENT),
            (["UP", "UP"], UP),
            (["DOWN", "DOWN"], DOWN),
            # One line left: the next failure is an outage.
            (["UP", "DOWN"], AT_RISK),
            (["UP", "DOWN", "DOWN"], AT_RISK),
            (["UP", "DOWN", "DOWN", "DOWN"], AT_RISK),
            # Two or more left: the redundancy has absorbed the failure.
            (["UP", "UP", "DOWN"], PARTIAL),
            (["UP", "UP", "UP", "DOWN"], PARTIAL),
            (["UP", "UP", "DOWN", "DOWN"], PARTIAL),
            (["UP", "UNKNOWN"], UNKNOWN),
            (["DOWN", "UNKNOWN"], UNKNOWN),
            (["UNKNOWN"], UNKNOWN),
        ],
    )
    def test_family_state(self, lines: list[str], expected: str) -> None:
        assert family_state(lines) == expected

    def test_zero_lines_is_absent_not_down(self) -> None:
        assert family_state([]) != DOWN

    def test_a_single_line_family_is_never_at_risk(self) -> None:
        """Risk is what is left after a loss. One line up has lost nothing, and
        one line down has lost everything - neither is "the last line"."""
        assert family_state(["UP"]) == UP
        assert family_state(["DOWN"]) == DOWN

    def test_how_bad_a_failure_is_the_number_of_lines_left(self) -> None:
        """The redundancy principle, as one sweep: one line fails in a family of
        n, then another, down to none. Severity rises with every loss."""
        severities = [
            family_state(["UP"] * (4 - failed) + ["DOWN"] * failed) for failed in range(0, 5)
        ]
        assert severities == [UP, PARTIAL, PARTIAL, AT_RISK, DOWN]

    def test_an_unknown_line_keeps_the_family_unresolved_whatever_is_left(self) -> None:
        """No redundancy count is claimed from a line nobody can vouch for."""
        assert family_state(["UP", "DOWN", "UNKNOWN"]) == UNKNOWN


class TestFreshness:
    def test_a_fresh_report_is_the_state(self) -> None:
        state = effective_line_state(
            "DOWN", T0 - timedelta(seconds=60), now=T0, freshness_seconds=900
        )
        assert (state.state, state.is_stale, state.unknown_reason) == ("DOWN", False, None)

    def test_exactly_at_the_threshold_is_still_fresh(self) -> None:
        state = effective_line_state(
            "UP", T0 - timedelta(seconds=900), now=T0, freshness_seconds=900
        )
        assert state.state == "UP"

    def test_one_tick_past_the_threshold_an_up_is_no_longer_up(self) -> None:
        state = effective_line_state(
            "UP", T0 - timedelta(seconds=900, microseconds=1), now=T0, freshness_seconds=900
        )
        assert (state.state, state.is_stale, state.unknown_reason) == (
            "UNKNOWN",
            True,
            c.UNKNOWN_STALE,
        )
        assert state.reported == "UP"

    def test_a_stale_down_is_unknown_too(self) -> None:
        """Not hearing from a line is not evidence that it failed - or recovered."""
        state = effective_line_state("DOWN", T0 - timedelta(hours=2), now=T0, freshness_seconds=900)
        assert state.state == "UNKNOWN"

    def test_no_observation_is_unknown(self) -> None:
        state = effective_line_state(None, None, now=T0, freshness_seconds=900)
        assert (state.state, state.unknown_reason) == ("UNKNOWN", c.UNKNOWN_NO_OBSERVATION)

    def test_a_reported_unknown_stays_unknown(self) -> None:
        state = effective_line_state("UNKNOWN", T0, now=T0, freshness_seconds=900)
        assert (state.state, state.unknown_reason) == ("UNKNOWN", c.UNKNOWN_REPORTED)
