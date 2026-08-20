"""Record-like token extraction.

Extraction is generous; resolution is strict. So what these tests pin is not
"is this a real record" - only the database can answer that - but that the
extractor offers the right *strings*, and in particular that it does not
manufacture references out of substrings.
"""

from __future__ import annotations

import pytest

from app.services.whatsapp_correlation.candidates import (
    Candidates,
    extract_candidates,
    merge,
)

CHANGE = "CHG0012345"
SYS_ID = "287ebd7da9fe198100f92cc8d1d2154e"


def numbers(body: str) -> tuple[str, ...]:
    return extract_candidates(body).numbers


def sys_ids(body: str) -> tuple[str, ...]:
    return extract_candidates(body).sys_ids


class TestRecordNumbers:
    def test_a_plain_reference_is_extracted(self) -> None:
        assert numbers(f"{CHANGE} is now in Implement") == (CHANGE,)

    @pytest.mark.parametrize(
        "body",
        [
            f"closing {CHANGE}.",
            f"({CHANGE})",
            f"see {CHANGE}, thanks",
            f"{CHANGE}",
            f"[{CHANGE}] done",
            f"ticket:{CHANGE}",
        ],
    )
    def test_ordinary_punctuation_is_a_boundary(self, body: str) -> None:
        assert numbers(body) == (CHANGE,)

    def test_lookup_is_case_normalised(self) -> None:
        # People type change numbers in lower case constantly. The token is
        # uppercased here and compared against `upper(number)` in SQL.
        assert numbers("closing chg0012345") == (CHANGE,)
        assert numbers("closing Chg0012345") == (CHANGE,)

    def test_a_letter_glued_to_the_front_is_a_different_token(self) -> None:
        # The substring false positive this design exists to prevent: a
        # prefix search would have found CHG0012345 inside XCHG0012345.
        assert numbers(f"X{CHANGE}") == (f"X{CHANGE}",)

    def test_a_digit_glued_to_the_end_is_a_different_token(self) -> None:
        assert numbers(f"{CHANGE}9") == (f"{CHANGE}9",)

    def test_a_hebrew_letter_glued_on_is_not_a_reference(self) -> None:
        # `str.isalnum()` is true for Hebrew, so the boundary check is
        # Unicode-aware. Being conservative costs an occasional missed
        # reference; being permissive would invent them.
        assert numbers(f"שדרוג{CHANGE}") == ()

    def test_a_hebrew_sentence_resolves_a_normally_spaced_reference(self) -> None:
        assert numbers(f"סיימנו את {CHANGE} בהצלחה") == (CHANGE,)

    def test_a_token_without_a_digit_is_not_a_candidate(self) -> None:
        assert numbers("checking the database again") == ()

    def test_a_token_without_a_letter_is_not_a_candidate(self) -> None:
        assert numbers("we saw 1234567 errors") == ()

    def test_short_and_very_long_tokens_are_ignored(self) -> None:
        assert numbers("ab12") == ()
        assert numbers("z" * 20 + "1" * 25) == ()

    def test_no_prefix_is_privileged(self) -> None:
        # A production instance can number records however it likes; an
        # allow-list would stop correlating the moment it did.
        assert numbers("ZQ99001234 needs review") == ("ZQ99001234",)

    def test_underscores_join_a_token_rather_than_splitting_it(self) -> None:
        # So `change_request.do` in a pasted URL offers nothing, and a
        # ServiceNow number - which never contains an underscore - is not
        # reconstructed out of the halves of an identifier.
        assert numbers("see change_request.do for the form") == ()
        assert numbers(f"u_custom_{CHANGE}") == ()

    def test_repeats_are_offered_once(self) -> None:
        assert numbers(f"{CHANGE} and again {CHANGE}") == (CHANGE,)

    def test_several_references_keep_first_appearance_order(self) -> None:
        assert numbers(f"INC0010001 then {CHANGE}") == ("INC0010001", CHANGE)


class TestSysIds:
    def test_a_bare_sys_id_is_extracted(self) -> None:
        assert sys_ids(f"record {SYS_ID}") == (SYS_ID,)

    def test_a_copied_servicenow_url_yields_the_sys_id(self) -> None:
        body = f"https://example.service-now.com/change_request.do?sys_id={SYS_ID}&x=1"

        assert SYS_ID in sys_ids(body)

    def test_a_sys_id_is_not_also_offered_as_a_record_number(self) -> None:
        # No ServiceNow number has that shape, so trying it as one would add
        # a guaranteed miss to the unresolved count for every copied URL.
        assert SYS_ID.upper() not in numbers(f"record {SYS_ID}")

    def test_case_is_normalised_downwards(self) -> None:
        assert sys_ids(f"record {SYS_ID.upper()}") == (SYS_ID,)

    def test_a_thirty_one_character_hex_string_is_not_a_sys_id(self) -> None:
        assert sys_ids(SYS_ID[:-1]) == ()

    def test_a_non_hex_thirty_two_character_token_is_not_a_sys_id(self) -> None:
        token = "z" + SYS_ID[1:]

        assert sys_ids(token) == ()
        assert numbers(token) == (token.upper(),)


class TestMerging:
    def test_candidate_sets_union_without_duplicates(self) -> None:
        merged = merge(
            extract_candidates(f"{CHANGE} started"),
            extract_candidates(f"{CHANGE} and {SYS_ID}"),
        )

        assert merged.numbers == (CHANGE,)
        assert merged.sys_ids == (SYS_ID,)

    def test_an_empty_set_is_falsy(self) -> None:
        assert not Candidates()
        assert not extract_candidates("just talking")
        assert extract_candidates(CHANGE)
