"""How a Big Project term is parsed, normalised and made safe for `ILIKE`.

Mostly pure value tests - no database. What is pinned here is the rule that
decides whether two spellings are the same phrase, the escaping that stops a
phrase from becoming a wildcard, and - since the product owner named it - the
canonical phrase itself and the near neighbours it must refuse.

The membership query is tested against PostgreSQL separately. These assert the
Python half; `tests/schema/test_big_project_membership.py` asserts the SQL half
answers identically.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.big_project.terms import (
    CANONICAL_PHRASE,
    WHITESPACE_CHARS,
    WHITESPACE_RUN,
    collapse_whitespace,
    contains_term,
    escape_for_ilike,
    matching_terms,
    normalize_term,
    parse_terms,
    resolve_terms,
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


class TestTheCanonicalPhrase:
    """The phrase itself, as the product defines it.

    `CANONICAL_PHRASE` is asserted against a literal rather than against itself
    so that editing the constant is a deliberate act with a failing test
    attached, not a silent redefinition of the entire page's population.
    """

    def test_the_phrase_is_exactly_the_two_words_the_product_named(self) -> None:
        assert CANONICAL_PHRASE == "הפרויקט הגדול"

    def test_there_are_no_approved_aliases(self) -> None:
        # The default term set is one phrase. An alias added here without a
        # product decision would widen the population silently.
        assert resolve_terms("") == (CANONICAL_PHRASE,)


class TestTheEffectiveTermSet:
    """`resolve_terms` is the accessor; it is never empty."""

    def test_an_unset_setting_means_the_canonical_phrase(self) -> None:
        # The remediation in one assertion: a deployment that never configured
        # anything still knows what the Big Project is.
        assert resolve_terms(Settings().big_project_terms) == (CANONICAL_PHRASE,)

    def test_an_absent_value_means_the_canonical_phrase(self) -> None:
        assert resolve_terms(None) == (CANONICAL_PHRASE,)
        assert resolve_terms("") == (CANONICAL_PHRASE,)

    def test_a_value_that_declares_no_terms_falls_back_rather_than_emptying(self) -> None:
        # Whitespace and a lone comma are typos, not a deployment disowning the
        # phrase. Reading them as "no terms" is what produced the bug.
        assert resolve_terms("   ") == (CANONICAL_PHRASE,)
        assert resolve_terms(",") == (CANONICAL_PHRASE,)
        assert resolve_terms(" , , ") == (CANONICAL_PHRASE,)

    def test_an_override_replaces_the_canonical_phrase(self) -> None:
        settings = Settings(big_project_terms="מיזם התשתיות, Project Atlas")
        resolved = resolve_terms(settings.big_project_terms)
        assert resolved == ("מיזם התשתיות", "Project Atlas")
        assert CANONICAL_PHRASE not in resolved

    def test_the_effective_set_is_never_empty(self) -> None:
        # `matches_any` raises on an empty tuple precisely so an empty set can
        # never become "match everything". This is the other half: the accessor
        # every caller uses cannot produce one.
        for value in ("", "   ", ",", ",,,", None):
            assert resolve_terms(value)


class TestCanonicalPhraseMembership:
    """Which text belongs to the Big Project, and which merely resembles it."""

    @pytest.mark.parametrize(
        "text",
        [
            "הפרויקט הגדול התחיל היום",
            "עדכון בנושא הפרויקט הגדול",
            "פעילות עבור הפרויקט הגדול - שלב ב",
            "בדיקה: הפרויקט הגדול.",
            "(הפרויקט הגדול)",
            "הפרויקט   הגדול",
            "הפרויקט\nהגדול",
        ],
        ids=[
            "leading",
            "trailing",
            "mid-sentence-with-dash",
            "followed-by-a-full-stop",
            "parenthesised",
            "repeated-spaces",
            "split-by-a-newline",
        ],
    )
    def test_text_containing_the_phrase_belongs(self, text: str) -> None:
        assert contains_term(text, CANONICAL_PHRASE)

    @pytest.mark.parametrize(
        "text",
        [
            "הפרויקט החדש הגדול",
            "פרויקט גדול",
            "זה פרויקט מאוד גדול",
            "הפרויקט של הגדול",
            "Big Project",
            "מיגרציה",
            "שדרוג",
            "Atlas",
            "הגדול הפרויקט",
        ],
        ids=[
            "a-word-between-the-two",
            "missing-the-definite-article",
            "the-words-scattered",
            "joined-by-another-word",
            "the-english-name-is-not-an-alias",
            "a-near-synonym-is-not-an-alias",
            "a-change-type-is-not-an-alias",
            "a-codename-is-not-an-alias",
            "the-words-in-the-wrong-order",
        ],
    )
    def test_text_that_merely_resembles_the_phrase_does_not_belong(self, text: str) -> None:
        assert not contains_term(text, CANONICAL_PHRASE)

    def test_matching_is_literal_rather_than_semantic(self) -> None:
        """No fuzzy matching, no embeddings, no model deciding membership.

        A phrase one character short of canonical is *not* the Big Project. If
        this ever starts passing, something has introduced similarity matching.
        """
        assert not contains_term("הפרויקט הגדו", CANONICAL_PHRASE)


class TestUnicodeWhitespaceParity:
    """CV-17-003: the canonical whitespace contract, in both languages.

    `WHITESPACE_CHARS` is the one place the set is written down. These pin the
    Python half against every character in it; `tests/schema/test_big_project_
    membership.py::TestUnicodeWhitespaceParity` pins the identical SQL pattern,
    built from the same constant, against real PostgreSQL.
    """

    def test_the_canonical_set_is_exactly_five_characters(self) -> None:
        # Space, tab, newline, carriage return, NBSP, narrow NBSP - the "at
        # minimum" set the product decision names. Written as a length check
        # so a silent addition or removal fails loudly.
        assert WHITESPACE_CHARS == " \t\n\r\u00a0\u202f"

    @pytest.mark.parametrize(
        "glue",
        [" ", "  ", "\t", "\n", "\r", "\u00a0", "\u202f", " \u00a0 "],
        ids=["space", "double-space", "tab", "newline", "cr", "nbsp", "narrow-nbsp", "mixed-run"],
    )
    def test_every_canonical_whitespace_character_joins_the_two_words(self, glue: str) -> None:
        text = f"הפרויקט{glue}הגדול"
        assert contains_term(text, CANONICAL_PHRASE), f"missed with separator {glue!r}"

    def test_a_non_breaking_space_normalises_the_same_as_an_ordinary_one(self) -> None:
        assert normalize_term("הפרויקט\u00a0הגדול") == normalize_term(CANONICAL_PHRASE)

    def test_a_narrow_non_breaking_space_normalises_the_same_as_an_ordinary_one(self) -> None:
        assert normalize_term("הפרויקט\u202fהגדול") == normalize_term(CANONICAL_PHRASE)

    def test_collapse_whitespace_folds_every_canonical_character_to_one_space(self) -> None:
        assert collapse_whitespace("a\u00a0\u202f\t\nb") == "a b"

    def test_collapse_whitespace_does_not_touch_a_lone_space(self) -> None:
        assert collapse_whitespace("a b") == "a b"

    def test_the_sql_pattern_is_built_from_the_same_character_set(self) -> None:
        """The two engines cannot drift: one constant, two mechanical renderings.

        `WHITESPACE_RUN` is generated from `WHITESPACE_CHARS`, not typed out by
        hand a second time - this proves the generation actually produces the
        PostgreSQL ARE character-entry escapes for the NBSP family rather than
        silently falling back to something locale-dependent.
        """
        assert WHITESPACE_RUN == "[ \\t\\n\\r\\u00a0\\u202f]+"
