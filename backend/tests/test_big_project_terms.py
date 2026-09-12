"""How a Big Project term is parsed, normalised and made safe for `ILIKE`.

Pure value tests - no database, no settings object. The membership query is
tested against PostgreSQL separately; what is pinned here is the rule that
decides whether two spellings are the same phrase, and the escaping that stops
a configured phrase from becoming a wildcard.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.big_project.terms import (
    contains_term,
    escape_for_ilike,
    matching_terms,
    normalize_term,
    parse_terms,
)


class TestParsingTheConfiguredValue:
    def test_one_term(self) -> None:
        assert parse_terms("Big Project") == ("Big Project",)

    def test_several_aliases_keep_their_configured_order(self) -> None:
        # The order is what the page reports back as the reason a record
        # qualified, so it is the operator's order rather than sorted.
        assert parse_terms("Big Project,Project Atlas,מיזם הענן") == (
            "Big Project",
            "Project Atlas",
            "מיזם הענן",
        )

    def test_surrounding_whitespace_is_not_part_of_a_term(self) -> None:
        assert parse_terms("  Big Project ,  Project Atlas  ") == (
            "Big Project",
            "Project Atlas",
        )

    def test_an_empty_entry_is_dropped_rather_than_matching_everything(self) -> None:
        # A trailing comma is a typo. Read as a term it would be the empty
        # string, which `ILIKE '%%'` matches for every row in the mirror.
        assert parse_terms("Big Project,,") == ("Big Project",)
        assert parse_terms("   ") == ()

    def test_no_configuration_is_no_terms(self) -> None:
        assert parse_terms("") == ()

    def test_duplicates_collapse_by_normalised_form(self) -> None:
        # Configuring the same phrase twice must not make a record match twice
        # or report its reason twice.
        assert parse_terms("Big Project,big  project,BIG PROJECT") == ("Big Project",)

    def test_the_first_spelling_of_a_duplicate_is_the_one_kept(self) -> None:
        assert parse_terms("BIG PROJECT,Big Project") == ("BIG PROJECT",)


class TestNormalisation:
    def test_case_is_not_part_of_a_phrase(self) -> None:
        assert normalize_term("Big Project") == normalize_term("BIG PROJECT")

    def test_internal_whitespace_runs_collapse(self) -> None:
        assert normalize_term("Big   Project") == normalize_term("Big Project")

    def test_a_tab_or_newline_is_whitespace_too(self) -> None:
        assert normalize_term("Big\tProject") == normalize_term("Big Project")

    def test_composed_and_decomposed_unicode_are_one_phrase(self) -> None:
        # NFKC, so a Hebrew or accented phrase typed on two keyboards is one
        # term rather than two that render identically and never match.
        composed = "Café Project"
        decomposed = "Café Project"
        assert composed != decomposed
        assert normalize_term(composed) == normalize_term(decomposed)

    def test_hebrew_survives_normalisation(self) -> None:
        assert normalize_term(" מיזם  הענן ") == "מיזם הענן"

    def test_punctuation_is_deliberately_preserved(self) -> None:
        # Stripping it would make "DC-2" and "DC2" one term, which is a guess
        # about naming rather than a normalisation - and its false positives
        # are invisible.
        assert normalize_term("DC-2") != normalize_term("DC2")


class TestWildcardEscaping:
    @pytest.mark.parametrize(
        ("term", "expected"),
        [
            ("100% uptime", "100\\% uptime"),
            ("snake_case", "snake\\_case"),
            ("back\\slash", "back\\\\slash"),
        ],
    )
    def test_like_specials_are_escaped(self, term: str, expected: str) -> None:
        assert escape_for_ilike(term) == expected

    def test_the_escape_character_is_escaped_first(self) -> None:
        # Otherwise the backslash added for `%` would itself be escaped on a
        # later pass, and the pattern would look for a literal backslash.
        assert escape_for_ilike("\\%") == "\\\\\\%"

    def test_an_ordinary_term_is_unchanged(self) -> None:
        assert escape_for_ilike("Big Project") == "Big Project"


class TestMatchingOneText:
    def test_a_term_is_found_regardless_of_case(self) -> None:
        assert contains_term("Work for the BIG PROJECT", "big project")

    def test_a_term_is_found_regardless_of_spacing(self) -> None:
        assert contains_term("the Big   Project migration", "Big Project")

    def test_absent_text_matches_nothing(self) -> None:
        assert not contains_term(None, "Big Project")
        assert not contains_term("", "Big Project")

    def test_an_unrelated_sentence_does_not_match(self) -> None:
        assert not contains_term("Routine certificate renewal", "Big Project")

    def test_every_matching_term_is_reported_in_configured_order(self) -> None:
        terms = ("Big Project", "Project Atlas")
        assert matching_terms("Project Atlas, part of the Big Project", terms) == terms

    def test_only_the_terms_that_match_are_reported(self) -> None:
        assert matching_terms("Big Project phase two", ("Big Project", "Project Atlas")) == (
            "Big Project",
        )


class TestTheSetting:
    def test_the_default_is_no_terms_rather_than_a_guessed_phrase(self) -> None:
        # The whole membership contract rests on this: a deployment that has
        # not been told the project's name selects nothing, and says so.
        assert parse_terms(Settings().big_project_terms) == ()

    def test_the_setting_carries_through_to_parsed_terms(self) -> None:
        settings = Settings(big_project_terms="Big Project, Project Atlas")
        assert parse_terms(settings.big_project_terms) == ("Big Project", "Project Atlas")
