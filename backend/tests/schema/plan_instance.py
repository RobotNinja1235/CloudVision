"""A mock ServiceNow that answers the hourly plans' queries.

The mirror tests' ``Instance`` understands one condition per clause and plain column names. The
plans ask more of an instance: a dot-walked column (``sc_item_option.sys_updated_on>=...``), a
negation (``name!=d_metadata``), a presence test (``request_item.cat_itemISNOTEMPTY``), an id list
(``element_idIN...``) and a union of two branches (``^NQ``). This serves a corpus through exactly
those, so a test can state what the *instance* would do with the query a plan wrote - and notice
when the plan wrote something the instance would read differently.

A row is a flat dict keyed by the name the plan asks for (``"sc_item_option.value"`` is a key, not a
nested object), which is what ``sysparm_fields`` with a dotted path returns. A value may be the raw
string or the ``{"value": ..., "display_value": ...}`` object ``sysparm_display_value=all`` returns.
"""

from __future__ import annotations

import re
from typing import Any

from tests.schema.test_strict_single_request import CountingInstance

_CLAUSE = re.compile(
    r"^(?P<field>[A-Za-z0-9_.]+?)(?P<op>ISNOTEMPTY|ISEMPTY|STARTSWITH|IN|>=|<=|!=|>|<|=)(?P<value>.*)$"
)


def raw(value: Any) -> str:
    """The stored side of a field, as a string ('' for nothing)."""
    if isinstance(value, dict):
        value = value.get("value")
    return "" if value is None else str(value)


#: Tables whose real column list is known. A condition on any other column of such a table is
#: **ignored** by ServiceNow - not an error, not an empty answer: the rows come back unfiltered.
#: The journal is the one that matters: it has only ``sys_created_on`` (no ``sys_updated_on``), and
#: a window written on the wrong clock quietly returned the whole journal every hour (measured on
#: the demonstration instance, 2026-11-07).
REAL_COLUMNS: dict[str, frozenset[str]] = {
    "sys_journal_field": frozenset(
        {"sys_id", "element", "element_id", "name", "value", "sys_created_by", "sys_created_on"}
    ),
}


#: A dot-walked condition the mock cannot resolve - it would need the referenced table's rows.
#: Treated as satisfied: the test that cares about it says so itself (the SLA definition's name).
UNRESOLVED_DOT_WALKS = frozenset({"sla.name"})


def matches(row: dict[str, Any], clause: str, columns: frozenset[str] | None = None) -> bool:
    found = _CLAUSE.match(clause)
    if found is None:
        raise AssertionError(f"unrecognised clause: {clause!r}")
    if columns is not None and found["field"] not in columns:
        return True  # the instance does not know the column, so it does not apply the condition
    if found["field"] in UNRESOLVED_DOT_WALKS and found["field"] not in row:
        return True
    actual = raw(row.get(found["field"]))
    operator, value = found["op"], found["value"]
    if operator == "ISNOTEMPTY":
        return actual != ""
    if operator == "ISEMPTY":
        return actual == ""
    if operator == "STARTSWITH":
        return actual.lower().startswith(value.lower())
    if operator == "IN":
        return actual in value.split(",")
    if operator == "!=":
        return actual != value
    if operator == "=":
        return actual == value
    # Timestamps in the instance's own text form compare in time order as text; a missing field
    # compares as the empty string, so it never satisfies a lower bound.
    if operator == ">=":
        return actual != "" and actual >= value
    if operator == "<=":
        return actual != "" and actual <= value
    if operator == ">":
        return actual != "" and actual > value
    return actual != "" and actual < value


def holds(row: dict[str, Any], parts: list[str], columns: frozenset[str] | None = None) -> bool:
    """One branch: its conditions are all true; ``^ORc`` is an alternative to the condition before
    it (``a^b^ORc`` is ``a AND (b OR c)``, as the instance reads it)."""
    values: list[bool] = []
    for part in parts:
        if part.startswith("OR") and values:
            values[-1] = values[-1] or matches(row, part[2:], columns)
        else:
            values.append(matches(row, part, columns))
    return all(values)


class PlanInstance(CountingInstance):
    """Serves a corpus through ``^NQ`` unions of dotted, negated, listed and presence conditions."""

    def __init__(
        self,
        corpus: dict[str, list[dict[str, Any]]],
        *,
        claim: int | None = None,
        send_count: bool = True,
        next_link: bool = False,
    ) -> None:
        super().__init__({}, claim=claim, send_count=send_count, next_link=next_link)
        self.corpus = {table: list(rows) for table, rows in corpus.items()}

    def _select(self, table: str, query: str) -> list[dict[str, Any]]:
        rows = self.corpus.get(table, [])
        columns = REAL_COLUMNS.get(table)
        branches = [
            [part for part in branch.split("^") if part and not part.startswith("ORDERBY")]
            for branch in query.split("^NQ")
        ]
        return [row for row in rows if any(holds(row, parts, columns) for parts in branches)]

    def fields_asked(self, table: str) -> set[str]:
        """Every field any request to ``table`` asked for (``sysparm_fields``)."""
        asked: set[str] = set()
        for request in self.requests:
            if request.url.path.endswith(table):
                asked.update(request.url.params.get("sysparm_fields", "").split(","))
        return asked

    def display_values(self, table: str) -> set[str | None]:
        return {
            request.url.params.get("sysparm_display_value")
            for request in self.requests
            if request.url.path.endswith(table)
        }
