"""Compare every record of two sides, by stable identity, cell by cell.

Two sides (``Side``) are read in **read-only, repeatable-read** transactions that stay open for the
whole table, so a table is compared against one consistent state of each database (the two states
are two moments, not one global instant - the manifest says so). Rows are streamed in key order and
merge-joined; nothing is loaded whole and nothing is queried per cell.

The unit of identity is the policy's: ``sys_id`` (with ``source_instance`` where the table has it),
the first unique constraint when the primary key is a surrogate, never a local sequence. A key that
appears twice on a side is reported as a duplicate and is not joined (a many-to-many join would
invent matches). A table with no usable identity is compared as a multiset of rows.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text

from app.services.reconcile import canonical as canon
from app.services.reconcile.inventory import ColumnInfo, TableInfo
from app.services.reconcile.mapping import ColumnMap, TableMap
from app.services.reconcile.policy import (
    CLASS_BUSINESS_SOURCE,
    CLASS_DERIVED,
    CLASS_OTHER_SOURCE,
    CLASS_TECHNICAL,
    Policy,
    TablePolicy,
)

# --- classifications (brief 33.13) ---------------------------------------------------------------
EXACT = "EXACT_OR_CANONICAL_MATCH"
EXPECTED_SCHEMA = "EXPECTED_SCHEMA_TRANSFORMATION"
EXPECTED_TECHNICAL = "EXPECTED_TECHNICAL_DIFFERENCE"
NEWER_VERSION = "NEWER_OR_DIFFERENT_SOURCE_VERSION"
SCOPE_DIFFERENCE = "INTENTIONAL_SCOPE_DIFFERENCE"
OTHER_SOURCE = "OTHER_SOURCE_NOT_YET_LOADED"
MISSING_RECORD = "MISSING_RELEVANT_RECORD"
MISSING_FIELD = "MISSING_OR_UNPOPULATED_FIELD"
VALUE_MISMATCH = "VALUE_OR_TYPE_MISMATCH"
BAD_RELATION = "WRONG_OR_MISSING_RELATIONSHIP"
DUPLICATE = "DUPLICATE_OR_AMBIGUOUS_IDENTITY"
COVERAGE_GAP = "COVERAGE_OR_BASELINE_GAP"
STALE_OLD = "STALE_OR_UNTRUSTED_OLD_VALUE"
UNRESOLVED = "UNRESOLVED"

#: Classifications that are findings to act on or explain, not explanations in themselves.
OPEN_CLASSES = frozenset(
    {
        MISSING_RECORD,
        MISSING_FIELD,
        VALUE_MISMATCH,
        BAD_RELATION,
        DUPLICATE,
        COVERAGE_GAP,
        UNRESOLVED,
    }
)

ROW_IDENTICAL = "IDENTICAL"
ROW_DIFFERENT = "DIFFERENT"
ROW_OLD_ONLY = "OLD_ONLY"
ROW_NEW_ONLY = "NEW_ONLY"
ROW_DUPLICATE = "DUPLICATE"

ROW_ORDER = (ROW_DUPLICATE, ROW_OLD_ONLY, ROW_NEW_ONLY, ROW_DIFFERENT, ROW_IDENTICAL)


class ReadOnlyViolation(RuntimeError):
    pass


@dataclass
class Side:
    """One database (or schema) to read. ``engine`` is only ever used through :meth:`snapshot`."""

    role: str  # old | new
    engine: Engine
    schema: str = "public"
    label: str = ""

    def snapshot(self) -> Connection:
        """A connection inside a read-only, repeatable-read transaction."""
        connection = self.engine.connect().execution_options(isolation_level="REPEATABLE READ")
        connection.execute(text("SET TRANSACTION READ ONLY"))
        return connection


@dataclass
class Context:
    """What the classification needs to know beyond the rows."""

    policy: Policy
    #: new side: ``{table: bootstrap state}`` - a table not VERIFIED is a coverage question.
    load_states: dict[str, str] = field(default_factory=dict)
    #: the moment the old side stopped changing (or was read); newer-than rows are not losses.
    old_frozen_at: datetime | None = None
    sample_limit: int = 5
    batch_rows: int = 500
    #: ``{table: keys}`` the contract (the registry) declares inside ``attributes``: a key that is
    #: only on the new side and is one of these is a field declared after the old row was read.
    contract_keys: dict[str, frozenset[str]] = field(default_factory=dict)


@dataclass
class Finding:
    table: str
    identity: dict[str, Any]
    row_status: str
    classification: str
    column: str | None = None
    path: str | None = None
    kind: str | None = None
    old: Any = None
    new: Any = None
    evidence: str = ""
    old_version: Any = None
    new_version: Any = None

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class TableResult:
    table: str
    table_class: str
    identity: list[str]
    keyed: bool
    old_rows: int = 0
    new_rows: int = 0
    common: int = 0
    old_only: int = 0
    new_only: int = 0
    duplicate_keys_old: int = 0
    duplicate_keys_new: int = 0
    identical: int = 0
    different: int = 0
    cells_compared: int = 0
    columns_compared: list[str] = field(default_factory=list)
    columns_excluded: dict[str, str] = field(default_factory=dict)
    column_differences: Counter[str] = field(default_factory=Counter)
    classifications: Counter[str] = field(default_factory=Counter)
    row_classifications: Counter[str] = field(default_factory=Counter)
    samples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    findings_file: str | None = None
    findings_sha256: str | None = None
    findings_count: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        for key in ("column_differences", "classifications", "row_classifications"):
            data[key] = dict(data[key])
        return data


# --- identity ------------------------------------------------------------------------------------


def identity_columns(info: TableInfo, policy: TablePolicy | None) -> list[str]:
    """The columns that identify a row across databases ([] = none usable)."""
    if policy and policy.identity:
        return list(policy.identity)
    key = info.primary_key
    surrogate = len(key) == 1 and key[0] == "id"
    if key and not surrogate:
        return list(key)
    for unique in info.uniques:
        if "id" not in unique:
            return list(unique)
    return []


# --- reading -------------------------------------------------------------------------------------


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _order_expression(column: ColumnInfo | None, name: str) -> str:
    quoted = _quote(name)
    if column is not None and column.logical == "text":
        return f'{quoted} COLLATE "C"'  # codepoint order, the order Python compares strings in
    return quoted


def _stream(
    connection: Connection,
    schema: str,
    table: str,
    columns: list[str],
    order: list[str],
    info: TableInfo,
    batch_rows: int,
    where: str | None,
) -> Iterator[dict[str, Any]]:
    select = ", ".join(_quote(name) for name in columns)
    ordering = ", ".join(_order_expression(info.column(name), name) for name in order)
    sql = f"SELECT {select} FROM {_quote(schema)}.{_quote(table)}"  # noqa: S608 - catalogue names
    if where:
        sql += f" WHERE {where}"
    if ordering:
        sql += f" ORDER BY {ordering}"
    # Per statement: ``Connection.execution_options`` changes the connection itself, and a
    # server-side cursor on every later statement (a savepoint, a count) would break them.
    result = connection.execute(
        text(sql), execution_options={"stream_results": True, "yield_per": batch_rows}
    )
    try:
        for row in result.mappings():
            yield dict(row)
    finally:
        result.close()


def _key_of(row: dict[str, Any], identity: list[str]) -> tuple[Any, ...]:
    return tuple(
        row[name] if isinstance(row[name], str | int | type(None)) else canon.canonical(row[name])
        for name in identity
    )


def _sortable(key: tuple[Any, ...]) -> tuple[Any, ...]:
    """Python's order for a key, matching the database's (``COLLATE "C"``, NULLs last)."""
    return tuple(
        (
            part is None,
            json.dumps(part, sort_keys=True)
            if isinstance(part, dict)
            else (part if part is not None else ""),
        )
        for part in key
    )


def _groups(
    rows: Iterator[dict[str, Any]], identity: list[str]
) -> Iterator[tuple[tuple[Any, ...], list[dict[str, Any]]]]:
    current: tuple[Any, ...] | None = None
    bucket: list[dict[str, Any]] = []
    for row in rows:
        key = _key_of(row, identity)
        if current is None or key != current:
            if current is not None:
                yield current, bucket
            current, bucket = key, []
        bucket.append(row)
    if current is not None:
        yield current, bucket


# --- classification ------------------------------------------------------------------------------


def _version(row: dict[str, Any] | None, columns: tuple[str, ...]) -> Any:
    if not row:
        return None
    for name in columns:
        value = row.get(name)
        if value is not None:
            return value
    return None


def classify_row_gap(
    status: str, table_policy: TablePolicy | None, row: dict[str, Any], ctx: Context, table: str
) -> tuple[str, str]:
    table_class = table_policy.table_class if table_policy else "unclassified"
    version = _version(row, table_policy.version_columns if table_policy else ())
    if status == ROW_OLD_ONLY:
        if table_class == CLASS_OTHER_SOURCE:
            return OTHER_SOURCE, "a source this installation has not loaded"
        if table_class == CLASS_DERIVED:
            return COVERAGE_GAP, "a derived row: its inputs or its step have not produced it here"
        if table_class == CLASS_BUSINESS_SOURCE:
            state = ctx.load_states.get(table)
            if state != "VERIFIED":
                return (
                    COVERAGE_GAP,
                    f"the new side's first load of {table} is {state or 'not recorded'}",
                )
            return MISSING_RECORD, "the first load is VERIFIED and the identity is still absent"
        return UNRESOLVED, f"table class {table_class}: nothing says whether this row should exist"
    if status == ROW_NEW_ONLY:
        if ctx.old_frozen_at and isinstance(version, datetime) and version > ctx.old_frozen_at:
            return NEWER_VERSION, "created or changed after the old side stopped changing"
        return UNRESOLVED, "present only on the new side and not newer than the old snapshot"
    return DUPLICATE, "the same identity appears more than once on a side"


def classify_field(
    table_policy: TablePolicy | None,
    table: str,
    column: str,
    difference: canon.Difference,
    old_row: dict[str, Any],
    new_row: dict[str, Any],
    ctx: Context,
    new_column: str | None = None,
) -> tuple[str, str]:
    head = difference.path.split(".")[0].split("[")[0]
    declared = ctx.policy.column(table, f"{column}.{head}" if head and head != "$" else column)
    if difference.kind == canon.KIND_MISSING_OLD and declared and declared.status == "NEW_FIELD":
        return (
            EXPECTED_SCHEMA,
            f"new key declared by the policy: {declared.source or declared.note}",
        )
    if (
        difference.kind == canon.KIND_MISSING_OLD
        and column == "attributes"
        and head in ctx.contract_keys.get(table, frozenset())
    ):
        return EXPECTED_SCHEMA, (
            "a field the registry declares: the old row was read before it was declared (a record "
            "gets the value when the instance next sends it); this installation read it"
        )
    if declared and declared.status == "NEW_FIELD" and difference.old is None:
        return (
            EXPECTED_SCHEMA,
            f"a column added after the old row was read: {declared.source or declared.note}",
        )
    if (
        difference.kind == canon.KIND_MISSING_NEW
        and declared
        and declared.status == "INTENTIONALLY_RETIRED"
    ):
        return EXPECTED_SCHEMA, f"retired key: {declared.replaced_by or declared.note}"
    columns = table_policy.version_columns if table_policy else ()
    old_version = _version(old_row, columns)
    new_version = _version(new_row, columns)
    if old_version is not None and new_version is not None:
        if new_version > old_version:
            return (
                NEWER_VERSION,
                f"the new side holds a newer source version ({new_version} > {old_version})",
            )
        if new_version < old_version:
            return (
                COVERAGE_GAP,
                f"the new side holds an older source version ({new_version} < {old_version})",
            )
        return (
            VALUE_MISMATCH,
            "same source version, different content: mapping, normalisation or fallback",
        )
    if difference.kind in (canon.KIND_MISSING_NEW,):
        return MISSING_FIELD, "present on the old side, absent on the new one"
    return UNRESOLVED, "no source version on this table to say which side is current"


# --- the table comparison ---------------------------------------------------------------------


def _data_columns(
    pairs: list[ColumnMap],
    policy: TablePolicy | None,
    old_info: TableInfo,
    identity: list[str],
) -> tuple[list[ColumnMap], dict[str, str]]:
    excluded = dict(policy.technical_columns) if policy else {}
    if old_info.primary_key == ["id"] and identity != ["id"]:
        # A local sequence is not an identity: it differs between installations by design.
        excluded.setdefault("id", "local surrogate key; identity is the source identity")
    compared = [
        pair
        for pair in pairs
        if pair.comparable
        and pair.status != "MOVED_TO_JSON_OR_ATTRIBUTE"
        and pair.old_column
        and pair.new_column
        and pair.old_column not in excluded
    ]
    return compared, excluded


class FindingWriter:
    """Findings as gzip JSON lines, written to a temporary name and sealed with a checksum."""

    def __init__(self, directory: Path, table: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.final = directory / f"findings-{table}.jsonl.gz"
        self.partial = directory / f"findings-{table}.jsonl.gz.partial"
        self._handle = gzip.open(self.partial, "wt", encoding="utf-8")  # noqa: SIM115 - sealed later
        self.count = 0

    def write(self, finding: Finding) -> None:
        self._handle.write(
            json.dumps(finding.as_dict(), ensure_ascii=False, default=str, sort_keys=True)
        )
        self._handle.write("\n")
        self.count += 1

    def seal(self) -> tuple[str, str, int]:
        self._handle.close()
        digest = hashlib.sha256(self.partial.read_bytes()).hexdigest()
        self.partial.replace(self.final)
        return self.final.name, digest, self.count

    def abandon(self) -> None:
        self._handle.close()
        self.partial.unlink(missing_ok=True)


def _record_sample(result: TableResult, finding: Finding, limit: int) -> None:
    bucket = result.samples.setdefault(finding.classification, [])
    if len(bucket) < limit:
        bucket.append(finding.as_dict())


def _emit(result: TableResult, writer: FindingWriter, finding: Finding, ctx: Context) -> None:
    writer.write(finding)
    result.classifications[finding.classification] += 1
    _record_sample(result, finding, ctx.sample_limit)


def compare_table(
    old: Side,
    new: Side,
    old_conn: Connection,
    new_conn: Connection,
    pair: TableMap,
    columns: list[ColumnMap],
    old_info: TableInfo,
    new_info: TableInfo,
    ctx: Context,
    out_dir: Path,
) -> TableResult:
    assert pair.old and pair.new
    table_policy = ctx.policy.table(pair.old)
    identity_old = identity_columns(old_info, table_policy)
    identity_new = [
        next((c.new_column for c in columns if c.old_column == name and c.new_column), name)
        for name in identity_old
    ]
    result = TableResult(
        table=pair.old,
        table_class=table_policy.table_class if table_policy else "unclassified",
        identity=identity_old,
        keyed=bool(identity_old),
    )
    compared, excluded = _data_columns(columns, table_policy, old_info, identity_old)
    result.columns_excluded = excluded
    result.columns_compared = [c.old_column for c in compared if c.old_column]
    moved = [c for c in columns if c.status == "MOVED_TO_JSON_OR_ATTRIBUTE" and c.old_column]
    retired = [c for c in columns if c.status == "INTENTIONALLY_RETIRED" and c.old_column]
    writer = FindingWriter(out_dir, pair.old)
    try:
        if not identity_old:
            _compare_keyless(
                old,
                new,
                old_conn,
                new_conn,
                pair,
                compared,
                old_info,
                new_info,
                ctx,
                result,
                writer,
            )
        else:
            _compare_keyed(
                old,
                new,
                old_conn,
                new_conn,
                pair,
                compared,
                moved,
                retired,
                identity_old,
                identity_new,
                old_info,
                new_info,
                ctx,
                result,
                writer,
            )
    except BaseException:
        writer.abandon()
        raise
    result.findings_file, result.findings_sha256, result.findings_count = writer.seal()
    return result


def _compare_keyed(
    old: Side,
    new: Side,
    old_conn: Connection,
    new_conn: Connection,
    pair: TableMap,
    compared: list[ColumnMap],
    moved: list[ColumnMap],
    retired: list[ColumnMap],
    identity_old: list[str],
    identity_new: list[str],
    old_info: TableInfo,
    new_info: TableInfo,
    ctx: Context,
    result: TableResult,
    writer: FindingWriter,
) -> None:
    table_policy = ctx.policy.table(pair.old or "")
    old_columns = sorted(
        {
            *identity_old,
            *(c.old_column for c in compared if c.old_column),
            *(c.old_column for c in moved if c.old_column),
            *(c.old_column for c in retired if c.old_column),
            *(table_policy.version_columns if table_policy else ()),
        }
        & {c.name for c in old_info.columns}
    )
    new_columns = sorted(
        {
            *identity_new,
            *(c.new_column for c in compared if c.new_column),
            *(c.new_column for c in moved if c.new_column),
            *(table_policy.version_columns if table_policy else ()),
        }
        & {c.name for c in new_info.columns}
    )
    old_rows = _groups(
        _stream(
            old_conn,
            old.schema,
            pair.old or "",
            old_columns,
            identity_old,
            old_info,
            ctx.batch_rows,
            None,
        ),
        identity_old,
    )
    new_rows = _groups(
        _stream(
            new_conn,
            new.schema,
            pair.new or "",
            new_columns,
            identity_new,
            new_info,
            ctx.batch_rows,
            None,
        ),
        identity_new,
    )
    left = next(old_rows, None)
    right = next(new_rows, None)
    while left is not None or right is not None:
        if right is None or (left is not None and _sortable(left[0]) < _sortable(right[0])):
            assert left is not None
            key, bucket = left
            result.old_rows += len(bucket)
            _only(
                result,
                writer,
                ROW_OLD_ONLY,
                key,
                identity_old,
                bucket,
                table_policy,
                ctx,
                pair.old or "",
            )
            left = next(old_rows, None)
        elif left is None or _sortable(right[0]) < _sortable(left[0]):
            key, bucket = right
            result.new_rows += len(bucket)
            _only(
                result,
                writer,
                ROW_NEW_ONLY,
                key,
                identity_new,
                bucket,
                table_policy,
                ctx,
                pair.old or "",
            )
            right = next(new_rows, None)
        else:
            key, old_bucket = left
            _, new_bucket = right
            result.old_rows += len(old_bucket)
            result.new_rows += len(new_bucket)
            result.common += 1
            if len(old_bucket) > 1 or len(new_bucket) > 1:
                result.duplicate_keys_old += len(old_bucket) > 1
                result.duplicate_keys_new += len(new_bucket) > 1
                _emit(
                    result,
                    writer,
                    Finding(
                        table=pair.old or "",
                        identity=dict(zip(identity_old, key, strict=False)),
                        row_status=ROW_DUPLICATE,
                        classification=DUPLICATE,
                        evidence=(
                            f"{len(old_bucket)} row(s) on the old side, "
                            f"{len(new_bucket)} on the new"
                        ),
                    ),
                    ctx,
                )
            else:
                _compare_row(
                    old_bucket[0],
                    new_bucket[0],
                    key,
                    identity_old,
                    compared,
                    moved,
                    retired,
                    table_policy,
                    ctx,
                    result,
                    writer,
                    pair.old or "",
                )
            left = next(old_rows, None)
            right = next(new_rows, None)


def _only(
    result: TableResult,
    writer: FindingWriter,
    status: str,
    key: tuple[Any, ...],
    names: list[str],
    bucket: list[dict[str, Any]],
    table_policy: TablePolicy | None,
    ctx: Context,
    table: str,
) -> None:
    if status == ROW_OLD_ONLY:
        result.old_only += 1
    else:
        result.new_only += 1
    classification, evidence = classify_row_gap(status, table_policy, bucket[0], ctx, table)
    result.row_classifications[classification] += 1
    columns = table_policy.version_columns if table_policy else ()
    _emit(
        result,
        writer,
        Finding(
            table=table,
            identity=dict(zip(names, key, strict=False)),
            row_status=status,
            classification=classification,
            evidence=evidence,
            old_version=_version(bucket[0], columns) if status == ROW_OLD_ONLY else None,
            new_version=_version(bucket[0], columns) if status == ROW_NEW_ONLY else None,
        ),
        ctx,
    )


def _compare_row(
    old_row: dict[str, Any],
    new_row: dict[str, Any],
    key: tuple[Any, ...],
    identity: list[str],
    compared: list[ColumnMap],
    moved: list[ColumnMap],
    retired: list[ColumnMap],
    table_policy: TablePolicy | None,
    ctx: Context,
    result: TableResult,
    writer: FindingWriter,
    table: str,
) -> None:
    ident = dict(zip(identity, key, strict=False))
    differing = 0
    versions = table_policy.version_columns if table_policy else ()

    def found(column: str, difference: canon.Difference, new_column: str | None = None) -> None:
        nonlocal differing
        differing += 1
        classification, evidence = classify_field(
            table_policy, table, column, difference, old_row, new_row, ctx, new_column
        )
        result.column_differences[column] += 1
        _emit(
            result,
            writer,
            Finding(
                table=table,
                identity=ident,
                row_status=ROW_DIFFERENT,
                classification=classification,
                column=column,
                path=difference.path,
                kind=difference.kind,
                old=difference.old,
                new=difference.new,
                evidence=evidence,
                old_version=_version(old_row, versions),
                new_version=_version(new_row, versions),
            ),
            ctx,
        )

    for item in compared:
        assert item.old_column and item.new_column
        result.cells_compared += 1
        for difference in canon.diff(
            canon.canonical(old_row.get(item.old_column)),
            canon.canonical(new_row.get(item.new_column)),
        ):
            found(item.old_column, difference, item.new_column)
    for item in moved:
        assert item.old_column and item.new_column
        result.cells_compared += 1
        _, _, path = (item.maps_to or "").partition(".")
        holder = canon.canonical(new_row.get(item.new_column)) or {}
        landed = holder.get(path) if isinstance(holder, dict) else None
        for difference in canon.diff(
            canon.canonical(old_row.get(item.old_column)), landed, f"{item.new_column}.{path}"
        ):
            found(item.old_column, difference, item.new_column)
    for item in retired:
        assert item.old_column
        if old_row.get(item.old_column) is not None:
            result.cells_compared += 1
            differing += 1
            result.column_differences[item.old_column] += 1
            # A retired column that still holds a value is reported, with where its meaning went.
            _emit(
                result,
                writer,
                Finding(
                    table=table,
                    identity=ident,
                    row_status=ROW_DIFFERENT,
                    classification=EXPECTED_SCHEMA,
                    column=item.old_column,
                    kind="retired_with_value",
                    old=canon.canonical(old_row[item.old_column]),
                    evidence=(
                        f"retired; meaning is in {item.maps_to or 'a replacement'}: "
                        "lineage must be checked"
                    ),
                ),
                ctx,
            )
    if differing:
        result.different += 1
    else:
        result.identical += 1


def _compare_keyless(
    old: Side,
    new: Side,
    old_conn: Connection,
    new_conn: Connection,
    pair: TableMap,
    compared: list[ColumnMap],
    old_info: TableInfo,
    new_info: TableInfo,
    ctx: Context,
    result: TableResult,
    writer: FindingWriter,
) -> None:
    """No usable identity: the rows of each side as a multiset of canonical rows."""
    names_old = [c.old_column for c in compared if c.old_column and c.old_column != "id"]
    names_new = [c.new_column for c in compared if c.new_column and c.old_column != "id"]
    result.notes.append("no stable identity: compared as a multiset of rows, local ids excluded")
    counts: Counter[str] = Counter()
    samples: dict[str, dict[str, Any]] = {}
    for row in _stream(
        old_conn, old.schema, pair.old or "", names_old, [], old_info, ctx.batch_rows, None
    ):
        result.old_rows += 1
        content = {name: canon.canonical(row[name]) for name in names_old}
        digest = canon.fingerprint([content])
        counts[digest] += 1
        samples.setdefault(digest, content)
    for row in _stream(
        new_conn, new.schema, pair.new or "", names_new, [], new_info, ctx.batch_rows, None
    ):
        result.new_rows += 1
        content = {
            old_name: canon.canonical(row[new_name])
            for old_name, new_name in zip(names_old, names_new, strict=True)
        }
        digest = canon.fingerprint([content])
        counts[digest] -= 1
        samples.setdefault(digest, content)
    table_policy = ctx.policy.table(pair.old or "")
    for digest, balance in counts.items():
        if balance == 0:
            result.identical += 1
            continue
        status = ROW_OLD_ONLY if balance > 0 else ROW_NEW_ONLY
        for _ in range(abs(balance)):
            if status == ROW_OLD_ONLY:
                result.old_only += 1
            else:
                result.new_only += 1
            classification, evidence = classify_row_gap(
                status, table_policy, {}, ctx, pair.old or ""
            )
            result.row_classifications[classification] += 1
            _emit(
                result,
                writer,
                Finding(
                    table=pair.old or "",
                    identity={"row_fingerprint": digest},
                    row_status=status,
                    classification=classification,
                    evidence=evidence + " (multiset)",
                    old=samples[digest] if status == ROW_OLD_ONLY else None,
                    new=samples[digest] if status == ROW_NEW_ONLY else None,
                ),
                ctx,
            )


# --- relations -----------------------------------------------------------------------------------


def orphans(
    connection: Connection,
    schema: str,
    child: str,
    child_cols: tuple[str, ...],
    parent: str,
    parent_cols: tuple[str, ...],
    limit: int = 50,
) -> tuple[int, list[list[Any]]]:
    """Child rows that name a parent which does not exist on that side."""
    on = " AND ".join(
        f"c.{_quote(a)} = p.{_quote(b)}" for a, b in zip(child_cols, parent_cols, strict=True)
    )
    present = " AND ".join(f"c.{_quote(a)} IS NOT NULL" for a in child_cols)
    absent = " AND ".join(f"p.{_quote(b)} IS NULL" for b in parent_cols[:1])
    base = (
        f"FROM {_quote(schema)}.{_quote(child)} c "  # noqa: S608
        f"LEFT JOIN {_quote(schema)}.{_quote(parent)} p ON {on} "
        f"WHERE {present} AND {absent}"
    )
    count = connection.execute(text(f"SELECT count(*) {base}")).scalar_one()  # noqa: S608
    select = ", ".join(f"c.{_quote(a)}" for a in child_cols)
    sample = [
        list(row) for row in connection.execute(text(f"SELECT {select} {base} LIMIT {limit}"))
    ]  # noqa: S608
    return int(count), sample


def utc_now() -> datetime:
    return datetime.now(UTC)


__all__ = ["CLASS_TECHNICAL", "Context", "Finding", "Side", "TableResult"]
