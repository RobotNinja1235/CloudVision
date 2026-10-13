"""Concept discovery can reach authored operational text without losing typed filters."""

from app.models.servicenow import CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE
from app.services.assistant.plans import PlanFilters
from app.services.assistant.structured_queries import constraints


def test_text_search_includes_authored_fields_for_each_event_table() -> None:
    expected = {
        CHANGE_TABLE: ("short_description", "description", "business_service"),
        INCIDENT_TABLE: ("description", "comments", "work_notes"),
        PROBLEM_TABLE: ("description", "cause_notes"),
        REQUEST_ITEM_TABLE: ("short_description", "description"),
    }
    for table, fields in expected.items():
        clauses = constraints(table, filters=PlanFilters(text_terms=("Redis",)), time_range=None)
        assert len(clauses) == 1
        sql = str(clauses[0])
        for field in fields:
            assert f"{table}.{field}" in sql
        assert "sys_id ILIKE" not in sql


def test_unresolved_service_filter_is_not_broadened_by_text_search() -> None:
    clauses = constraints(
        CHANGE_TABLE,
        filters=PlanFilters(services=("Redis",), text_terms=("cache",)),
        time_range=None,
    )
    assert len(clauses) == 2
    assert "business_service IN" in str(clauses[0])
