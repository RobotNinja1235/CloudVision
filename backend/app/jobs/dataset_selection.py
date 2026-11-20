"""Shared ``--table`` handling for the ServiceNow commands.

Both the historical import and the incremental sync accept the same flag, and
both must resolve it the same way. Two copies would drift - one would learn
about a new dataset and the other would keep rejecting it.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.servicenow import registry
from app.services.servicenow.models import LogicalDataset


def resolve_datasets(
    requested: Sequence[str] | None,
    schema_tables: dict[LogicalDataset, str],
    order: Sequence[LogicalDataset],
) -> tuple[LogicalDataset, ...]:
    """Map ``--table`` values to logical datasets.

    Accepts either the logical name or the internal ServiceNow table name, so
    an operator reading a failure log can paste back exactly what they saw.
    """
    if not requested:
        # No table named: what the registry reads. A table it switched off (the group names, since
        # 2026-11-07) is read only when an operator names it.
        return tuple(
            dataset
            for dataset in order
            if dataset not in schema_tables or registry.table_enabled(schema_tables[dataset])
        )

    by_internal = {internal: dataset for dataset, internal in schema_tables.items()}
    selected: list[LogicalDataset] = []
    for value in requested:
        key = value.strip()
        matched: LogicalDataset | None = None
        for dataset in LogicalDataset:
            if key == dataset.value:
                matched = dataset
                break
        if matched is None:
            matched = by_internal.get(key)
        if matched is None:
            known = ", ".join(d.value for d in LogicalDataset)
            internals = ", ".join(sorted(by_internal))
            raise SystemExit(
                f"Unknown --table {value!r}. Logical datasets: {known}. "
                f"Internal tables: {internals}."
            )
        if matched not in selected:
            selected.append(matched)
    # Preserve the deterministic processing order regardless of flag order.
    return tuple(dataset for dataset in order if dataset in selected)


__all__ = ["resolve_datasets"]
