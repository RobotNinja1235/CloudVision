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
        # Beside the text clause: a request carries the visibility rules (Closed Incomplete and On Hold
        # show nowhere; states -5 and 7 are not listed), an activity the two status rules (a status
        # and not cancelled).
        hidden = {CHANGE_TABLE: 2, REQUEST_ITEM_TABLE: 2}.get(table, 0)
        assert len(clauses) == 1 + hidden
        sql = str(clauses[-1])
        for field in fields:
            assert f"{table}.{field}" in sql
        assert "sys_id ILIKE" not in sql


def test_unresolved_service_filter_is_not_broadened_by_text_search() -> None:
    clauses = constraints(
        CHANGE_TABLE,
        filters=PlanFilters(services=("Redis",), text_terms=("cache",)),
        time_range=None,
    )
    # The service clause, the text clause and the two status rules of an activity.
    assert len(clauses) == 4
    assert any("business_service IN" in str(clause) for clause in clauses)
