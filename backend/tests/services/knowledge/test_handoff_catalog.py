"""The navigation catalog must not promote tests or demo data into facts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.knowledge.handoff_catalog import CATALOG, validate_catalog


def test_current_catalog_is_valid_and_has_one_importable_general_pack() -> None:
    catalog = validate_catalog()
    importable = [item for item in catalog["items"] if item["runtime_use"] == "importable"]
    assert [item["id"] for item in importable] == ["general-technical-reference"]
    assert all(
        item["runtime_use"] == "evaluation_only" for item in catalog["items"] if item["demo_only"]
    )


def test_demo_material_cannot_be_imported(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    original = json.loads(CATALOG.read_text(encoding="utf-8"))
    original["items"][-1]["runtime_use"] = "importable"
    path.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(ValueError, match="demo material cannot be importable"):
        validate_catalog(path, root=CATALOG.parent.parent)
