"""Phase 11 under ChangeForge: renamed fields, and per-dataset capability.

Customer/company is unsupported on two datasets for two different reasons, and
supported on the other two. The interesting assertions are the ones that stop a
missing dimension being handled by degrading it everywhere: an incident
customer question is still answerable, and is not made less correct by a Change
question that is not.
"""

from __future__ import annotations

import pytest

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.plans import AverageField, GroupDimension, PlanFilters, TimeAxis
from app.services.assistant.structured_queries import (
    UnsupportedQueryError,
    constraints,
    supports_axis,
    supports_dimension,
)

CUSTOMER_FILTER = PlanFilters(customers=("c" * 32,))


class TestChangeFieldMappings:
    """The renames the assistant has to follow."""

    def test_the_average_fields_use_the_canonical_names(self) -> None:
        assert AverageField.DURATION_ACTUAL == "db_actual_duration"
        assert AverageField.UNUSED_PERCENT == "db_actual_unused_percents"
        assert AverageField.EXCEEDED_PERCENT == "db_actual_percents_exceeded"
        assert AverageField.DURATION_DELAY == "db_delay_duration"

    def test_planned_duration_reads_db_duration(self) -> None:
        """Never `end_date - start_date`: that authority is superseded."""
        assert AverageField.PLANNED_DURATION == "db_duration"

    def test_no_average_field_uses_an_old_name(self) -> None:
        superseded = {
            "duration_actual_db",
            "unused_percent_actual_db",
            "exceeded_percent_actual_db",
            "duration_delay_db",
        }
        assert {field.value for field in AverageField} & superseded == set()

    def test_the_actual_start_axis_maps_to_the_renamed_column(self) -> None:
        assert supports_axis(CHANGE_TABLE, TimeAxis.ACTUAL_START)

    def test_change_type_grouping_still_works(self) -> None:
        assert supports_dimension(CHANGE_TABLE, GroupDimension.CHANGE_TYPE)


class TestCustomerCapabilityIsPerDataset:
    def test_change_does_not_support_customer_grouping(self) -> None:
        """`company` was dropped by the amendment."""
        assert not supports_dimension(CHANGE_TABLE, GroupDimension.CUSTOMER)

    def test_problem_does_not_support_customer_grouping(self) -> None:
        """A correction, not a removal: Problem never mirrored `company`."""
        assert not supports_dimension(PROBLEM_TABLE, GroupDimension.CUSTOMER)

    def test_incident_still_supports_customer_grouping(self) -> None:
        assert supports_dimension(INCIDENT_TABLE, GroupDimension.CUSTOMER)

    def test_request_item_still_supports_customer_grouping(self) -> None:
        assert supports_dimension(REQUEST_ITEM_TABLE, GroupDimension.CUSTOMER)

    def test_a_change_customer_filter_is_refused_rather_than_ignored(self) -> None:
        """Silently dropping the constraint would answer a different question."""
        with pytest.raises(UnsupportedQueryError):
            constraints(CHANGE_TABLE, filters=CUSTOMER_FILTER, time_range=None)

    def test_a_problem_customer_filter_is_refused_rather_than_ignored(self) -> None:
        with pytest.raises(UnsupportedQueryError):
            constraints(PROBLEM_TABLE, filters=CUSTOMER_FILTER, time_range=None)

    def test_an_incident_customer_filter_still_builds_a_clause(self) -> None:
        clauses = constraints(INCIDENT_TABLE, filters=CUSTOMER_FILTER, time_range=None)
        assert len(clauses) == 1

    def test_a_request_customer_filter_still_builds_a_clause(self) -> None:
        """The customer clause, beside the visibility rule every request query carries (a request
        in Closed Incomplete or On Hold is shown nowhere)."""
        clauses = constraints(REQUEST_ITEM_TABLE, filters=CUSTOMER_FILTER, time_range=None)
        rendered = [
            str(clause.compile(compile_kwargs={"literal_binds": True})) for clause in clauses
        ]
        assert len(clauses) == 3  # the customer, the visibility rule and the hidden states -5 and 7
        assert any("company IN" in sql for sql in rendered)
        assert any("state NOT IN (4, 5)" in sql for sql in rendered)

    def test_no_generated_change_sql_can_reference_company(self) -> None:
        """The column is gone, so the only safe outcome is a refusal."""
        with pytest.raises(UnsupportedQueryError, match="company"):
            constraints(CHANGE_TABLE, filters=CUSTOMER_FILTER, time_range=None)

    def test_no_generated_problem_sql_can_reference_company(self) -> None:
        with pytest.raises(UnsupportedQueryError, match="company"):
            constraints(PROBLEM_TABLE, filters=CUSTOMER_FILTER, time_range=None)

    def test_the_dimension_is_not_degraded_globally(self) -> None:
        """Two tables lacking it is not a reason to remove it from the other two.

        This is the assertion that would fail if someone "fixed" the
        unsupported cases by deleting CUSTOMER from the dimension map.
        """
        supported = {
            table
            for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE)
            if supports_dimension(table, GroupDimension.CUSTOMER)
        }
        assert supported == {INCIDENT_TABLE, REQUEST_ITEM_TABLE}


class TestOtherDimensionsAreUnaffected:
    def test_team_is_supported_everywhere(self) -> None:
        for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            assert supports_dimension(table, GroupDimension.TEAM)

    def test_state_is_supported_everywhere(self) -> None:
        for table in (CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE):
            assert supports_dimension(table, GroupDimension.STATE)

    def test_change_still_supports_service(self) -> None:
        assert supports_dimension(CHANGE_TABLE, GroupDimension.SERVICE)
