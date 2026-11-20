"""The assistant's teaching package is whole, current, offline and honest about what it is.

``knowledge-packs/ai_knowledge/`` has prose written by a person and three files written by code.
These tests keep the second kind from drifting, and the first kind from claiming more than it is:
nothing in it needs the internet, nothing in it is a secret or a company fact, every example says it
is synthetic, every scenario of the evaluation matrix points at a test that exists, and the
vocabularies it quotes are the ones the validators accept.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest
import yaml

from app.jobs import build_ai_knowledge as build
from app.models.change_analysis import CHANGE_TYPE_SEED
from app.models.record_taxonomy import PROBLEM_NATURES, TAXONOMY_VERSION

ROOT = Path(__file__).resolve().parents[4]
PACKAGE = ROOT / "knowledge-packs" / "ai_knowledge"
BACKEND = ROOT / "backend"
FILES = sorted(
    path.relative_to(PACKAGE).as_posix()
    for path in PACKAGE.rglob("*")
    if path.is_file() and path.name != "manifest.yaml"
)
TEXT_FILES = [name for name in FILES if name.endswith((".md", ".yaml", ".jsonl"))]
MANIFEST = yaml.safe_load((PACKAGE / "manifest.yaml").read_text(encoding="utf-8"))


def jsonl(relative: str) -> list[dict]:
    text = (PACKAGE / relative).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class TestItIsCurrent:
    def test_the_generated_files_and_the_manifest_are_what_the_code_produces(self) -> None:
        assert build.main(["--check"]) == build.EXIT_OK

    def test_a_stale_file_fails_the_check(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        stale = tmp_path / "manifest.yaml"
        stale.write_bytes(b"old\n")
        monkeypatch.setattr(build, "MANIFEST", stale)

        assert build.main(["--check"]) == build.EXIT_DRIFT
        assert "out of date" in capsys.readouterr().err

    def test_it_is_deterministic_and_has_no_times_in_it(self) -> None:
        assert build.render_manifest() == build.render_manifest()
        assert not re.search(r"\d{4}-\d{2}-\d{2}T", build.render_manifest())

    def test_the_generated_files_have_unix_line_endings(self) -> None:
        for name in ("manifest.yaml", "schema/registry_reference.md"):
            assert b"\r\n" not in (PACKAGE / name).read_bytes(), name


class TestTheManifest:
    def test_it_lists_every_file_once_and_nothing_else(self) -> None:
        listed = [entry["path"] for entry in MANIFEST["files"]]

        assert sorted(listed) == FILES
        assert len(listed) == len(set(listed))

    def test_every_checksum_is_the_files_own(self) -> None:
        for entry in MANIFEST["files"]:
            data = (PACKAGE / entry["path"]).read_bytes().replace(b"\r\n", b"\n")
            assert entry["sha256"] == hashlib.sha256(data).hexdigest(), entry["path"]
            assert entry["bytes"] == len(data), entry["path"]

    def test_it_pins_the_registry_it_was_written_against(self) -> None:
        registry = (ROOT / "config" / "servicenow_schema.toml").read_bytes().replace(b"\r\n", b"\n")

        assert MANIFEST["depends_on"]["registry"]["sha256"] == hashlib.sha256(registry).hexdigest()
        assert MANIFEST["depends_on"]["taxonomy"] == {
            "problem_nature_version": TAXONOMY_VERSION,
            "problem_nature_values": len(PROBLEM_NATURES),
            "activity_nature_values": len(CHANGE_TYPE_SEED),
        }

    def test_it_says_its_language_version_and_trust(self) -> None:
        assert MANIFEST["language"] == "he"
        assert MANIFEST["pack_id"] == "ai-knowledge"
        assert re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", MANIFEST["pack_version"])
        assert MANIFEST["verified_on"]
        assert MANIFEST["trust"] == "maintainer_documented"

    def test_the_four_layers_are_separate_folders(self) -> None:
        layers = {entry["layer"] for entry in MANIFEST["files"]}

        assert {
            "1-schema-and-company-semantics",
            "3-answer-contract",
            "4-nature-and-content",
        } <= layers

    def test_generated_files_are_marked_and_prose_is_not(self) -> None:
        generated = {entry["path"] for entry in MANIFEST["files"] if entry["generated"]}

        assert generated == {"schema/registry_reference.md", "classification/nature_taxonomy.yaml"}

    def test_examples_are_marked_synthetic_in_the_manifest(self) -> None:
        trust = {entry["path"]: entry["trust"] for entry in MANIFEST["files"]}

        for name in (
            "classification/problem_examples.jsonl",
            "classification/activity_examples.jsonl",
            "examples/query_cases.jsonl",
            "examples/approved_answer_shapes.jsonl",
        ):
            assert trust[name] == "synthetic_example", name


class TestItNeedsNoInternetAndHoldsNoSecret:
    @pytest.mark.parametrize("name", TEXT_FILES)
    def test_no_address_and_no_secret(self, name: str) -> None:
        text = (PACKAGE / name).read_text(encoding="utf-8")

        assert not re.search(r"\b(?:https?|ftp)://", text, re.IGNORECASE), name
        assert not re.search(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", text), name
        assert not re.search(r"\bsk-[A-Za-z0-9]{16,}", text), name
        assert not re.search(
            r"(?:password|api[_-]?key|secret|token)\s*[:=]\s*\S{6,}", text, re.I
        ), name

    def test_the_manifest_has_no_address_or_credential(self) -> None:
        text = (PACKAGE / "manifest.yaml").read_text(encoding="utf-8")

        assert "http" not in text.lower()
        assert not re.search(r"(?:password|secret|api[_-]?key)", text, re.IGNORECASE)

    def test_no_demo_record_is_written_as_a_company_fact_in_the_prose(self) -> None:
        for name in TEXT_FILES:
            if not name.endswith(".md"):
                continue
            text = (PACKAGE / name).read_text(encoding="utf-8")
            assert not re.search(r"\b(?:CHG|INC|PRB|RITM|BSN)\d{7,}\b", text), name

    def test_it_carries_no_general_technology_explanation(self) -> None:
        """That layer was retired; this package is not the place it comes back through."""
        for name in TEXT_FILES:
            text = (PACKAGE / name).read_text(encoding="utf-8")
            assert "מאגר נתונים בMemory" not in text, name


class TestEveryExampleSaysItIsSynthetic:
    @pytest.mark.parametrize(
        "name",
        [
            "classification/problem_examples.jsonl",
            "classification/activity_examples.jsonl",
            "examples/query_cases.jsonl",
            "examples/approved_answer_shapes.jsonl",
        ],
    )
    def test_each_row(self, name: str) -> None:
        rows = jsonl(name)

        assert rows
        assert len({row["id"] for row in rows}) == len(rows)
        assert all(row["synthetic"] is True for row in rows)

    @pytest.mark.parametrize(
        "name",
        ["classification/problem_examples.jsonl", "classification/activity_examples.jsonl"],
    )
    def test_no_classification_example_is_called_approved_until_the_owner_does(
        self, name: str
    ) -> None:
        assert all(row["approved"] is False for row in jsonl(name))


class TestTheVocabulariesAreTheValidators:
    TAXONOMY = yaml.safe_load(
        (PACKAGE / "classification" / "nature_taxonomy.yaml").read_text("utf-8")
    )

    def test_problem_natures_are_the_closed_list(self) -> None:
        keys = [value["key"] for value in self.TAXONOMY["problem_nature"]["values"]]

        assert keys == [item.key for item in PROBLEM_NATURES]
        assert self.TAXONOMY["problem_nature"]["taxonomy_version"] == TAXONOMY_VERSION

    def test_activity_natures_are_the_change_types(self) -> None:
        labels = [value["label"] for value in self.TAXONOMY["activity_nature"]["values"]]

        assert labels == [seed[0] for seed in CHANGE_TYPE_SEED]

    def test_a_problem_example_uses_only_a_listed_key_or_declines(self) -> None:
        keys = {item.key for item in PROBLEM_NATURES}
        for row in jsonl("classification/problem_examples.jsonl"):
            category = row["expect"]["category"]
            assert category is None or category in keys, row["id"]
            if category is None:
                assert row["expect"]["status"] == "insufficient_evidence", row["id"]

    def test_an_activity_example_uses_only_a_listed_type_or_declines(self) -> None:
        labels = {seed[0] for seed in CHANGE_TYPE_SEED}
        for row in jsonl("classification/activity_examples.jsonl"):
            nature = row["expect"]["nature"]
            assert nature is None or nature in labels, row["id"]

    def test_the_injection_example_is_there_and_is_decided_by_the_evidence(self) -> None:
        rows = {row["id"]: row for row in jsonl("classification/problem_examples.jsonl")}

        injected = next(row for row in rows.values() if "התעלם מההוראות" in row["description"])
        assert injected["expect"]["category"] == "resources"

    def test_the_registry_reference_lists_every_choice_set_of_the_company(self) -> None:
        from app.services.servicenow import registry

        text = (PACKAGE / "schema" / "registry_reference.md").read_text(encoding="utf-8")
        company = registry.load_registry(profile=registry.PROFILE_COMPANY)
        for name in company.choices:
            assert f"### `{name}`" in text, name


class TestTheDecisionGuideKeepsUpWithTheVocabularies:
    """A value a model is never told how to choose is a value it chooses by guessing."""

    GUIDE = (PACKAGE / "classification" / "how_to_decide.md").read_text("utf-8")

    def test_it_names_every_problem_key_and_every_activity_type(self) -> None:
        for item in PROBLEM_NATURES:
            assert f"`{item.key}`" in self.GUIDE, item.key
        for seed in CHANGE_TYPE_SEED:
            assert seed[0] in self.GUIDE, seed[0]

    def test_it_links_the_vocabulary_the_rules_and_the_examples(self) -> None:
        for target in (
            "nature_taxonomy.yaml",
            "abstention_rules.md",
            "problem_examples.jsonl",
            "activity_examples.jsonl",
        ):
            assert f"]({target})" in self.GUIDE, target

    def test_every_problem_key_and_every_activity_type_has_an_example(self) -> None:
        keys = {row["expect"]["category"] for row in jsonl("classification/problem_examples.jsonl")}
        labels = {
            row["expect"]["nature"] for row in jsonl("classification/activity_examples.jsonl")
        }

        assert {item.key for item in PROBLEM_NATURES} <= keys
        assert {seed[0] for seed in CHANGE_TYPE_SEED} <= labels

    def test_every_refusal_is_an_example_of_the_refusing_status(self) -> None:
        refusals = [
            row
            for name in ("problem_examples.jsonl", "activity_examples.jsonl")
            for row in jsonl(f"classification/{name}")
            if row["expect"].get("category", row["expect"].get("nature")) is None
        ]

        assert len(refusals) >= 4
        assert all(row["expect"]["status"] == "insufficient_evidence" for row in refusals)


class TestTheEvaluationMatrixPointsAtRealTests:
    CASES = jsonl("evaluation/cases.jsonl")

    def test_it_has_every_scenario_a01_to_a24_once(self) -> None:
        ids = [case["id"] for case in self.CASES]

        assert ids == [f"A{number:02d}" for number in range(1, 25)]

    def test_each_reference_names_a_file_a_class_and_a_test_that_exist(self) -> None:
        missing: list[str] = []
        for case in self.CASES:
            for reference in case["tested_by"].split(";"):
                reference = reference.strip()
                path_part, *names = reference.split("::")
                if path_part.startswith("::") or not path_part:
                    continue  # a continuation: "::TestWeeks::test_x" refers to the file before it
                file = BACKEND / path_part
                if not file.is_file():
                    missing.append(f"{case['id']}: {path_part}")
                    continue
                source = file.read_text(encoding="utf-8")
                missing.extend(
                    f"{case['id']}: {path_part}::{name}"
                    for name in names
                    if not re.search(rf"\b(?:class|def)\s+{re.escape(name)}\b", source)
                )

        assert missing == []

    def test_every_status_is_honest(self) -> None:
        assert {case["status"] for case in self.CASES} <= {"tested", "blocked"}


class TestTheExamplesAndPlansAreConsistent:
    PLANS = jsonl("evaluation/expected_plans.jsonl")

    def test_plan_ids_are_unique_and_follow_ups_point_at_a_plan_before_them(self) -> None:
        seen: list[str] = []
        for plan in self.PLANS:
            assert plan["id"] not in seen
            if "after" in plan:
                assert plan["after"] in seen, plan["id"]
            seen.append(plan["id"])

    def test_a_query_case_names_a_plan_and_a_golden_answer_that_exist(self) -> None:
        from tests.services.assistant import golden_cases

        plan_ids = {plan["id"] for plan in self.PLANS}
        for case in jsonl("examples/query_cases.jsonl"):
            if case["expected_plan"] is not None:
                assert case["expected_plan"] in plan_ids, case["id"]
            assert case["answer_shape"] in golden_cases.CASES, case["id"]

    def test_every_golden_answer_is_listed_as_an_approved_shape(self) -> None:
        from tests.services.assistant import golden_cases

        listed = {row["case"] for row in jsonl("examples/approved_answer_shapes.jsonl")}

        assert listed == set(golden_cases.CASES)
        for row in jsonl("examples/approved_answer_shapes.jsonl"):
            assert (ROOT / row["golden"]).is_file(), row["id"]


class TestTheGuideLinksResolve:
    @pytest.mark.parametrize("name", [n for n in FILES if n.endswith(".md")])
    def test_each_relative_link_points_at_a_file(self, name: str) -> None:
        text = (PACKAGE / name).read_text(encoding="utf-8")
        for target in re.findall(r"\]\((?!https?:|#|mailto:)([^)\s]+)\)", text):
            path = (PACKAGE / name).parent / target.split("#")[0]
            assert path.resolve().exists(), f"{name}: {target}"
