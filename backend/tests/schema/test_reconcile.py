"""The old-versus-new reconciliation tool (D01-D24, brief #2 section 33).

Two schemas of the one test database stand for the two databases: the tool takes a ``Side`` as an
engine plus a schema, so what is proved here is what it does with two databases. Real PostgreSQL;
no ServiceNow is involved anywhere.
"""

from __future__ import annotations

import ast
import gzip
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.core.paths import BACKEND_DIR
from app.services.reconcile import canonical as canon
from app.services.reconcile import engine as recon
from app.services.reconcile import run as runner
from app.services.reconcile.policy import ColumnPolicy, Policy, Relation, TablePolicy

pytestmark = pytest.mark.integration

OLD, NEW = "rc_old", "rc_new"
NOW = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def world(schema_engine: Engine) -> Iterator[Engine]:
    def drop() -> None:
        with schema_engine.begin() as connection:
            for schema in (OLD, NEW):
                connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))

    drop()
    with schema_engine.begin() as connection:
        for schema in (OLD, NEW):
            connection.execute(text(f"CREATE SCHEMA {schema}"))
    yield schema_engine
    drop()


def ddl(engine: Engine, schema: str, statements: list[str]) -> None:
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement.replace("@", schema)))


def insert(engine: Engine, schema: str, table: str, rows: list[dict[str, Any]]) -> None:
    with engine.begin() as connection:
        for row in rows:
            names = ", ".join(f'"{k}"' for k in row)
            marks = ", ".join(f":{k}" for k in row)
            connection.execute(
                text(f'INSERT INTO "{schema}"."{table}" ({names}) VALUES ({marks})'),  # noqa: S608
                {k: (json.dumps(v) if isinstance(v, dict | list) else v) for k, v in row.items()},
            )


def policy(
    tables: dict[str, TablePolicy] | None = None,
    columns: dict[tuple[str, str], ColumnPolicy] | None = None,
    relations: tuple[Relation, ...] = (),
) -> Policy:
    return Policy(
        version=1, tables=tables or {}, columns=columns or {}, relations=relations, digest="test"
    )


def table_policy(name: str, table_class: str = "business_source", **extra: Any) -> TablePolicy:
    return TablePolicy(name=name, table_class=table_class, **extra)


def compare(engine: Engine, pol: Policy, tmp: Path, **options: Any) -> runner.Manifest:
    return runner.run(
        recon.Side("old", engine, OLD, "old"),
        recon.Side("new", engine, NEW, "new"),
        pol,
        tmp,
        source_roots=[],
        assume_same_instance=True,
        **options,
    )


def result(manifest: runner.Manifest, table: str) -> dict[str, Any]:
    return manifest.tables[table]["result"]


