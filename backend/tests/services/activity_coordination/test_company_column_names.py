"""The company's column names are the contract, not the demonstration's misspellings.

The demonstration instance holds two columns that the company's instance holds under one name:
``u_cases_responses`` beside the misspelled ``u_caise_responses`` (risk) and ``u_comments`` beside
``u_coments`` (preliminary actions). The kept columns of a section come from the table's list
layout,
which on the demonstration still shows the misspelled ones - so the request asked for them, and the
owner saw ``u_caise_responses`` in the address (2026-11-06). The section now keeps the company's
column where the instance has it, in the misspelled one's place, and never both.
"""

from __future__ import annotations

import pytest

from app.services.activity_coordination import metadata, related

from .fake_instance import FakeInstance, dictionary_entry

RISK = related.SECTIONS_BY_KEY["risk"]
PREPARATIONS = related.SECTIONS_BY_KEY["preparations"]


@pytest.fixture(autouse=True)
def _fresh_metadata() -> None:
    metadata.clear_cache()


def risk_instance(*, company_column: bool, layout: list[str]) -> FakeInstance:
    entries = [
        dictionary_entry("u_risk_management", "u_change", "reference", "Change", "change_request"),
        dictionary_entry("u_risk_management", "u_risk", "string", "Risk"),
        dictionary_entry("u_risk_management", "u_caise_responses", "string", "Responses"),
        dictionary_entry("u_risk_management", "u_reduced_reasonability", "string", "Reduced"),
    ]
    if company_column:
        entries.append(
            dictionary_entry("u_risk_management", "u_cases_responses", "string", "Responses")
        )
    return FakeInstance(
        tables={"u_risk_management"},
        dictionary={"u_risk_management": entries},
        list_layouts={"u_risk_management": layout},
    )


def columns(instance: FakeInstance, spec: related.SectionSpec = RISK) -> list[str]:
    with instance.client() as client:
        meta = metadata.read_related_table(client, spec.table, renames=spec.renames)
    return [column.name for column in meta.columns]


class TestTheCompanysSpellingWins:
    def test_the_company_column_takes_the_misspelled_ones_place(self) -> None:
        instance = risk_instance(
            company_column=True, layout=["u_risk", "u_caise_responses", "u_reduced_reasonability"]
        )

        assert columns(instance) == ["u_risk", "u_cases_responses", "u_reduced_reasonability"]

    def test_the_misspelled_column_is_never_kept_beside_it(self) -> None:
        instance = risk_instance(
            company_column=True,
            layout=["u_risk", "u_caise_responses", "u_cases_responses", "u_reduced_reasonability"],
        )

        kept = columns(instance)

        assert "u_caise_responses" not in kept
        assert kept.count("u_cases_responses") == 1

    def test_a_layout_that_never_showed_the_misspelled_one_gets_the_company_column_at_the_end(
        self,
    ) -> None:
        instance = risk_instance(company_column=True, layout=["u_risk", "u_reduced_reasonability"])

        assert columns(instance) == ["u_risk", "u_reduced_reasonability", "u_cases_responses"]

    def test_an_instance_without_the_company_column_is_left_as_it_is(self) -> None:
        instance = risk_instance(
            company_column=False, layout=["u_risk", "u_caise_responses", "u_reduced_reasonability"]
        )

        assert columns(instance) == ["u_risk", "u_caise_responses", "u_reduced_reasonability"]

    def test_the_company_instance_itself_is_untouched(self) -> None:
        """No misspelled column at all: the company's own layout is exactly what is kept."""
        entries = [
            dictionary_entry(
                "u_risk_management", "u_change", "reference", "Change", "change_request"
            ),
            dictionary_entry("u_risk_management", "u_risk", "string", "Risk"),
            dictionary_entry("u_risk_management", "u_cases_responses", "string", "Responses"),
        ]
        instance = FakeInstance(
            tables={"u_risk_management"},
            dictionary={"u_risk_management": entries},
            list_layouts={"u_risk_management": ["u_risk", "u_cases_responses"]},
        )

        assert columns(instance) == ["u_risk", "u_cases_responses"]

    def test_the_preliminary_actions_comment_follows_the_same_rule(self) -> None:
        table = "u_preliminary_actions_preparations"
        instance = FakeInstance(
            tables={table},
            dictionary={
                table: [
                    dictionary_entry(table, "u_change", "reference", "Change", "change_request"),
                    dictionary_entry(table, "u_change_action", "string", "Action"),
                    dictionary_entry(table, "u_coments", "string", "Comments"),
                    dictionary_entry(table, "u_comments", "string", "Comments"),
                ]
            },
            list_layouts={table: ["u_change_action", "u_coments"]},
        )

        assert columns(instance, PREPARATIONS) == ["u_change_action", "u_comments"]
