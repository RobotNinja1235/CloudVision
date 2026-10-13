"""The offline field map must cover every modeled local column."""

from __future__ import annotations

import json
from pathlib import Path

from app.models.servicenow import INCIDENT_TABLE
from app.services.assistant.field_inventory import inventory

INVENTORY = (
    Path(__file__).resolve().parents[4]
    / "knowledge-packs"
    / "assistant-handoff"
    / "schema-inventory.json"
)


def test_checked_in_inventory_matches_all_current_models() -> None:
    current = inventory()
    assert json.loads(INVENTORY.read_text(encoding="utf-8")) == current
    assert current["table_count"] == len(current["tables"])
    assert current["column_count"] == sum(len(table["columns"]) for table in current["tables"])


def test_incomplete_journal_history_is_disclosed_per_column() -> None:
    incident = next(table for table in inventory()["tables"] if table["table"] == INCIDENT_TABLE)
    for column in incident["columns"]:
        if column["name"] in {"comments", "work_notes"}:
            assert "historical journal not mirrored" in column["coverage_note"]
