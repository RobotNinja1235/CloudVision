"""The request audit: lineage of every requested field, and the check against the instance.

The lineage is built from the functions the synchronisation calls, so a field cannot be requested
without being accounted for here; the metadata check is the one place the *instance* is the
authority and the registry is the thing being checked.
"""

from __future__ import annotations

import json

import pytest

from app.jobs import servicenow_request_audit as cli
from app.services.servicenow import registry
from app.services.servicenow import request_audit as audit

RETIRED = {"u_cpu", "u_memory", "u_object", "u_block", "opened_by"}


@pytest.fixture(params=["pdi_demo", "company"])
def rows(request: pytest.FixtureRequest) -> list[audit.Lineage]:
    with registry.use_registry(registry.load_registry(profile=request.param)):
        return audit.lineage()


class TestLineage:
    def test_every_requested_field_is_accounted_for(self, rows: list[audit.Lineage]) -> None:
        assert audit.unexplained(rows) == []

    def test_no_table_asks_for_a_field_twice(self, rows: list[audit.Lineage]) -> None:
        pairs = [(row.table, row.field, row.reader) for row in rows]

        assert len(pairs) == len(set(pairs))

    def test_a_retired_column_is_not_requested(self, rows: list[audit.Lineage]) -> None:
        asked = {row.field for row in rows if row.table == "sc_req_item"}

        assert not RETIRED & asked

    def test_the_identity_of_every_table_is_requested(self, rows: list[audit.Lineage]) -> None:
        for table in audit.MIRROR_TABLES:
            asked = {row.field for row in rows if row.table == table}
            if table in ("sys_user_group", "cmdb_ci_service"):
                # Not read since 2026-11-07 (the names come with the records): nothing is requested.
                assert not asked, table
                continue
            assert {"sys_id", "sys_updated_on"} <= asked, table

    def test_the_budget_answers_are_not_a_sc_req_item_field(
        self, rows: list[audit.Lineage]
    ) -> None:
        variables = {row.field for row in rows if row.table == "sc_item_option_mtom"}

        assert "sc_item_option.value" in variables
        assert "sc_item_option.item_option_new.name" in variables


class TestTheMetadataScript:
    def test_it_only_reads(self) -> None:
        script = audit.metadata_script()

        for write in (".insert(", ".update(", ".deleteRecord(", ".setValue(", ".setWorkflow("):
            assert write not in script
        assert "isValidField" in script and "CLOUDVISION_FIELD_AUDIT" in script

    def test_it_names_every_table_and_path_the_requests_use(
        self, rows: list[audit.Lineage]
    ) -> None:
        script = audit.metadata_script(rows)

        for table, path in audit.paths(rows):
            assert json.dumps([table, path]) in script


class TestComparingWithTheInstance:
    @staticmethod
    def agreeing(rows: list[audit.Lineage]) -> list[dict[str, object]]:
        expected = registry.SERVICENOW_TYPE
        answer = []
        for table, path in audit.paths(rows):
            row = next(item for item in rows if (item.table, item.field) == (table, path))
            kind = expected.get(row.declared_type or "string", "string")
            hops = [{"name": part, "type": "reference"} for part in path.split(".")[:-1]]
            hops.append({"name": path.split(".")[-1], "type": kind})
            answer.append({"table": table, "path": path, "exists": True, "hops": hops})
        return answer

    def test_an_instance_that_agrees_is_clean(self, rows: list[audit.Lineage]) -> None:
        assert audit.check_metadata(self.agreeing(rows), rows) == []

    def test_a_missing_field_is_named(self, rows: list[audit.Lineage]) -> None:
        answer = self.agreeing(rows)
        answer[0] = {**answer[0], "exists": False, "error": "field:gone"}

        problems = audit.check_metadata(answer, rows)

        assert len(problems) == 1 and "does not exist" in problems[0]

    def test_a_type_the_registry_does_not_declare_is_named(self) -> None:
        with registry.use_registry(registry.load_registry(profile="company")):
            rows = audit.lineage()
        answer = self.agreeing(rows)
        typed = next(row for row in rows if row.declared_type == "glide_date_time")
        for item in answer:
            if (item["table"], item["path"]) == (typed.table, typed.field):
                item["hops"][-1]["type"] = "string"  # type: ignore[index]

        problems = audit.check_metadata(answer, rows)

        assert any(
            typed.field in problem and "instance says string" in problem for problem in problems
        )

    def test_a_field_the_script_was_not_asked_about_is_reported(
        self, rows: list[audit.Lineage]
    ) -> None:
        problems = audit.check_metadata(self.agreeing(rows)[1:], rows)

        assert len(problems) == 1 and "was not asked" in problems[0]

    def test_the_command_reads_the_log_line_the_script_prints(
        self, rows: list[audit.Lineage]
    ) -> None:
        line = "2026-10-19 CLOUDVISION_FIELD_AUDIT " + json.dumps(self.agreeing(rows))
        # The marker may be preceded by a log prefix; the payload is what follows it.
        text = line[line.index(cli.MARK) :]
        assert cli._answer_of(text) == self.agreeing(rows)
