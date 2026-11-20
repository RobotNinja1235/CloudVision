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

from app.models.servicenow import CHANGE_TABLE, SERVICE_TABLE
from app.services.servicenow import registry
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


#: The thirteen physical columns the amended Change contract permits.
#:
#: Declared as a set so the candidate lists below can be checked against it at
#: import time. A contract that is only written in a document is a contract the
#: code can drift away from quietly.
CHANGE_SOURCE_CONTRACT: frozenset[str] = frozenset(
    {
        "sys_id",
        "number",
        "sys_created_on",
        "sys_updated_on",
        "u_state",
        "short_description",
        "description",
        "u_type",
        "start_date",
        "end_date",
        "assignment_group",
        "business_service",
        "u_duration",
    }
)

#: Change fields whose ServiceNow *display value* is what CloudVision keeps.
#:
#: Both are references. Their sys_id is an identity nothing downstream can
#: read: these are the team and service dimensions every dashboard groups on,
#: every chart labels with, and the assistant filters by. Declared here, beside
#: the contract, because which side of a reference to keep is a property of the
#: source contract and not of the code that happens to fetch it.
#:
#: Deliberately short. ``u_state`` and ``u_type`` also arrive with labels
#: attached, and taking the label would replace an integer authority with a
#: Hebrew string that compares equal to nothing.
CHANGE_DISPLAY_VALUE_FIELDS: frozenset[str] = frozenset(
    {
        "assignment_group",
        "business_service",
    }
)

#: Physical table -> fields stored as display text. The single authority.
#:
#: Keyed by the ServiceNow table name because that is what the conversion layer
#: is handed, and looked up *there* rather than passed in by each caller. It
#: was a caller-supplied argument until the incremental sync path forgot it and
#: stored sys_ids: the fetch already asked for display values, the conversion
#: silently kept the raw side, and nothing failed - the dashboard simply filled
#: with 32-character identities. An optional argument that four call sites must
#: remember is not a contract, it is four chances to get it wrong.
#: `cmdb_ci_service.assignment_group` is a reference to `sys_user_group`, and
#: it is stored as the group's display name for the same reason Change stores
#: its own that way: the name is what a reader needs, and `teams` holds no
#: mapping to resolve a `sys_id` against - it is empty. Storing the identity
#: would render the owning team as 32 hex characters everywhere.
SERVICE_DISPLAY_VALUE_FIELDS: frozenset[str] = frozenset({"assignment_group"})

DISPLAY_VALUE_FIELDS_BY_TABLE: dict[str, frozenset[str]] = {
    CHANGE_TABLE: CHANGE_DISPLAY_VALUE_FIELDS,
    SERVICE_TABLE: SERVICE_DISPLAY_VALUE_FIELDS,
    # The request's cluster is a catalogue variable: a choice is read by its label, the way a person
    # says it (a text variable has the same words on both sides).
    "sc_req_item": frozenset({"variables.cluster"}),
}


#: Columns that hold the *display text* of a reference whose identity another column holds, by
#: table: ``{table: {reference column: companion column}}``. The one response already carries
#: both sides (``sysparm_display_value=all``); the identity stays the authority for grouping,
#: filtering and linking, and the companion is what is shown. No further read is made for it.
DISPLAY_COMPANIONS: dict[str, dict[str, str]] = {
    "incident": {"u_project": "u_project_name"},
    "sc_req_item": {"u_project": "u_project_name"},
}

#: Mirror columns that are not a ServiceNow field of their own name, and the field the existing
#: read asks for in their place. ``urgent_production_issue_raw`` is the request's catalogue
#: variable, asked for through the same ``sysparm_fields`` of the same ``sc_req_item`` read.
REQUESTED_AS: dict[str, dict[str, str]] = {
    "sc_req_item": {"urgent_production_issue_raw": "variables.is_an_urgent_production_issue"},
}

