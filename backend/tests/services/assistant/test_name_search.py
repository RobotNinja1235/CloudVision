"""Reading "starts with / ends with / contains" out of a question about records.

The phrase is Hebrew, so it comes in four genders and numbers, takes the relative "ש", glues
the preposition ב onto the first word that follows, and is sometimes negated. Every one of
those is a way a person actually asks, and the owner asked for all of them: "הפעילות
שמתחילה ב...", "הפעילויות שמכילות את...", and "הפעילויות שמכילות ..." without the "את".

What matters beside the words is what is left of the question: the phrase has to come out of
it, or the entity and time parsers read its words as a team, a service or a period nobody
named.
"""

from __future__ import annotations

import pytest

from app.services.assistant import name_search
from app.services.assistant.domain import ENTITY_WORDS
from app.services.assistant.plans import NameMatch, NameMode

NOUNS = tuple(word for words in ENTITY_WORDS.values() for word in words)


def found(question: str) -> name_search.Found:
    return name_search.extract(question, record_nouns=NOUNS)


def match(mode: NameMode, term: str, *, negate: bool = False) -> NameMatch:
    return NameMatch(mode=mode, term=term, negate=negate)


class TestTheWordsTheOwnerAskedFor:
    def test_an_activity_that_starts_with(self) -> None:
        result = found("אני רוצה שתמצא לי את הפעילות שמתחילה בהחלפת צומת")
        assert result.matches == (match(NameMode.STARTS, "החלפת צומת"),)
        assert result.remaining == "אני רוצה שתמצא לי את הפעילות"

    def test_activities_that_contain_with_the_article(self) -> None:
        result = found("אני רוצה שתמצא לי את הפעילויות שמכילות את החלפת צומת")
        assert result.matches == (match(NameMode.CONTAINS, "החלפת צומת"),)
        assert result.remaining == "אני רוצה שתמצא לי את הפעילויות"

    def test_the_same_without_the_article(self) -> None:
        result = found("אני רוצה שתמצא לי את הפעילויות שמכילות החלפת צומת")
        assert result.matches == (match(NameMode.CONTAINS, "החלפת צומת"),)
        assert result.remaining == "אני רוצה שתמצא לי את הפעילויות"


class TestEveryGenderAndNumber:
    @pytest.mark.parametrize(
        "verb",
        ["מתחיל", "מתחילה", "מתחילים", "מתחילות", "שמתחיל", "שמתחילה", "שמתחילים", "שמתחילות"],
    )
    def test_starts(self, verb: str) -> None:
        result = found(f"הפעילויות {verb} בבדיקת מעבר")
        assert result.matches == (match(NameMode.STARTS, "בדיקת מעבר"),)

    @pytest.mark.parametrize(
        "verb",
        [
            "נגמר",
            "נגמרת",
            "נגמרים",
            "נגמרות",
            "מסתיים",
            "מסתיימת",
            "מסתיימים",
            "מסתיימות",
            "שנגמרת",
            "שמסתיימות",
        ],
    )
    def test_ends(self, verb: str) -> None:
        result = found(f"הטיקטים {verb} ב-DNS")
        assert result.matches == (match(NameMode.ENDS, "DNS"),)

    @pytest.mark.parametrize(
        "verb", ["מכיל", "מכילה", "מכילים", "מכילות", "שמכיל", "שמכילה", "שמכילים", "שמכילות"]
    )
    def test_contains(self, verb: str) -> None:
        result = found(f"התקלות {verb} את Redis")
        assert result.matches == (match(NameMode.CONTAINS, "Redis"),)

    @pytest.mark.parametrize("verb", ["שכולל", "שכוללת", "שכוללים", "שכוללות"])
    def test_includes_is_read_only_as_a_relative(self, verb: str) -> None:
        assert found(f"הבקשות {verb} Redis").matches == (match(NameMode.CONTAINS, "Redis"),)

    def test_including_on_its_own_is_not_a_search(self) -> None:
        """ "הצג את הפעילויות כולל התיאור" asks for more detail, not for names."""
        result = found("הצג את הפעילויות כולל התיאור")
        assert result.matches == ()
        assert result.remaining == "הצג את הפעילויות כולל התיאור"


