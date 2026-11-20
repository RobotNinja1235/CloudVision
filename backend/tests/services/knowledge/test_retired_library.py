"""The general technology library is gone from the active pack, and stays gone.

The owner's closed-network model already knows what Redis is; teaching it again is a cost and a
risk (an article read as a fact about the company). So on 2026-10-16 the 55 general articles were
retired from the pack, the index and the prompts, and the product's own vocabulary stayed.

What these tests pin is the *pack as shipped*: it holds the vocabulary and nothing else, it names
every retired key in its manifest so an import retires them from a database that already has them,
the ledger a human reads says the same thing, and nothing in the application hard-codes a key that
is gone. The database half (stale chunks are not retrieved before the index is rebuilt) is in
``tests/schema/search/test_retired_library.py``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.services.knowledge.exceptions import KnowledgePackError
from app.services.knowledge.handoff_catalog import validate_catalog
from app.services.knowledge.pack import read_pack

ROOT = Path(__file__).resolve().parents[4]
PACKS = ROOT / "knowledge-packs"
PACK = PACKS / "cloud-technologies"
MANIFEST = json.loads((PACK / "manifest.json").read_text(encoding="utf-8"))
RETIRED = tuple(MANIFEST["retired"])
VOCABULARY = "cloudvision/terminology"


class TestThePackAsShipped:
    def test_it_holds_the_products_vocabulary_and_nothing_else(self) -> None:
        pack = read_pack(PACK)

        assert [document.canonical_key for document in pack.documents] == [VOCABULARY]

    def test_it_retires_every_general_article(self) -> None:
        assert len(RETIRED) == 55
        assert len(set(RETIRED)) == len(RETIRED)
        assert VOCABULARY not in RETIRED
        assert read_pack(PACK).retired_keys == RETIRED

    def test_no_article_file_is_left_behind(self) -> None:
        files = sorted(
            path.relative_to(PACK).as_posix()
            for path in PACK.rglob("*")
            if path.is_file() and path.name != "manifest.json"
        )

        assert files == ["cloudvision/terminology.md"]

    def test_the_version_moved_with_the_retirement(self) -> None:
        assert MANIFEST["pack_version"] == "2026.10.16"
        assert MANIFEST["prepared_at"] == "2026-10-16"

    def test_an_old_build_cannot_bring_one_back_beside_its_retirement(self, tmp_path: Path) -> None:
        """A pack that both carries a key and retires it is a broken pack, not a restoration."""
        (tmp_path / "a.md").write_text("# Redis\n\ntext\n", encoding="utf-8")
        (tmp_path / "manifest.json").write_text(
            json.dumps(
                {
                    "pack_id": "cloud-technologies",
                    "pack_version": "9",
                    "prepared_at": "2026-10-16",
                    "documents": [
                        {
                            "key": RETIRED[0],
                            "path": "a.md",
                            "title": "Redis",
                            "technology": "Redis",
                            "license": "CC0-1.0",
                        }
                    ],
                    "retired": [RETIRED[0]],
                }
            ),
            encoding="utf-8",
        )

        with pytest.raises(KnowledgePackError, match="both imported and retired"):
            read_pack(tmp_path)


class TestTheLedgerAHumanReads:
    LEDGER = (PACKS / "RETIRED.md").read_text(encoding="utf-8")

    def test_it_lists_every_retired_key_once(self) -> None:
        for key in RETIRED:
            assert self.LEDGER.count(f"`{key}`") == 1, key

    def test_it_lists_nothing_that_was_not_retired(self) -> None:
        listed = set(re.findall(r"`([a-z0-9-]+/[a-z0-9-]+)`", self.LEDGER))

        # The vocabulary is named too - as what stayed.
        assert listed - {VOCABULARY} == set(RETIRED)

    def test_it_says_the_model_s_own_knowledge_was_not_touched(self) -> None:
        assert "אינו נוגע בידע המובנה במשקולות המודל" in self.LEDGER

    def test_it_says_the_count_it_lists(self) -> None:
        assert f"({len(RETIRED)})" in self.LEDGER

    def test_it_says_what_stayed(self) -> None:
        assert "cloudvision/terminology" in self.LEDGER


class TestTheCatalogStillRoutes:
    def test_it_validates_and_has_one_importable_pack(self) -> None:
        catalog = validate_catalog()

        importable = [i for i in catalog["items"] if i["runtime_use"] == "importable"]
        assert [i["id"] for i in importable] == ["general-technical-reference"]
        assert importable[0]["version"] == MANIFEST["pack_version"]

    def test_the_ledger_and_the_guide_are_in_it_as_authoring_only(self) -> None:
        by_id = {i["id"]: i for i in validate_catalog()["items"]}

        assert by_id["retired-ledger"]["runtime_use"] == "authoring_only"
        assert by_id["ai-knowledge-guide"]["runtime_use"] == "authoring_only"


class TestNothingHardCodesWhatIsGone:
    def test_no_application_file_names_a_retired_key(self) -> None:
        """A prompt, a route or a registry that still named an article would ask for one that is
        not there - or, worse, find an old copy of it."""
        offenders: list[str] = []
        for root in (ROOT / "backend" / "app", ROOT / "frontend" / "src"):
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix not in {".py", ".ts", ".tsx", ".json"}:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                offenders.extend(
                    f"{path.relative_to(ROOT).as_posix()}: {key}" for key in RETIRED if key in text
                )

        assert offenders == []
