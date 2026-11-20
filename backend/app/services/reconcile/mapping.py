"""Which table and which column on the old side is which on the new side.

Every table and every column of both inventories gets exactly one row here, with a status. A name
that is the same is ``SAME_COLUMN``; a difference is explained by the policy
(``RENAMED``, ``MOVED_TO_JSON_OR_ATTRIBUTE``, ``INTENTIONALLY_RETIRED``, ``NEW_FIELD`` ...) or it is
``UNMAPPED`` - an open question, not a footnote. Nothing is left out because its name differs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.reconcile.inventory import ColumnInfo, Inventory, TableInfo
from app.services.reconcile.policy import Policy

SAME_COLUMN = "SAME_COLUMN"
TYPE_CHANGED = "TYPE_CHANGED"
UNMAPPED = "UNMAPPED"
UNMAPPED_NEW = "UNMAPPED_NEW"

TABLE_BOTH = "BOTH"
TABLE_OLD_ONLY = "OLD_ONLY"
TABLE_NEW_ONLY = "NEW_ONLY"
TABLE_RENAMED = "RENAMED"


@dataclass
class TableMap:
    old: str | None
    new: str | None
    status: str
    table_class: str
    note: str = ""
    old_rows: int | None = None
    new_rows: int | None = None


@dataclass
class ColumnMap:
    old_table: str | None
    new_table: str | None
    old_column: str | None
    new_column: str | None
    status: str
    old_type: str | None = None
    new_type: str | None = None
    maps_to: str | None = None
    evidence: str = ""
    consumers: list[str] = field(default_factory=list)
    comparable: bool = True

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


_TEXT_CACHE: dict[Path, list[tuple[str, str]]] = {}


def _texts(root: Path) -> list[tuple[str, str]]:
    if root not in _TEXT_CACHE:
        items: list[tuple[str, str]] = []
        for path in sorted(root.rglob("*.py")):
            if {"__pycache__", "models", "alembic"} & set(path.parts):
                continue
            try:
                items.append(
                    (path.relative_to(root.parent).as_posix(), path.read_text(encoding="utf-8"))
                )
            except OSError:
                continue
        _TEXT_CACHE[root] = items
    return _TEXT_CACHE[root]


def consumers_of(column: str, source_roots: list[Path], limit: int = 5) -> list[str]:
    """The files under ``source_roots`` that mention a column by attribute or quoted name."""
    if len(column) < 4:
        return []
    pattern = re.compile(rf"(\.{re.escape(column)}\b|[\"']{re.escape(column)}[\"'])")
    found: list[str] = []
    for root in source_roots:
        for relative, text in _texts(root):
            if pattern.search(text):
                found.append(relative)
                if len(found) >= limit:
                    return found
    return found


def _same_type(old: ColumnInfo, new: ColumnInfo) -> bool:
    return (old.data_type, old.precision, old.scale) == (new.data_type, new.precision, new.scale)


def map_tables(old: Inventory, new: Inventory, policy: Policy) -> list[TableMap]:
    maps: list[TableMap] = []
    seen_new: set[str] = set()
    for name, table in sorted(old.tables.items()):
        known = policy.table(name)
        table_class = known.table_class if known else "unclassified"
        target = known.renamed_to if known and known.renamed_to else name
        if target in new.tables:
            seen_new.add(target)
            status = TABLE_BOTH if target == name else TABLE_RENAMED
            maps.append(
                TableMap(
                    name,
                    target,
                    status,
                    table_class,
                    known.note if known else "",
                    table.rows,
                    new.tables[target].rows,
                )
            )
        else:
            maps.append(
                TableMap(
                    name,
                    None,
                    TABLE_OLD_ONLY,
                    table_class,
                    known.note if known else "",
                    table.rows,
                    None,
                )
            )
    for name, table in sorted(new.tables.items()):
        if name in seen_new:
            continue
        known = policy.table(name)
        maps.append(
            TableMap(
                None,
                name,
                TABLE_NEW_ONLY,
                known.table_class if known else "unclassified",
                known.note if known else "",
                None,
                table.rows,
            )
        )
    return maps


def map_columns(
    old: Inventory, new: Inventory, tables: list[TableMap], policy: Policy, source_roots: list[Path]
) -> list[ColumnMap]:
    rows: list[ColumnMap] = []
    for pair in tables:
        old_table: TableInfo | None = old.tables.get(pair.old) if pair.old else None
        new_table: TableInfo | None = new.tables.get(pair.new) if pair.new else None
        if old_table is None and new_table is not None:
            for column in new_table.columns:
                declared = policy.column(new_table.name, column.name)
                rows.append(
                    ColumnMap(
                        None,
                        new_table.name,
                        None,
                        column.name,
                        "NEW_FIELD"
                        if (declared or pair.table_class != "unclassified")
                        else UNMAPPED_NEW,
                        None,
                        column.data_type,
                        evidence=(declared.source or declared.note) if declared else "new table",
                        comparable=False,
                    )
                )
            continue
        if old_table is not None and new_table is None:
            for column in old_table.columns:
                rows.append(
                    ColumnMap(
                        old_table.name,
                        None,
                        column.name,
                        None,
                        UNMAPPED,
                        column.data_type,
                        None,
                        evidence="the table does not exist on the new side",
                        comparable=False,
                    )
                )
            continue
        assert old_table is not None and new_table is not None
        covered_new: set[str] = set()
        for column in old_table.columns:
            declared = policy.column(old_table.name, column.name)
            counterpart = new_table.column(column.name)
            if declared and declared.status == "RENAMED" and declared.maps_to:
                target = new_table.column(declared.maps_to)
                status = "RENAMED" if target else UNMAPPED
                if target:
                    covered_new.add(target.name)
                rows.append(
                    ColumnMap(
                        old_table.name,
                        new_table.name,
                        column.name,
                        declared.maps_to,
                        status,
                        column.data_type,
                        target.data_type if target else None,
                        declared.maps_to,
                        evidence=declared.note or "policy",
                        comparable=bool(target),
                    )
                )
            elif declared and declared.status == "MOVED_TO_JSON_OR_ATTRIBUTE":
                holder, _, path = (declared.maps_to or "").partition(".")
                has_holder = new_table.column(holder) is not None
                rows.append(
                    ColumnMap(
                        old_table.name,
                        new_table.name,
                        column.name,
                        holder or None,
                        "MOVED_TO_JSON_OR_ATTRIBUTE" if has_holder else UNMAPPED,
                        column.data_type,
                        "jsonb",
                        maps_to=declared.maps_to,
                        evidence=declared.note or "policy",
                        comparable=has_holder,
                    )
                )
            elif declared and declared.status in (
                "INTENTIONALLY_RETIRED",
                "SPLIT",
                "MERGED",
                "DERIVED_REPLACEMENT",
            ):
                rows.append(
                    ColumnMap(
                        old_table.name,
                        new_table.name,
                        column.name,
                        column.name if counterpart else None,
                        declared.status,
                        column.data_type,
                        counterpart.data_type if counterpart else None,
                        maps_to=declared.replaced_by,
                        evidence=declared.replaced_by or declared.note,
                        comparable=False,
                    )
                )
                if counterpart:
                    covered_new.add(counterpart.name)
            elif counterpart is not None:
                covered_new.add(counterpart.name)
                same = _same_type(column, counterpart)
                rows.append(
                    ColumnMap(
                        old_table.name,
                        new_table.name,
                        column.name,
                        column.name,
                        SAME_COLUMN if same else TYPE_CHANGED,
                        column.data_type,
                        counterpart.data_type,
                        evidence="" if same else "physical type differs: compared without coercion",
                    )
                )
            else:
                rows.append(
                    ColumnMap(
                        old_table.name,
                        new_table.name,
                        column.name,
                        None,
                        UNMAPPED,
                        column.data_type,
                        None,
                        evidence="no counterpart and no policy",
                        comparable=False,
                    )
                )
        for column in new_table.columns:
            if column.name in covered_new:
                continue
            declared = policy.column(new_table.name, column.name)
            rows.append(
                ColumnMap(
                    old_table.name,
                    new_table.name,
                    None,
                    column.name,
                    "NEW_FIELD" if declared and declared.status == "NEW_FIELD" else UNMAPPED_NEW,
                    None,
                    column.data_type,
                    evidence=(declared.source or declared.note) if declared else "no policy",
                    comparable=False,
                )
            )
    for row in rows:
        name = row.old_column or row.new_column
        if name:
            row.consumers = consumers_of(name, source_roots)
    return rows