class TestThePrepositionIsNotPartOfTheName:
    def test_the_attached_bet_is_taken_off(self) -> None:
        assert found("פעילויות שמתחילות בהחלפה").matches[0].term == "החלפה"

    def test_a_name_that_begins_with_bet_keeps_its_own(self) -> None:
        assert found("פעילויות שמתחילות בבדיקה").matches[0].term == "בדיקה"

    def test_a_latin_name_after_a_hyphen(self) -> None:
        assert found("פעילויות שמתחילות ב-Kafka").matches[0].term == "Kafka"

    def test_the_words_that_say_what_the_words_are(self) -> None:
        assert found("פעילויות שמתחילות במילה בדיקה").matches[0].term == "בדיקה"
        assert found("פעילויות שמכילות את הביטוי החלפת צומת").matches[0].term == "החלפת צומת"
        assert found("פעילויות שמכילות את המילה צומת").matches[0].term == "צומת"


class TestWhereTheWordsEnd:
    def test_a_quotation_is_the_words(self) -> None:
        result = found("פעילויות שמכילות 'מעבר בין אזורים' בצוות Software")
        assert result.matches == (match(NameMode.CONTAINS, "מעבר בין אזורים"),)
        assert result.remaining == "פעילויות בצוות Software"

    def test_a_quotation_after_the_preposition(self) -> None:
        result = found('פעילויות שמתחילות ב"בדיקת מעבר"')
        assert result.matches == (match(NameMode.STARTS, "בדיקת מעבר"),)

    @pytest.mark.parametrize(
        ("question", "kept"),
        [
            ("פעילויות שמכילות החלפת צומת בצוות Software", "פעילויות בצוות Software"),
            ("פעילויות שמכילות החלפת צומת של צוות Software", "פעילויות של צוות Software"),
            ("פעילויות שמכילות החלפת צומת בשירות Compute", "פעילויות בשירות Compute"),
            ("פעילויות שמכילות החלפת צומת בשבוע האחרון", "פעילויות בשבוע האחרון"),
            ("פעילויות שמכילות החלפת צומת השבוע", "פעילויות השבוע"),
            ("פעילויות שמכילות החלפת צומת היום", "פעילויות היום"),
            ("פעילויות שמכילות החלפת צומת ב-7 הימים האחרונים", "פעילויות ב-7 הימים האחרונים"),
            ("פעילויות שמכילות החלפת צומת בחודש אוגוסט", "פעילויות בחודש אוגוסט"),
            ("תקלות שמכילות החלפת צומת הפתוחות", "תקלות הפתוחות"),
        ],
    )
    def test_the_question_moves_on_to_a_team_a_service_or_a_period(
        self, question: str, kept: str
    ) -> None:
        result = found(question)
        assert result.matches == (match(NameMode.CONTAINS, "החלפת צומת"),)
        assert result.remaining == kept

    @pytest.mark.parametrize(
        ("question", "mode", "term", "remaining"),
        [
            (
                "הפעילות ששמה העברת שירות חיפוש לאזור חדש",
                NameMode.EQUALS,
                "העברת שירות חיפוש לאזור חדש",
                "הפעילות",
            ),
            ("פעילויות שמתחילות בהעברת שירות", NameMode.STARTS, "העברת שירות", "פעילויות"),
            ("פעילויות שמכילות את שירות תורים", NameMode.CONTAINS, "שירות תורים", "פעילויות"),
            ("פעילויות שנגמרות בהוספת צוות", NameMode.ENDS, "הוספת צוות", "פעילויות"),
            ("פעילויות שמתחילות בעדכון לקוח חדש", NameMode.STARTS, "עדכון לקוח חדש", "פעילויות"),
        ],
    )
    def test_a_team_or_a_service_word_inside_the_name_stays_in_the_name(
        self, question: str, mode: NameMode, term: str, remaining: str
    ) -> None:
        """ "העברת שירות" is how many activities are called. The bare word is not a clause."""
        result = found(question)
        assert result.matches == (match(mode, term),)
        assert result.remaining == remaining

    def test_the_name_ends_where_the_team_is_introduced_even_when_it_has_such_a_word(self) -> None:
        result = found("פעילויות שמתחילות בהעברת שירות של צוות Software")
        assert result.matches == (match(NameMode.STARTS, "העברת שירות"),)
        assert result.remaining == "פעילויות של צוות Software"

    def test_the_closing_question_mark_is_not_part_of_the_name(self) -> None:
        assert found("אילו פעילויות מכילות החלפת צומת?").matches[0].term == "החלפת צומת"

    def test_two_phrases_in_one_question(self) -> None:
        result = found("פעילויות שמתחילות בבדיקה ונגמרות ב-DNS")
        assert result.matches == (
            match(NameMode.STARTS, "בדיקה"),
            match(NameMode.ENDS, "DNS"),
        )
        assert result.remaining == "פעילויות"