#: The type of those columns, which no discovery of a *field* can supply: they hold text, except a
#: request's project - the catalogue variable ``variables.u_project``, no longer a column of
#: ``sc_req_item`` (2026-11-07), so an instance that has moved it has no field for discovery to
#: type. Where discovery does know the type (an incident's ``u_project`` column) it is the one used.
VIRTUAL_COLUMN_TYPES: dict[str, str] = {
    "u_project_name": "string",
    "urgent_production_issue_raw": "string",
    "cluster": "string",
    "u_project": "reference",
}


#: The owner's added fields, by table. A response that *returned* one empty clears the stored value
#: (the key is there, holding ``None``); a response that did not return it at all says nothing, so
#: the stored value is left alone. The API ignores a field name it does not know, so "not returned"
#: is what an instance without the field - or a variable it does not define - looks like, and
#: wiping stored values for it would turn a missing field into data loss.
KEEP_WHEN_NOT_RETURNED: dict[str, frozenset[str]] = {
    "incident": frozenset({"u_project", "u_project_name", "u_first_response_at"}),
    "problem": frozenset({"closed_at"}),
    "sc_req_item": frozenset(
        {
            "u_project",
            "u_project_name",
            "urgent_production_issue_raw",
            "cluster",
        }
    ),
}


#: The registry's JSONB column on the three mirrors it covers.
ATTRIBUTES_COLUMN = "attributes"


def writable_columns(
    table_name: str, columns: list[str], rows: list[dict[str, object]]
) -> list[str]:
    """The columns an upsert of ``rows`` may overwrite.

    Every importable column, except an added field that some row of the page did not carry: that
    one is left out of the update (and filled with ``None`` for a *new* row, so the insert has one
    shape), which is how "not returned" is told from "returned empty".
    """
    kept = KEEP_WHEN_NOT_RETURNED.get(table_name, frozenset()) | registry.optional_columns(
        table_name
    )
    update: list[str] = []
    for column in columns:
        if column in kept and not all(column in row for row in rows):
            for row in rows:
                row.setdefault(column, None)
            continue
        update.append(column)
    if any(ATTRIBUTES_COLUMN in row for row in rows):
        # The registry's open-ended column: merged key by key (see `upsert_rows`), so a row that
        # carries nothing for it is `{}` - which changes nothing - and never `NULL`.
        for row in rows:
            row.setdefault(ATTRIBUTES_COLUMN, {})
        update.append(ATTRIBUTES_COLUMN)
    return update


def upsert_batches(
    table_name: str, columns: list[str], rows: list[dict[str, object]]
) -> list[tuple[list[str], list[dict[str, object]]]]:
    """A page as the batches that can each be upserted in one statement: ``(update columns, rows)``.

    An added field that a row did not carry is left out of the update (see
    :func:`writable_columns`), and one statement has one update list. Applied to a whole page, a
    single row that omitted the field - an access rule on that record, say - would leave the field
    out of the update for every row of the page, and the rows that did carry a new value would keep
    the old one. So the page is split by *which* optional fields each row omitted: rows that omitted
    the same ones go together, and each batch updates exactly what its rows said. A page where all
    rows agree (the usual one) is one batch.
    """
    kept = KEEP_WHEN_NOT_RETURNED.get(table_name, frozenset()) | registry.optional_columns(
        table_name
    )
    optional = [column for column in columns if column in kept]
    groups: dict[tuple[str, ...], list[dict[str, object]]] = {}
    for row in rows:
        omitted = tuple(column for column in optional if column not in row)
        groups.setdefault(omitted, []).append(row)
    return [(writable_columns(table_name, columns, group), group) for group in groups.values()]


def companion_columns(table_name: str) -> frozenset[str]:
    """The columns of a table that are filled from another field's display text."""
    return frozenset(DISPLAY_COMPANIONS.get(table_name, {}).values())


