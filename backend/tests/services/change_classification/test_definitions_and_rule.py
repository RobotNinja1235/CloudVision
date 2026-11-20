"""What the model is taught about an activity's nature, and the one rule that needs no model.

The definitions live in code (not in the database, which is disposable), so a database built from
empty classifies the way the old one did. These tests pin that: every type has a definition, the
prompt carries them and the decision rules, and the activity types that mean "there is a fault" are
answered by the rule alone.
"""

from __future__ import annotations

import pytest

from app.models.servicenow import (
    CHANGE_U_TYPE_EMERGENT,
    CHANGE_U_TYPE_INCIDENT_PROCEDURE,
    CHANGE_U_TYPE_LABELS,
    CHANGE_U_TYPE_UNIT_COORDINATION,
)
from app.services.change_classification.normalization import normalize_input
from app.services.change_classification.prompt import build_prompt, render_rules
from app.services.change_classification.service import FAULT_U_TYPES, fault_reason
from app.services.change_classification.taxonomy import (
    DECISION_RULES,
    TAXONOMY_DEFINITIONS,
    ChangeType,
)
from app.services.change_classification.types import ClassificationInput


class TestTheDefinitions:
    def test_every_type_has_exactly_one_definition_in_hebrew(self) -> None:
        defined = [change_type for change_type, _ in TAXONOMY_DEFINITIONS]

        assert sorted(defined, key=lambda item: item.name) == sorted(
            ChangeType, key=lambda item: item.name
        )
        for _, definition in TAXONOMY_DEFINITIONS:
            assert any("א" <= char <= "ת" for char in definition)

    @pytest.mark.parametrize(
        ("change_type", "phrases"),
        [
            (ChangeType.DECOMMISSIONING, ("שאין בהם שימוש", "רכיב פיזי")),
            (ChangeType.MAINTENANCE, ("התקנה", "Failover", "Deployment")),
            (ChangeType.MIGRATION, ("לסביבה אחרת", "Data Centers")),
            (ChangeType.UPGRADE, ("Patch", "שדרוג גרסה")),
            (ChangeType.BACKUP_RESTORE, ("גיבוי", "שחזור")),
            (ChangeType.CERTIFICATE_RENEWAL, ("Certificate", "CA")),
        ],
    )
    def test_the_owners_own_words_are_in_the_definition(
        self, change_type: ChangeType, phrases: tuple[str, ...]
    ) -> None:
        definition = dict(TAXONOMY_DEFINITIONS)[change_type]

        for phrase in phrases:
            assert phrase in definition

    def test_the_prompt_carries_every_definition_and_every_decision_rule(self) -> None:
        prompt = build_prompt(
            normalize_input(ClassificationInput(change_sys_id="1" * 32, short_description="x"))
        )

        for change_type, definition in TAXONOMY_DEFINITIONS:
            assert f"- {change_type.label}: {definition}" in prompt
        for rule in DECISION_RULES:
            assert f"- {rule}" in prompt
        assert render_rules().count("\n") == len(DECISION_RULES) - 1


class TestTheFaultRule:
    @pytest.mark.parametrize("u_type", [CHANGE_U_TYPE_EMERGENT, CHANGE_U_TYPE_INCIDENT_PROCEDURE])
    def test_an_emergent_activity_and_a_fault_procedure_have_a_reason(self, u_type: int) -> None:
        reason = fault_reason(u_type)

        assert reason is not None
        assert CHANGE_U_TYPE_LABELS[u_type] in reason

    @pytest.mark.parametrize("u_type", [CHANGE_U_TYPE_UNIT_COORDINATION, None, 3, -1])
    def test_any_other_type_has_none(self, u_type: int | None) -> None:
        assert fault_reason(u_type) is None

    def test_exactly_the_two_types_the_owner_named(self) -> None:
        named = {CHANGE_U_TYPE_EMERGENT, CHANGE_U_TYPE_INCIDENT_PROCEDURE}

        assert set(FAULT_U_TYPES) == named
