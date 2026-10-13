"""Which evidence a sentence stands on, and what happens to a sentence that stands on none.

The measurement is lexical, so the tests say what it can and cannot do: a faithful paraphrase that
shares the vocabulary stands on its evidence, a sentence about something the passage never mentions
does not, and a sentence that says what the evidence lacks is exempt, because it is *meant* to be
unsupported by it. Evidence written in English cannot be compared word by word with a Hebrew answer,
and that is "cannot verify", never "unsupported".
"""

from __future__ import annotations

from app.services.assistant import support
from app.services.assistant.evidence import SEMANTIC, EvidencePackage, RecordEvidence


def record(evidence_id: str, text: str, *, kind: str = "general_knowledge") -> RecordEvidence:
    return RecordEvidence(
        evidence_id=evidence_id,
        evidence_type=SEMANTIC,
        source_kind=kind,
        source_table="knowledge_document",
        source_identity=f"k/{evidence_id}",
        title="כותרת",
        excerpts=[f"Section: א\n{text}"],
    )


REDIS = record(
    "S1",
    "פינוי מתרחש רק כשהזיכרון מגיע לתקרת maxmemory. אז Redis מוחק מפתחות לפי המדיניות "
    "maxmemory-policy. ברירת המחדל noeviction אינה מוחקת דבר.",
)
RDB = record("S2", "RDB שומר תמונת מצב של כל הנתונים במרווחי זמן.")


def package(*records: RecordEvidence) -> EvidencePackage:
    out = EvidencePackage()
    out.records.extend(records)
    return out


class TestContentWords:
    def test_inflections_of_one_word_meet(self) -> None:
        assert support.content_words("מפתחות") & support.content_words("מפתח")

    def test_a_prefix_does_not_make_a_different_word(self) -> None:
        assert support.content_words("ברדיס") & support.content_words("רדיס")

    def test_grammar_words_carry_no_meaning(self) -> None:
        assert support.content_words("של את על הוא היא") == set()

    def test_an_identifier_is_also_its_parts(self) -> None:
        words = support.content_words("maxmemory-policy")
        assert "maxmemory" in words and "policy" in words

    def test_a_short_number_is_kept(self) -> None:
        assert "5" in support.content_words("נמצאו 5 טיקטים")


class TestAttribution:
    def test_a_sentence_that_stands_on_the_evidence_gets_its_marker(self) -> None:
        result = support.attribute(
            "Redis מוחק מפתחות לפי המדיניות maxmemory-policy.", package(REDIS)
        )
        assert result.answer == "Redis מוחק מפתחות לפי המדיניות maxmemory-policy [S1]."
        assert result.marked == 1 and not result.dropped

    def test_the_marker_goes_beside_the_claim_it_supports(self) -> None:
        answer = "פינוי מתרחש כשהזיכרון מגיע לתקרת maxmemory. RDB שומר תמונת מצב של הנתונים."
        result = support.attribute(answer, package(REDIS, RDB))
        first, second = result.answer.split(". ", 1)
        assert first.endswith("[S1]") and "[S2]" in second

    def test_a_marker_the_model_wrote_is_kept_as_it_is(self) -> None:
        result = support.attribute(
            "פינוי מתרחש כשהזיכרון מגיע לתקרת maxmemory [S1].", package(REDIS)
        )
        assert result.answer.count("[S1]") == 1 and result.marked == 0

    def test_a_sentence_about_something_else_is_removed(self) -> None:
        answer = "פינוי מתרחש כשהזיכרון מגיע לתקרת maxmemory. Memcached מתאים לעומסים אחרים לגמרי."
        result = support.attribute(answer, package(REDIS))
        assert "Memcached" not in result.answer
        assert result.dropped[0][1] == "unsupported_by_evidence"

    def test_a_marker_does_not_make_an_unsupported_sentence_supported(self) -> None:
        result = support.attribute("הענן של AWS זול יותר מכל מתחרה אחר [S1].", package(REDIS))
        assert result.answer == "" and result.dropped

    def test_a_statement_about_what_the_evidence_lacks_stays(self) -> None:
        result = support.attribute(
            "פינוי מתרחש כשהזיכרון מגיע לתקרת maxmemory. הראיות אינן מכסות את נושא האבטחה.",
            package(REDIS),
        )
        assert "הראיות אינן מכסות" in result.answer

    def test_bullets_survive(self) -> None:
        result = support.attribute(
            "- פינוי מתרחש כשהזיכרון מגיע לתקרת maxmemory.\n- RDB שומר תמונת מצב של הנתונים.",
            package(REDIS, RDB),
        )
        lines = result.answer.splitlines()
        assert lines[0].startswith("- ") and lines[1].startswith("- ")

    def test_when_the_model_cited_one_record_only_that_record_is_a_candidate(self) -> None:
        result = support.attribute(
            "RDB שומר תמונת מצב של כל הנתונים.", package(REDIS, RDB), cited=["S1"]
        )
        # Pointing at S1 and describing S2: the sentence stands on nothing it cited.
        assert result.answer == ""

    def test_a_count_restated_in_prose_stands_on_the_fact(self) -> None:
        result = support.attribute(
            "נמצאו 5 טיקטים בשירות Redis בספטמבר.",
            package(),
            fact_texts={"Q1": "נמצאו 5 טיקטים בשירות Redis בטווח חודש ספטמבר 2026"},
        )
        assert result.answer.endswith("[Q1].")

    def test_no_evidence_to_compare_changes_nothing(self) -> None:
        result = support.attribute("כל משפט שהוא.", package())
        assert result.answer == "כל משפט שהוא."


class TestEvidenceInAnotherLanguage:
    english = record("S1", "Redis evicts keys when memory reaches the maxmemory limit.")

    def test_a_hebrew_sentence_cannot_be_checked_and_is_not_removed(self) -> None:
        result = support.attribute("Redis מוחק מפתחות כשהזיכרון מלא.", package(self.english))
        assert result.answer.startswith("Redis מוחק מפתחות") and not result.dropped

    def test_the_only_candidate_gets_the_marker(self) -> None:
        result = support.attribute("Redis מוחק מפתחות כשהזיכרון מלא.", package(self.english))
        assert result.answer.endswith("[S1].")

    def test_two_candidates_get_no_guessed_marker(self) -> None:
        other = record("S2", "Kafka stores messages in partitions.")
        result = support.attribute("Redis מוחק מפתחות כשהזיכרון מלא.", package(self.english, other))
        assert "[S" not in result.answer
