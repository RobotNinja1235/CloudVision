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
#
# Split into a core and an operational-assignment group to mirror the ORM,
# which the ChangeForge amendment split for the same reason: `active` and
# `assigned_to` are no longer mirrored for Change, and a single shared tuple
# would have gone on requesting them.
CORE_FIELDS: tuple[FieldSpec, ...] = (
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
    FieldSpec("short_description", ("short_description",), description="Title"),
    FieldSpec("description", ("description",), description="Full description"),
    FieldSpec(
        "assignment_group",
        ("assignment_group", "u_team", "support_group"),
        description="Responsible team",
    ),
)

#: Requested for Incident, Problem and Request Item only. ChangeForge removed
#: both from the Change model, so Change stops requesting them too - a field
#: that is not mirrored has no business being fetched.
OPERATIONAL_ASSIGNMENT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("active", ("active",), description="Whether the record is open"),
    FieldSpec("assigned_to", ("assigned_to",), description="Responsible person"),
)

#: What the three non-Change mirrors ask for. Unchanged by this amendment.
COMMON_FIELDS: tuple[FieldSpec, ...] = CORE_FIELDS + OPERATIONAL_ASSIGNMENT_FIELDS


#: The ChangeForge Change source contract: thirteen retained fields.
#:
#: `active`, `assigned_to`, `implementation_plan`, `close_notes`, `company`,
#: `source_duration` (`calendar_duration`), `work_start` and `work_end` are
#: deliberately absent. They were removed from the Change model by the
#: amendment, and a discovery spec that still probed for them would keep
#: resolving columns nothing mirrors.
#:
#: They are absent as *candidates* too, which is the part that was missed the
#: first time. Removing a field spec stops discovery resolving that logical
#: field; leaving the same column name in another field's candidate list leaves
#: a way back in. `work_start` and `work_end` sat in `planned_start` and
#: `planned_end`, so an instance without `start_date` would have re-admitted a
#: column the amendment had just removed - and every assertion about the
#: mirror's thirteen columns would still have passed, because the mirror had
#: not changed yet.
CHANGE_FIELDS: tuple[FieldSpec, ...] = CORE_FIELDS + (
    FieldSpec(
        "planned_start",
        ("start_date",),
        required=True,
        description=(
            "Planned start; drives the weekly calendar and delay metrics. "
            "One candidate, because `start_date` is the accepted authority and "
            "the amendment's source contract is exhaustive - a fallback is a "
            "standing permission to resolve onto a column the contract does not "
            "include. `work_start` sat here until it was noticed, which would "
            "have re-admitted a column ChangeForge had just removed."
        ),
    ),
    FieldSpec(
        "planned_end",
        ("end_date",),
        required=True,
        description=(
            "Planned end; drives the weekly calendar and delay metrics. "
            "One candidate, for the same reason as `planned_start`, and "
            "`work_end` sat here for the same length of time."
        ),
    ),
    FieldSpec(
        "planned_duration",
        ("u_duration", "duration", "work_duration"),
        required=True,
        description=(
            "The planned-duration authority. Verified as `u_duration`: a custom "
            "glide_duration column defined directly on change_request, encoded "
            "as an offset from 1970-01-01. Required, because ChangeForge derives "
            "db_duration from it and every planned-duration statistic reads that "
            "- an instance without it must fail loudly rather than silently "
            "reporting no planned durations at all."
        ),
    ),
    FieldSpec(
        "service",
        ("business_service", "service_offering", "cmdb_ci", "u_service"),
        description="Affected service",
    ),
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