#: Mirror columns whose source field the *profile* names through a registry binding: ``{table:
#: {column: binding}}``. The column is asked for only when the profile binds it to a field of that
#: very name; where the profile binds another field (the company's ``u_requested_for``), the
#: registry's own fields carry the person - one field, never both.
PROFILE_BOUND_COLUMNS: dict[str, dict[str, str]] = {
    "sc_req_item": {"requested_for": "request_requester"},
}


def _unbound_columns(table_name: str) -> frozenset[str]:
    """Columns the active profile has bound to a different source field: not asked for."""
    bound = PROFILE_BOUND_COLUMNS.get(table_name)
    if not bound:
        return frozenset()
    live = registry.get_registry()
    return frozenset(column for column, binding in bound.items() if live.binding(binding) != column)


def requested_fields(table_name: str, columns: list[str]) -> list[str]:
    """The ServiceNow field names to ask for, given the mirror columns to fill.

    A companion is not a field (it is the display side of one already asked for), and a column
    that stands for a dotted variable is asked for by that name. Everything else is its own name.
    """
    skipped = companion_columns(table_name) | _unbound_columns(table_name)
    renamed = requested_as(table_name)
    asked = list(
        dict.fromkeys(renamed.get(column, column) for column in columns if column not in skipped)
    )
    # What the registry adds to this table's one read: its open-ended fields (and the dot-walked
    # paths among them). Appended to the list the table already gets - never a request of their own.
    for name in registry.extra_request_fields(table_name):
        if name not in asked:
            asked.append(name)
    return asked


def requested_as(table_name: str) -> dict[str, str]:
    """Mirror columns mapped to their declared ServiceNow source fields.

    A request's compatible ``short_description`` column holds ``cat_item.name``; the source
    registry owns that mapping, so neither a stale discovery artifact nor a raw payload field
    can restore the retired ServiceNow ``short_description`` field.
    """
    source = registry.mirror_source(table_name)
    declared = (
        {
            item.store_name: item.source
            for item in source.column_fields()
            if item.requested and item.source is not None
        }
        if source
        else {}
    )
    return REQUESTED_AS.get(table_name, {}) | declared


def display_value_fields(table_name: str) -> frozenset[str]:
    """Fields of this table stored as display text rather than raw value."""
    return DISPLAY_VALUE_FIELDS_BY_TABLE.get(table_name, frozenset())


def display_value_mode(table_name: str) -> bool | str:
    """The ``sysparm_display_value`` this table must be fetched with.

    ``"all"`` for a table that needs display text - every field arrives as
    ``{"value": …, "display_value": …}``, so both sides are available and the
    raw one remains the authority for everything not declared above. ``False``
    for tables that need none, so nothing changes for them.
    """
    wants_display = (
        display_value_fields(table_name)
        or DISPLAY_COMPANIONS.get(table_name)
        or registry.needs_display_values(table_name)
    )
    return "all" if wants_display else False


#: What every mirror shares, with Change's candidates narrowed to the contract.
#:
#: Change needs its own core because the shared one probes alternative spellings
#: - `on_updated_sys` for `sys_updated_on`, `u_team` or `support_group` for
#: `assignment_group` - which are useful for the other three mirrors and are
#: exactly what the Change contract forbids. Each is a standing permission for
#: a future discovery run to resolve a logical field onto a fourteenth physical
#: column, and the amendment's whole point is that there is no fourteenth.
#:
#: The other three keep `CORE_FIELDS` untouched; this amendment is Change-only.
CHANGE_CORE_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("sys_id", ("sys_id",), required=True, description="Stable source identity"),
    FieldSpec(
        "sys_updated_on",
        ("sys_updated_on",),
        required=True,
        description="Source update timestamp; drives the sync watermark",
    ),
    FieldSpec("sys_created_on", ("sys_created_on",), description="Source creation timestamp"),
    FieldSpec("number", ("number",), description="Human-facing record number"),
    FieldSpec("short_description", ("short_description",), description="Title"),
    FieldSpec("description", ("description",), description="Full description"),
    FieldSpec(
        "assignment_group",
        ("assignment_group",),
        description=(
            "Responsible team; the identity every Change dashboard groups on. "
            "Stored as the reference display value, never the sys_id."
        ),
    ),
)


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
CHANGE_FIELDS: tuple[FieldSpec, ...] = CHANGE_CORE_FIELDS + (
    FieldSpec(
        "u_state",
        ("u_state",),
        required=True,
        description=(
            "The Change lifecycle authority: a custom field carrying the "
            "company's own six-value ladder. One candidate, and deliberately "
            "not ('state', 'u_state'): the built-in column exists on the same "
            "table with a similar-looking ladder that means something else, so "
            "a fallback would not be a fallback - it would be a silent "
            "substitution of one lifecycle for another."
        ),
    ),
    FieldSpec(
        "u_type",
        ("u_type",),
        required=True,
        description=(
            "The instance's operational activity type. One candidate, for the "
            "same reason as u_state: the built-in `type` is a different field. "
            "Distinct from db_change_type, which CloudVision derives."
        ),
    ),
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
        ("u_duration",),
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
        ("business_service",),
        description=(
            "Affected service. Stored as the reference display value: it is a "
            "dashboard dimension, and a sys_id cannot be read off an axis."
        ),
    ),
)