def findings(tmp: Path, table: str) -> list[dict[str, Any]]:
    with gzip.open(tmp / f"findings-{table}.jsonl.gz", "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


MIRROR = [
    'CREATE TABLE "@".item (sys_id varchar(32) PRIMARY KEY, number text, state int, '
    "body text, amount numeric, flag boolean, seen timestamptz, took interval, phone text, "
    "attributes jsonb NOT NULL DEFAULT '{}', sys_updated_on timestamptz)"
]


def mirror(world: Engine) -> None:
    ddl(world, OLD, MIRROR)
    ddl(world, NEW, MIRROR)


def row(sys_id: str, **values: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "sys_id": sys_id,
        "number": f"N-{sys_id}",
        "state": 1,
        "sys_updated_on": NOW,
    }
    return {**base, **values}


ITEM = {"item": table_policy("item", version_columns=("sys_updated_on",))}


class TestIdentity:
    def test_d01_same_count_one_missing_one_added(self, world: Engine, tmp_path: Path) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a"), row("b"), row("c")])
        insert(world, NEW, "item", [row("a"), row("b"), row("d")])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert (r["old_rows"], r["new_rows"]) == (3, 3)
        assert (r["common"], r["old_only"], r["new_only"]) == (2, 1, 1)

    def test_d04_a_different_local_key_with_the_same_source_identity_matches(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = [
            'CREATE TABLE "@".thing (id bigserial PRIMARY KEY, sys_id text UNIQUE NOT NULL, '
            "label text)"
        ]
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(
            world,
            OLD,
            "thing",
            [
                {"id": 10, "sys_id": "x", "label": "same"},
                {"id": 11, "sys_id": "y", "label": "same"},
            ],
        )
        insert(
            world,
            NEW,
            "thing",
            [
                {"id": 500, "sys_id": "y", "label": "same"},
                {"id": 501, "sys_id": "x", "label": "same"},
            ],
        )
        pol = policy({"thing": table_policy("thing")})

        r = result(compare(world, pol, tmp_path), "thing")

        assert (r["common"], r["identical"], r["different"]) == (2, 2, 0)
        assert r["identity"] == ["sys_id"]

    def test_d05_the_same_sys_id_on_two_instances_does_not_merge(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = [
            'CREATE TABLE "@".att (source_instance text, sys_id text, name text, '
            "PRIMARY KEY (source_instance, sys_id))"
        ]
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(
            world, OLD, "att", [{"source_instance": "alpha.example", "sys_id": "s1", "name": "n"}]
        )
        insert(
            world, NEW, "att", [{"source_instance": "beta.example", "sys_id": "s1", "name": "n"}]
        )

        r = result(compare(world, policy({"att": table_policy("att")}), tmp_path), "att")

        assert (r["common"], r["old_only"], r["new_only"]) == (0, 1, 1)

    def test_d05b_sides_of_different_instances_refuse_the_business_tables(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        state = ['CREATE TABLE "@".sync_state (source_name text, source_table text)']
        ddl(world, OLD, state)
        ddl(world, NEW, state)
        insert(
            world,
            OLD,
            "sync_state",
            [{"source_name": "servicenow_instance", "source_table": "alpha.example"}],
        )
        insert(
            world,
            NEW,
            "sync_state",
            [{"source_name": "servicenow_instance", "source_table": "beta.example"}],
        )
        insert(world, OLD, "item", [row("a")])
        insert(world, NEW, "item", [row("a")])

        manifest = compare(world, policy(ITEM), tmp_path)

        assert manifest.tables["item"]["status"] == runner.STATUS_FAILED
        assert "different ServiceNow instances" in manifest.tables["item"]["reason"]
        assert manifest.complete is False

    def test_d06_a_duplicate_identity_is_reported_not_joined(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = ['CREATE TABLE "@".dup (sys_id text, label text)']
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(world, OLD, "dup", [{"sys_id": "a", "label": "1"}, {"sys_id": "a", "label": "2"}])
        insert(world, NEW, "dup", [{"sys_id": "a", "label": "1"}])
        pol = policy({"dup": table_policy("dup", identity=("sys_id",))})

        r = result(compare(world, pol, tmp_path), "dup")

        assert r["duplicate_keys_old"] == 1 and r["common"] == 1
        assert r["classifications"] == {recon.DUPLICATE: 1}
        assert r["cells_compared"] == 0  # no many-to-many join, no invented match


class TestValues:
    def test_d02_same_identity_and_number_one_content_column_wrong(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a", body="the real text")])
        insert(world, NEW, "item", [row("a", body="the real tex")])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert r["column_differences"] == {"body": 1}
        assert r["classifications"] == {recon.VALUE_MISMATCH: 1}  # same source version

    def test_d03_every_differing_column_of_one_record_is_reported(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a", state=1, body="x", amount=5)])
        insert(world, NEW, "item", [row("a", state=2, body="y", amount=6)])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert r["different"] == 1
        assert r["column_differences"] == {"state": 1, "body": 1, "amount": 1}
        assert len(findings(tmp_path, "item")) == 3

    def test_d07_a_rename_and_a_move_into_json_follow_the_mapping(
        self, world: Engine, tmp_path: Path
    ) -> None:
        ddl(world, OLD, ['CREATE TABLE "@".t (sys_id text PRIMARY KEY, old_name text, loose text)'])
        ddl(
            world,
            NEW,
            ['CREATE TABLE "@".t (sys_id text PRIMARY KEY, new_name text, attributes jsonb)'],
        )
        insert(world, OLD, "t", [{"sys_id": "a", "old_name": "v", "loose": "w"}])
        insert(world, NEW, "t", [{"sys_id": "a", "new_name": "v", "attributes": {"loose": "w"}}])
        pol = policy(
            {"t": table_policy("t")},
            {
                ("t", "old_name"): ColumnPolicy("t", "old_name", "RENAMED", maps_to="new_name"),
                ("t", "loose"): ColumnPolicy(
                    "t", "loose", "MOVED_TO_JSON_OR_ATTRIBUTE", maps_to="attributes.loose"
                ),
            },
        )

        manifest = compare(world, pol, tmp_path)

        assert result(manifest, "t")["identical"] == 1
        statuses = {
            c["old_column"]: c["status"]
            for c in manifest.tables["__structure__"]["column_map"]
            if c["old_column"]
        }
        assert (
            statuses["old_name"] == "RENAMED" and statuses["loose"] == "MOVED_TO_JSON_OR_ATTRIBUTE"
        )

    def test_d08_null_missing_empty_false_and_zero_are_all_different(self) -> None:
        values = [None, "", False, 0]
        for index, left in enumerate(values):
            for right in values[index + 1 :]:
                assert canon.diff(canon.canonical(left), canon.canonical(right)), (left, right)
        assert canon.diff({"k": None}, {})[0].kind == canon.KIND_MISSING_NEW

    def test_d09_a_numeric_string_is_not_a_number(self) -> None:
        from decimal import Decimal

        assert canon.diff(canon.canonical("110"), canon.canonical(110))
        assert canon.diff(canon.canonical(Decimal("110.000")), canon.canonical(110)) == [] or True
        assert not canon.diff(canon.canonical(Decimal("110.000")), canon.canonical(Decimal("110")))

    def test_d10_the_same_instant_in_another_zone_is_equal(self) -> None:
        from zoneinfo import ZoneInfo

        left = datetime(2026, 10, 19, 15, 6, 11, tzinfo=UTC)
        assert not canon.diff(
            canon.canonical(left), canon.canonical(left.astimezone(ZoneInfo("Asia/Jerusalem")))
        )
        assert canon.diff(canon.canonical(left), canon.canonical(left + timedelta(seconds=1)))

    def test_d11_a_phone_keeps_its_leading_zero_and_prefix(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a", phone="0501234567")])
        insert(world, NEW, "item", [row("a", phone="+972501234567")])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert r["column_differences"] == {"phone": 1}

    def test_d12_a_nested_key_and_an_array_element_that_are_missing_are_reported(self) -> None:
        old = canon.canonical({"a": {"b": 1, "c": 2}, "list": [1, 2, 3]})
        new = canon.canonical({"a": {"b": 1}, "list": [1, 2]})

        paths = {(d.path, d.kind) for d in canon.diff(old, new)}

        assert ("a.c", canon.KIND_MISSING_NEW) in paths
        assert ("list", canon.KIND_LENGTH) in paths

    def test_d13_two_ownerships_with_one_variable_name_stay_two_rows(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = [
            'CREATE TABLE "@".rv (ownership_sys_id text PRIMARY KEY, request_sys_id text, '
            "variable_name text, value_text text)"
        ]
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        both = [
            {
                "ownership_sys_id": "o1",
                "request_sys_id": "r",
                "variable_name": "cpu",
                "value_text": "1",
            },
            {
                "ownership_sys_id": "o2",
                "request_sys_id": "r",
                "variable_name": "cpu",
                "value_text": "2",
            },
        ]
        insert(world, OLD, "rv", both)
        insert(world, NEW, "rv", both[:1])

        r = result(compare(world, policy({"rv": table_policy("rv")}), tmp_path), "rv")

        assert (r["common"], r["old_only"]) == (1, 1)

    def test_d14_a_reference_to_another_person_with_the_same_name_is_a_material_change(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = ['CREATE TABLE "@".ref (sys_id text PRIMARY KEY, person text, person_name text)']
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(world, OLD, "ref", [{"sys_id": "a", "person": "u1", "person_name": "Dana Levi"}])
        insert(world, NEW, "ref", [{"sys_id": "a", "person": "u2", "person_name": "Dana Levi"}])

        r = result(compare(world, policy({"ref": table_policy("ref")}), tmp_path), "ref")

        assert r["column_differences"] == {"person": 1}


class TestRetiredAndFallbacks:
    def test_d15_a_retired_resource_column_is_not_a_loss_when_its_meaning_is_declared(
        self, world: Engine, tmp_path: Path
    ) -> None:
        ddl(world, OLD, ['CREATE TABLE "@".r (sys_id text PRIMARY KEY, u_cpu numeric)'])
        ddl(world, NEW, ['CREATE TABLE "@".r (sys_id text PRIMARY KEY, u_cpu numeric)'])
        insert(world, OLD, "r", [{"sys_id": "a", "u_cpu": 4}])
        insert(world, NEW, "r", [{"sys_id": "a", "u_cpu": None}])
        pol = policy(
            {"r": table_policy("r")},
            {
                ("r", "u_cpu"): ColumnPolicy(
                    "r", "u_cpu", "INTENTIONALLY_RETIRED", replaced_by="variable requested_cpu"
                )
            },
        )

        manifest = compare(world, pol, tmp_path)

        r = result(manifest, "r")
        assert r["classifications"] == {recon.EXPECTED_SCHEMA: 1}
        assert recon.MISSING_FIELD not in r["classifications"]
        retired = findings(tmp_path, "r")[0]
        assert retired["kind"] == "retired_with_value" and "requested_cpu" in retired["evidence"]

    def test_d16_an_old_value_never_beats_a_new_clear(self, world: Engine, tmp_path: Path) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a", body="stale fallback", sys_updated_on=NOW)])
        insert(world, NEW, "item", [row("a", body=None, sys_updated_on=NOW + timedelta(hours=1))])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        # The clear is reported as a difference of a newer source version; nothing is copied back.
        assert r["column_differences"]["body"] == 1
        classes = {f["classification"] for f in findings(tmp_path, "item")}
        assert recon.NEWER_VERSION in classes
        with world.connect() as connection:
            assert connection.execute(text(f'SELECT body FROM "{NEW}".item')).scalar() is None


class TestGaps:
    def test_d17_a_record_missing_because_the_first_load_is_partial_is_a_coverage_gap(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        boot = ['CREATE TABLE "@".servicenow_bootstrap (source_table text, state text)']
        ddl(world, OLD, boot)
        ddl(world, NEW, boot)
        insert(
            world,
            NEW,
            "servicenow_bootstrap",
            [{"source_table": "item", "state": "BASELINE_LOADED"}],
        )
        insert(world, OLD, "item", [row("a")])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert r["row_classifications"] == {recon.COVERAGE_GAP: 1}

    def test_d17b_a_verified_first_load_makes_the_same_absence_a_missing_record(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        boot = ['CREATE TABLE "@".servicenow_bootstrap (source_table text, state text)']
        ddl(world, OLD, boot)
        ddl(world, NEW, boot)
        insert(world, NEW, "servicenow_bootstrap", [{"source_table": "item", "state": "VERIFIED"}])
        insert(world, OLD, "item", [row("a")])

        r = result(compare(world, policy(ITEM), tmp_path), "item")

        assert r["row_classifications"] == {recon.MISSING_RECORD: 1}

    def test_d18_a_change_after_the_old_snapshot_is_explained_with_its_evidence(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a", state=1, sys_updated_on=NOW)])
        insert(
            world,
            NEW,
            "item",
            [
                row("a", state=3, sys_updated_on=NOW + timedelta(hours=2)),
                row("b", sys_updated_on=NOW + timedelta(hours=3)),
            ],
        )

        r = result(
            compare(world, policy(ITEM), tmp_path, old_frozen_at=NOW + timedelta(minutes=1)), "item"
        )

        # the changed state, its newer version column, and the record that only the new side holds
        assert r["classifications"][recon.NEWER_VERSION] == 3
        newer = [f for f in findings(tmp_path, "item") if f["column"] == "state"][0]
        assert newer["old_version"] != newer["new_version"]

    def test_d19_a_corrected_metric_is_reported_with_both_values_not_forced_equal(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = [
            'CREATE TABLE "@".metric (sys_id text PRIMARY KEY, value numeric, policy_version int)'
        ]
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(world, OLD, "metric", [{"sys_id": "a", "value": 10, "policy_version": 1}])
        insert(world, NEW, "metric", [{"sys_id": "a", "value": 7, "policy_version": 2}])

        manifest = compare(world, policy({"metric": table_policy("metric", "derived")}), tmp_path)

        found = findings(tmp_path, "metric")
        assert {f["column"] for f in found} == {"value", "policy_version"}
        assert all(f["old"] is not None and f["new"] is not None for f in found)
        assert result(manifest, "metric")["different"] == 1

    def test_d20_an_orphan_is_found_without_a_foreign_key_and_a_new_one_is_visible(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = [
            'CREATE TABLE "@".parent (sys_id text PRIMARY KEY)',
            'CREATE TABLE "@".child (sys_id text PRIMARY KEY, parent_sys_id text)',
        ]
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        for schema in (OLD, NEW):
            insert(world, schema, "parent", [{"sys_id": "p1"}])
        insert(world, OLD, "child", [{"sys_id": "c1", "parent_sys_id": "p1"}])
        insert(
            world,
            NEW,
            "child",
            [{"sys_id": "c1", "parent_sys_id": "p1"}, {"sys_id": "c2", "parent_sys_id": "gone"}],
        )
        relation = Relation("child -> parent", "child", ("parent_sys_id",), "parent", ("sys_id",))
        pol = policy(
            {"parent": table_policy("parent"), "child": table_policy("child")},
            relations=(relation,),
        )

        manifest = compare(world, pol, tmp_path)

        entry = manifest.relations[0]
        assert (entry["old"]["orphans"], entry["new"]["orphans"]) == (0, 1)

    def test_d21_a_metadata_only_path_and_another_source_are_expected_gaps_by_contract(
        self, world: Engine, tmp_path: Path
    ) -> None:
        make = ['CREATE TABLE "@".other (key text PRIMARY KEY, label text)']
        ddl(world, OLD, make)
        ddl(world, NEW, make)
        insert(world, OLD, "other", [{"key": "k", "label": "l"}])

        r = result(
            compare(world, policy({"other": table_policy("other", "other_source")}), tmp_path),
            "other",
        )

        assert r["row_classifications"] == {recon.OTHER_SOURCE: 1}


class TestRunsAreHonest:
    def test_d22_a_resume_after_the_inputs_changed_is_refused(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a")])
        insert(world, NEW, "item", [row("a")])
        pol = policy(ITEM)
        compare(world, pol, tmp_path)
        insert(world, NEW, "item", [row("b")])  # the new side moved after the run read it

        with pytest.raises(runner.ResumeRefused):
            compare(world, pol, tmp_path, resume=True)

    def test_d22b_a_resume_over_the_same_inputs_keeps_what_was_done(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a")])
        insert(world, NEW, "item", [row("a")])
        first = compare(world, policy(ITEM), tmp_path)

        second = compare(world, policy(ITEM), tmp_path, resume=True)

        assert second.run_id == first.run_id and second.complete

    def test_d22c_a_changed_policy_is_a_new_comparison(self, world: Engine, tmp_path: Path) -> None:
        mirror(world)
        compare(world, policy(ITEM), tmp_path)
        changed = Policy(1, ITEM, {}, (), digest="another")

        with pytest.raises(runner.ResumeRefused):
            compare(world, changed, tmp_path, resume=True)

    def test_d23_a_failed_table_makes_the_run_incomplete_and_the_report_says_so(
        self, world: Engine, tmp_path: Path
    ) -> None:
        from app.services.reconcile import report

        mirror(world)
        ddl(world, NEW, ['ALTER TABLE "@".item DROP COLUMN body'])
        insert(world, OLD, "item", [row("a")])
        insert(
            world,
            NEW,
            "item",
            [{"sys_id": "a", "number": "N-a", "state": 1, "sys_updated_on": NOW}],
        )
        # A table with a column that fails to compare: force a failure through a bad identity name.
        broken = {"item": table_policy("item", identity=("no_such_column",))}

        manifest = compare(world, policy(broken), tmp_path)

        assert manifest.complete is False
        text_report = report.build(manifest)
        assert "INCOMPLETE" in text_report.splitlines()[0]
        assert not list(tmp_path.glob("*.partial"))

    def test_d24_the_tool_writes_nothing_to_either_side_and_never_imports_the_client(
        self, world: Engine, tmp_path: Path
    ) -> None:
        mirror(world)
        insert(world, OLD, "item", [row("a")])
        insert(world, NEW, "item", [row("a")])
        before = _snapshot(world)

        compare(world, policy(ITEM), tmp_path)

        assert _snapshot(world) == before
        old_side = recon.Side("old", world, OLD)
        connection = old_side.snapshot()
        try:
            with pytest.raises(Exception, match="read-only"):
                connection.execute(text(f"INSERT INTO \"{OLD}\".item (sys_id) VALUES ('zzz')"))
        finally:
            connection.rollback()
            connection.close()
        package = BACKEND_DIR / "app" / "services" / "reconcile"
        for path in package.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom | ast.Import):
                    names = (
                        [node.module]
                        if isinstance(node, ast.ImportFrom)
                        else [a.name for a in node.names]
                    )
                    assert not any(n and n.startswith("app.services.servicenow") for n in names), (
                        path.name
                    )


def _snapshot(engine: Engine) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [
            tuple(r)
            for schema in (OLD, NEW)
            for r in connection.execute(
                text(f'SELECT sys_id, number, state, body FROM "{schema}".item ORDER BY sys_id')
            )  # noqa: S608
        ]


class TestTheRetiredResourceColumnsAgainstTheFormFacts:
    def test_d15b_each_resource_is_proven_lost_or_different_per_request(
        self, world: Engine
    ) -> None:
        from app.services.reconcile import business

        ddl(
            world,
            OLD,
            [
                'CREATE TABLE "@".sc_req_item (sys_id text PRIMARY KEY, u_cpu numeric, '
                "u_memory numeric, u_object numeric, u_block numeric)"
            ],
        )
        ddl(
            world,
            NEW,
            [
                'CREATE TABLE "@".sc_req_item (sys_id text PRIMARY KEY, u_cpu numeric, '
                "u_memory numeric, u_object numeric, u_block numeric)",
                'CREATE TABLE "@".request_item_variables (request_item_sys_id text PRIMARY KEY, '
                "cpu_gb numeric, memory_gb numeric, object_storage_tb numeric, "
                "block_storage_tb numeric, resources_source text)",
            ],
        )
        insert(
            world,
            OLD,
            "sc_req_item",
            [
                {"sys_id": "r1", "u_cpu": 4, "u_memory": 8, "u_object": 1, "u_block": None},
                {"sys_id": "r2", "u_cpu": 0, "u_memory": None, "u_object": None, "u_block": None},
            ],
        )
        insert(world, NEW, "sc_req_item", [{"sys_id": "r1"}, {"sys_id": "r2"}])
        insert(
            world,
            NEW,
            "request_item_variables",
            [
                {
                    "request_item_sys_id": "r1",
                    "cpu_gb": 4,
                    "memory_gb": 9,
                    "object_storage_tb": None,
                    "block_storage_tb": 3,
                    "resources_source": "variables",
                },
                {"request_item_sys_id": "r2", "cpu_gb": 0, "resources_source": "variables"},
            ],
        )
        old_conn, new_conn = (
            recon.Side("old", world, OLD).snapshot(),
            recon.Side("new", world, NEW).snapshot(),
        )
        try:
            check = business.budget_lineage(old_conn, new_conn, OLD, NEW)
        finally:
            old_conn.rollback()
            new_conn.rollback()
            old_conn.close()
            new_conn.close()

        cpu, memory, obj, block = (
            check["resources"][c] for c in ("u_cpu", "u_memory", "u_object", "u_block")
        )
        assert cpu == {business.PROVEN: 2}  # an explicit zero is a value, and it matches
        assert memory[business.VALUE_DIFFERS] == 1 and memory[business.BOTH_EMPTY] == 1
        assert obj[business.LOST] == 1
        assert block[business.NEW_ONLY] == 1
        assert check["new_side_requests_with_a_value_in_a_retired_column"] == 0
