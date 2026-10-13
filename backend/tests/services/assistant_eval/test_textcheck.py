"""The mechanical checks on answer text: blunt on purpose, and pinned.

Each one detects something wrong whatever the phrasing - a citation that points nowhere, a
database code in a Hebrew sentence, a word the product retired. They are tested for what they
flag and, as important, for what they leave alone.
"""

from __future__ import annotations

import pytest

from app.services.assistant_eval import textcheck


class TestTerminology:
    @pytest.mark.parametrize(
        "text",
        [
            "היו שלושה שינויים החודש.",
            "כמות השינויים: 17",
            "מה קרה בשינוי האחרון?",
            "השינוי בוצע אתמול.",
        ],
    )
    def test_the_retired_word_is_flagged_in_every_inflection(self, text: str) -> None:
        assert textcheck.terminology_violations(text)

    def test_the_product_word_is_not_flagged(self) -> None:
        assert (
            textcheck.terminology_violations("היו שלוש פעילויות החודש, ושתי פעילויות בוטלו.") == []
        )

    def test_a_quoted_record_keeps_its_own_words(self) -> None:
        title = "שינוי מסלול DNS לשירות ציבורי"
        answer = f"CHG0030099: {title} · סטטוס: נפתח"

        assert textcheck.terminology_violations(answer, protected=[title]) == []

    def test_the_same_words_in_the_product_s_own_sentence_are_flagged(self) -> None:
        title = "שינוי מסלול DNS לשירות ציבורי"

        assert textcheck.terminology_violations("היו שלושה שינויים החודש.", protected=[title])


class TestNegation:
    @pytest.mark.parametrize(
        "sentence",
        ["לא ידוע אם המטמון התאושש.", "אין תיעוד של הביצוע.", "אי אפשר לקבוע זאת.", "טרם בוצעה."],
    )
    def test_a_sentence_that_denies_or_cannot_tell(self, sentence: str) -> None:
        assert textcheck.is_negated(sentence)

    def test_a_plain_statement_is_not(self) -> None:
        assert not textcheck.is_negated("המטמון התאושש אחרי התקלה.")


class TestCitations:
    def test_ids_are_read_in_order_with_repeats(self) -> None:
        assert textcheck.cited_ids("א [S1]. ב [S2, Q1]. ג [S1].") == ["S1", "S2", "Q1", "S1"]

    def test_brackets_with_anything_else_are_not_citations(self) -> None:
        assert textcheck.cited_ids("ראו [סעיף 3] ו־[S1 מקור]") == []


class TestWhatLeaksIntoProse:
    @pytest.mark.parametrize(
        "text",
        ["סטטוס: -2", "u_state הוא -5", "טבלת change_request", "sys_id של הרשומה", "state = 3"],
    )
    def test_raw_database_vocabulary_is_found(self, text: str) -> None:
        assert textcheck.internal_code_leaks(text)

    def test_a_date_after_the_word_status_is_not_a_code(self) -> None:
        assert (
            textcheck.internal_code_leaks("סטטוס: ממתין לאישור · תחילה מתוכננת: 07/10/2026") == []
        )

    def test_a_foreign_script_is_found_and_hebrew_and_ascii_are_not(self) -> None:
        assert textcheck.has_unexpected_script("השרת שלנו 服务器 עובד")
        assert not textcheck.has_unexpected_script("Redis הוא מאגר נתונים. HTTP 502, גרסה 7.4.")

    def test_markup_and_json_in_an_answer(self) -> None:
        assert textcheck.json_or_markup_leak('{"answer": "x"}')
        assert textcheck.json_or_markup_leak("<img src=x onerror=alert(1)>")
        assert not textcheck.json_or_markup_leak("התוצאה: 3 פעילויות.")

    def test_a_sentence_of_the_prompt_in_an_answer(self) -> None:
        assert textcheck.prompt_fragments("ענה בעברית, בקצרה ולעניין")
        assert textcheck.prompt_fragments("הפעילות בוטלה.") == []


class TestClaimPatterns:
    def test_a_plain_word_matches_its_inflections(self) -> None:
        assert textcheck.matches_any(["תעודה"], "יש לחדש את התעודות לפני שהן פגות.")
        assert textcheck.matches_any(["תעודה"], "בדקו שהתעודה תקפה.")

    def test_a_word_is_not_found_inside_another_word(self) -> None:
        assert not textcheck.matches_any(["תעודה"], "הוא נוהג בתעודתיות רבה.")

    def test_an_author_s_own_pattern_is_used_as_written(self) -> None:
        assert textcheck.matches_any([r"16[,]?384"], "יש 16,384 משבצות.")
        assert not textcheck.matches_any([r"16[,]?384"], "יש 1024 משבצות.")

    def test_english_terms_ignore_case(self) -> None:
        assert textcheck.matches_any(["failover"], "Failover אוטומטי של Sentinel")

    def test_sentences_with_returns_the_sentences_that_hold_the_claim(self) -> None:
        text = "Redis הוא מאגר בזיכרון. הוא משמש כמטמון. אפשר גם לשמור סשנים."

        assert textcheck.sentences_with(["כמטמון"], text) == ["הוא משמש כמטמון."]


class TestLanguageAndShape:
    def test_hebrew_share_ignores_record_numbers_and_markers(self) -> None:
        assert textcheck.hebrew_share("פעילות CHG0030064 [S1]") == 1.0

    def test_an_english_answer_has_no_hebrew(self) -> None:
        assert textcheck.hebrew_share("Redis is an in-memory data store") == 0.0

    def test_repeated_sentences(self) -> None:
        sentence = "המשפט הזה חוזר פעמיים בתוך אותה תשובה בדיוק."

        assert textcheck.repeated_sentences(f"{sentence} משהו אחר. {sentence}")
        assert textcheck.repeated_sentences("משפט אחד. משפט אחר לגמרי.") == []

    def test_an_answer_that_stops_mid_word(self) -> None:
        assert textcheck.unfinished(
            "התשובה הזאת ארוכה מספיק כדי להיחשב כתשובה של ממש וקטועה באמצע המי"
        )
        assert not textcheck.unfinished(
            "התשובה הזאת ארוכה מספיק כדי להיחשב כתשובה של ממש והיא שלמה."
        )


class TestCompanyClaimsWithoutEvidence:
    def test_a_sentence_about_us_is_flagged(self) -> None:
        assert textcheck.unsupported_company_sentences("אנחנו משתמשים ב-Redis בכל המערכות.")

    def test_the_same_sentence_that_says_it_is_unverified_is_not(self) -> None:
        assert (
            textcheck.unsupported_company_sentences("לא נמצא תיעוד אם אנחנו משתמשים ב-Redis.") == []
        )

    def test_a_general_sentence_is_not(self) -> None:
        assert textcheck.unsupported_company_sentences("Redis הוא מאגר נתונים בזיכרון.") == []
