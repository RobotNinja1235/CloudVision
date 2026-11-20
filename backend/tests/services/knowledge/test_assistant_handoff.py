"""The portable Q&A bundle must never turn demo rows into company facts."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BUNDLE = ROOT / "knowledge-packs" / "assistant-handoff"
EXAMPLES = BUNDLE / "qa" / "examples.jsonl"
MANIFEST = ROOT / "knowledge-packs" / "cloud-technologies" / "manifest.json"
SCOPES = {
    "company_record",
    "structured_mirror",
    "correlated_whatsapp",
    "published_dci",
    "unsupported",
}


def test_handoff_examples_have_a_source_boundary_and_no_demo_claims() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    keys = {document["key"] for document in manifest["documents"]}
    cases = [json.loads(line) for line in EXAMPLES.read_text(encoding="utf-8").splitlines() if line]
    assert len(cases) >= 20
    assert len({case["id"] for case in cases}) == len(cases)
    assert {case["scope"] for case in cases} == SCOPES
    for case in cases:
        assert case["question"].strip()
        assert case["answer_pattern"].strip()
        assert case["must_not"].strip()
        assert case["demo_only"] is False
        # There is no general-reference scope any more (the library was retired on 2026-10-16):
        # an example cannot point at an article, and one that names a key must name a current one.
        assert case["scope"] != "general_reference"
        if "source_key" in case:
            assert case["source_key"] in keys
        # IDs and record values from DEVELOPMENT are not permanent company knowledge.
        assert not re.search(r"\b(?:CHG|INC|PRB|RITM|BSN)\d{7,}\b", case["answer_pattern"])
        assert not re.search(r"\[[SQ]\d+\]", case["answer_pattern"])


def test_handoff_directory_explains_import_vs_evaluation() -> None:
    guide = (BUNDLE / "README.md").read_text(encoding="utf-8")
    rules = (BUNDLE / "source-rules.md").read_text(encoding="utf-8")
    assert "knowledge_import" in guide
    assert "refresh_search_index" in guide
    assert "not imported" in guide.lower() or "not** imported" in guide.lower()
    assert "demo" in rules.lower()
