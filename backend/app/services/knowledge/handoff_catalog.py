"""Validate the portable handoff's routing, without publishing any content.

This catalog is a navigation map for operators and development agents. Only the
separate technical pack manifest is importable. Evaluation and demo material
must never become source facts merely because a file exists in this directory.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.services.knowledge.pack import read_pack

CATALOG = Path(__file__).resolve().parents[4] / "knowledge-packs" / "catalog.json"
REQUIRED = frozenset(
    {
        "id",
        "path",
        "type",
        "version",
        "source",
        "approval",
        "updated_at",
        "demo_only",
        "runtime_use",
    }
)
RUNTIME_USES = frozenset({"importable", "authoring_only", "evaluation_only"})


def validate_catalog(path: Path = CATALOG, *, root: Path | None = None) -> dict[str, Any]:
    root = root or path.resolve().parent.parent
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("catalog needs a nonempty items list")
    ids: set[str] = set()
    paths: set[Path] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != REQUIRED:
            raise ValueError("catalog item has missing or unknown fields")
        if any(not str(item[key]).strip() for key in REQUIRED - {"demo_only"}):
            raise ValueError(f"catalog item has an empty field: {item.get('id')}")
        if not isinstance(item["demo_only"], bool) or item["runtime_use"] not in RUNTIME_USES:
            raise ValueError(f"catalog item has an invalid classification: {item['id']}")
        target = (root / item["path"]).resolve()
        if not target.is_relative_to(root) or not target.exists():
            raise ValueError(f"catalog path is missing or outside the repository: {item['id']}")
        if item["id"] in ids or target in paths:
            raise ValueError(f"catalog has duplicate identity or path: {item['id']}")
        ids.add(item["id"])
        paths.add(target)
        if item["demo_only"] and item["runtime_use"] != "evaluation_only":
            raise ValueError(f"demo material cannot be importable: {item['id']}")
        if item["runtime_use"] == "importable":
            if item["type"] != "curated_general_reference" or target.name != "manifest.json":
                raise ValueError(f"only the curated general pack may be imported: {item['id']}")
            read_pack(target.parent)
    if sum(item["runtime_use"] == "importable" for item in items) != 1:
        raise ValueError("catalog must identify exactly one importable pack")
    return raw
