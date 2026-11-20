"""The owner's updated incident, problem and request-item fields, through the existing reads.

What these pin: that the new fields arrive by *editing* the reads that already exist (the field list
and the display-value mode) and by nothing else - no read is added or removed - and that each value
survives the trip as what it is: an identity beside its display text, a ``false`` that is not an
absent answer, a zero that is not a missing number, and a number that does not parse as a failure
rather than a zero.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.paths import BACKEND_DIR
from app.models.servicenow import Incident, Problem, RequestItem
from app.services.servicenow.conversion import ServiceNowRecordConversionError, convert_record
from app.services.servicenow.datasets import (
    VIRTUAL_COLUMN_TYPES,
    display_value_mode,
    requested_fields,
)

PROJECT = "p" * 32
TYPES_REQUEST = {
    "sys_id": "GUID",
    "u_project": "reference",
    "u_project_name": "string",
    "u_cpu": "decimal",
    "u_memory": "decimal",
    "u_object": "decimal",
    "u_block": "decimal",
    "urgent_production_issue_raw": "string",
}
TYPES_INCIDENT = {
    "sys_id": "GUID",
    "u_project": "reference",
    "u_project_name": "string",
    "u_first_response_at": "glide_date_time",
}


def pair(value: str, display: str) -> dict[str, str]:
    return {"value": value, "display_value": display}


class TestWhatTheExistingReadsAskFor:
    def columns(self, model: type) -> list[str]:
        return [column.name for column in model.__table__.columns]  # type: ignore[attr-defined]

    def test_an_incident_read_asks_for_the_new_fields_and_keeps_every_other(self) -> None:
        asked = requested_fields("incident", self.columns(Incident))

        assert {"u_project", "u_first_response_at", "state", "business_service"} <= set(asked)
        # Every field an incident read asked for before is still asked for.
        assert {"sys_id", "number", "opened_at", "closed_at", "assignment_group", "impact"} <= set(
            asked
        )

    def test_the_display_text_of_a_reference_is_never_a_field_of_its_own(self) -> None:
        asked = requested_fields("incident", self.columns(Incident))

        assert "u_project_name" not in asked
        assert "u_project_name" not in requested_fields("sc_req_item", self.columns(RequestItem))

    def test_a_request_read_asks_for_the_four_resources_and_the_variable_by_its_exact_name(
        self,
    ) -> None:
        asked = requested_fields("sc_req_item", self.columns(RequestItem))

        # The project is a catalogue variable of the request (2026-11-07): asked for by name.
        assert {"u_cpu", "u_memory", "u_object", "u_block", "variables.u_project", "state"} <= set(
            asked
        )
        assert "u_project" not in asked
        assert "variables.is_an_urgent_production_issue" in asked
        assert "urgent_production_issue_raw" not in asked
        # Not the column the owner did not create.
        assert not any("u_is_an_urgent" in field for field in asked)

    def test_a_problem_read_asks_for_its_closing_time_and_nothing_a_problem_does_not_have(
        self,
    ) -> None:
        asked = requested_fields("problem", self.columns(Problem))

        assert "closed_at" in asked
        assert "u_project" not in asked
        assert "u_first_response_at" not in asked

    def test_one_read_per_page_not_one_per_record(self) -> None:
        """A field list is one parameter of one request. Nothing here can fan out by record."""
        assert isinstance(requested_fields("incident", self.columns(Incident)), list)

    def test_incident_and_request_ask_for_both_sides_of_a_reference_in_the_same_response(
        self,
    ) -> None:
        assert display_value_mode("incident") == "all"
        assert display_value_mode("sc_req_item") == "all"
        # The registry gave a problem's dialog its reference, choice and list fields, which keep
        # the instance's own label beside the value: that needs the two-sided form too.
        assert display_value_mode("problem") == "all"

    def test_the_text_columns_have_their_type_without_a_discovery_that_cannot_supply_it(
        self,
    ) -> None:
        assert VIRTUAL_COLUMN_TYPES == {
            "u_project_name": "string",
            "urgent_production_issue_raw": "string",
            # A request's cluster (the catalogue variable ``variables.cluster``), stored as text.
            "cluster": "string",
            # A request's project (``variables.u_project``) is no longer a field discovery can type.
            "u_project": "reference",
        }


class TestAProjectIsAnIdentityBesideItsName:
    def test_both_sides_of_the_reference_are_kept(self) -> None:
        row = convert_record(
            "incident",
            {"sys_id": "a" * 32, "u_project": pair(PROJECT, "Atlas Analytics")},
            TYPES_INCIDENT,
        )

        assert row["u_project"] == PROJECT
        assert row["u_project_name"] == "Atlas Analytics"

    def test_an_identity_with_no_display_text_is_kept_and_the_text_is_missing(self) -> None:
        row = convert_record(
            "incident",
            {"sys_id": "a" * 32, "u_project": pair(PROJECT, "")},
            TYPES_INCIDENT,
        )

        assert row["u_project"] == PROJECT
        assert row["u_project_name"] is None

    def test_an_empty_reference_has_neither(self) -> None:
        row = convert_record(
            "incident",
            {"sys_id": "a" * 32, "u_project": pair("", "")},
            TYPES_INCIDENT,
        )

        assert row["u_project"] is None
        assert row["u_project_name"] is None

    def test_a_field_the_response_did_not_return_changes_nothing(self) -> None:
        row = convert_record("incident", {"sys_id": "a" * 32}, TYPES_INCIDENT)

        assert "u_project" not in row
        assert "u_project_name" not in row

    def test_the_same_holds_on_a_request(self) -> None:
        row = convert_record(
            "sc_req_item",
            {"sys_id": "a" * 32, "variables.u_project": pair(PROJECT, "Orion Production")},
            TYPES_REQUEST,
        )

        assert (row["u_project"], row["u_project_name"]) == (PROJECT, "Orion Production")


class TestTheFirstResponseTime:
    def test_the_raw_utc_time_is_kept_and_an_empty_one_is_null(self) -> None:
        answered = convert_record(
            "incident",
            {
                "sys_id": "a" * 32,
                "u_first_response_at": pair("2026-10-14 02:54:17", "2026-10-14 05:54:17"),
            },
            TYPES_INCIDENT,
        )
        unanswered = convert_record(
            "incident",
            {"sys_id": "b" * 32, "u_first_response_at": pair("", "")},
            TYPES_INCIDENT,
        )

        # The raw side, in UTC, never the display time already moved to a user's zone.
        assert answered["u_first_response_at"].isoformat() == "2026-10-14T02:54:17+00:00"
        assert unanswered["u_first_response_at"] is None


class TestTheResourcesAreFourSeparateNumbers:
    def convert(self, **values: str) -> dict:
        record = {"sys_id": "a" * 32, **{key: pair(value, value) for key, value in values.items()}}
        return convert_record("sc_req_item", record, TYPES_REQUEST)

    def test_a_request_with_cpu_and_block_keeps_both_and_nothing_else(self) -> None:
        row = self.convert(u_cpu="2", u_block="150", u_memory="", u_object="")

        assert row["u_cpu"] == Decimal("2")
        assert row["u_block"] == Decimal("150")
        assert row["u_memory"] is None
        assert row["u_object"] is None

    def test_zero_is_zero_and_empty_is_not_asked_for(self) -> None:
        row = self.convert(u_cpu="0", u_memory="")

        assert row["u_cpu"] == Decimal("0")
        assert row["u_memory"] is None

    def test_decimals_are_not_truncated(self) -> None:
        assert self.convert(u_memory="7.25")["u_memory"] == Decimal("7.25")

    def test_a_value_that_is_not_a_number_fails_rather_than_becoming_zero(self) -> None:
        with pytest.raises(ServiceNowRecordConversionError):
            self.convert(u_cpu="a lot")


class TestTheUrgentVariableKeepsWhatItSaid:
    def convert(self, record: dict) -> dict:
        return convert_record("sc_req_item", {"sys_id": "a" * 32, **record}, TYPES_REQUEST)

    @pytest.mark.parametrize("raw", ["true", "false", "1", "0", "maybe"])
    def test_a_flat_key_keeps_its_text_whatever_it_is(self, raw: str) -> None:
        row = self.convert({"variables.is_an_urgent_production_issue": pair(raw, raw)})

        assert row["urgent_production_issue_raw"] == raw

    def test_an_explicit_false_is_the_text_false_and_not_nothing(self) -> None:
        row = self.convert({"variables.is_an_urgent_production_issue": "false"})

        assert row["urgent_production_issue_raw"] == "false"

    def test_a_nested_variables_object_is_read_too(self) -> None:
        row = self.convert({"variables": {"is_an_urgent_production_issue": "true"}})

        assert row["urgent_production_issue_raw"] == "true"

    def test_an_empty_answer_is_none(self) -> None:
        row = self.convert({"variables.is_an_urgent_production_issue": pair("", "")})

        assert row["urgent_production_issue_raw"] is None

    def test_an_answer_that_did_not_come_back_leaves_the_column_alone(self) -> None:
        """The API ignores a field name it does not know; that proves nothing was deleted."""
        row = self.convert({})

        assert "urgent_production_issue_raw" not in row


class TestNoReadIsAddedOrRemoved:
    """The inventory of the code that reads ServiceNow, pinned.

    Call sites of ``get_records`` / ``iter_records`` per module, as documented in
    ``docs/servicenow/FIELD_MAPPING.md``. Adding the owner's fields touched none of them; a
    change here is a read added or taken away, and has to be a decision, written down.
    """

    EXPECTED = {
        "jobs/servicenow_time_canary.py": 1,
        "services/activity_children/detect.py": 1,
        "services/activity_children/reconcile.py": 1,
        "services/activity_children/streams.py": 3,
        "services/activity_coordination/metadata.py": 7,
        "services/activity_coordination/record.py": 2,
        "services/servicenow/client.py": 7,
        "services/servicenow/discovery.py": 3,
        "services/servicenow/importer.py": 2,
        "services/sync/servicenow_sync.py": 2,
    }

    def test_the_call_sites_are_the_documented_ones(self) -> None:
        found: dict[str, int] = {}
        app = Path(BACKEND_DIR) / "app"
        for path in app.rglob("*.py"):
            count = len(re.findall(r"\.(?:iter_records|get_records)\(", path.read_text("utf-8")))
            if count:
                found[path.relative_to(app).as_posix()] = count

        assert found == self.EXPECTED

    def test_nothing_in_the_reads_writes(self) -> None:
        app = Path(BACKEND_DIR) / "app" / "services" / "servicenow"
        text = (app / "client.py").read_text("utf-8")

        assert re.search(r"\.(post|put|patch|delete)\(", text) is None
