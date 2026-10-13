"""Making the words of a question comparable without changing what they say.

Special characters are written as ``chr(...)`` of an integer code point on purpose: an escape
sequence for an invisible or look-alike character is the first thing an editor, a formatter or
a tool that rewrites files will turn into the character itself, and a test whose input has
silently become something else tests nothing.
"""

from __future__ import annotations

import pytest

from app.services.textnorm import (
    name_key,
    normalize_question,
    strip_hebrew_prefix,
    without_leading_conjunction,
)

MAQAF = chr(0x05BE)
RLM = chr(0x200F)
LRM = chr(0x200E)
ZWSP = chr(0x200B)
NBSP = chr(0x00A0)
EN_DASH = chr(0x2013)
CURLY_OPEN = chr(0x201C)
CURLY_CLOSE = chr(0x201D)
GERSHAYIM = chr(0x05F4)
GERESH = chr(0x05F3)
NIQQUD_PATAH = chr(0x05B7)


class TestNormalizeQuestion:
    def test_the_maqaf_is_a_hyphen(self) -> None:
        assert normalize_question(f"מה זה ב{MAQAF}Redis?") == "מה זה ב-Redis?"

    def test_every_dash_is_the_ascii_hyphen(self) -> None:
        assert normalize_question(f"mongo{EN_DASH}db") == "mongo-db"

    def test_invisible_controls_are_removed(self) -> None:
        assert normalize_question(f"{RLM}Redis{LRM}{ZWSP} פועל") == "Redis פועל"

    def test_no_break_spaces_and_runs_of_whitespace_collapse(self) -> None:
        assert normalize_question(f"  כמה{NBSP}{NBSP}טיקטים \n היו  ") == "כמה טיקטים היו"

    def test_quotation_marks_become_ascii(self) -> None:
        assert normalize_question(f"{CURLY_OPEN}Redis{CURLY_CLOSE}") == '"Redis"'
        assert normalize_question(f"סה{GERSHAYIM}כ") == 'סה"כ'
        assert normalize_question(f"נג{GERESH}ינקס") == "נג'ינקס"

    def test_vowel_points_are_removed(self) -> None:
        assert normalize_question(f"ש{NIQQUD_PATAH}לום") == "שלום"

    def test_meaningful_punctuation_survives(self) -> None:
        assert normalize_question("כמה פעילויות היו ב-CHG0012345/6?") == (
            "כמה פעילויות היו ב-CHG0012345/6?"
        )

    def test_it_is_idempotent(self) -> None:
        once = normalize_question(f"{RLM}מה  זה ב{MAQAF}Redis{ZWSP}?")
        assert normalize_question(once) == once

    def test_the_original_is_not_the_working_copy(self) -> None:
        original = f"מה זה ב{MAQAF}Redis?"
        normalize_question(original)
        assert MAQAF in original


class TestNameKey:
    @pytest.mark.parametrize(
        "spelling", ["Mongo DB", "mongo-db", "MONGODB", f"Mongo{MAQAF}DB", "mongo_db"]
    )
    def test_spellings_of_one_name_are_one_key(self, spelling: str) -> None:
        assert name_key(spelling) == "mongodb"

    def test_open_id_connect(self) -> None:
        assert name_key("Open ID Connect") == name_key("OpenID Connect") == "openidconnect"

    def test_slash_and_dots_fold_away(self) -> None:
        assert name_key("Pub/Sub") == "pubsub"
        assert name_key("S3 API") == "s3api"

    def test_hebrew_names_keep_their_letters(self) -> None:
        assert name_key("רדיס") == "רדיס"
        assert name_key("מונגו דיבי") == "מונגודיבי"

    @pytest.mark.parametrize("value", [None, "", "  ", "---", "!!!"])
    def test_a_name_with_no_letters_or_digits_has_no_key(self, value: str | None) -> None:
        assert name_key(value) == ""


class TestHebrewPrefix:
    def test_a_prefix_is_removed_when_enough_remains(self) -> None:
        assert strip_hebrew_prefix("ברדיס") == "רדיס"
        assert strip_hebrew_prefix("לקפקא") == "קפקא"

    def test_a_two_letter_prefix_goes_before_a_one_letter_prefix(self) -> None:
        assert strip_hebrew_prefix("ומהשרת") == "השרת"

    def test_a_short_word_is_not_stripped_to_nothing(self) -> None:
        assert strip_hebrew_prefix("בית") == "בית"
        assert strip_hebrew_prefix("שם") == "שם"

    def test_a_word_without_a_prefix_is_unchanged(self) -> None:
        assert strip_hebrew_prefix("קפקא") == "קפקא"


class TestLeadingConjunction:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("ואיך משתמשים בו?", "איך משתמשים בו?"),
            ("וכמה מהם היו?", "כמה מהם היו?"),
            ("ומי עשה את זה?", "מי עשה את זה?"),
        ],
    )
    def test_a_vav_before_a_question_word_goes(self, question: str, expected: str) -> None:
        assert without_leading_conjunction(question) == expected

    def test_a_word_that_merely_starts_with_vav_stays(self) -> None:
        assert without_leading_conjunction("ורשה היא עיר") == "ורשה היא עיר"
