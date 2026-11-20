"""The reconciliation policy: what each table is, how it is identified, what changed on purpose.

Read from ``config/reconcile_policy.toml`` (or any file with the same shape). Nothing is decided in
code that a reviewer cannot read there: a table's class, its identity, the technical columns
and why, a renamed / moved / retired column and where its meaning went, and the relations to check.
A table or column the policy does not mention is reported as ``UNMAPPED`` - never silently skipped.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.paths import REPO_ROOT

POLICY_PATH = REPO_ROOT / "config" / "reconcile_policy.toml"

CLASS_BUSINESS_SOURCE = "business_source"
CLASS_DERIVED = "derived"
CLASS_TECHNICAL = "technical"
CLASS_SEARCH_CACHE = "search_cache"
CLASS_OTHER_SOURCE = "other_source"
CLASS_APPLICATION = "application"
CLASSES = (
    CLASS_BUSINESS_SOURCE,
    CLASS_DERIVED,
    CLASS_TECHNICAL,
    CLASS_SEARCH_CACHE,
    CLASS_OTHER_SOURCE,
    CLASS_APPLICATION,
)

#: Column statuses a policy may declare (the rest are found by comparing the two structures).
STATUSES = (
    "RENAMED",
    "MOVED_TO_JSON_OR_ATTRIBUTE",
    "SPLIT",
    "MERGED",
    "DERIVED_REPLACEMENT",
    "INTENTIONALLY_RETIRED",
    "NEW_FIELD",
)


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class TablePolicy:
    name: str
    table_class: str
    identity: tuple[str, ...] = ()
    #: Business time columns that are a *version* of the source row (used to explain a difference).
    version_columns: tuple[str, ...] = ()
    #: column -> reason it is technical and excluded from value comparison.
    technical_columns: dict[str, str] = field(default_factory=dict)
    #: Keys the registry/contract knows inside a JSON column: ``{column: [keys]}``.
    json_keys: dict[str, tuple[str, ...]] = field(default_factory=dict)
    renamed_to: str | None = None
    note: str = ""


@dataclass(frozen=True)
class ColumnPolicy:
    table: str
    column: str
    status: str
    maps_to: str | None = None
    replaced_by: str | None = None
    source: str | None = None
    note: str = ""


@dataclass(frozen=True)
class Relation:
    name: str
    child: str
    child_columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]


@dataclass(frozen=True)
class Policy:
    version: int
    tables: dict[str, TablePolicy]
    columns: dict[tuple[str, str], ColumnPolicy]
    relations: tuple[Relation, ...]
    digest: str

    def table(self, name: str) -> TablePolicy | None:
        return self.tables.get(name)

    def column(self, table: str, column: str) -> ColumnPolicy | None:
        return self.columns.get((table, column))


def load_policy(path: Path | None = None) -> Policy:
    target = path or POLICY_PATH
    raw_bytes = target.read_bytes()
    raw: dict[str, Any] = tomllib.loads(raw_bytes.decode("utf-8"))
    tables: dict[str, TablePolicy] = {}
    for name, item in (raw.get("tables") or {}).items():
        table_class = item.get("class")
        if table_class not in CLASSES:
            raise PolicyError(f"table {name}: class {table_class!r} is not one of {CLASSES}")
        tables[name] = TablePolicy(
            name=name,
            table_class=table_class,
            identity=tuple(item.get("identity") or ()),
            version_columns=tuple(item.get("version_columns") or ()),
            technical_columns=dict(item.get("technical_columns") or {}),
            json_keys={k: tuple(v) for k, v in (item.get("json_keys") or {}).items()},
            renamed_to=item.get("renamed_to"),
            note=str(item.get("note") or ""),
        )
    columns: dict[tuple[str, str], ColumnPolicy] = {}
    for dotted, item in (raw.get("columns") or {}).items():
        table, _, column = dotted.partition(".")
        status = item.get("status")
        if status not in STATUSES:
            raise PolicyError(f"column {dotted}: status {status!r} is not one of {STATUSES}")
        if status == "INTENTIONALLY_RETIRED" and not (item.get("replaced_by") or item.get("note")):
            raise PolicyError(f"column {dotted}: a retired column says where its meaning went")
        columns[(table, column)] = ColumnPolicy(
            table=table,
            column=column,
            status=status,
            maps_to=item.get("maps_to"),
            replaced_by=item.get("replaced_by"),
            source=item.get("source"),
            note=str(item.get("note") or ""),
        )
    relations = tuple(
        Relation(
            name=item["name"],
            child=item["child"],
            child_columns=tuple(item["child_columns"]),
            parent=item["parent"],
            parent_columns=tuple(item["parent_columns"]),
        )
        for item in raw.get("relations") or []
    )
    return Policy(
        version=int(raw.get("version", 1)),
        tables=tables,
        columns=columns,
        relations=relations,
        digest=hashlib.sha256(raw_bytes).hexdigest(),
    )
