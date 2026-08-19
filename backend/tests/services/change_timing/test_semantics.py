"""Resolving Implement / Closed / Canceled from the verified source mapping.

The codes are instance data, not constants. A hard-coded ``-1`` would keep
working on the development PDI and silently derive wrong actual-start
timestamps on a customised production instance - the worst possible failure
mode, because nothing downstream would look broken.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.services.change_timing.exceptions import ChangeStateSemanticsError
from app.services.change_timing.semantics import (
    ChangeStateSemantics,
    resolve_change_state_semantics,
)
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import ResolvedTable, resolve_schema

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
DISCOVERY_FIXTURE = FIXTURES / "servicenow_discovery.json"
COMMITTED_DISCOVERY = Path(__file__).resolve().parents[4] / "docs" / "servicenow" / "discovery.json"


def table(state_values: dict[str, str]) -> ResolvedTable:
    return ResolvedTable(
        logical_dataset=LogicalDataset.CHANGES,
        internal_name="change_request",
        fields={},
        state_field="state",
        state_values=state_values,
    )


def changes_table(payload: dict[str, Any]) -> ResolvedTable:
    schema = resolve_schema(ServiceNowDiscoveryResult.model_validate(payload))
    return schema.table(LogicalDataset.CHANGES)


class TestAgainstTheVerifiedArtifact:
    def test_the_test_fixture_resolves_to_the_documented_codes(self) -> None:
        payload = json.loads(DISCOVERY_FIXTURE.read_text(encoding="utf-8"))
        semantics = resolve_change_state_semantics(changes_table(payload))
        assert (semantics.implement, semantics.closed, semantics.canceled) == (-1, 3, 4)

    @pytest.mark.skipif(
        not COMMITTED_DISCOVERY.exists(), reason="no live discovery artifact in this checkout"
    )
    def test_the_committed_live_artifact_resolves_identically(self) -> None:
        """The fixture must not have drifted from what discovery recorded."""
        payload = json.loads(COMMITTED_DISCOVERY.read_text(encoding="utf-8"))
        semantics = resolve_change_state_semantics(changes_table(payload))
        assert (semantics.implement, semantics.closed, semantics.canceled) == (-1, 3, 4)

    def test_the_codes_come_from_the_artifact_not_from_the_code(self) -> None:
        # A relabelled instance resolves to its own codes, unchanged code.
        semantics = resolve_change_state_semantics(
            table({"10": "Implement", "20": "Closed", "30": "Canceled"})
        )
        assert (semantics.implement, semantics.closed, semantics.canceled) == (10, 20, 30)


class TestLabelMatching:
    def test_matching_ignores_case_and_padding(self) -> None:
        semantics = resolve_change_state_semantics(table({"-1": "  implement ", "3": "CLOSED"}))
        assert (semantics.implement, semantics.closed) == (-1, 3)

    def test_both_spellings_of_cancelled_are_accepted(self) -> None:
        # The instance writes "Canceled"; the project documents "Cancelled".
        # Neither spelling is worth a failed deployment.
        for spelling in ("Canceled", "Cancelled"):
            semantics = resolve_change_state_semantics(
                table({"-1": "Implement", "3": "Closed", "4": spelling})
            )
            assert semantics.canceled == 4

    def test_an_absent_cancel_label_is_not_fatal(self) -> None:
        # Canceled drives no timing rule, so it is optional.
        semantics = resolve_change_state_semantics(table({"-1": "Implement", "3": "Closed"}))
        assert semantics.canceled is None

    def test_a_non_integer_state_code_is_skipped(self) -> None:
        # The mirror's `state` column is INTEGER; a non-numeric code could
        # never match a stored value anyway.
        semantics = resolve_change_state_semantics(
            table({"impl": "Implement", "-1": "Implement", "3": "Closed"})
        )
        assert semantics.implement == -1


class TestRefusalToGuess:
    @pytest.mark.parametrize(
        ("state_values", "missing"),
        [
            ({"3": "Closed"}, "Implement"),
            ({"-1": "Implement"}, "Closed"),
            ({}, "Implement"),
        ],
    )
    def test_an_unresolvable_code_raises_rather_than_defaulting(
        self, state_values: dict[str, str], missing: str
    ) -> None:
        with pytest.raises(ChangeStateSemanticsError, match=missing):
            resolve_change_state_semantics(table(state_values))

    def test_the_error_says_what_to_do_next(self) -> None:
        with pytest.raises(ChangeStateSemanticsError) as caught:
            resolve_change_state_semantics(table({"-2": "Scheduled"}))
        message = str(caught.value)
        assert "servicenow_discover" in message
        assert "servicenow_source_overrides.toml" in message
        # The discovered choices are echoed so the operator can see the gap.
        assert "-2=Scheduled" in message


class TestPredicates:
    SEMANTICS = ChangeStateSemantics(implement=-1, closed=3, canceled=4)

    def test_a_null_state_matches_nothing(self) -> None:
        # A change with no state must not be treated as Implement.
        assert self.SEMANTICS.is_implement(None) is False
        assert self.SEMANTICS.is_closed(None) is False

    def test_the_predicates_are_exact(self) -> None:
        assert self.SEMANTICS.is_implement(-1) is True
        assert self.SEMANTICS.is_implement(3) is False
        assert self.SEMANTICS.is_closed(3) is True
        assert self.SEMANTICS.is_closed(4) is False
