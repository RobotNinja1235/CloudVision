"""The model-facing policy and the runtime input must describe the same thing.

They did not. The prompt told the model that "the source system's own change
type is weak secondary evidence", and the renderer had already been cut to
title and description - so the model was asked to weigh a field it never
received. That is worse than redundant: an instruction to consider absent
evidence invites the model to look for it, and to guess when it is not there.

These tests read the production prompt rather than restating it, so a rule
added back to ``SYSTEM_INSTRUCTIONS`` fails here without anybody having to
remember this file exists.
"""

from __future__ import annotations

import pytest

from app.services.change_classification.prompt import (
    FIELD_LABELS,
    NON_EVIDENCE_FIELDS,
    SYSTEM_INSTRUCTIONS,
    allowed_labels,
    build_prompt,
    render_taxonomy,
)
from app.services.change_classification.types import NormalizedInput

#: The seven canonical values, written out rather than imported.
#:
#: Importing the enum and comparing it to itself would pass against any
#: taxonomy the code happened to hold, including a wrong one - which is the
#: whole failure this file guards.
CANONICAL_LABELS = (
    "תחזוקה",
    "שדרוג",
    "גיבוי ושחזור",
    "מיגרציה",
    "גריטה",
    "חידוש תעודות",
    "טיפול בתקלה",
)

#: The retired English taxonomy. None of these may be an output value.
RETIRED_ENGLISH_LABELS = (
    "Maintenance",
    "Upgrade",
    "Backup and Restore",
    "Migration",
    "Decommissioning",
    "Certificate Renewal",
    "Incident Remediation",
)


def prompt_for(title: str = "Patch the cluster", body: str = "Rolling restart.") -> str:
    return build_prompt(
        NormalizedInput(
            change_sys_id="a" * 32,
            fields=(("short_description", title), ("description", body)),
            fingerprint="f" * 64,
        )
    )


class TestTheEvidenceIsTwoFields:
    def test_the_renderer_supplies_exactly_title_and_description(self) -> None:
        assert set(FIELD_LABELS) == {"short_description", "description"}

    @pytest.mark.parametrize("field", NON_EVIDENCE_FIELDS)
    def test_no_withheld_field_is_named_in_the_instructions(self, field: str) -> None:
        """The column name itself must not appear in the model-facing text."""
        assert field not in SYSTEM_INSTRUCTIONS

    @pytest.mark.parametrize("field", NON_EVIDENCE_FIELDS)
    def test_no_withheld_field_reaches_the_assembled_prompt(self, field: str) -> None:
        assert field not in prompt_for()

    @pytest.mark.parametrize(
        "phrase",
        [
            "secondary evidence",
            "source system's own change type",
            "implementation plan",
            "owning team",
            "affected service",
        ],
    )
    def test_no_retired_evidence_phrase_survives(self, phrase: str) -> None:
        """Named in prose rather than by column name, which is how the stale
        rule was written: "the source system's own change type"."""
        instructions = " ".join(SYSTEM_INSTRUCTIONS.lower().split())

        assert phrase.lower() not in instructions

    def test_the_instructions_say_the_two_fields_are_the_only_evidence(self) -> None:
        """Not just silence about the others - an explicit statement.

        Silence leaves the model free to wonder; an explicit boundary tells it
        not to infer what it was not given.
        """
        # Whitespace-collapsed: the rule wraps across lines in the source, and
        # a substring test against the raw text would be asserting the line
        # width rather than the policy.
        instructions = " ".join(SYSTEM_INSTRUCTIONS.lower().split())

        assert "only evidence you have and the only evidence you may use" in instructions

    def test_the_evidence_block_contains_only_the_supplied_fields(self) -> None:
        rendered = prompt_for(title="Upgrade the balancer", body="Move to 2.4.")

        assert "Title: Upgrade the balancer" in rendered
        assert "Description: Move to 2.4." in rendered
        assert rendered.count("Title:") == 1
        assert rendered.count("Description:") == 1


class TestTheOutputTaxonomy:
    def test_the_allowed_labels_are_the_seven_canonical_values(self) -> None:
        assert set(allowed_labels()) == set(CANONICAL_LABELS)
        assert len(allowed_labels()) == 7

    @pytest.mark.parametrize("label", CANONICAL_LABELS)
    def test_each_canonical_label_is_offered_to_the_model(self, label: str) -> None:
        assert label in render_taxonomy()

    @pytest.mark.parametrize("label", RETIRED_ENGLISH_LABELS)
    def test_no_retired_english_label_is_an_output_value(self, label: str) -> None:
        assert label not in allowed_labels()

    def test_the_taxonomy_block_offers_exactly_seven_categories(self) -> None:
        lines = [line for line in render_taxonomy().splitlines() if line.startswith("- ")]

        assert len(lines) == 7

    def test_no_escape_category_is_offered(self) -> None:
        """ "Other" would turn "could not decide" into something dashboards
        count."""
        instructions = SYSTEM_INSTRUCTIONS

        assert "Never invent a category" in instructions
        for escape in ("Other", "Unknown", "General", "Routine"):
            assert escape not in allowed_labels()


class TestTheCanonicalFieldName:
    def test_the_prompt_never_names_the_retired_column(self) -> None:
        """`change_type_db` was the pre-ChangeForge name; the column is
        `db_change_type`. Neither belongs in model-facing text, but the retired
        one appearing anywhere current is a sign the rename was partial."""
        assert "change_type_db" not in SYSTEM_INSTRUCTIONS
        assert "change_type_db" not in prompt_for()
