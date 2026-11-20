"""The evaluation dataset is an artefact with rules, checked like code.

A typo in an expectation silently weakens a case, an oracle that writes would damage the
mirror it reads, and a split that quietly mixes cases written before and after a diagnosis
would let a number claim more than it measured. None of that needs a database to check.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from app.services.assistant_eval import dataset
from app.services.assistant_eval.dataset import CATEGORIES, DatasetError

DATASET = Path(__file__).resolve().parents[2] / "ai_eval" / "dataset"
_WRITES = re.compile(
    r"\b(?:insert|update|delete|drop|alter|truncate|create|grant|revoke|copy)\b", re.IGNORECASE
)


@pytest.fixture(scope="module")
def cases() -> list[dataset.Case]:
    return dataset.load_dataset(DATASET)


def test_every_case_has_its_own_id(cases: list[dataset.Case]) -> None:
    ids = [case.id for case in cases]
    assert len(ids) == len(set(ids))


def test_all_four_splits_exist(cases: list[dataset.Case]) -> None:
    assert set(Counter(case.split for case in cases)) == {"dev", "heldout", "fresh", "final"}


@pytest.mark.parametrize("split", ["dev", "heldout", "fresh", "final"])
def test_every_category_is_measured_in_every_split(cases: list[dataset.Case], split: str) -> None:
    """A split that lacks a category cannot say anything about it."""
    present = {case.category for case in cases if case.split == split}

    assert present == set(CATEGORIES)


@pytest.mark.parametrize("split", ["fresh", "final"])
def test_a_split_written_after_a_diagnosis_is_a_file_of_its_own(
    cases: list[dataset.Case], split: str
) -> None:
    """They were written after an earlier split had been read; nothing else may live in them."""
    files = {case.source_file for case in cases if case.split == split}

    assert files == {f"{split}.jsonl"}
    assert {case.split for case in cases if case.source_file == f"{split}.jsonl"} == {split}


def test_the_final_split_shares_no_record_with_the_others(cases: list[dataset.Case]) -> None:
    """A generalisation claim cannot stand on records an earlier split already asked about."""
    pattern = re.compile(r"\b(?:CHG|INC|PRB|RITM)\d{5,8}\b")

    def numbers(split: str) -> set[str]:
        return {
            number
            for case in cases
            if case.split == split
            for turn in case.turns
            for number in pattern.findall(turn.question + str(turn.expect))
        }

    earlier = numbers("dev") | numbers("heldout") | numbers("fresh")
    assert numbers("final")
    assert not numbers("final") & earlier


def test_an_oracle_reads_and_never_writes(cases: list[dataset.Case]) -> None:
    for case in cases:
        for turn in case.turns:
            for key in ("numeric", "oracle_numbers", "oracle_text"):
                if key in turn.expect:
                    sql = turn.expect[key]["sql"]
                    assert not _WRITES.search(sql), f"{case.id}: {key} writes"
                    assert ";" not in sql.strip().rstrip(";"), (
                        f"{case.id}: {key} is not one statement"
                    )


def test_the_weights_cover_every_category() -> None:
    assert set(dataset.CATEGORY_WEIGHTS) == set(CATEGORIES)


def test_select_filters_by_split_and_category(cases: list[dataset.Case]) -> None:
    chosen = dataset.select(cases, split="fresh", categories=["numeric"])

    assert chosen
    assert {case.split for case in chosen} == {"fresh"}
    assert {case.category for case in chosen} == {"numeric"}


def test_fingerprint_identifies_the_selected_cases_and_expectations(
    cases: list[dataset.Case],
) -> None:
    selected = cases[:2]
    original = dataset.fingerprint(selected)
    assert len(original) == 64
    assert original == dataset.fingerprint(selected)
    assert original != dataset.fingerprint(list(reversed(selected)))
    revised_turn = replace(selected[0].turns[0], question=selected[0].turns[0].question + "?")
    revised_case = replace(selected[0], turns=(revised_turn, *selected[0].turns[1:]))
    assert original != dataset.fingerprint([revised_case, selected[1]])


class TestAMalformedCaseIsRefusedAtLoad:
    def test_an_unknown_split(self) -> None:
        with pytest.raises(DatasetError, match="split"):
            dataset.parse_case(
                {"id": "X", "split": "later", "category": "numeric", "turns": [{"q": "?"}]}
            )

    def test_an_unknown_expectation_key(self) -> None:
        with pytest.raises(DatasetError, match="unknown expectation"):
            dataset.parse_case(
                {
                    "id": "X",
                    "split": "dev",
                    "category": "numeric",
                    "turns": [{"q": "כמה?", "expect": {"claim": []}}],
                }
            )

    def test_an_oracle_that_is_not_a_select(self) -> None:
        with pytest.raises(DatasetError, match="SELECT"):
            dataset.parse_case(
                {
                    "id": "X",
                    "split": "dev",
                    "category": "numeric",
                    "turns": [
                        {"q": "כמה?", "expect": {"numeric": {"sql": "DELETE FROM incident"}}}
                    ],
                }
            )

    def test_a_pattern_that_does_not_compile(self) -> None:
        with pytest.raises(DatasetError, match="not a valid pattern"):
            dataset.parse_case(
                {
                    "id": "X",
                    "split": "dev",
                    "category": "numeric",
                    "turns": [{"q": "?", "expect": {"none": ["("]}}],
                }
            )

    def test_a_case_with_no_turns(self) -> None:
        with pytest.raises(DatasetError, match="at least one turn"):
            dataset.parse_case({"id": "X", "split": "dev", "category": "numeric", "turns": []})


class TestCasesAboutTheRetiredLibrary:
    """131 of the original cases asked what a general technology article said (or expected one to be
    cited). The library was retired on 2026-10-16; those cases stay as history and are not run by
    default, because scoring them would report the retirement as the assistant failing."""

    def test_the_library_categories_are_retired_by_definition(
        self, cases: list[dataset.Case]
    ) -> None:
        library = [case for case in cases if case.category in dataset.LIBRARY_CATEGORIES]

        assert library
        assert all(case.retired for case in library)

    def test_a_case_that_expects_a_withdrawn_article_to_be_cited_is_retired(
        self, cases: list[dataset.Case]
    ) -> None:
        gone = dataset.retired_keys()
        assert len(gone) == 55

        for case in cases:
            names_one = any(
                key in json.dumps(turn.expect, ensure_ascii=False)
                for turn in case.turns
                for key in gone
            )
            if names_one:
                assert case.retired, case.id

    def test_a_case_about_the_company_is_not_retired(self, cases: list[dataset.Case]) -> None:
        company = [case for case in cases if case.category in {"numeric", "incidents", "requests"}]

        assert company
        assert not any(case.retired for case in company)

    def test_an_unknown_product_is_still_answerable_and_so_is_not_retired_by_category(
        self, cases: list[dataset.Case]
    ) -> None:
        unknown = [case for case in cases if case.category == "unknown_product"]

        assert unknown
        assert any(not case.retired for case in unknown)

    def test_selection_keeps_them_unless_asked_not_to(self, cases: list[dataset.Case]) -> None:
        everything = dataset.select(cases)
        current = dataset.select(cases, include_retired=False)

        assert len(everything) == len(cases)
        assert 0 < len(current) < len(cases)
        assert not any(case.retired for case in current)
        assert {case.id for case in everything} - {case.id for case in current} == {
            case.id for case in cases if case.retired
        }

    def test_a_missing_manifest_retires_nothing_by_key(self, tmp_path: Path) -> None:
        assert dataset.retired_keys(tmp_path / "nowhere.json") == frozenset()

    def test_the_command_says_how_many_it_skipped(self, capsys: pytest.CaptureFixture[str]) -> None:
        from app.jobs import ai_evaluate

        code = ai_evaluate.main(["--list"])

        captured = capsys.readouterr()
        assert code == ai_evaluate.EXIT_OK
        assert "skipped" in captured.err and "retired on 2026-10-16" in captured.err
        assert "GD-01" not in captured.out
