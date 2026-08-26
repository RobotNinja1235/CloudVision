"""Extracting exact ServiceNow references from a question.

Extraction is pure text work, so it is tested without a database. What
extraction must never do is decide a record *exists* - that is resolution's
job, against the mirror, and the split is the point: a number with the right
shape and no matching row has to be dropped rather than described.
"""

from __future__ import annotations

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.identifiers import NUMBER_PREFIXES, extract


class TestRecordNumbers:
    @pytest.mark.parametrize(
        ("question", "table", "number"),
        [
            ("מה קרה ב-CHG0012345?", CHANGE_TABLE, "CHG0012345"),
            ("what about INC0009876?", INCIDENT_TABLE, "INC0009876"),
            ("PRB0001111 status", PROBLEM_TABLE, "PRB0001111"),
            ("RITM0002222 please", REQUEST_ITEM_TABLE, "RITM0002222"),
        ],
    )
    def test_each_prefix_maps_to_its_table(self, question: str, table: str, number: str) -> None:
        found = extract(question)
        assert found.numbers == ((table, number),)

    def test_the_longest_prefix_wins(self) -> None:
        """``RITM0002222`` is a request item, not ``RI`` followed by digits.

        The alternation is sorted longest-first for exactly this case; sorted
        the other way the table would be wrong and the number would still look
        plausible.
        """
        found = extract("RITM0002222")
        assert found.numbers == ((REQUEST_ITEM_TABLE, "RITM0002222"),)

    def test_a_lowercase_reference_is_still_a_reference(self) -> None:
        """People type ``chg0012345``. Normalised so the mirror lookup matches."""
        found = extract("מה קרה ב-chg0012345?")
        assert found.numbers == ((CHANGE_TABLE, "CHG0012345"),)

    def test_the_same_number_twice_is_one_reference(self) -> None:
        found = extract("CHG0012345 - ומה עם CHG0012345?")
        assert found.numbers == ((CHANGE_TABLE, "CHG0012345"),)

    def test_several_records_are_all_kept_in_order(self) -> None:
        found = extract("השווה בין CHG0012345 ל-INC0009876")
        assert found.numbers == (
            (CHANGE_TABLE, "CHG0012345"),
            (INCIDENT_TABLE, "INC0009876"),
        )

    def test_a_prefix_with_too_few_digits_is_not_a_reference(self) -> None:
        """``CHG12`` is prose, not an identifier. Four digits is the floor."""
        assert extract("CHG12").is_empty

    def test_a_prefix_inside_a_word_is_not_a_reference(self) -> None:
        assert extract("XCHG0012345X").is_empty

    def test_every_declared_prefix_is_recognised(self) -> None:
        """The pattern is built from the mapping, so they cannot drift apart."""
        for prefix, table in NUMBER_PREFIXES.items():
            found = extract(f"{prefix}0001234")
            assert found.numbers == ((table, f"{prefix}0001234"),), prefix


class TestSysIds:
    def test_a_bare_sys_id_is_found(self) -> None:
        sys_id = "a" * 32
        assert extract(f"מה קרה ב-{sys_id}?").sys_ids == (sys_id,)

    def test_a_sys_id_pasted_inside_a_url_is_found(self) -> None:
        """The common case: someone pastes a ServiceNow link into chat.

        The id is a query-parameter value there, so its neighbours are
        punctuation rather than spaces and a word-boundary pattern misses it.
        """
        sys_id = "0123456789abcdef0123456789abcdef"
        question = f"https://example.service-now.com/change_request.do?sys_id={sys_id}&x=1"
        assert extract(question).sys_ids == (sys_id,)

    def test_an_uppercase_sys_id_is_normalised(self) -> None:
        assert extract("AB" * 16).sys_ids == ("ab" * 16,)

    def test_a_longer_hex_run_is_not_a_sys_id(self) -> None:
        """33 hex characters is not a 32-character id with something attached."""
        assert extract("f" * 33).sys_ids == ()

    def test_a_shorter_hex_run_is_not_a_sys_id(self) -> None:
        assert extract("f" * 31).sys_ids == ()

    def test_non_hex_characters_disqualify_a_candidate(self) -> None:
        assert extract("z" * 32).sys_ids == ()

    def test_the_same_id_twice_is_one_reference(self) -> None:
        sys_id = "c" * 32
        assert extract(f"{sys_id} ו-{sys_id}").sys_ids == (sys_id,)


class TestEmptiness:
    def test_a_question_naming_nothing_is_empty(self) -> None:
        found = extract("כמה שינויים היו החודש?")
        assert found.is_empty
        assert found.numbers == ()
        assert found.sys_ids == ()

    def test_a_question_naming_something_is_not_empty(self) -> None:
        assert not extract("CHG0012345").is_empty
