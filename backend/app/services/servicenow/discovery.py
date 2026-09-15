"""Read-only ServiceNow schema discovery.

Evidence is gathered at three levels, strongest first:

* **Level A - dictionary metadata.** ``sys_dictionary`` states the internal
  name, label, type and reference target directly. When readable it is
  authoritative.
* **Level B - table sample.** One record is read and its keys inspected. This
  proves a field exists and shows its raw API shape, but not its declared type.
* **Level C - unresolved.** Neither level could confirm the field. Discovery
  records that fact and moves on.

Discovery never guesses. An unconfirmed field stays ``unresolved`` and an
ambiguous table stays ``needs_review`` with its candidates listed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.logging import get_logger
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.datasets import DATASET_SPECS, DatasetSpec, FieldSpec
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowConnectionError,
    ServiceNowError,
)
from app.services.servicenow.models import (
    DiscoveredField,
    DiscoveredTable,
    LogicalDataset,
    ServiceNowDiscoveryResult,
    StateChoice,
    TableStatus,
)

logger = get_logger(__name__)

#: Table used purely to prove that DNS, TLS, authentication and the Table API
#: all work. Tiny and universally present.
CONNECTIVITY_TABLE = "sys_user"


def _truthy(value: Any) -> bool | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes"}


def _display_of(value: Any) -> str | None:
    """Extract a display value from a ``sysparm_display_value=all`` payload."""
    if isinstance(value, dict):
        display = value.get("display_value")
        return str(display) if display not in (None, "") else None
    return str(value) if value not in (None, "") else None


def _display_if_present(value: Any) -> str | None:
    """Display value only when the payload actually carried one.

    A bare raw value must not be echoed back as a discovered label: the report
    would then claim a state mapping that the instance never supplied.
    """
    if isinstance(value, dict):
        display = value.get("display_value")
        return str(display) if display not in (None, "") else None
    return None


def _raw_of(value: Any) -> Any:
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def classify_raw_shape(value: Any) -> str | None:
    """Describe how a reference field arrives over the API.

    Phase 03 must persist stable source identity rather than a display label,
    so the difference matters.
    """
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        if "link" in value and "value" in value:
            return "link_object"
        if "value" in value:
            return "value_object"
        return "object"
    text = str(value)
    if len(text) == 32 and all(c in "0123456789abcdefABCDEF" for c in text):
        return "sys_id"
    return "display_string"


class DiscoveryEngine:
    """Drives read-only discovery for every configured logical dataset."""

    def __init__(
        self,
        client: ServiceNowClient,
        specs: dict[LogicalDataset, DatasetSpec] | None = None,
    ) -> None:
        self._client = client
        self._specs = specs if specs is not None else DATASET_SPECS

    # -- entry point -------------------------------------------------------

    def run(self) -> ServiceNowDiscoveryResult:
        """Discover every dataset, returning a complete result artifact."""
        result = ServiceNowDiscoveryResult(
            generated_at=datetime.now(tz=UTC),
            instance_host=self._client.host,
        )

        result.connection_ok = self._check_connectivity()
        if not result.connection_ok:
            # Never overwrite a good report with an empty "successful" one.
            raise ServiceNowConnectionError(
                "ServiceNow connectivity check failed; no discovery was performed."
            )

        for dataset, spec in self._specs.items():
            table = self.discover_dataset(spec)
            result.tables[dataset] = table
            result.warnings.extend(self._warnings_for(table))

        return result

    def _check_connectivity(self) -> bool:
        """Prove DNS, TLS, authentication and Table API access with one tiny read."""
        try:
            self._client.get_records(CONNECTIVITY_TABLE, fields=["sys_id"], limit=1)
        except ServiceNowAuthenticationError:
            raise
        except ServiceNowError:
            # The probe table may be restricted; fall back to any candidate.
            for spec in self._specs.values():
                for candidate in spec.table_candidates:
                    try:
                        self._client.get_records(candidate, fields=["sys_id"], limit=1)
                    except ServiceNowError:
                        continue
                    return True
            return False
        return True

    @staticmethod
    def _warnings_for(table: DiscoveredTable) -> list[str]:
        warnings: list[str] = []
        if table.status != "verified":
            warnings.append(
                f"{table.logical_dataset.value}: table is {table.status} "
                f"(candidates: {', '.join(table.candidates) or 'none'})"
            )
        for missing in table.missing_required_fields:
            warnings.append(f"{table.logical_dataset.value}: required field {missing} unresolved")
        # Only a dataset that *has* a lifecycle can be missing its values. A
        # dataset declaring no state field candidates has none by design - the
        # assignment-group mirror is reference data, and `sys_user_group.active`
        # is a boolean flag, not a ladder. Warning there described a deliberate
        # decision as an instance problem, which is the same mistake the
        # hardcoded `"state"` lookup made for Change before it was fixed below.
        declares_lifecycle = bool(DATASET_SPECS[table.logical_dataset].state_field_candidates)
        if table.internal_name and declares_lifecycle and not table.state_choices:
            warnings.append(f"{table.logical_dataset.value}: state values could not be enumerated")
        return warnings

    # -- per-dataset -------------------------------------------------------

    def discover_dataset(self, spec: DatasetSpec) -> DiscoveredTable:
        """Resolve one logical dataset to an internal table plus field mapping."""
        table = DiscoveredTable(
            logical_dataset=spec.dataset,
            candidates=list(spec.table_candidates),
            notes=list(spec.notes),
        )

        accepted, sample = self._select_table(spec, table)
        if accepted is None:
            table.status = "unresolved"
            return table

        table.internal_name = accepted
        table.evidence.append("table_api_accessible")

        dictionary = self._read_dictionary(accepted, table)
        sample_keys = set(sample or {})
        if sample is not None:
            table.evidence.append("sample_record_retrieved")
        else:
            table.notes.append(
                "Table is readable but empty; field discovery relied on dictionary metadata only."
            )

        for field_spec in spec.fields:
            table.fields[field_spec.logical_name] = self._discover_field(
                field_spec, dictionary, sample_keys, sample
            )

        # Which resolved field *is* the lifecycle one, per the dataset's own
        # declaration. Looked up by the spec's `state_field_candidates` rather
        # than by the literal logical name "state": Change keeps its lifecycle
        # in `u_state`, and a hardcoded name silently enumerated nothing for it
        # while reporting a warning that read like an instance problem.
        resolved_state = next(
            (
                discovered
                for discovered in table.fields.values()
                if discovered.internal_name in spec.state_field_candidates
            ),
            None,
        )
        if resolved_state and resolved_state.internal_name:
            table.state_field = resolved_state.internal_name
            table.state_choices = self._discover_state_choices(
                accepted, resolved_state.internal_name
            )

        table.status = self._table_status(table)
        return table

    @staticmethod
    def _table_status(table: DiscoveredTable) -> TableStatus:
        if table.missing_required_fields:
            return "needs_review"
        return "verified"

    def _select_table(
        self, spec: DatasetSpec, table: DiscoveredTable
    ) -> tuple[str | None, dict[str, Any] | None]:
        """Pick the first candidate that both exists and looks semantically right."""
        for candidate in spec.table_candidates:
            try:
                sample = self._client.get_table_sample(candidate)
            except ServiceNowError as exc:
                table.rejected_candidates[candidate] = type(exc).__name__
                continue

            if sample is None:
                # Readable but empty: acceptable, semantics cannot be checked.
                return candidate, None

            missing_markers = [m for m in spec.semantic_markers if m not in sample]
            if missing_markers:
                # Exists, but does not look like the intended dataset.
                table.rejected_candidates[candidate] = (
                    f"missing expected fields: {', '.join(missing_markers)}"
                )
                continue

            return candidate, sample

        return None, None

    def _read_dictionary(
        self, table_name: str, table: DiscoveredTable
    ) -> dict[str, dict[str, Any]]:
        """Level A evidence. Returns an empty mapping when metadata is restricted."""
        try:
            entries = self._client.get_dictionary_entries(table_name)
        except ServiceNowError as exc:
            table.notes.append(
                f"Dictionary metadata unavailable ({type(exc).__name__}); "
                "field discovery fell back to sample inspection."
            )
            return {}

        table.evidence.append("dictionary_metadata_read")
        mapping: dict[str, dict[str, Any]] = {}
        for entry in entries:
            element = _raw_of(entry.get("element"))
            if element:
                mapping[str(element)] = entry
        return mapping

    def _discover_field(
        self,
        spec: FieldSpec,
        dictionary: dict[str, dict[str, Any]],
        sample_keys: set[str],
        sample: dict[str, Any] | None,
    ) -> DiscoveredField:
        field = DiscoveredField(
            logical_name=spec.logical_name,
            required=spec.required,
            candidates=list(spec.candidates),
            notes=[spec.description] if spec.description else [],
        )

        for candidate in spec.candidates:
            entry = dictionary.get(candidate)
            if entry is not None:
                field.internal_name = candidate
                field.status = "verified"
                field.evidence.append("dictionary")
                field.label = _display_of(entry.get("column_label"))
                # Raw values drive Phase 03 column typing; the labels are
                # recorded only so a human can read the report.
                raw_type = _raw_of(entry.get("internal_type"))
                field.internal_type = str(raw_type) if raw_type not in (None, "") else None
                field.internal_type_label = _display_if_present(entry.get("internal_type"))
                raw_reference = _raw_of(entry.get("reference"))
                field.reference = str(raw_reference) if raw_reference not in (None, "") else None
                field.reference_label = _display_if_present(entry.get("reference"))
                max_length = _raw_of(entry.get("max_length"))
                field.max_length = int(max_length) if str(max_length or "").isdigit() else None
                active = _truthy(_raw_of(entry.get("active")))
                if active is False:
                    field.notes.append("Dictionary marks this column inactive.")
                if candidate in sample_keys and sample is not None:
                    field.evidence.append("sample")
                    field.raw_shape = classify_raw_shape(sample.get(candidate))
                return field

        for candidate in spec.candidates:
            if candidate in sample_keys and sample is not None:
                field.internal_name = candidate
                # A sample proves existence, not the declared type, so this is
                # weaker than dictionary evidence and is labelled as such.
                field.status = "candidate"
                field.evidence.append("sample")
                field.raw_shape = classify_raw_shape(sample.get(candidate))
                field.notes.append(
                    "Inferred from a sample record; dictionary metadata did not confirm it."
                )
                return field

        field.status = "unresolved"
        return field

    def _discover_state_choices(self, table_name: str, state_field: str) -> list[StateChoice]:
        """Enumerate raw/display state pairs.

        The instance is the source of truth: generic ServiceNow knowledge about
        which number means "Closed" is never assumed.
        """
        choices: list[StateChoice] = []
        try:
            entries = self._client.get_choice_entries(table_name, state_field)
        except ServiceNowError:
            entries = []

        for entry in entries:
            raw = _raw_of(entry.get("value"))
            if raw in (None, ""):
                continue
            choices.append(
                StateChoice(
                    raw_value=str(raw),
                    display_value=_display_of(entry.get("label")),
                    inactive=_truthy(_raw_of(entry.get("inactive"))),
                    language=_display_of(entry.get("language")),
                    source="choice_metadata",
                )
            )
        if choices:
            return choices

        # Fallback: observe raw/display pairs on a small sample of real records.
        return self._sample_state_choices(table_name, state_field)

    def _sample_state_choices(self, table_name: str, state_field: str) -> list[StateChoice]:
        try:
            records = self._client.get_records(
                table_name, fields=[state_field], limit=50, display_value="all"
            )
        except ServiceNowError:
            return []

        seen: dict[str, StateChoice] = {}
        for record in records:
            value = record.get(state_field)
            raw = _raw_of(value)
            if raw in (None, ""):
                continue
            key = str(raw)
            if key not in seen:
                seen[key] = StateChoice(
                    raw_value=key,
                    display_value=_display_if_present(value),
                    source="sample",
                )
        return [seen[key] for key in sorted(seen)]


def discover(
    client: ServiceNowClient,
    specs: dict[LogicalDataset, DatasetSpec] | None = None,
) -> ServiceNowDiscoveryResult:
    """Convenience wrapper around :class:`DiscoveryEngine`."""
    return DiscoveryEngine(client, specs).run()


__all__ = [
    "CONNECTIVITY_TABLE",
    "DiscoveryEngine",
    "classify_raw_shape",
    "discover",
]
