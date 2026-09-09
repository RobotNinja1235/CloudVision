"""The `cmdb_ci_service` contract is discovered, not invented - and read-only.

Two properties, and both are about how the contract came to exist rather than
what it says.

**Every mirrored column is one discovery confirmed.** The first attempt at
Phase 15.3 could not reach the instance and built a local service table instead;
the correction was only allowed to proceed once discovery authenticated and
returned a real field map. So these tests read the committed discovery artifact
and check the ORM against it, the same way the Change contract is held.

**Nothing about a catalogue makes it writable.** ServiceNow stays GET-only, and
the transport guard is what enforces it. A service mirror is the first table
CloudVision holds that an operator might plausibly want to *edit* - a name, an
owner - which makes it exactly the place to state that CloudVision does not.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.models.servicenow import SERVICE_TABLE, CmdbCiService
from app.services.servicenow.datasets import (
    DATASET_SPECS,
    SERVICE_FIELDS,
    display_value_fields,
)
from app.services.servicenow.importer import IMPORT_ORDER
from app.services.servicenow.models import LogicalDataset

REPO_ROOT = Path(__file__).resolve().parents[3]
DISCOVERY = REPO_ROOT / "docs" / "servicenow" / "discovery.json"

#: What the mirror stores. Kept here as the accepted contract so a column added
#: to the model without a discovered source fails loudly.
ACCEPTED_SERVICE_COLUMNS: frozenset[str] = frozenset(
    {
        "sys_id",
        "sys_created_on",
        "sys_updated_on",
        "name",
        "number",
        "short_description",
        "operational_status",
        "assignment_group",
    }
)


@pytest.fixture(scope="module")
def discovered() -> dict[str, Any]:
    artifact = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    tables = artifact["tables"]
    assert "services" in tables, "discovery has no services dataset"
    return tables["services"]


class TestTheContractIsReal:
    def test_discovery_resolved_the_table(self, discovered: dict[str, Any]) -> None:
        assert discovered["internal_name"] == SERVICE_TABLE
        assert discovered["status"] == "verified"

    def test_every_mirrored_column_was_discovered(self, discovered: dict[str, Any]) -> None:
        """The rule the first attempt could not satisfy.

        A column here that discovery never confirmed would be a guess, and a
        guess is what the remediation contract forbids above everything else.
        """
        confirmed = {
            field["internal_name"]
            for field in discovered["fields"].values()
            if field.get("internal_name")
        }
        mirrored = {column.name for column in CmdbCiService.__table__.columns}

        assert mirrored <= confirmed, f"not discovered: {sorted(mirrored - confirmed)}"

    def test_the_mirror_matches_the_accepted_contract(self) -> None:
        assert {column.name for column in CmdbCiService.__table__.columns} == (
            ACCEPTED_SERVICE_COLUMNS
        )

    def test_it_does_not_mirror_a_field_the_source_lacks(self, discovered: dict[str, Any]) -> None:
        """`cmdb_ci_service` has `short_description` and no `description`.

        The four event mirrors share a core that carries both. Reusing it here
        would have created a column the source can never fill.
        """
        confirmed = {
            field["internal_name"]
            for field in discovered["fields"].values()
            if field.get("internal_name")
        }
        mirrored = {column.name for column in CmdbCiService.__table__.columns}

        assert "description" not in confirmed
        assert "description" not in mirrored

    def test_every_requested_field_resolved(self, discovered: dict[str, Any]) -> None:
        """No candidate was left unverified, so nothing is fetched speculatively."""
        statuses = {logical: field.get("status") for logical, field in discovered["fields"].items()}

        assert set(statuses) == {spec.logical_name for spec in SERVICE_FIELDS}
        assert set(statuses.values()) == {"verified"}

    def test_the_lifecycle_field_is_the_configuration_item_one(
        self, discovered: dict[str, Any]
    ) -> None:
        """Not `state`. A CI's lifecycle is `operational_status`."""
        assert discovered["state_field"] == "operational_status"

    def test_the_state_choices_came_from_the_instance(self, discovered: dict[str, Any]) -> None:
        """Choice metadata, not a sample - so the set is the real one."""
        choices = discovered["state_choices"]

        assert choices, "no operational_status choices were discovered"
        assert {choice["source"] for choice in choices} == {"choice_metadata"}
        assert "1" in {choice["raw_value"] for choice in choices}


