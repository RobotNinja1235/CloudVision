"""The structure of one side: every table, view and column, read from the catalogue.

Read-only. Everything a comparison needs to know about a side that is not a row: the physical and
logical type of each column, nullability, default, generated expression, length and precision, the
primary key, unique constraints, foreign keys, check constraints and indexes, and how many rows each
table holds. Nothing here is limited to the tables the registry knows.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import Connection, text


@dataclass
class ColumnInfo:
    name: str
    position: int
    data_type: str
    udt_name: str
    nullable: bool
    default: str | None
    generated: str | None
    char_length: int | None
    precision: int | None
    scale: int | None

    @property
    def logical(self) -> str:
        """The logical family of the type, for deciding how two columns may be compared."""
        kind = self.udt_name
        if kind in ("int2", "int4", "int8", "numeric", "float4", "float8"):
            return "number"
        if kind in ("timestamptz", "timestamp", "date", "time", "timetz"):
            return "time"
        if kind == "interval":
            return "interval"
        if kind in ("jsonb", "json"):
            return "json"
        if kind == "bytea":
            return "bytes"
        if kind == "bool":
            return "boolean"
        if kind.startswith("_"):
            return "array"
        if kind in ("text", "varchar", "bpchar", "name"):
            return "text"
        return kind


@dataclass
class TableInfo:
    name: str
    kind: str  # table | view | matview
    columns: list[ColumnInfo] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    uniques: list[list[str]] = field(default_factory=list)
    foreign_keys: list[dict[str, Any]] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    indexes: list[dict[str, Any]] = field(default_factory=list)
    rows: int | None = None

    def column(self, name: str) -> ColumnInfo | None:
        return next((item for item in self.columns if item.name == name), None)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Inventory:
    schema: str
    tables: dict[str, TableInfo]
    enums: dict[str, list[str]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "tables": {name: table.as_dict() for name, table in self.tables.items()},
            "enums": self.enums,
        }


def read_inventory(
    connection: Connection, schema: str = "public", *, count_rows: bool = True
) -> Inventory:
    tables: dict[str, TableInfo] = {}
    kinds = {"r": "table", "p": "table", "v": "view", "m": "matview"}
    for name, relkind in connection.execute(
        text(
            "SELECT c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :s AND c.relkind IN ('r','p','v','m') ORDER BY c.relname"
        ),
        {"s": schema},
    ):
        tables[name] = TableInfo(name=name, kind=kinds[relkind])
    for row in connection.execute(
        text(
            "SELECT a.attname, a.attnum, format_type(a.atttypid, a.atttypmod), t.typname, "
            "NOT a.attnotnull, pg_get_expr(d.adbin, d.adrelid), a.attgenerated, c.relname, "
            "information_schema._pg_char_max_length(a.atttypid, a.atttypmod), "
            "information_schema._pg_numeric_precision(a.atttypid, a.atttypmod), "
            "information_schema._pg_numeric_scale(a.atttypid, a.atttypmod) "
            "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_type t ON t.oid = a.atttypid "
            "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "WHERE n.nspname = :s AND a.attnum > 0 AND NOT a.attisdropped "
            "AND c.relkind IN ('r','p','v','m') ORDER BY c.relname, a.attnum"
        ),
        {"s": schema},
    ):
        name, position, data_type, udt, nullable, default, generated, table, length, prec, scale = (
            row
        )
        if table in tables:
            tables[table].columns.append(
                ColumnInfo(
                    name,
                    position,
                    data_type,
                    udt,
                    bool(nullable),
                    default,
                    "stored" if generated == "s" else None,
                    length,
                    prec,
                    scale,
                )
            )
    for table, contype, columns, definition in connection.execute(
        text(
            "SELECT c.relname, con.contype, "
            "(SELECT array_agg(a.attname ORDER BY k.ord) "
            " FROM unnest(con.conkey) WITH ORDINALITY k(attnum, ord) "
            " JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum), "
            "pg_get_constraintdef(con.oid) "
            "FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :s "
            "AND con.contype IN ('p','u','f','c') ORDER BY c.relname, con.conname"
        ),
        {"s": schema},
    ):
        if table not in tables:
            continue
        info = tables[table]
        if contype == "p":
            info.primary_key = list(columns or [])
        elif contype == "u":
            info.uniques.append(list(columns or []))
        elif contype == "f":
            info.foreign_keys.append({"columns": list(columns or []), "definition": definition})
        else:
            info.checks.append(definition)
    for table, name, definition in connection.execute(
        text(
            "SELECT tablename, indexname, indexdef FROM pg_indexes "
            "WHERE schemaname = :s ORDER BY 1, 2"
        ),
        {"s": schema},
    ):
        if table in tables:
            tables[table].indexes.append({"name": name, "definition": definition})
    enums: dict[str, list[str]] = {}
    for name, label in connection.execute(
        text(
            "SELECT t.typname, e.enumlabel FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid "
            "JOIN pg_namespace n ON n.oid = t.typnamespace WHERE n.nspname = :s "
            "ORDER BY t.typname, e.enumsortorder"
        ),
        {"s": schema},
    ):
        enums.setdefault(name, []).append(label)
    if count_rows:
        for name, info in tables.items():
            info.rows = connection.execute(
                text(f'SELECT count(*) FROM "{schema}"."{name}"')  # noqa: S608 - catalogue names
            ).scalar_one()
    return Inventory(schema=schema, tables=tables, enums=enums)