def _assert_change_candidates_match_the_contract() -> None:
    """Fail at import if a Change candidate could resolve outside the contract.

    Checked here rather than only in a test because this is the property the
    whole amendment rests on, and the failure it guards against is silent: an
    added alias changes nothing until the day an instance happens to lack the
    canonical column, at which point a fourteenth physical field becomes live
    and every assertion about the mirror still passes.

    The union must *equal* the contract, not merely be contained by it - a
    contracted column with no candidate is a field that can never resolve.

    The realignment added a sharper version of the same trap. ``state`` and
    ``type`` still exist on ``change_request``; they are simply not authorities
    for it. Re-admitting either as a candidate would not fail anywhere - the
    column is real, the type is right, the import would succeed - and every
    Change lifecycle decision would quietly be made from ServiceNow's ladder
    instead of the company's.
    """
    union = {candidate for spec in CHANGE_FIELDS for candidate in spec.candidates}
    if union != CHANGE_SOURCE_CONTRACT:
        extra = sorted(union - CHANGE_SOURCE_CONTRACT)
        missing = sorted(CHANGE_SOURCE_CONTRACT - union)
        raise RuntimeError(
            "Change discovery candidates do not match the accepted source contract: "
            f"outside the contract={extra}, contracted but unreachable={missing}"
        )


_assert_change_candidates_match_the_contract()


INCIDENT_FIELDS: tuple[FieldSpec, ...] = COMMON_FIELDS + (
    FieldSpec("priority", ("priority",), required=True, description="Original priority"),
    FieldSpec("urgency", ("urgency",), description="Original urgency"),
    FieldSpec("impact", ("impact",), description="Original impact"),
    FieldSpec("opened_at", ("opened_at",), required=True, description="Ticket open time"),
    FieldSpec("resolved_at", ("resolved_at", "closed_at"), description="Resolution time"),
    FieldSpec("closed_at", ("closed_at",), description="Closure time"),
    FieldSpec(
        "project",
        ("u_project",),
        description="Project, a reference; identity and display text from one response",
    ),
    FieldSpec(
        "first_response_at",
        ("u_first_response_at",),
        description="When the ticket was first answered, as the instance records it",
    ),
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
    FieldSpec("closed_at", ("closed_at",), description="Closure time, when there is one"),
    FieldSpec("cause_notes", ("cause_notes", "fix_notes"), description="Root cause narrative"),
    FieldSpec(
        "service",
        ("business_service", "service_offering", "cmdb_ci"),
        description="Affected service",
    ),
)


