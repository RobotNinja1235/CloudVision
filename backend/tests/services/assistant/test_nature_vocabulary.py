"""The owner's names for the two things that were both called "type".

An activity has a *nature* (מהות הפעילות): maintenance, upgrade, backup and restore,
migration, decommissioning, certificate renewal, incident remediation - CloudVision's
own classification. It also has a *type* (סוג הפעילות): a single coordination
activity, an incident procedure, a burst - ServiceNow's ``u_type``. The assistant can
group by the first and has no column for the second, so the first is what it must
call by its name, and must understand being asked for by it.
"""

from __future__ import annotations

import pytest

from app.services.assistant import vocabulary
from app.services.assistant.plans import GroupDimension
from app.services.assistant.rendering import DIMENSION_NOUNS


class TestAskingForTheNature:
    @pytest.mark.parametrize(
        "question",
        [
            "כמה שינויים לפי מהות הפעילות?",
            "כמה שינויים לפי מהות?",
            "כמה פעילויות לפי מהות השינוי?",
            # The older phrasing is still understood.
            "כמה שינויים לפי סוג?",
            "כמה שינויים לפי סוג השינוי?",
        ],
    )
    def test_each_phrasing_groups_by_the_category(self, question: str) -> None:
        assert vocabulary.group_dimension(question) == (GroupDimension.CHANGE_TYPE, "")

    def test_an_unrelated_dimension_is_still_named_back_rather_than_guessed(self) -> None:
        assert vocabulary.group_dimension("כמה שינויים לפי אזור?") == (None, "אזור")


class TestCallingItByItsName:
    def test_the_answer_says_the_nature_not_the_type(self) -> None:
        assert DIMENSION_NOUNS[GroupDimension.CHANGE_TYPE] == "מהות הפעילות"

    def test_no_other_dimension_took_the_word(self) -> None:
        assert [
            dimension
            for dimension, noun in DIMENSION_NOUNS.items()
            if "מהות" in noun or "סוג" in noun
        ] == [GroupDimension.CHANGE_TYPE]
