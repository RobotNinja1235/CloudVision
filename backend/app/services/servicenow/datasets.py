"""What discovery looks for, per logical dataset.

Everything here is a *candidate*, never an assumption. The planning material
uses several names inconsistently (``request_change`` vs ``change_request``,
``item_req_sc`` vs the standard requested-item table, ``on_updated_sys`` vs
``sys_updated_on``), so each candidate must be confirmed against the live
instance before it is used.

Discovery never silently accepts the first candidate that returns HTTP 200:
a table also has to look semantically right, which is what
:data:`DatasetSpec.semantic_markers` checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.servicenow.models import LogicalDataset


@dataclass(frozen=True)
class FieldSpec:
    """One logical field and the internal names it might carry."""

    logical_name: str
    #: Ordered by preference. The first candidate confirmed on the instance wins.
    candidates: tuple[str, ...]
    #: A missing required field blocks Phase 03 for this dataset.
    required: bool = False
    description: str = ""


@dataclass(frozen=True)
class DatasetSpec:
    """Candidate tables and wanted fields for one logical dataset."""

    dataset: LogicalDataset
    table_candidates: tuple[str, ...]
    fields: tuple[FieldSpec, ...]
    #: Internal field names that a table of this kind should expose. Used to
    #: reject a table that merely exists but is not the intended dataset.
    semantic_markers: tuple[str, ...] = ()
    state_field_candidates: tuple[str, ...] = ("state",)
    notes: tuple[str, ...] = field(default_factory=tuple)


# Present on every ServiceNow table CloudVision mirrors. `sys_id` is the stable
# logical identity and `sys_updated_on` drives incremental synchronisation, so
# both are required everywhere.
COMMON_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("sys_id", ("sys_id",), required=True, description="Stable source identity"),
    FieldSpec(
        "sys_updated_on",
        # `on_updated_sys` appears in the planning document; it is treated as a
        # naming inconsistency to resolve, not as a second field to create.
        ("sys_updated_on", "on_updated_sys"),
        required=True,
        description="Source update timestamp; drives the sync watermark",
    ),
    FieldSpec("sys_created_on", ("sys_created_on",), description="Source creation timestamp"),
    FieldSpec("number", ("number",), description="Human-facing record number"),
    FieldSpec("state", ("state",), required=True, description="Lifecycle state"),
    FieldSpec("active", ("active",), description="Whether the record is open"),
    FieldSpec("short_description", ("short_description",), description="Title"),
    FieldSpec("description", ("description",), description="Full description"),
    FieldSpec(
        "assignment_group",
        ("assignment_group", "u_team", "support_group"),
        description="Responsible team",
    ),
    FieldSpec("assigned_to", ("assigned_to",), description="Responsible person"),
)


CHANGE_FIELDS: tuple[FieldSpec, ...] = COMMON_FIELDS + (
    FieldSpec(
        "planned_start",
        ("start_date", "planned_start_date", "work_start", "date_start", "u_planned_start"),
        required=True,
        description="Planned start; drives the weekly calendar and delay metrics",
    ),
    FieldSpec(
        "planned_end",
        ("end_date", "planned_end_date", "work_end", "date_end", "u_planned_end"),
        required=True,
        description="Planned end; drives the weekly calendar and delay metrics",
    ),
    FieldSpec(
        "planned_duration",
        ("duration", "work_duration", "u_duration"),
        description=(
            "A distinct planned-duration column, if the instance defines one. "
            "Otherwise the planned window is planned_end - planned_start."
        ),
    ),
    FieldSpec(
        "source_duration",
        ("calendar_duration", "business_duration"),
        description=(
            "ServiceNow source duration field, mirrored as a raw source fact. "
            "CloudVision does not use this field as its planned-duration or "
            "actual-duration authority."
        ),
    ),
    FieldSpec(
        "work_start",
        ("work_start",),
        description=(
            "ServiceNow actual start. CloudVision still derives its own "
            "date_start_actual_db from state transitions."
        ),
    ),
    FieldSpec(
        "work_end",
        ("work_end",),
        description="ServiceNow actual end. See work_start.",
    ),
    FieldSpec(
        "implementation_plan",
        ("implementation_plan", "u_implementation", "work_notes"),
        description="Implementation steps; a priority input for AI classification",
    ),
    FieldSpec("close_notes", ("close_notes",), description="Closure summary"),
    FieldSpec(
        "service",
        ("business_service", "service_offering", "cmdb_ci", "u_service"),
        description="Affected service",
    ),
    FieldSpec("company", ("company",), description="Customer, when modelled"),
    FieldSpec("change_type", ("type", "category"), description="Native ServiceNow change type"),
)


INCIDENT_FIELDS: tuple[FieldSpec, ...] = COMMON_FIELDS + (
    FieldSpec("priority", ("priority",), required=True, description="Original priority"),
    FieldSpec("urgency", ("urgency",), description="Original urgency"),
    FieldSpec("impact", ("impact",), description="Original impact"),
    FieldSpec("opened_at", ("opened_at",), required=True, description="Ticket open time"),
    FieldSpec("resolved_at", ("resolved_at", "closed_at"), description="Resolution time"),
    FieldSpec("caller", ("caller_id", "opened_by"), description="Reporting person"),
    FieldSpec("company", ("company", "account"), description="Customer"),
    FieldSpec(
        "service",
        ("business_service", "service_offering", "cmdb_ci"),
        description="Affected service",
    ),
    FieldSpec(
        "comments",
        ("comments", "comments_and_work_notes"),
        description="Customer-visible dialogue; availability only, not ingested in Phase 02",
    ),
    FieldSpec("work_notes", ("work_notes",), description="Internal dialogue; availability only"),
)


PROBLEM_FIELDS: tuple[FieldSpec, ...] = COMMON_FIELDS + (
    FieldSpec("opened_at", ("opened_at",), description="Report time"),
    FieldSpec("resolved_at", ("resolved_at", "closed_at"), description="Resolution time"),
    FieldSpec("cause_notes", ("cause_notes", "fix_notes"), description="Root cause narrative"),
    FieldSpec(
        "service",
        ("business_service", "service_offering", "cmdb_ci"),
        description="Affected service",
    ),
)


REQUEST_ITEM_FIELDS: tuple[FieldSpec, ...] = COMMON_FIELDS + (
    FieldSpec("priority", ("priority",), required=True, description="Original priority"),
    FieldSpec("urgency", ("urgency",), description="Original urgency"),
    FieldSpec("opened_at", ("opened_at",), description="Request open time"),
    FieldSpec("requested_for", ("requested_for", "u_requested_for"), description="Customer"),
    FieldSpec("opened_by", ("opened_by",), description="Requester"),
    FieldSpec("company", ("company",), description="Customer organisation"),
    FieldSpec("catalog_item", ("cat_item", "u_cat_item"), description="Requested catalogue item"),
    FieldSpec("parent_request", ("request",), description="Parent request, when modelled"),
)


DATASET_SPECS: dict[LogicalDataset, DatasetSpec] = {
    LogicalDataset.PROBLEMS: DatasetSpec(
        dataset=LogicalDataset.PROBLEMS,
        table_candidates=("problem",),
        fields=PROBLEM_FIELDS,
        semantic_markers=("number", "state", "short_description"),
    ),
    LogicalDataset.CHANGES: DatasetSpec(
        dataset=LogicalDataset.CHANGES,
        # The planning document alternates between these two spellings.
        table_candidates=("change_request", "request_change", "u_change_request"),
        fields=CHANGE_FIELDS,
        semantic_markers=("number", "state", "short_description"),
        notes=(
            "The planning document uses both request_change and change_request; "
            "only the instance decides which is real.",
        ),
    ),
    LogicalDataset.INCIDENTS: DatasetSpec(
        dataset=LogicalDataset.INCIDENTS,
        table_candidates=("incident",),
        fields=INCIDENT_FIELDS,
        semantic_markers=("number", "state", "priority"),
    ),
    LogicalDataset.REQUEST_ITEMS: DatasetSpec(
        dataset=LogicalDataset.REQUEST_ITEMS,
        # `item_req_sc` comes from the planning document and looks like a
        # transposition of the standard `sc_req_item`; both are probed.
        table_candidates=("sc_req_item", "item_req_sc", "sc_request", "u_sc_req_item"),
        fields=REQUEST_ITEM_FIELDS,
        semantic_markers=("number", "state"),
        notes=(
            "The planning document uses item_req_sc, which is not a standard "
            "ServiceNow table name; sc_req_item is probed as the likely intent.",
        ),
    ),
}


def dataset_spec(dataset: LogicalDataset) -> DatasetSpec:
    return DATASET_SPECS[dataset]


__all__ = [
    "CHANGE_FIELDS",
    "COMMON_FIELDS",
    "DATASET_SPECS",
    "INCIDENT_FIELDS",
    "PROBLEM_FIELDS",
    "REQUEST_ITEM_FIELDS",
    "DatasetSpec",
    "FieldSpec",
    "dataset_spec",
]
