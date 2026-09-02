"""Post-cutover insert eligibility: which unknown Changes may enter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.changeforge.sync import partition_baseline

CUTOFF = datetime(2025, 6, 1, tzinfo=UTC)


def row(sys_id: str, created: datetime | None) -> dict[str, Any]:
    return {"sys_id": sys_id, "sys_created_on": created}


class TestPartitionBaseline:
    def test_an_unknown_change_created_after_the_cutoff_is_admitted(self) -> None:
        rows = [row("a", CUTOFF + timedelta(days=1))]

        admitted, rejected = partition_baseline(rows, set(), CUTOFF)

        assert [r["sys_id"] for r in admitted] == ["a"]
        assert rejected == []

    def test_an_unknown_change_created_before_the_cutoff_is_rejected(self) -> None:
        """A new sys_updated_on is not a reason to re-admit old history."""
        rows = [row("b", CUTOFF - timedelta(days=1))]

        admitted, rejected = partition_baseline(rows, set(), CUTOFF)

        assert admitted == []
        assert rejected == ["b"]

    def test_a_change_exactly_on_the_cutoff_is_admitted(self) -> None:
        admitted, rejected = partition_baseline([row("c", CUTOFF)], set(), CUTOFF)

        assert [r["sys_id"] for r in admitted] == ["c"]
        assert rejected == []

    def test_a_change_already_in_the_population_keeps_receiving_updates(self) -> None:
        """Admission is decided once. Re-deciding it every sync is how a
        population starts drifting under a boundary that is supposed to be
        fixed."""
        rows = [row("d", CUTOFF - timedelta(days=400))]

        admitted, rejected = partition_baseline(rows, {"d"}, CUTOFF)

        assert [r["sys_id"] for r in admitted] == ["d"]
        assert rejected == []

    def test_an_unknown_change_with_no_creation_time_is_rejected(self) -> None:
        """CV-CF-IMPL-007. Admission needs positive evidence.

        The eligibility rule is `sys_created_on >= baseline_cutoff_at`, and a
        NULL does not satisfy it. Reading the absence as "no evidence it is
        old" inverts the burden: this is a fixed population, and a record that
        cannot be placed on the axis has not been shown to belong on it.
        """
        admitted, rejected = partition_baseline([row("e", None)], set(), CUTOFF)

        assert admitted == []
        assert rejected == ["e"]

    def test_a_known_change_with_no_creation_time_still_receives_updates(self) -> None:
        """Rejection is about *admission*, never about evicting a member.

        A row already in the population was admitted under the fixed cutoff.
        Re-deciding that on every sync - and on a field that may simply be
        absent from one response - is how a fixed population stops being fixed.
        """
        admitted, rejected = partition_baseline([row("e", None)], {"e"}, CUTOFF)

        assert [r["sys_id"] for r in admitted] == ["e"]
        assert rejected == []

    def test_nothing_is_filtered_before_cutover(self) -> None:
        """With no persisted cutoff there is no baseline to be outside of."""
        rows = [row("f", datetime(2001, 1, 1, tzinfo=UTC))]

        admitted, rejected = partition_baseline(rows, set(), None)

        assert [r["sys_id"] for r in admitted] == ["f"]
        assert rejected == []

    def test_the_four_boundary_cases_together(self) -> None:
        """Before / exactly on / after the cutoff, and no creation time."""
        rows = [
            row("before", CUTOFF - timedelta(seconds=1)),
            row("exactly", CUTOFF),
            row("after", CUTOFF + timedelta(seconds=1)),
            row("null", None),
        ]

        admitted, rejected = partition_baseline(rows, set(), CUTOFF)

        assert [r["sys_id"] for r in admitted] == ["exactly", "after"]
        assert rejected == ["before", "null"]

    def test_a_mixed_page_is_split_rather_than_dropped_wholesale(self) -> None:
        rows = [
            row("old", CUTOFF - timedelta(days=10)),
            row("new", CUTOFF + timedelta(days=10)),
            row("known", CUTOFF - timedelta(days=500)),
        ]

        admitted, rejected = partition_baseline(rows, {"known"}, CUTOFF)

        assert {r["sys_id"] for r in admitted} == {"new", "known"}
        assert rejected == ["old"]