REQUEST_ITEM_FIELDS: tuple[FieldSpec, ...] = tuple(
    item for item in COMMON_FIELDS if item.logical_name != "short_description"
) + (
    FieldSpec("priority", ("priority",), required=True, description="Original priority"),
    FieldSpec("urgency", ("urgency",), description="Original urgency"),
    FieldSpec("opened_at", ("opened_at",), description="Request open time"),
    FieldSpec("requested_for", ("requested_for", "u_requested_for"), description="Customer"),
    FieldSpec("opened_by", ("opened_by",), description="Requester"),
    FieldSpec("company", ("company",), description="Customer organisation"),
    FieldSpec("catalog_item", ("cat_item", "u_cat_item"), description="Requested catalogue item"),
    FieldSpec("parent_request", ("request",), description="Parent request, when modelled"),
    # Since 2026-11-07 a request's project is a catalogue variable, `variables.u_project` (the
    # registry's source of the typed `u_project` column), not a column of `sc_req_item`:
    # discovery of the column finds nothing on an instance that moved it, which does not stop
    # the read - the registry, not this candidate list, says what the request read asks for.
    FieldSpec(
        "project",
        ("u_project",),
        description="Project, a reference; identity and display text from one response",
    ),
)


#: What CloudVision asks `cmdb_ci_service` for.
#:
#: Deliberately *not* built from :data:`CORE_FIELDS`. That tuple requires
#: `state`, which is not this table's lifecycle field, and it asks for
#: `description`, which `cmdb_ci_service` does not have at all - it carries
#: `short_description` alone. Reusing the core would have requested a column the
#: source cannot supply and mirrored it as permanently NULL.
#:
#: The set is minimal on purpose: identity, the watermark, enough to name and
#: describe a service, its lifecycle status, and its owning group. The table
#: exposes far more - cost, location, vendor, criticality, warranty - and none
#: of it has a consumer in Phase 15.3. A field that nothing reads has no
#: business being fetched, which is the same rule ChangeForge applied when it
#: stopped requesting `active` and `assigned_to` for Change.
SERVICE_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("sys_id", ("sys_id",), required=True, description="Stable source identity"),
    FieldSpec(
        "sys_updated_on",
        ("sys_updated_on",),
        required=True,
        description="Source update timestamp; drives the sync watermark",
    ),
    FieldSpec("sys_created_on", ("sys_created_on",), description="Source creation timestamp"),
    FieldSpec("name", ("name",), required=True, description="The service's name"),
    FieldSpec("number", ("number",), description="Human-facing record number"),
    FieldSpec(
        "short_description",
        ("short_description",),
        description="What the service is; the instance holds this in Hebrew",
    ),
    FieldSpec(
        "operational_status",
        ("operational_status",),
        description="Whether the service is operational",
    ),
    #: The ownership fact. `support_group`, `managed_by_group`, `owned_by`,
    #: `managed_by` and `change_control` all exist on the table and are empty on
    #: every row; `assignment_group` carries the owning cloud team. The
    #: alternatives stay as candidates so a differently-populated instance
    #: resolves rather than failing.
    FieldSpec(
        "assignment_group",
        ("assignment_group", "support_group", "managed_by_group"),
        description="The cloud team responsible for the service",
    ),
)


