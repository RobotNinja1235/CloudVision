"""Resolved source mapping consumed by later phases.

Phase 03 must never parse the Markdown report. It reads ``discovery.json``,
optionally layered with a hand-approved override file, and gets back a
:class:`ResolvedServiceNowSchema` whose required mappings are guaranteed
present.

The override file exists for the case discovery cannot settle on its own: two
plausible tables, or a field the instance exposes under a name CloudVision did
not think to probe. It carries schema mapping only, never credentials.

TOML is used rather than YAML because ``tomllib`` is in the standard library:
the closed-network deployment gains no new dependency.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.paths import REPO_ROOT
from app.services.servicenow import registry
from app.services.servicenow.datasets import dataset_spec
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.models import (
    DISCOVERY_SCHEMA_VERSION,
    LogicalDataset,
    ServiceNowDiscoveryResult,
)

DEFAULT_DISCOVERY_PATH = REPO_ROOT / "docs" / "servicenow" / "discovery.json"
DEFAULT_OVERRIDES_PATH = REPO_ROOT / "config" / "servicenow_source_overrides.toml"

#: Timestamp column the incremental sync filters on. Overridable per dataset
#: in the approved overrides file.
DEFAULT_IMPORT_DATE_FIELD = "sys_updated_on"

#: Timestamp column the *historical baseline* is selected by, per dataset.
#:
#: Change is `sys_created_on` under ChangeForge: the baseline is one year of
#: Change *history*, and a Change created three years ago does not belong in it
#: merely because someone touched it last week. The other three datasets keep
#: `sys_updated_on`, because this amendment changes Change and nothing else.
DEFAULT_BASELINE_DATE_FIELD = "sys_updated_on"
BASELINE_DATE_FIELD_BY_DATASET: dict[str, str] = {
    LogicalDataset.CHANGES.value: "sys_created_on",
}

#: Datasets whose historical baseline is the **whole table**, not a time window.
#:
#: The window exists because event tables are unbounded history: a year of
#: Changes is a deliberate scope decision, and importing all of it would pull
#: records nothing will ever ask about. Reference data is the opposite. A group
#: is not "old news" because nobody edited it recently - it is the current
#: authoritative answer to what a record's `assignment_group` means, and its
#: `sys_updated_on` says when the row was last *edited*, not when it was last
#: relevant.
#:
#: This is not hypothetical. On the live instance 42 of 56 groups were last
#: touched more than a year ago, and three of them - `Database`, `Openspace` and
#: `Hardware` - are referenced by current Incident, Problem and Request Item
#: rows. A windowed baseline imports 14 groups, resolves nine of the twelve
#: identities the mirrors actually hold, and leaves the other three rendering as
#: "צוות לא ממופה" - the exact defect the mirror was added to fix, fixed for
#: three quarters of the data.
#:
#: `services` is deliberately **not** here. It has the same shape of exposure -
#: one of its 26 rows predates the window - but that row is `All`, a 2014
#: umbrella configuration item rather than a cloud service, and the accepted
#: Phase 15.3 population is the other 25. Adding it would change the indexed
#: company-knowledge corpus to gain a service that is not one.
UNWINDOWED_DATASETS: frozenset[str] = frozenset({LogicalDataset.USER_GROUPS.value})


@dataclass(frozen=True)
class ResolvedTable:
    """One logical dataset bound to a concrete ServiceNow table and columns."""

    logical_dataset: LogicalDataset
    internal_name: str
    #: logical field name -> ServiceNow internal column name
    fields: dict[str, str]
    #: ServiceNow internal column name -> ServiceNow internal type. Drives
    #: both the PostgreSQL column type and the import-time conversion.
    field_types: dict[str, str] = field(default_factory=dict)
    state_field: str | None = None
    #: raw state value -> display label, as observed on the instance
    state_values: dict[str, str] = field(default_factory=dict)
    #: Timestamp column the historical import filters on. `sys_updated_on`
    #: for every dataset: it is the one field guaranteed present on all of
    #: them, and it is the same field incremental sync will use, so the
    #: handoff between the two is expressed in one consistent dimension.
    #: This is an ingestion boundary, not a business date filter.
    import_date_field: str = DEFAULT_IMPORT_DATE_FIELD
    #: Timestamp column the one-time historical baseline is selected by. Equal
    #: to `import_date_field` for every dataset except Change, where
    #: ChangeForge defines the population by creation time. Kept separate
    #: because the incremental sync must keep using `sys_updated_on`: it asks
    #: "what may have changed", which creation time cannot answer.
    baseline_date_field: str = DEFAULT_BASELINE_DATE_FIELD
    #: Whether the historical baseline is bounded by a time window at all.
    #:
    #: True for every event dataset. False for reference data, where the whole
    #: table *is* the baseline - see :data:`UNWINDOWED_DATASETS`. This affects
    #: the one-time baseline only: incremental sync afterwards is driven by the
    #: watermark and is identical either way.
    windowed_baseline: bool = True

    def column(self, logical_name: str) -> str:
        """Return the internal column for a logical field, or raise."""
        try:
            return self.fields[logical_name]
        except KeyError as exc:
            raise ServiceNowConfigurationError(
                f"Logical field {logical_name!r} is not mapped for {self.logical_dataset.value}."
            ) from exc


@dataclass(frozen=True)
class ResolvedServiceNowSchema:
    """The validated mapping later phases build the mirror schema from."""

    source_mapping_version: int
    instance_host: str
    tables: dict[LogicalDataset, ResolvedTable]

    def table(self, dataset: LogicalDataset) -> ResolvedTable:
        try:
            return self.tables[dataset]
        except KeyError as exc:
            raise ServiceNowConfigurationError(
                f"Logical dataset {dataset.value!r} has no resolved mapping."
            ) from exc


def load_discovery_result(path: Path | None = None) -> ServiceNowDiscoveryResult:
    """Read and validate a discovery artifact."""
    target = path or DEFAULT_DISCOVERY_PATH
    if not target.exists():
        raise ServiceNowConfigurationError(
            f"No discovery artifact at {target}. Run: python -m app.jobs.servicenow_discover"
        )
    payload = json.loads(target.read_text(encoding="utf-8"))
    version = payload.get("discovery_schema_version")
    if version != DISCOVERY_SCHEMA_VERSION:
        raise ServiceNowConfigurationError(
            f"Discovery artifact uses schema version {version!r}, "
            f"this build understands {DISCOVERY_SCHEMA_VERSION}. Re-run discovery."
        )
    return ServiceNowDiscoveryResult.model_validate(payload)


def load_overrides(path: Path | None = None) -> dict[str, Any]:
    """Read the optional approved override file."""
    target = path or DEFAULT_OVERRIDES_PATH
    if not target.exists():
        return {}
    with target.open("rb") as handle:
        data = tomllib.load(handle)
    # A mapping file must never carry credentials; fail loudly if one appears.
    for forbidden in ("password", "token", "username", "secret"):
        if forbidden in json.dumps(data).lower():
            raise ServiceNowConfigurationError(
                f"{target.name} appears to contain a credential-like key "
                f"({forbidden!r}). This file holds schema mapping only."
            )
    return data


def resolve_schema(
    discovery: ServiceNowDiscoveryResult,
    overrides: dict[str, Any] | None = None,
    *,
    required_datasets: set[LogicalDataset] | None = None,
) -> ResolvedServiceNowSchema:
    """Combine discovery output with approved overrides into a final mapping.

    Raises when a required dataset or a required field is still unresolved:
    later phases must never mirror a guessed column name.
    """
    overrides = overrides or {}
    wanted = required_datasets if required_datasets is not None else set(discovery.tables)
    resolved: dict[LogicalDataset, ResolvedTable] = {}
    problems: list[str] = []

    for dataset in sorted(wanted, key=lambda d: d.value):
        table = discovery.tables.get(dataset)
        override = overrides.get(dataset.value, {})

        internal_name = override.get("table") or (table.internal_name if table else None)
        if not internal_name:
            problems.append(f"{dataset.value}: no internal table resolved")
            continue

        # The current specification is the authority on what may become live.
        # The artifact is evidence of what was found on the instance once, and
        # the override file is a human resolving an ambiguity - neither may
        # widen the contract the code declares today.
        specs = {spec.logical_name: spec for spec in dataset_spec(dataset).fields}

        field_map: dict[str, str] = {}
        unresolved_required: list[str] = []
        rejected: list[str] = []

        if table is not None:
            for logical_name, discovered in table.fields.items():
                spec = specs.get(logical_name)
                if spec is None:
                    # A logical field the dataset no longer asks for. Retained
                    # in the evidence deliberately; simply not live.
                    continue
                if not discovered.internal_name:
                    if spec.required:
                        unresolved_required.append(logical_name)
                    continue
                if discovered.internal_name not in spec.candidates:
                    # The artifact names a physical column this field is no
                    # longer allowed to resolve to - a stale artifact written
                    # before the candidate list was narrowed. Recording the
                    # rejection rather than skipping quietly: the difference
                    # between "this field is unresolved" and "this field points
                    # somewhere it may not" is what an operator needs to know.
                    rejected.append(
                        f"{logical_name} -> {discovered.internal_name!r} "
                        f"(allowed: {', '.join(spec.candidates)})"
                    )
                    if spec.required:
                        unresolved_required.append(logical_name)
                    continue
                field_map[logical_name] = discovered.internal_name

        # Overrides resolve ambiguity *inside* the current contract. A human
        # reviewed the instance and decided - between the candidates the code
        # declares, not beyond them. An override naming an undeclared column is
        # a configuration error, and is reported as one rather than obeyed or
        # silently dropped: both of those turn a mistake into a mapping nobody
        # meant to make.
        for raw_key, raw_value in (override.get("fields") or {}).items():
            logical_name, internal = str(raw_key), str(raw_value)
            spec = specs.get(logical_name)
            if spec is None:
                rejected.append(
                    f"override {logical_name!r} is not a field of {dataset.value} "
                    f"(known: {', '.join(sorted(specs))})"
                )
                continue
            if internal not in spec.candidates:
                rejected.append(
                    f"override {logical_name} -> {internal!r} is not an accepted "
                    f"source column (allowed: {', '.join(spec.candidates)})"
                )
                continue
            field_map[logical_name] = internal

        # A required field the artifact never mentions at all. The loop above
        # only sees what the artifact contains, so absence has to be checked
        # against the specification instead of inferred from it.
        missing_entirely = [
            name
            for name, spec in specs.items()
            if spec.required and name not in field_map and name not in unresolved_required
        ]
        unresolved_required.extend(missing_entirely)

        if rejected:
            problems.append(
                f"{dataset.value}: source mapping outside the accepted contract: "
                + "; ".join(sorted(rejected))
            )
            continue

        still_missing = [name for name in unresolved_required if name not in field_map]
        if still_missing:
            problems.append(
                f"{dataset.value}: required field(s) unresolved: {', '.join(sorted(still_missing))}"
            )
            continue

        state_values = {
            choice.raw_value: choice.display_value or ""
            for choice in (table.state_choices if table else [])
        }
        state_values.update(
            {str(k): str(v) for k, v in (override.get("state_values") or {}).items()}
        )

        field_types: dict[str, str] = {}
        if table is not None:
            for discovered in table.fields.values():
                if discovered.internal_name and discovered.internal_type:
                    field_types[discovered.internal_name] = discovered.internal_type
        field_types.update({str(k): str(v) for k, v in (override.get("field_types") or {}).items()})
        # The registry declares the type of the typed columns it added (a company field the
        # discovery run never looked at). Discovery and the approved overrides win; this only fills
        # what neither said, so no column is left without a type.
        for column, declared_type in registry.column_types_of(str(internal_name)).items():
            field_types.setdefault(column, declared_type)

        import_date_field = str(override.get("import_date_field") or DEFAULT_IMPORT_DATE_FIELD)
        baseline_date_field = str(
            override.get("baseline_date_field")
            or BASELINE_DATE_FIELD_BY_DATASET.get(dataset.value, DEFAULT_BASELINE_DATE_FIELD)
        )
        # The import boundary must be a column the mapping actually resolves,
        # otherwise the historical query would filter on a field that is not
        # mirrored. Its *type* is validated separately, by the importer.
        if table is not None and import_date_field not in set(field_map.values()):
            problems.append(
                f"{dataset.value}: import_date_field {import_date_field!r} is not a "
                "resolved column on this table"
            )
            continue
        if table is not None and baseline_date_field not in set(field_map.values()):
            problems.append(
                f"{dataset.value}: baseline_date_field {baseline_date_field!r} is not a "
                "resolved column on this table"
            )
            continue

        resolved[dataset] = ResolvedTable(
            logical_dataset=dataset,
            internal_name=str(internal_name),
            fields=field_map,
            field_types=field_types,
            state_field=override.get("state_field") or (table.state_field if table else None),
            state_values=state_values,
            import_date_field=import_date_field,
            baseline_date_field=baseline_date_field,
            windowed_baseline=dataset.value not in UNWINDOWED_DATASETS,
        )

    if problems:
        raise ServiceNowConfigurationError(
            "ServiceNow source mapping is not ready:\n  - " + "\n  - ".join(problems)
        )

    return ResolvedServiceNowSchema(
        source_mapping_version=discovery.source_mapping_version,
        instance_host=discovery.instance_host,
        tables=resolved,
    )


def load_resolved_schema(
    discovery_path: Path | None = None,
    overrides_path: Path | None = None,
    *,
    required_datasets: set[LogicalDataset] | None = None,
) -> ResolvedServiceNowSchema:
    """Load discovery plus overrides and return the validated mapping."""
    return resolve_schema(
        load_discovery_result(discovery_path),
        load_overrides(overrides_path),
        required_datasets=required_datasets,
    )


__all__ = [
    "DEFAULT_DISCOVERY_PATH",
    "DEFAULT_IMPORT_DATE_FIELD",
    "DEFAULT_OVERRIDES_PATH",
    "UNWINDOWED_DATASETS",
    "ResolvedServiceNowSchema",
    "ResolvedTable",
    "load_discovery_result",
    "load_overrides",
    "load_resolved_schema",
    "resolve_schema",
]