class TestOwnershipIsASourceFact:
    def test_the_owning_group_is_mirrored(self) -> None:
        assert "assignment_group" in {column.name for column in CmdbCiService.__table__.columns}

    def test_it_is_stored_as_the_group_display_name(self) -> None:
        """`teams` holds no group mapping to resolve an identity against.

        Change stores its own owning group the same way, for the same reason: a
        `sys_id` renders as thirty-two hex characters wherever a reader needs a
        team name.
        """
        assert "assignment_group" in display_value_fields(SERVICE_TABLE)

    def test_no_locally_authored_owner_replaced_it(self) -> None:
        columns = {column.name for column in CmdbCiService.__table__.columns}

        assert "owner_team_id" not in columns

    def test_the_candidates_include_the_alternatives_that_were_empty(self) -> None:
        """`support_group` and `managed_by_group` exist on the table and carry
        nothing. They stay as candidates so a differently populated instance
        resolves rather than failing."""
        spec = next(item for item in SERVICE_FIELDS if item.logical_name == "assignment_group")

        assert spec.candidates[0] == "assignment_group"
        assert "support_group" in spec.candidates


class TestItJoinsTheExistingArchitecture:
    def test_the_dataset_is_registered(self) -> None:
        spec = DATASET_SPECS[LogicalDataset.SERVICES]

        assert spec.table_candidates == (SERVICE_TABLE,)

    def test_it_is_in_the_import_and_sync_order(self) -> None:
        """One order drives both the historical import and the incremental sync."""
        assert LogicalDataset.SERVICES in IMPORT_ORDER

    def test_no_one_off_client_was_introduced(self) -> None:
        """It goes through the same importer as every other mirrored table."""
        from app.services.servicenow import importer

        source = Path(importer.__file__).read_text(encoding="utf-8")

        assert "cmdb_ci_service" not in source, "the importer special-cases the catalogue"


class TestServiceNowStaysReadOnly:
    @pytest.mark.parametrize("verb", ["post", "put", "patch", "delete"])
    def test_the_client_exposes_no_mutating_verb(self, verb: str) -> None:
        from app.services.servicenow import client

        assert not hasattr(client.ServiceNowClient, verb)

    @pytest.mark.parametrize("verb", ["POST", "PUT", "PATCH", "DELETE"])
    def test_the_transport_refuses_the_verb_before_the_socket(self, verb: str) -> None:
        """Exercised, not grepped.

        The guard raises before delegating, so a write never reaches the
        network. Driving a real request through it is the only way to show
        that; a test that searched the source for verb names would pass just as
        happily if the check were deleted and the words left in a comment.
        """
        import httpx

        from app.services.servicenow.client import ReadOnlyTransport
        from app.services.servicenow.exceptions import ServiceNowReadOnlyViolation

        class Unreachable(httpx.BaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                raise AssertionError("the request reached the inner transport")

        transport = ReadOnlyTransport(Unreachable())
        request = httpx.Request(verb, "https://example.test/api/now/table/cmdb_ci_service")

        with pytest.raises(ServiceNowReadOnlyViolation):
            transport.handle_request(request)

    def test_the_transport_still_permits_a_read(self) -> None:
        """The guard refuses writes; it must not refuse the reads sync needs."""
        import httpx

        from app.services.servicenow.client import ReadOnlyTransport

        class Reached(httpx.BaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json={"result": []})

        transport = ReadOnlyTransport(Reached())
        request = httpx.Request("GET", "https://example.test/api/now/table/cmdb_ci_service")

        assert transport.handle_request(request).status_code == 200

    def test_the_service_package_issues_no_mutating_call(self) -> None:
        package = Path(__file__).resolve().parents[2] / "app" / "services" / "servicenow"
        offenders: list[str] = []
        for module in package.glob("*.py"):
            source = module.read_text(encoding="utf-8")
            for verb in (".post(", ".put(", ".patch(", ".delete("):
                if verb in source:
                    offenders.append(f"{module.name}{verb}")

        assert offenders == [], f"mutating call sites: {offenders}"
