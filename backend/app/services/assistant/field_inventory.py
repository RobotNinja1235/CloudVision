"""Complete local-column inventory with explicit assistant coverage decisions.

This describes the *local mirror*, not every field present in a remote source.
ServiceNow discovery may select different physical names per instance. Unknown
source-only and journal-history fields remain a separately reported gap.
"""

from __future__ import annotations

from typing import Any

import app.models  # noqa: F401 - registers every SQLAlchemy table
from app.db.base import Base
from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE
from app.services.assistant.structured_queries import _SEARCH_TEXT_FIELDS
from app.services.servicenow.datasets import DATASET_SPECS
from app.services.servicenow.models import LogicalDataset

MIRROR_DATASETS = {
    CHANGE_TABLE: LogicalDataset.CHANGES,
    INCIDENT_TABLE: LogicalDataset.INCIDENTS,
    PROBLEM_TABLE: LogicalDataset.PROBLEMS,
    REQUEST_ITEM_TABLE: LogicalDataset.REQUEST_ITEMS,
    "cmdb_ci_service": LogicalDataset.SERVICES,
    "sys_user_group": LogicalDataset.USER_GROUPS,
}

# Deliberate document-builder contract, separately guarded by
# tests/services/assistant/test_operational_field_coverage.py.
VECTOR_TEXT_FIELDS = {
    CHANGE_TABLE: {
        "number",
        "short_description",
        "description",
        "business_service",
        "db_change_type",
    },
    INCIDENT_TABLE: {"number", "short_description", "description", "comments", "work_notes"},
    PROBLEM_TABLE: {"number", "short_description", "description", "cause_notes"},
    REQUEST_ITEM_TABLE: {"number", "short_description", "description"},
}


def _family(table: str) -> str:
    if table in MIRROR_DATASETS:
        return "servicenow_mirror"
    if table.startswith(("whatsapp_", "conversation_group", "message_record", "source_import")):
        return "whatsapp_source_or_projection"
    if table.startswith("dci_"):
        return "grafana_dci"
    if table.startswith(("knowledge_", "search_", "company_search")):
        return "knowledge_or_search"
    if table.startswith("ai_"):
        return "assistant_history"
    if table.startswith(("sync_", "activity_child")):
        return "sync_or_child_projection"
    return "other_local_data"


def inventory() -> dict[str, Any]:
    """Every SQLAlchemy table and column, with no silent default to searchable."""
    tables: list[dict[str, Any]] = []
    for name, table in sorted(Base.metadata.tables.items()):
        dataset = MIRROR_DATASETS.get(name)
        specs = (
            {field.logical_name: field for field in DATASET_SPECS[dataset].fields}
            if dataset is not None
            else {}
        )
        sql_text = set(_SEARCH_TEXT_FIELDS.get(name, ()))
        vector_text = VECTOR_TEXT_FIELDS.get(name, set())
        columns: list[dict[str, Any]] = []
        for column in table.columns:
            source = specs.get(column.name)
            sql = column.name in sql_text
            vector = column.name in vector_text
            index_names = sorted(
                index.name or "<unnamed>"
                for index in table.indexes
                if column.name in {part.name for part in index.columns}
            )
            if column.index and not index_names:
                index_names = [f"implicit index on {column.name}"]
            if sql and vector:
                decision = "sql_mention_and_semantic_document"
            elif sql:
                decision = "sql_mention_only"
            elif vector:
                decision = "semantic_document_only"
            elif source:
                decision = "mirrored_typed_filter_display_or_provenance"
            else:
                decision = "not_in_assistant_text_search_by_default"
            columns.append(
                {
                    "name": column.name,
                    "type": str(column.type),
                    "nullable": column.nullable,
                    "primary_key": column.primary_key,
                    "foreign_keys": sorted(str(fk.target_fullname) for fk in column.foreign_keys),
                    "indexed": bool(index_names),
                    "database_indexes": index_names,
                    "source_candidates": list(source.candidates) if source else [],
                    "source_required": source.required if source else False,
                    "source_description": source.description if source else None,
                    "business_meaning": (
                        source.description
                        or column.comment
                        or "not documented; review with source owner"
                        if source
                        else column.comment or "not documented; local schema name only"
                    ),
                    "decision": decision,
                    "sql_mention": sql,
                    "semantic_document": vector,
                    "assistant_retrieval": (
                        "sql_contains_and_active_generation_vector"
                        if sql and vector
                        else "sql_contains"
                        if sql
                        else "active_generation_vector"
                        if vector
                        else "not_in_general_text_retrieval"
                    ),
                    "full_value_access": "current_local_row_by_identity; not a completeness claim",
                    "source_history_completeness": (
                        "latest_entry_only"
                        if name == INCIDENT_TABLE and column.name in {"comments", "work_notes"}
                        else "not_verified_against_remote_source"
                        if dataset is not None
                        else "local_value_only"
                    ),
                    "coverage_note": (
                        "latest Table API journal entry only; historical journal not mirrored"
                        if name == INCIDENT_TABLE and column.name in {"comments", "work_notes"}
                        else None
                    ),
                }
            )
        tables.append(
            {
                "table": name,
                "family": _family(name),
                "source_dataset": dataset.value if dataset else None,
                "columns": columns,
            }
        )
    return {
        "scope": "local_sqlalchemy_schema_not_complete_remote_sources",
        "review_state": "automatic_inventory_requires_business_and_source_review",
        "table_count": len(tables),
        "column_count": sum(len(table["columns"]) for table in tables),
        "tables": tables,
    }
