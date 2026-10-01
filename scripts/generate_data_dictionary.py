"""Generate `docs/DATA_DICTIONARY.md` from the SQLAlchemy metadata.

Generated rather than hand-written so it cannot drift from the schema. Run
after any model change:

    backend/.venv/Scripts/python scripts/generate_data_dictionary.py

Ownership and prose descriptions live in this file; everything structural
(columns, types, nullability, keys, constraints, indexes) is read from the
models themselves.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

import app.models  # noqa: F401  - registers every model
from app.db.base import Base
from app.models import CHANGE_DERIVED_COLUMNS
from app.models.servicenow import SERVICENOW_MIRROR_TABLES
from sqlalchemy.dialects import postgresql

POSTGRES_DIALECT = postgresql.dialect()

OUTPUT = REPO_ROOT / "docs" / "DATA_DICTIONARY.md"
DISCOVERY = REPO_ROOT / "docs" / "servicenow" / "discovery.json"

OWNERSHIP: dict[str, str] = {
    **{table: "ServiceNow mirror" for table in SERVICENOW_MIRROR_TABLES},
    "change_state_history": "CloudVision derived",
    "change_classifications": "CloudVision derived",
    "change_type_values": "CloudVision lookup",
    "sync_runs": "CloudVision metadata",
    "sync_state": "CloudVision metadata",
    "source_imports": "CloudVision metadata",
    "source_records": "CloudVision metadata",
    "whatsapp_messages": "WhatsApp source",
    "whatsapp_message_occurrences": "WhatsApp provenance",
    "conversation_groups": "CloudVision derived",
    "conversation_group_messages": "CloudVision derived",
    "message_record_links": "CloudVision correlation",
    "people": "CloudVision local",
    "org_units": "CloudVision local",
    "teams": "CloudVision local",
    "team_memberships": "CloudVision local",
    "org_relationships": "CloudVision local",
    # The cloud knowledge graph. The catalogue itself is a ServiceNow mirror
    # (registered above with the other four); everything here is CloudVision's
    # own knowledge attached to it.
    "customers": "CloudVision local",
    "customer_systems": "CloudVision local",
    "customer_system_services": "CloudVision local",
    "cloud_service_dependencies": "CloudVision local",
    "cloud_service_knowledge": "CloudVision local",
    "dci_sites": "Grafana source (local model)",
    "dci_links": "Grafana source (local model)",
    "dci_observations": "Grafana source (local model)",
    # Bookkeeping for the derived search corpus: how many times each company
    # document's authoritative inputs have changed.
    "company_search_revisions": "CloudVision metadata",
    # Carried in from a prepared pack rather than observed here. Kept in its own
    # ownership class because the distinction between "what this company runs"
    # and "how the technology works" is the point of the whole subsystem.
    "knowledge_imports": "CloudVision metadata",
    "knowledge_documents": "Offline knowledge",
    # What people decided on the coordination board; never written to ServiceNow.
    "activity_approval_events": "CloudVision local",
}

PURPOSE: dict[str, str] = {
    "cmdb_ci_service": (
        "Mirror of the ServiceNow `cmdb_ci_service` table: the authoritative "
        "catalogue of the company's cloud services. CloudVision reads it and "
        "never writes it, and every piece of local knowledge below attaches to "
        "its `sys_id`. `assignment_group` is the owning cloud team, stored as "
        "the group's display name."
    ),
    "customers": "A customer or project the cloud serves. CloudVision-owned.",
    "customer_systems": (
        "An application or platform a customer runs on the cloud. Belongs to "
        "exactly one customer; names are unique within that customer."
    ),
    "customer_system_services": (
        "Which cloud services a customer system consumes. The many-to-many that "
        "answers who is affected when a service is. `service_id` references the "
        "mirrored `cmdb_ci_service`."
    ),
    "cloud_service_dependencies": (
        "One mirrored service requiring another, directional. Self-edges and "
        "duplicate directed pairs are refused. The edge is CloudVision's; both "
        "endpoints are ServiceNow's."
    ),
    "cloud_service_knowledge": (
        "The company's own knowledge about running one of its services - "
        "purpose, internal description, customer usage, operations, "
        "architecture and support. One profile per service."
    ),
    "problem": "Mirror of the ServiceNow `problem` table: reported operational problems and outages.",
    "change_request": (
        "Mirror of the ServiceNow `change_request` table: planned operational change "
        "activities. Also carries CloudVision's derived timing and classification columns."
    ),
    "incident": "Mirror of the ServiceNow `incident` table: customer tickets.",
    "sc_req_item": "Mirror of the ServiceNow `sc_req_item` table: customer requested items.",
    "change_state_history": (
        "Every observed state transition of a change. Makes actual start/end reconstructable, "
        "which a latest-row mirror alone cannot do."
    ),
    "change_classifications": (
        "AI/rule classifications of a change with confidence, evidence and model version. "
        "Kept out of the mirror so classifications can be re-run and compared."
    ),
    "change_type_values": (
        "Allowed values for `db_change_type`, with English and Hebrew display labels."
    ),
    "sync_runs": "One execution of an import or synchronisation job, with its counters.",
    "sync_state": "Persisted per-source, per-table synchronisation watermark.",
    "source_imports": "One manually supplied import: a WhatsApp export or the historical load.",
    "source_records": (
        "Table-scoped cross-source identity index. Identity only - the mirrors own the facts."
    ),
    "whatsapp_messages": "One canonical logical WhatsApp message, identified by fingerprint.",
    "whatsapp_message_occurrences": (
        "Evidence that a canonical message appeared in one specific import."
    ),
    "conversation_groups": "One deterministic conversation window inside one import, identified by import, algorithm version and gap.",
    "conversation_group_messages": "Membership of one message occurrence in a conversation group. Occurrence-based, so a repeated canonical message keeps both positions.",
    "message_record_links": (
        "Link between one canonical WhatsApp message and one source record. "
        "One row per pair; multiple signals accumulate in `evidence`."
    ),
    "people": "One human. Reused across every role they hold.",
    "org_units": "A department or organisational unit, nested via `parent_unit_id`.",
    "teams": "A cloud team, optionally owned by an organisational unit.",
    "team_memberships": "A person's role in a team, bounded in time.",
    "org_relationships": "A person's relationship to an organisational unit, bounded in time.",
    "dci_sites": "A data centre.",
    "dci_links": "One DCI circuit between two sites.",
    "dci_observations": "A timestamped status reading for one link.",
    "company_search_revisions": (
        "The authoritative revision of one company-knowledge search document. "
        "Advanced inside the same transaction as any write that changes what the "
        "document says, which is how the index knows work is owed after a process "
        "dies between a commit and its refresh. `source_table` names the document "
        "identity - `cloud_service_profile`, `customer_profile`, "
        "`customer_system_profile` - not a physical table."
    ),
    "knowledge_imports": (
        "One run of `python -m app.jobs.knowledge_import`, successful or not. "
        "`manifest_hash` is what makes re-importing the same pack a no-op, and a "
        "failed row is what explains why documents an operator expected are absent."
    ),
    "knowledge_documents": (
        "One version of one general-reference document, carried in from a local "
        "pack. `canonical_key` identifies the document across versions; a partial "
        "unique index guarantees at most one version per key has `is_current`. "
        "Superseded and retired versions keep their rows, because an answer that "
        "cited one has to stay checkable. This is reference material about "
        "technologies - never a fact about this deployment."
    ),
    "activity_approval_events": (
        "What the coordination meeting approved: one row per approval or withdrawal of "
        "an approval of a Change, never updated or deleted - the latest row for a Change "
        "is its current state. Keyed by the Change's `sys_id` with no foreign key, so a "
        "re-import of the mirror neither blocks nor erases it; each approval stores the "
        "planned window it was given for, so a later reschedule is visible."
    ),
}


def discovery_field_map() -> dict[str, dict[str, str]]:
    """internal table -> {internal column: logical CloudVision name}."""
    if not DISCOVERY.exists():
        return {}
    payload = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    mapping: dict[str, dict[str, str]] = {}
    for table in payload["tables"].values():
        name = table.get("internal_name")
        if not name:
            continue
        mapping[name] = {
            field["internal_name"]: logical
            for logical, field in table["fields"].items()
            if field.get("internal_name")
        }
    return mapping


def render() -> str:
    logical_names = discovery_field_map()
    lines: list[str] = [
        "# CloudVision Data Dictionary",
        "",
        "Generated from the SQLAlchemy models by",
        "`scripts/generate_data_dictionary.py`. Do not edit by hand - change the",
        "models and regenerate.",
        "",
        "For the design reasoning behind these tables see",
        "[`DATABASE_MODEL.md`](DATABASE_MODEL.md).",
        "",
        "## Ownership legend",
        "",
        "| Ownership | Meaning |",
        "|---|---|",
        "| ServiceNow mirror | Table and column names are validated ServiceNow internal names. Read-only source facts. |",
        "| WhatsApp source | Canonical facts parsed from a WhatsApp export. |",
        "| WhatsApp provenance | Which import a message was seen in. |",
        "| Grafana source (local model) | Shape for Grafana-derived DCI data. |",
        "| CloudVision derived | Calculated by CloudVision. |",
        "| CloudVision correlation | Inferred relationships between sources. |",
        "| CloudVision local | Data CloudVision owns outright, such as the org chart. |",
        "| CloudVision metadata | Import and synchronisation bookkeeping. |",
        (
            "| Offline knowledge | General reference material about technologies, "
            "carried in from a prepared local pack. Explains how something works; "
            "never states what this company runs. |"
        ),
        "",
        "Columns ending in `_db` are **always** CloudVision-derived, never source facts.",
        "",
        "## Tables",
        "",
    ]

    for name in sorted(Base.metadata.tables):
        table = Base.metadata.tables[name]
        ownership = OWNERSHIP.get(name, "CloudVision local")
        is_mirror = name in SERVICENOW_MIRROR_TABLES

        lines += [f"### `{name}`", ""]
        lines.append(f"**Ownership:** {ownership}")
        lines.append("")
        if name in PURPOSE:
            lines += [PURPOSE[name], ""]

        pk = [c.name for c in table.primary_key.columns]
        lines.append(f"**Primary key:** {', '.join(f'`{c}`' for c in pk) or 'none'}")
        lines.append("")

        header = "| Column | Type | Null | Origin |"
        separator = "|---|---|---|---|"
        if is_mirror:
            header = "| Column | Type | Null | Origin | CloudVision logical name |"
            separator = "|---|---|---|---|---|"
        lines += [header, separator]

        for column in table.columns:
            derived = column.name in CHANGE_DERIVED_COLUMNS
            if is_mirror:
                origin = "CloudVision derived" if derived else "ServiceNow source field"
            else:
                origin = ownership
            nullable = "yes" if column.nullable else "no"
            # Compile against PostgreSQL so the dictionary shows the real
            # column type (TIMESTAMP WITH TIME ZONE, INTERVAL) rather than the
            # generic SQLAlchemy name.
            column_type = column.type.compile(dialect=POSTGRES_DIALECT)
            cells = [f"`{column.name}`", column_type, nullable, origin]
            if is_mirror:
                logical = (
                    "-"
                    if derived
                    else logical_names.get(name, {}).get(column.name, "-")
                )
                cells.append(logical)
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

        uniques = [
            c for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"
        ]
        if uniques:
            lines.append("**Unique constraints:**")
            lines.append("")
            for constraint in uniques:
                cols = ", ".join(f"`{c.name}`" for c in constraint.columns)
                lines.append(f"- `{constraint.name}` on {cols}")
            lines.append("")

        checks = sorted(
            (c for c in table.constraints if c.__class__.__name__ == "CheckConstraint"),
            key=lambda c: c.name or "",
        )
        if checks:
            lines.append("**Check constraints:**")
            lines.append("")
            for constraint in checks:
                lines.append(f"- `{constraint.name}`: `{constraint.sqltext}`")
            lines.append("")

        if table.indexes:
            lines.append("**Indexes:**")
            lines.append("")
            for index in sorted(table.indexes, key=lambda i: i.name or ""):
                cols = ", ".join(f"`{c.name}`" for c in index.columns)
                unique = " (unique)" if index.unique else ""
                lines.append(f"- `{index.name}` on {cols}{unique}")
            lines.append("")

        foreign_keys = sorted(
            (f"`{fk.parent.name}` -> `{fk.column.table.name}.{fk.column.name}`")
            for fk in table.foreign_keys
        )
        if foreign_keys:
            lines.append("**Foreign keys:**")
            lines.append("")
            lines += [f"- {fk}" for fk in foreign_keys]
            lines.append("")

    return "\n".join(lines)


def main() -> int:
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    table_count = len(Base.metadata.tables)
    print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)} covering {table_count} tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