class TestNegation:
    @pytest.mark.parametrize(
        "phrase",
        ["שלא מכילות", "שאינן מכילות", "לא מכילות", "שאינם מכילים", "אינה מכילה"],
    )
    def test_not_containing(self, phrase: str) -> None:
        result = found(f"תקלות {phrase} Redis")
        assert result.matches == (match(NameMode.CONTAINS, "Redis", negate=True),)
        assert result.remaining == "תקלות"

    def test_not_starting(self) -> None:
        result = found("טיקטים שאינם מתחילים ב-DNS")
        assert result.matches == (match(NameMode.STARTS, "DNS", negate=True),)


class TestEqualsAndNamed:
    def test_called(self) -> None:
        assert found("הפעילות שנקראת החלפת צומת").matches == (match(NameMode.EQUALS, "החלפת צומת"),)

    def test_whose_name_is(self) -> None:
        assert found("הפעילות ששמה החלפת צומת").matches == (match(NameMode.EQUALS, "החלפת צומת"),)
        assert found("הפעילות ששמה הוא החלפת צומת").matches == (
            match(NameMode.EQUALS, "החלפת צומת"),
        )

    def test_in_the_name_of_is_a_name_only_after_a_kind_of_record(self) -> None:
        assert found("הפעילות בשם החלפת צומת").matches == (match(NameMode.EQUALS, "החלפת צומת"),)
        assert found("הצוות בשם Data").matches == ()

    def test_in_their_name(self) -> None:
        assert found("הפעילויות שיש בשמן החלפה").matches == (match(NameMode.CONTAINS, "החלפה"),)
        assert found("הפעילויות שבשמן מופיע Redis").matches == (match(NameMode.CONTAINS, "Redis"),)


class TestEnglish:
    def test_starts_with(self) -> None:
        result = found("find the activities that start with Node replacement")
        assert result.matches == (match(NameMode.STARTS, "Node replacement"),)

    def test_does_not_end_with(self) -> None:
        result = found("tickets that don't end with DNS")
        assert result.matches == (match(NameMode.ENDS, "DNS", negate=True),)


class TestNothingToFind:
    @pytest.mark.parametrize(
        "question",
        [
            "כמה פעילויות היו השבוע?",
            "אילו תקלות פתוחות כרגע?",
            "סכם לי את הפעילויות של צוות Software",
            "מה מצב הטיקטים של הלקוחות?",
            "מה זה Kubernetes?",
        ],
    )
    def test_a_question_that_says_nothing_about_names(self, question: str) -> None:
        result = found(question)
        assert result.matches == ()
        assert result.remaining == question

    def test_a_verb_with_no_words_after_it_is_not_a_search(self) -> None:
        assert found("הפעילויות שמתחילות").matches == ()
