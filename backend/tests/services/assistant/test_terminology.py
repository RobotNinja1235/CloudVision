"""The product's words for its records stay the product's words.

A Change is a **פעילות** here (plural **פעילויות**), an Incident a **טיקט**, a Problem a
**תקלה** and a Request item a **בקשה**. "שינוי" is an ordinary Hebrew noun for *modification*,
and used as the name of a record type it makes two datasets go by one name in a sentence. The
retired word is still *understood* - a person may type it - and is never *written*.

These tests hold that in four places a regression would come from: the text the application prints,
the text it sends to a model, the reference library it ships, and the source code that produces
either. The last one reads the code itself, so that a new string literal with the old word in it
fails here before it can reach a reader.
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE
from app.services.assistant import generation, record_answers, rendering, terminology
from app.services.assistant.domain import ENTITY_SINGULARS, briefing
from app.services.assistant.evidence import EvidencePackage
from app.services.assistant.outcomes import MESSAGES, partial_message
from app.services.assistant.plans import (
    GroupDimension,
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
)
from app.services.assistant.structured_queries import StructuredFact

REPO = Path(__file__).resolve().parents[4]
ASSISTANT = REPO / "backend" / "app" / "services" / "assistant"
PACK = REPO / "knowledge-packs"

NOW = datetime(2026, 10, 8, 10, 0, tzinfo=UTC)
TABLES = [CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE]


def fact(
    operation: StructuredOperation, value: object, table: str, **extra: object
) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=operation,
        table=table,
        value=value,
        filters=PlanFilters(),
        contributing_count=int(extra.pop("contributing", 3)),  # type: ignore[arg-type]
        **extra,  # type: ignore[arg-type]
    )


ROW = {
    "sys_id": "a" * 32,
    "number": "CHG0012345",
    "short_description": "חידוש Certificate",
    "state": 3,
    "planned_start": "2026-09-01T09:00:00+00:00",
    "planned_end": "2026-09-01T10:00:00+00:00",
    "actual_start": "2026-09-01T09:05:00+00:00",
    "actual_end": "2026-09-01T09:50:00+00:00",
    "service": "SSO",
    "team": "Identity",
    "change_type": "חידוש תעודות",
}


class TestTheNormaliser:
    @pytest.mark.parametrize(
        ("written", "expected"),
        [
            ("שינוי CHG0030071 הסתיים", "פעילות CHG0030071 הסתיים"),
            ("השינוי CHG0030071", "הפעילות CHG0030071"),
            ("2 שינויים", "2 פעילויות"),
            ("כמות השינויים", "כמות הפעילויות"),
            ("רשימת השינויים של צוות Data", "רשימת הפעילויות של צוות Data"),
            ("כמה שינויים היו", "כמה פעילויות היו"),
        ],
    )
    def test_the_unambiguous_uses_are_corrected(self, written: str, expected: str) -> None:
        assert terminology.normalize(written) == expected

    @pytest.mark.parametrize(
        "sentence", ["שינוי תצורה בנתב", "אין שינוי בנתונים", "בוצע שינוי קטן"]
    )
    def test_a_modification_is_left_alone(self, sentence: str) -> None:
        assert terminology.normalize(sentence) == sentence

    def test_the_detector_sees_every_inflection(self) -> None:
        for word in ("שינוי", "שינויים", "השינויים", "בשינוי", "לשינויי"):
            assert terminology.uses_retired_word(
                f"נא לטפל ב{word} האלה" if word[0] != "ב" else word
            )

    def test_the_detector_ignores_the_verb(self) -> None:
        assert not terminology.uses_retired_word("הגדרות הרשת השתנו אתמול")


class TestWhatTheApplicationPrints:
    def test_every_dataset_has_its_product_noun(self) -> None:
        assert rendering.TABLE_NOUNS[CHANGE_TABLE] == "פעילויות"
        assert ENTITY_SINGULARS[CHANGE_TABLE] == "פעילות"
        assert rendering.TABLE_NOUNS[INCIDENT_TABLE] == "טיקטים"
        assert rendering.TABLE_NOUNS[PROBLEM_TABLE] == "תקלות"

    @pytest.mark.parametrize("table", TABLES)
    @pytest.mark.parametrize("count", [0, 1, 7])
    def test_a_count_never_uses_the_retired_word(self, table: str, count: int) -> None:
        text = rendering.render_fact(
            fact(StructuredOperation.COUNT_RECORDS, count, table, contributing=count)
        )
        assert not terminology.uses_retired_word(text), text

    @pytest.mark.parametrize("table", TABLES)
    def test_a_listing_never_uses_the_retired_word(self, table: str) -> None:
        text = rendering.render_fact(
            fact(StructuredOperation.LIST_RECORDS, [ROW, ROW], table, contributing=25)
        )
        assert not terminology.uses_retired_word(text), text

    @pytest.mark.parametrize("table", TABLES)
    def test_a_breakdown_never_uses_the_retired_word(self, table: str) -> None:
        text = rendering.render_fact(
            fact(
                StructuredOperation.GROUP_COUNT,
                {"Data": 4, "Network": 2},
                table,
                unit=str(GroupDimension.TEAM),
                contributing=6,
            )
        )
        assert not terminology.uses_retired_word(text), text

    def test_a_record_card_never_uses_the_retired_word(self) -> None:
        for state in (-5, -3, -2, -1, 3, 4, None):
            text = rendering.render_record({**ROW, "state": state}, CHANGE_TABLE)
            assert not terminology.uses_retired_word(text), text

    @pytest.mark.parametrize(
        "question",
        ["האם CHG0012345 בוצעה בהצלחה?", "מי ביצע את CHG0012345?", "מתי הסתיימה CHG0012345?"],
    )
    @pytest.mark.parametrize("state", [-5, -3, -2, -1, 3, 4])
    def test_an_outcome_answer_never_uses_the_retired_word(self, question: str, state: int) -> None:
        answer = record_answers.assess(
            {**ROW, "state": state}, CHANGE_TABLE, question, now=NOW, timezone="Asia/Jerusalem"
        )
        assert not terminology.uses_retired_word("\n".join(answer.lines())), answer.lines()

    def test_no_fixed_message_uses_the_retired_word(self) -> None:
        messages = [*MESSAGES.values(), *(partial_message(status) for status in MESSAGES)]
        for message in messages:
            assert not terminology.uses_retired_word(message), message


class TestWhatTheModelIsTold:
    def test_the_prompt_names_the_term_and_forbids_the_old_one(self) -> None:
        prompt = generation.build_prompt(
            "מה קרה?",
            EvidencePackage(),
            QuestionPlan(route=Route.SEMANTIC, question="מה קרה?", normalized_question="מה קרה?"),
        )
        assert 'רשומת Change נקראת "פעילות"' in prompt
        forbidding = 'אף פעם לא "שינוי" או\n"שינויים"'
        assert forbidding in prompt
        # The retired word appears once, in the sentence that forbids it, and nowhere else.
        assert not terminology.uses_retired_word(prompt.replace(forbidding, ""))

    @pytest.mark.parametrize("tables", [[CHANGE_TABLE], TABLES])
    def test_the_handbook_names_each_record_by_its_product_noun(self, tables: list[str]) -> None:
        text = briefing(tables, include_states=True, include_fields=True)
        stripped = text.replace('"שינוי" או\n"שינויים"', "").replace('"שינוי" ו"שינויים"', "")
        assert "פעילות" in text
        assert not terminology.uses_retired_word(stripped), text


class TestTheReferenceLibrary:
    def test_no_article_uses_the_retired_word(self) -> None:
        offenders = []
        for path in sorted(PACK.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            if terminology.uses_retired_word(text):
                offenders.append(path.relative_to(PACK).as_posix())
        assert offenders == []

    def test_no_manifest_entry_uses_the_retired_word(self) -> None:
        for manifest in sorted(PACK.rglob("manifest.json")):
            text = json.dumps(json.loads(manifest.read_text(encoding="utf-8")), ensure_ascii=False)
            assert not terminology.uses_retired_word(text), manifest

    def test_the_glossary_is_in_the_library(self) -> None:
        text = (PACK / "cloud-technologies" / "cloudvision" / "terminology.md").read_text("utf-8")
        for needed in ("פעילות", "פעילויות", "טיקט", "תקלה", "בקשה", "CHG"):
            assert needed in text


#: Files that name the retired word on purpose: the recognised-input tables and the rule that
#: forbids it. Nothing else under the assistant may contain it in a string it can print.
_RECOGNISES_THE_OLD_WORD = {
    "domain.py",  # the words a person may type; the handbook sentence that forbids it
    "vocabulary.py",  # "מהות השינוי" - a phrase a person may type to group by activity nature
    "terminology.py",  # the rule itself
}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
    return ids


class TestTheSourceCode:
    def test_no_string_the_assistant_can_print_contains_the_retired_word(self) -> None:
        offenders: list[str] = []
        for path in sorted(ASSISTANT.glob("*.py")):
            if path.name in _RECOGNISES_THE_OLD_WORD:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = _docstring_nodes(tree)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docstrings
                    and terminology.uses_retired_word(node.value)
                ):
                    offenders.append(f"{path.name}:{node.lineno}: {node.value[:60]!r}")
        assert offenders == []

    def test_the_files_that_may_name_it_still_exist(self) -> None:
        for name in _RECOGNISES_THE_OLD_WORD:
            assert (ASSISTANT / name).is_file()
