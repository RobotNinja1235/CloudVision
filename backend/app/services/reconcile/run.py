"""A reconciliation run: fixed inputs, a manifest, resumable, honest about what it did not finish.

A run writes into its own directory: ``manifest.json`` (inputs, versions, per-table progress and
results), one sealed ``findings-<table>.jsonl.gz`` per table and, when it ends, ``report.md``.

**Inputs are fixed.** Each side is identified (database, schema, revision, instance, load states)
and every table gets a *fingerprint* (rows, a digest of its identities, the newest source version).
``resume`` recomputes the fingerprints of the tables already done and of the side identities; if any
differ, the old run is refused - a new run is a new comparison, and half of this morning's scan is
never joined to half of this evening's. A run that did not reach its last table, or whose findings
file is not sealed, is ``INCOMPLETE`` and says so; it is never read as "no differences".
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app.services.reconcile import business, engine, inventory, mapping
from app.services.reconcile import canonical as canon
from app.services.reconcile.policy import CLASS_TECHNICAL, Policy

TOOL_VERSION = "reconcile-1"

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"


class ResumeRefused(RuntimeError):
    """The inputs are not the ones the run began with."""


class SameSideError(ValueError):
    """Both sides point at the same database and schema."""


@dataclass
class SideIdentity:
    role: str
    label: str
    database: str
    host: str
    schema: str
    revision: str | None
    instance: list[str]
    load_states: dict[str, str]
    snapshot_at: str

    def stable(self) -> dict[str, Any]:
        """The part of the identity that must not change between a run and its resume."""
        data = asdict(self)
        data.pop("snapshot_at")
        data.pop("load_states")
        return data


def read_identity(
    side: engine.Side, connection: Connection, inv: inventory.Inventory
) -> SideIdentity:
    database, host = connection.execute(
        text(
            "SELECT current_database(), "
            "coalesce(host(inet_server_addr()), 'local') || ':' || inet_server_port()"
        )
    ).one()
    revision = None
    if "alembic_version" in inv.tables:
        revision = connection.execute(
            text(f'SELECT max(version_num) FROM "{side.schema}"."alembic_version"')  # noqa: S608
        ).scalar()
    instance: list[str] = []
    if "sync_state" in inv.tables:
        instance = sorted(
            connection.execute(
                text(
                    f'SELECT source_table FROM "{side.schema}"."sync_state" '  # noqa: S608
                    "WHERE source_name = 'servicenow_instance'"
                )
            ).scalars()
        )
    states: dict[str, str] = {}
    if "servicenow_bootstrap" in inv.tables:
        states = {
            table: state
            for table, state in connection.execute(
                text(f'SELECT source_table, state FROM "{side.schema}"."servicenow_bootstrap"')  # noqa: S608
            )
        }
    return SideIdentity(
        role=side.role,
        label=side.label or database,
        database=str(database),
        host=str(host),
        schema=side.schema,
        revision=revision,
        instance=instance,
        load_states=states,
        snapshot_at=connection.execute(text("SELECT now()"))
        .scalar_one()
        .astimezone(UTC)
        .isoformat(),
    )


def table_fingerprint(
    connection: Connection,
    side: engine.Side,
    info: inventory.TableInfo,
    identity: list[str],
    version_columns: tuple[str, ...],
) -> dict[str, Any]:
    quoted = f'"{side.schema}"."{info.name}"'
    rows = connection.execute(text(f"SELECT count(*) FROM {quoted}")).scalar_one()  # noqa: S608
    digest = None
    if identity:
        parts = " || '|' || ".join(f"coalesce(\"{c}\"::text, '')" for c in identity)
        digest = connection.execute(
            text(
                f"SELECT md5(coalesce(string_agg({parts}, ',' ORDER BY {parts}), '')) FROM {quoted}"
            )  # noqa: S608
        ).scalar()
    newest = None
    for column in version_columns:
        if info.column(column) is not None:
            value = connection.execute(text(f'SELECT max("{column}") FROM {quoted}')).scalar()  # noqa: S608
            newest = value.isoformat() if value is not None else None
            break
    return {"rows": rows, "identity_digest": digest, "newest_version": newest}


@dataclass
class Manifest:
    run_id: str
    tool_version: str
    canon_version: str
    policy_digest: str
    created_at: str
    old: dict[str, Any]
    new: dict[str, Any]
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)
    relations: list[dict[str, Any]] = field(default_factory=list)
    business: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    finished_at: str | None = None
    notes: list[str] = field(default_factory=list)

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / "manifest.json"
        partial = directory / "manifest.json.partial"
        partial.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=1, default=str), encoding="utf-8"
        )
        partial.replace(target)

    @classmethod
    def load(cls, directory: Path) -> Manifest:
        return cls(**json.loads((directory / "manifest.json").read_text(encoding="utf-8")))


def _same_instance_problem(old: SideIdentity, new: SideIdentity, assume_same: bool) -> str | None:
    if old.instance and new.instance and old.instance != new.instance:
        return (
            f"the sides belong to different ServiceNow instances ({old.instance} vs {new.instance})"
        )
    if (not old.instance or not new.instance) and not assume_same:
        return (
            "a side has no verified instance (legacy data): "
            "pass assume_same_instance to compare anyway"
        )
    return None


def run(
    old: engine.Side,
    new: engine.Side,
    policy: Policy,
    directory: Path,
    *,
    source_roots: list[Path],
    only_tables: list[str] | None = None,
    resume: bool = False,
    assume_same_instance: bool = False,
    old_frozen_at: datetime | None = None,
    sample_limit: int = 5,
    batch_rows: int = 500,
    contract_keys: dict[str, frozenset[str]] | None = None,
) -> Manifest:
    if (
        old.engine.url.render_as_string(hide_password=True)
        == new.engine.url.render_as_string(hide_password=True)
        and old.schema == new.schema
    ):
        raise SameSideError("both sides are the same database and schema")
    old_conn, new_conn = old.snapshot(), new.snapshot()
    try:
        old_inv = inventory.read_inventory(old_conn, old.schema)
        new_inv = inventory.read_inventory(new_conn, new.schema)
        old_id = read_identity(old, old_conn, old_inv)
        new_id = read_identity(new, new_conn, new_inv)
        if (old_id.database, old_id.host, old_id.schema) == (
            new_id.database,
            new_id.host,
            new_id.schema,
        ):
            raise SameSideError("both sides resolve to the same database and schema")
        problem = _same_instance_problem(old_id, new_id, assume_same_instance)
        tables = mapping.map_tables(old_inv, new_inv, policy)
        columns = mapping.map_columns(old_inv, new_inv, tables, policy, source_roots)
        if directory.joinpath("manifest.json").exists():
            manifest = Manifest.load(directory)
            if not resume:
                raise ResumeRefused(
                    "a run already exists in this directory: resume it or use another"
                )
            _check_resume(manifest, policy, old_id, new_id)
        else:
            manifest = Manifest(
                run_id=hashlib.sha256(
                    f"{old_id.snapshot_at}{new_id.snapshot_at}".encode()
                ).hexdigest()[:12],
                tool_version=TOOL_VERSION,
                canon_version=canon.CANON_VERSION,
                policy_digest=policy.digest,
                created_at=datetime.now(UTC).isoformat(),
                old=asdict(old_id),
                new=asdict(new_id),
                notes=[
                    "the two sides are two databases read at two moments: "
                    f"old at {old_id.snapshot_at}, new at {new_id.snapshot_at}",
                ]
                + ([problem] if problem else []),
            )
        manifest.old["load_states"], manifest.new["load_states"] = (
            old_id.load_states,
            new_id.load_states,
        )
        manifest.old["structure"] = {
            "tables": len(old_inv.tables),
            "columns": sum(len(t.columns) for t in old_inv.tables.values()),
        }
        manifest.new["structure"] = {
            "tables": len(new_inv.tables),
            "columns": sum(len(t.columns) for t in new_inv.tables.values()),
        }
        manifest.tables.setdefault("__structure__", {})["table_map"] = [
            asdict(item) for item in tables
        ]
        manifest.tables["__structure__"]["column_map"] = [item.as_dict() for item in columns]
        ctx = engine.Context(
            policy=policy,
            load_states=new_id.load_states,
            old_frozen_at=old_frozen_at,
            sample_limit=sample_limit,
            batch_rows=batch_rows,
            contract_keys=contract_keys or {},
        )
        by_table: dict[str, list[mapping.ColumnMap]] = {}
        for item in columns:
            by_table.setdefault(item.old_table or item.new_table or "", []).append(item)
        manifest.save(directory)
        for pair in tables:
            name = pair.old or pair.new or ""
            if only_tables and name not in only_tables:
                continue
            record = manifest.tables.setdefault(name, {"status": STATUS_PENDING})
            if pair.old is None or pair.new is None:
                record.update(
                    status=STATUS_SKIPPED,
                    reason=f"table exists only on the {'new' if pair.old is None else 'old'} side",
                    table_class=pair.table_class,
                    old_rows=pair.old_rows,
                    new_rows=pair.new_rows,
                )
                continue
            policy_table = policy.table(pair.old)
            if policy_table and policy_table.table_class == CLASS_TECHNICAL:
                record.update(
                    status=STATUS_SKIPPED,
                    reason="technical state: each side builds its own",
                    table_class=pair.table_class,
                    old_rows=pair.old_rows,
                    new_rows=pair.new_rows,
                )
                continue
            if problem and policy_table and policy_table.table_class == "business_source":
                record.update(status=STATUS_FAILED, reason=problem, table_class=pair.table_class)
                continue
            old_info, new_info = old_inv.tables[pair.old], new_inv.tables[pair.new]
            identity = engine.identity_columns(old_info, policy_table)
            versions = policy_table.version_columns if policy_table else ()
            try:
                # A savepoint per table: a table that cannot be read fails alone, and the
                # transaction - which is the snapshot - stays usable for the next one.
                with old_conn.begin_nested(), new_conn.begin_nested():
                    fingerprints = {
                        "old": table_fingerprint(old_conn, old, old_info, identity, versions),
                        "new": table_fingerprint(new_conn, new, new_info, identity, versions),
                    }
                    if record.get("status") == STATUS_DONE:
                        if record.get("fingerprints") != fingerprints:
                            raise ResumeRefused(
                                f"{name}: the inputs changed since this run read the table"
                            )
                        continue
                    result = engine.compare_table(
                        old,
                        new,
                        old_conn,
                        new_conn,
                        pair,
                        by_table.get(name, []),
                        old_info,
                        new_info,
                        ctx,
                        directory,
                    )
            except ResumeRefused:
                raise
            except Exception as error:  # noqa: BLE001 - recorded, and the run is incomplete
                record.update(status=STATUS_FAILED, reason=f"{type(error).__name__}: {error}"[:300])
                manifest.save(directory)
                continue
            record.update(status=STATUS_DONE, fingerprints=fingerprints, result=result.as_dict())
            manifest.save(directory)
        relation_rows = []
        for relation in policy.relations:
            entry: dict[str, Any] = {"name": relation.name}
            for side, conn in ((old, old_conn), (new, new_conn)):
                if (
                    relation.child in (old_inv if side is old else new_inv).tables
                    and relation.parent in (old_inv if side is old else new_inv).tables
                ):
                    count, sample = engine.orphans(
                        conn,
                        side.schema,
                        relation.child,
                        relation.child_columns,
                        relation.parent,
                        relation.parent_columns,
                    )
                    entry[side.role] = {"orphans": count, "sample": sample}
                else:
                    entry[side.role] = {
                        "orphans": None,
                        "reason": "a table of the relation is absent",
                    }
            relation_rows.append(entry)
        manifest.relations = relation_rows
        manifest.business = []
        if {"sc_req_item", "request_item_variables"} <= set(
            new_inv.tables
        ) and "sc_req_item" in old_inv.tables:
            try:
                with old_conn.begin_nested(), new_conn.begin_nested():
                    manifest.business.append(
                        business.budget_lineage(old_conn, new_conn, old.schema, new.schema)
                    )
            except Exception as error:  # noqa: BLE001 - reported as a failed check
                manifest.business.append({"check": "budget answers", "failed": str(error)[:300]})
                manifest.notes.append("a business check failed: the run is not complete")
                manifest.complete = False
        expected = [
            pair.old or pair.new or ""
            for pair in tables
            if not only_tables or (pair.old or pair.new) in only_tables
        ]
        manifest.complete = (
            all(
                manifest.tables.get(name, {}).get("status") in (STATUS_DONE, STATUS_SKIPPED)
                for name in expected
            )
            and not only_tables
        )
        manifest.finished_at = datetime.now(UTC).isoformat()
        manifest.save(directory)
        return manifest
    finally:
        old_conn.rollback()
        new_conn.rollback()
        old_conn.close()
        new_conn.close()


def _check_resume(
    manifest: Manifest, policy: Policy, old_id: SideIdentity, new_id: SideIdentity
) -> None:
    if manifest.tool_version != TOOL_VERSION or manifest.canon_version != canon.CANON_VERSION:
        raise ResumeRefused("the comparison rules changed: start a new run")
    if manifest.policy_digest != policy.digest:
        raise ResumeRefused("the policy changed since this run began: start a new run")
    for recorded, current, role in ((manifest.old, old_id, "old"), (manifest.new, new_id, "new")):
        was = {k: recorded.get(k) for k in current.stable()}
        if was != current.stable():
            raise ResumeRefused(f"the {role} side is not the one this run began with")
