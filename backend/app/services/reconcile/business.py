"""Focused checks of meaning that a cell-by-cell comparison cannot make on its own (brief 33.10).

A column retired on purpose is not a loss *if* the same information now arrives another way. These
checks say whether it does, per record, with both values - they do not copy anything and they do not
force the two sides to agree.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

#: old retired ``sc_req_item`` column -> the new side's form fact that carries its meaning.
RESOURCES: dict[str, tuple[str, str]] = {
    "u_cpu": ("cpu_gb", "GB"),
    "u_memory": ("memory_gb", "GB"),
    "u_object": ("object_storage_tb", "TB"),
    "u_block": ("block_storage_tb", "TB"),
}

PROVEN = "lineage_proven"
VALUE_DIFFERS = "value_differs"
LOST = "old_value_without_new_fact"
NEW_ONLY = "new_fact_without_old_column"
BOTH_EMPTY = "both_empty"
NOT_IN_NEW = "request_absent_on_new_side"


def _number(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def budget_lineage(
    old: Connection, new: Connection, old_schema: str, new_schema: str, *, examples: int = 5
) -> dict[str, Any]:
    """Per request and resource: did the retired column's value reach the new form fact?"""
    old_rows = old.execute(
        text(
            f'SELECT sys_id, u_cpu, u_memory, u_object, u_block FROM "{old_schema}".sc_req_item'  # noqa: S608
        )
    ).all()
    facts = {
        row[0]: row[1:]
        for row in new.execute(
            text(
                "SELECT request_item_sys_id, cpu_gb, memory_gb, object_storage_tb, "  # noqa: S608
                "block_storage_tb, "
                f'resources_source FROM "{new_schema}".request_item_variables'
            )
        )
    }
    still_in_column = new.execute(
        text(
            f'SELECT count(*) FROM "{new_schema}".sc_req_item '  # noqa: S608
            "WHERE u_cpu IS NOT NULL OR u_memory IS NOT NULL OR u_object IS NOT NULL "
            "OR u_block IS NOT NULL"
        )
    ).scalar_one()
    counts: dict[str, Counter[str]] = {name: Counter() for name in RESOURCES}
    sample: list[dict[str, Any]] = []
    order = list(RESOURCES)
    for sys_id, *values in old_rows:
        record = facts.get(sys_id)
        for index, column in enumerate(order):
            was = _number(values[index])
            now = _number(record[index]) if record else None
            if record is None:
                state = NOT_IN_NEW if was is not None else BOTH_EMPTY
            elif was is None and now is None:
                state = BOTH_EMPTY
            elif was is None:
                state = NEW_ONLY
            elif now is None:
                state = LOST
            elif was == now:
                state = PROVEN
            else:
                state = VALUE_DIFFERS
            counts[column][state] += 1
            if state in (LOST, VALUE_DIFFERS, NOT_IN_NEW) and len(sample) < examples * 4:
                sample.append(
                    {
                        "request": sys_id,
                        "resource": column,
                        "state": state,
                        "old": str(was),
                        "new": None if now is None else str(now),
                    }
                )
    sources = Counter(str(row[4]) for row in facts.values())
    return {
        "check": "budget answers: retired sc_req_item columns versus the new form facts",
        "resources": {name: dict(item) for name, item in counts.items()},
        "new_side_requests_with_a_value_in_a_retired_column": still_in_column,
        "new_side_resources_source": dict(sources),
        "examples": sample,
        "reading": (
            f"{PROVEN}: the retired column's value is the form fact's value. "
            f"{LOST}: the old column "
            "had a value and no fact carries it (lineage not proven). The new side must not read a "
            "retired column: its count above should be zero."
        ),
    }