#: What CloudVision asks `sys_user_group` for. Four fields, and no more.
#:
#: Deliberately *not* built from :data:`CORE_FIELDS`, for the same reason
#: :data:`SERVICE_FIELDS` is not: that tuple requires `state` and asks for
#: `number`, `short_description`, `description` and `assignment_group`, and
#: `sys_user_group` has none of them. Reusing the core would request five
#: columns the source cannot supply.
#:
#: The set is the minimum the authorisation permits: the identity to join on,
#: the watermark incremental sync needs, and the name that is the entire reason
#: the mirror exists. Read-only discovery confirmed all three on the instance,
#: alongside `active`, `description`, `email`, `manager`, `parent`, `roles`,
#: `cost_center`, `default_assignee` and `type`. None of those has a CloudVision
#: consumer, and several of them are Phase 21's subject matter, so none is
#: requested - the authorisation is for display-name resolution, and the field
#: list is what holds it to that.
USER_GROUP_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("sys_id", ("sys_id",), required=True, description="Stable source identity"),
    FieldSpec(
        "sys_updated_on",
        ("sys_updated_on",),
        required=True,
        description="Source update timestamp; drives the sync watermark",
    ),
    FieldSpec(
        "name",
        ("name",),
        required=True,
        description=(
            "The authoritative group name. Required: a mirror of this table "
            "that resolved no name would have no reason to exist, and would "
            "leave every unresolved team silently unresolved."
        ),
    ),
    FieldSpec(
        "parent",
        ("parent",),
        description=(
            "The group this one sits under. Read for one consumer: the Requests dashboard "
            "separates the requests of the support group's children from every other team's."
        ),
    ),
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
        # `u_state` rather than `state`: the choice list worth enumerating is
        # the company's, and pointing discovery at the built-in column would
        # record an enumeration CloudVision never reads.
        state_field_candidates=("u_state",),
        semantic_markers=("number", "u_state", "short_description"),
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
    LogicalDataset.SERVICES: DatasetSpec(
        dataset=LogicalDataset.SERVICES,
        table_candidates=("cmdb_ci_service",),
        fields=SERVICE_FIELDS,
        # `name` alone would match half the CMDB. Pairing it with
        # `operational_status` rejects a table that merely has names.
        semantic_markers=("name", "operational_status"),
        # Not `state`. A configuration item's lifecycle is
        # `operational_status`; the inherited `state` column means something
        # else and is empty here.
        state_field_candidates=("operational_status",),
        notes=(
            "cmdb_ci_service is the authoritative catalogue of the company's "
            "cloud services. CloudVision mirrors it read-only and attaches its "
            "own knowledge to the mirrored identity; it never authors a "
            "service.",
        ),
    ),
    LogicalDataset.USER_GROUPS: DatasetSpec(
        dataset=LogicalDataset.USER_GROUPS,
        table_candidates=("sys_user_group",),
        fields=USER_GROUP_FIELDS,
        # `name` alone matches most of the `sys_` namespace. Pairing it with
        # `manager` rejects a table that merely has names: discovery verified
        # `manager` exists here, and requiring it as a *marker* costs nothing
        # because a marker is checked for presence and never mirrored.
        semantic_markers=("name", "manager"),
        # This table has no lifecycle. `active` exists and is a boolean flag on
        # the group, not a state ladder; pointing discovery at it would record
        # a two-value "enumeration" nothing reads.
        state_field_candidates=(),
        notes=(
            "sys_user_group is mirrored for display-name resolution only, "
            "under the Phase 17.1 product-owner authorisation. It is not "
            "organisation management: no membership, manager, role or "
            "hierarchy field is requested, and Phase 21 remains the authority "
            "for all of those.",
        ),
    ),
}


def dataset_spec(dataset: LogicalDataset) -> DatasetSpec:
    return DATASET_SPECS[dataset]


__all__ = [
    "CHANGE_DISPLAY_VALUE_FIELDS",
    "SERVICE_DISPLAY_VALUE_FIELDS",
    "SERVICE_FIELDS",
    "DISPLAY_VALUE_FIELDS_BY_TABLE",
    "DISPLAY_COMPANIONS",
    "KEEP_WHEN_NOT_RETURNED",
    "REQUESTED_AS",
    "VIRTUAL_COLUMN_TYPES",
    "companion_columns",
    "requested_fields",
    "requested_as",
    "upsert_batches",
    "writable_columns",
    "display_value_fields",
    "display_value_mode",
    "CHANGE_CORE_FIELDS",
    "CHANGE_FIELDS",
    "CHANGE_SOURCE_CONTRACT",
    "COMMON_FIELDS",
    "DATASET_SPECS",
    "INCIDENT_FIELDS",
    "PROBLEM_FIELDS",
    "REQUEST_ITEM_FIELDS",
    "USER_GROUP_FIELDS",
    "DatasetSpec",
    "FieldSpec",
    "dataset_spec",
]
