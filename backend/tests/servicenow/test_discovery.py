"""Discovery behaviour against a simulated instance.

Fixtures cover the cases that decide whether Phase 03 can proceed: a standard
table, an alternate candidate, a missing candidate, dictionary available and
forbidden, ambiguous fields, state choices, and a missing planned end.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.services.servicenow import ServiceNowClient
from app.services.servicenow.datasets import DatasetSpec, FieldSpec
from app.services.servicenow.discovery import DiscoveryEngine, classify_raw_shape
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowConnectionError,
)
from app.services.servicenow.models import LogicalDataset

from .conftest import json_response, result_response

ClientFactory = Callable[..., ServiceNowClient]

TABLE_RE = re.compile(r"/api/now/table/([A-Za-z0-9_]+)")


def table_of(request: httpx.Request) -> str:
    match = TABLE_RE.search(request.url.path)
    assert match is not None
    return match.group(1)


def dictionary_entry(element: str, **overrides: Any) -> dict[str, Any]:
    entry = {
        "name": "change_request",
        "element": element,
        "column_label": element.replace("_", " ").title(),
        "internal_type": "string",
        "reference": "",
        "max_length": "255",
        "active": "true",
    }
    entry.update(overrides)
    return entry


class InstanceSimulator:
    """A tiny fake ServiceNow instance driven by declarative fixtures."""

    def __init__(
        self,
        *,
        tables: dict[str, list[dict[str, Any]]],
        dictionary: dict[str, list[dict[str, Any]]] | None = None,
        choices: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
        dictionary_status: int = 200,
        choice_status: int = 200,
        parents: dict[str, str] | None = None,
    ) -> None:
        self.tables = tables
        self.dictionary = dictionary or {}
        self.choices = choices or {}
        self.dictionary_status = dictionary_status
        self.choice_status = choice_status
        # child table -> parent table, mirroring sys_db_object.super_class
        self.parents = parents or {}

    def _db_object_rows(self, query: str) -> list[dict[str, Any]]:
        """Model sys_db_object well enough to walk super_class."""
        if query.startswith("sys_id="):
            wanted = query.split("sys_id=", 1)[1].split("^", 1)[0]
            name = wanted.removeprefix("id-")
            return [{"name": name}] if name in self.parents.values() else []
        name = query.split("name=", 1)[-1].split("^", 1)[0]
        parent = self.parents.get(name)
        return [{"name": name, "super_class": f"id-{parent}" if parent else ""}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        table = table_of(request)
        query = request.url.params.get("sysparm_query", "")

        if table == "sys_db_object":
            return result_response(self._db_object_rows(query))

        if table == "sys_dictionary":
            if self.dictionary_status != 200:
                return json_response({"error": "forbidden"}, self.dictionary_status)
            if query.startswith("nameIN"):
                names = query.split("nameIN", 1)[1].split("^", 1)[0].split(",")
            else:
                names = [query.split("name=", 1)[-1].split("^", 1)[0]]
            entries: list[dict[str, Any]] = []
            for name in names:
                entries.extend(self.dictionary.get(name, []))
            return result_response(entries)

        if table == "sys_choice":
            if self.choice_status != 200:
                return json_response({"error": "forbidden"}, self.choice_status)
            name = query.split("name=", 1)[-1].split("^", 1)[0]
            element = query.split("element=", 1)[-1].split("^", 1)[0] if "element=" in query else ""
            return result_response(self.choices.get((name, element), []))

        if table not in self.tables:
            return json_response({"error": {"message": "not found"}}, 404)

        limit = int(request.url.params.get("sysparm_limit", 100))
        return result_response(self.tables[table][:limit])


CHANGE_RECORD = {
    "sys_id": "0123456789abcdef0123456789abcdef",
    "sys_updated_on": "2026-08-01 10:00:00",
    "sys_created_on": "2026-07-01 09:00:00",
    "number": "CHG0012345",
    "state": "3",
    "active": "false",
    "short_description": "Upgrade cluster",
    "description": "Full description",
    "start_date": "2026-08-02 08:00:00",
    "end_date": "2026-08-02 12:00:00",
    "assignment_group": {"link": "https://x.invalid/api/now/table/sys_user_group/1", "value": "1"},
}

CHANGE_DICTIONARY = [
    dictionary_entry("sys_id", internal_type="GUID"),
    dictionary_entry("sys_updated_on", internal_type="glide_date_time"),
    dictionary_entry("sys_created_on", internal_type="glide_date_time"),
    dictionary_entry("number"),
    dictionary_entry("state", internal_type="integer"),
    dictionary_entry("active", internal_type="boolean"),
    dictionary_entry("short_description"),
    dictionary_entry("description"),
    dictionary_entry("start_date", internal_type="glide_date_time"),
    dictionary_entry("end_date", internal_type="glide_date_time"),
    dictionary_entry("assignment_group", internal_type="reference", reference="sys_user_group"),
]

CHANGE_SPEC = DatasetSpec(
    dataset=LogicalDataset.CHANGES,
    table_candidates=("change_request", "request_change"),
    fields=(
        FieldSpec("sys_id", ("sys_id",), required=True),
        FieldSpec("sys_updated_on", ("sys_updated_on", "on_updated_sys"), required=True),
        FieldSpec("state", ("state",), required=True),
        FieldSpec("planned_start", ("start_date", "date_start"), required=True),
        FieldSpec("planned_end", ("end_date", "date_end"), required=True),
        FieldSpec("assignment_group", ("assignment_group", "u_team")),
    ),
    semantic_markers=("number", "state", "short_description"),
)


def run_discovery(
    make_client: ClientFactory,
    simulator: InstanceSimulator,
    spec: DatasetSpec = CHANGE_SPEC,
) -> Any:
    client = make_client(simulator)
    return DiscoveryEngine(client, {spec.dataset: spec}).discover_dataset(spec)


class TestTableSelection:
    def test_standard_candidate_is_verified(self, make_client: ClientFactory) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
            ),
        )

        assert table.internal_name == "change_request"
        assert table.status == "verified"
        assert "table_api_accessible" in table.evidence

    def test_alternate_candidate_is_used_when_the_first_is_absent(
        self, make_client: ClientFactory
    ) -> None:
        """The planning document also spells this table `request_change`."""
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"request_change": [CHANGE_RECORD]},
                dictionary={"request_change": CHANGE_DICTIONARY},
            ),
        )

        assert table.internal_name == "request_change"
        assert "change_request" in table.rejected_candidates

    def test_no_candidate_leaves_the_dataset_unresolved(self, make_client: ClientFactory) -> None:
        table = run_discovery(make_client, InstanceSimulator(tables={}))

        assert table.internal_name is None
        assert table.status == "unresolved"
        assert set(table.rejected_candidates) == {"change_request", "request_change"}

    def test_a_table_that_exists_but_lacks_domain_fields_is_rejected(
        self, make_client: ClientFactory
    ) -> None:
        """HTTP 200 alone must not be enough to claim a semantic match."""
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={
                    "change_request": [{"sys_id": "x", "unrelated": "1"}],
                    "request_change": [CHANGE_RECORD],
                },
                dictionary={"request_change": CHANGE_DICTIONARY},
            ),
        )

        assert table.internal_name == "request_change"
        assert "missing expected fields" in table.rejected_candidates["change_request"]

    def test_an_empty_but_readable_table_is_accepted(self, make_client: ClientFactory) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": []},
                dictionary={"change_request": CHANGE_DICTIONARY},
            ),
        )

        assert table.internal_name == "change_request"
        assert any("readable but empty" in note for note in table.notes)


class TestFieldDiscovery:
    def test_dictionary_metadata_produces_verified_fields(self, make_client: ClientFactory) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
            ),
        )

        start = table.fields["planned_start"]
        assert start.internal_name == "start_date"
        assert start.status == "verified"
        assert start.internal_type == "glide_date_time"
        assert "dictionary" in start.evidence

    def test_reference_metadata_is_captured(self, make_client: ClientFactory) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
            ),
        )

        group = table.fields["assignment_group"]
        assert group.reference == "sys_user_group"
        assert group.raw_shape == "link_object"

    def test_forbidden_dictionary_falls_back_to_sample_inference(
        self, make_client: ClientFactory
    ) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary_status=403,
            ),
        )

        start = table.fields["planned_start"]
        assert start.internal_name == "start_date"
        # Weaker evidence must be labelled as such, never as verified.
        assert start.status == "candidate"
        assert start.evidence == ["sample"]
        assert any("Dictionary metadata unavailable" in note for note in table.notes)

    def test_sample_only_discovery_marks_the_table_needing_review(
        self, make_client: ClientFactory
    ) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(tables={"change_request": [CHANGE_RECORD]}, dictionary_status=403),
        )

        assert table.status == "needs_review"
        assert table.missing_required_fields

    def test_a_missing_planned_end_stays_unresolved(self, make_client: ClientFactory) -> None:
        record = {k: v for k, v in CHANGE_RECORD.items() if k != "end_date"}
        dictionary = [e for e in CHANGE_DICTIONARY if e["element"] != "end_date"]

        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [record]},
                dictionary={"change_request": dictionary},
            ),
        )

        assert table.fields["planned_end"].status == "unresolved"
        assert table.fields["planned_end"].internal_name is None
        assert "planned_end" in table.missing_required_fields
        assert table.status == "needs_review"

    def test_candidate_order_decides_an_ambiguous_field(self, make_client: ClientFactory) -> None:
        """Both `start_date` and `date_start` exist; the preferred one wins."""
        dictionary = [*CHANGE_DICTIONARY, dictionary_entry("date_start")]

        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": dictionary},
            ),
        )

        assert table.fields["planned_start"].internal_name == "start_date"
        assert "date_start" in table.fields["planned_start"].candidates

    def test_the_update_timestamp_naming_inconsistency_is_resolved(
        self, make_client: ClientFactory
    ) -> None:
        """The planning document says `on_updated_sys`; the instance decides."""
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
            ),
        )

        updated = table.fields["sys_updated_on"]
        assert updated.internal_name == "sys_updated_on"
        assert updated.status == "verified"
        assert "on_updated_sys" in updated.candidates

    def test_an_inactive_column_is_noted(self, make_client: ClientFactory) -> None:
        dictionary = [
            dictionary_entry("state", active="false") if e["element"] == "state" else e
            for e in CHANGE_DICTIONARY
        ]

        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": dictionary},
            ),
        )

        assert any("inactive" in note for note in table.fields["state"].notes)


class TestStateDiscovery:
    def test_choice_metadata_is_preferred(self, make_client: ClientFactory) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
                choices={
                    ("change_request", "state"): [
                        {"value": "-1", "label": "Implement", "inactive": "false"},
                        {"value": "3", "label": "Closed", "inactive": "false"},
                        {"value": "4", "label": "Cancelled", "inactive": "true"},
                    ]
                },
            ),
        )

        assert table.state_field == "state"
        mapping = {c.raw_value: c.display_value for c in table.state_choices}
        assert mapping == {"-1": "Implement", "3": "Closed", "4": "Cancelled"}
        assert all(c.source == "choice_metadata" for c in table.state_choices)
        assert table.state_choices[2].inactive is True

    def test_sample_fallback_when_choice_metadata_is_forbidden(
        self, make_client: ClientFactory
    ) -> None:
        record = {**CHANGE_RECORD, "state": {"value": "3", "display_value": "Closed"}}

        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [record]},
                dictionary={"change_request": CHANGE_DICTIONARY},
                choice_status=403,
            ),
        )

        assert [(c.raw_value, c.display_value, c.source) for c in table.state_choices] == [
            ("3", "Closed", "sample")
        ]

    def test_no_state_values_available_is_recorded_not_invented(
        self, make_client: ClientFactory
    ) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
                choice_status=403,
            ),
        )

        # The sample carries a raw state with no display value: recorded as-is.
        assert [c.display_value for c in table.state_choices] == [None]


class TestRawShapeClassification:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ({"link": "https://x/1", "value": "1"}, "link_object"),
            ({"value": "1"}, "value_object"),
            ("0123456789abcdef0123456789abcdef", "sys_id"),
            ("Network Team", "display_string"),
            ("", None),
            (None, None),
        ],
    )
    def test_shapes(self, value: Any, expected: str | None) -> None:
        assert classify_raw_shape(value) == expected


class TestFullRun:
    def test_run_populates_every_dataset_and_collects_warnings(
        self, make_client: ClientFactory
    ) -> None:
        simulator = InstanceSimulator(
            tables={"sys_user": [{"sys_id": "u1"}], "change_request": [CHANGE_RECORD]},
            dictionary={"change_request": CHANGE_DICTIONARY},
        )
        client = make_client(simulator)

        result = DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

        assert result.connection_ok is True
        assert result.instance_host == "cloudvision-demo.invalid"
        assert result.tables[LogicalDataset.CHANGES].status == "verified"
        assert result.is_ready_for_schema_generation is True

    def test_unresolved_dataset_produces_a_warning_not_a_guess(
        self, make_client: ClientFactory
    ) -> None:
        simulator = InstanceSimulator(tables={"sys_user": [{"sys_id": "u1"}]})
        client = make_client(simulator)

        result = DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

        assert result.tables[LogicalDataset.CHANGES].internal_name is None
        assert any("unresolved" in w for w in result.warnings)
        assert result.is_ready_for_schema_generation is False

    def test_authentication_failure_aborts_before_any_discovery(
        self, status_client: ClientFactory
    ) -> None:
        client = status_client(401)

        with pytest.raises(ServiceNowAuthenticationError):
            DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

    def test_total_connection_failure_raises_rather_than_reporting_success(
        self, status_client: ClientFactory
    ) -> None:
        client = status_client(404)

        with pytest.raises(ServiceNowConnectionError):
            DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

    def test_connectivity_falls_back_to_a_candidate_table(self, make_client: ClientFactory) -> None:
        """A restricted `sys_user` must not fail an otherwise healthy instance."""
        simulator = InstanceSimulator(
            tables={"change_request": [CHANGE_RECORD]},
            dictionary={"change_request": CHANGE_DICTIONARY},
        )
        client = make_client(simulator)

        result = DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

        assert result.connection_ok is True

    def test_discovery_reads_only_tiny_pages(self, make_client: ClientFactory) -> None:
        """Discovery inspects structure; it must never pull a dataset."""
        simulator = InstanceSimulator(
            tables={"sys_user": [{"sys_id": "u1"}], "change_request": [CHANGE_RECORD]},
            dictionary={"change_request": CHANGE_DICTIONARY},
        )
        client = make_client(simulator)

        DiscoveryEngine(client, {LogicalDataset.CHANGES: CHANGE_SPEC}).run()

        limits = [
            int(r.url.params.get("sysparm_limit", 0))
            for r in client.transport.requests  # type: ignore[attr-defined]
            if "/table/change_request" in r.url.path
        ]
        assert limits and max(limits) <= 50


class TestInheritedColumns:
    """ServiceNow records a column against the table that declares it.

    Most operational tables extend `task`, so querying the child table alone
    misses state, number, sys_updated_on and the rest. These are regression
    tests: without the hierarchy walk every such field degrades to
    sample-only `candidate` and the dataset never reaches `verified`.
    """

    @staticmethod
    def _split_dictionary() -> dict[str, list[dict[str, Any]]]:
        child_columns = {"start_date", "end_date"}
        return {
            "change_request": [e for e in CHANGE_DICTIONARY if e["element"] in child_columns],
            "task": [e for e in CHANGE_DICTIONARY if e["element"] not in child_columns],
        }

    def test_columns_declared_on_a_parent_table_are_verified(
        self, make_client: ClientFactory
    ) -> None:
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary=self._split_dictionary(),
                parents={"change_request": "task"},
            ),
        )

        # Declared on `task`, not on `change_request`.
        assert table.fields["state"].status == "verified"
        assert table.fields["sys_updated_on"].status == "verified"
        assert "dictionary" in table.fields["state"].evidence
        # Declared on the child table itself.
        assert table.fields["planned_start"].status == "verified"
        assert table.status == "verified"

    def test_without_inheritance_those_columns_would_only_be_candidates(
        self, make_client: ClientFactory
    ) -> None:
        """The pre-fix behaviour, reproduced by omitting the parent link."""
        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary=self._split_dictionary(),
                parents={},
            ),
        )

        assert table.fields["state"].status == "candidate"
        assert table.status == "needs_review"

    def test_hierarchy_walk_stops_on_a_cycle(self, make_client: ClientFactory) -> None:
        client = make_client(
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": CHANGE_DICTIONARY},
                parents={"change_request": "task", "task": "change_request"},
            )
        )

        hierarchy = client.get_table_hierarchy("change_request")

        assert hierarchy == ["change_request", "task"]

    def test_unreadable_schema_tables_fall_back_to_the_table_alone(
        self, status_client: ClientFactory
    ) -> None:
        client = status_client(403)

        assert client.get_table_hierarchy("change_request") == ["change_request"]


class TestRawMetadataValues:
    """Phase 03 types columns from raw metadata, never from display labels."""

    def test_raw_type_and_reference_are_preferred_over_labels(
        self, make_client: ClientFactory
    ) -> None:
        dictionary = [e for e in CHANGE_DICTIONARY if e["element"] != "assignment_group"]
        dictionary.append(
            dictionary_entry(
                "assignment_group",
                internal_type={"value": "reference", "display_value": "Reference"},
                reference={"value": "sys_user_group", "display_value": "Group"},
            )
        )

        table = run_discovery(
            make_client,
            InstanceSimulator(
                tables={"change_request": [CHANGE_RECORD]},
                dictionary={"change_request": dictionary},
            ),
        )

        group = table.fields["assignment_group"]
        assert group.internal_type == "reference"
        assert group.internal_type_label == "Reference"
        assert group.reference == "sys_user_group"
        assert group.reference_label == "Group"
