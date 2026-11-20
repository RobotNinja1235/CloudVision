"""The six related tables the coordination modal shows.

The table *identities* are the product's decision and are fixed here. Nothing
else about them is: which column links a row to its Change, which columns a row
has and what they are called are read from the instance (:mod:`.metadata`),
because the reference image that named these tables is a picture, not a
dictionary, and the development instance does not have them at all.

So a section is in exactly one of these states, and they are never collapsed:

``loaded``
    The relationship was established from the instance's metadata and the rows
    were read. Zero rows is a real, successful answer.
``unavailable``
    The instance has no such table. On the development PDI that is all six.
``unmapped``
    The table exists but no parent column could be established without
    guessing - none references a Change, or more than one does and the form
    names neither.
``forbidden``
    The integration account may not read it.
``not_configured``
    CloudVision has no ServiceNow connection configured.
``error``
    The read failed for any other reason. Never rendered as an empty table.

The browser chooses a section by key from this fixed catalogue. It can never
supply a table name, a field list or a query.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.config import Settings
from app.services.activity_coordination import metadata
from app.services.activity_coordination.detail import open_client
from app.services.activity_coordination.values import FieldValue, convert
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowError,
)

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_SYS_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class SectionSpec:
    key: str
    table: str
    label: str
    technical_label: str
    #: ``full`` - a card of its own; ``attached`` - drawn inside the card of the section
    #: before it, under a dashed divider (the total under the steps it adds up).
    layout: str
    #: ``(the demonstration's spelling, the company's spelling)``: the demonstration instance
    #: carries a few columns with a misspelled name next to the company's own. The company's
    #: name is the contract: when the instance has it, the section keeps IT (in the other's
    #: place) and never the misspelled twin. An instance without it is left as it is.
    renames: tuple[tuple[str, str], ...] = ()
    #: The section's whole set of columns, in the order shown, when the product states it: these
    #: and no others are kept, whatever the table's list layout shows and whatever an administrator
    #: adds. Only a column the instance has is kept (a missing one is not invented). Empty = the
    #: instance's own Default list layout decides (what the other sections do).
    fields: tuple[str, ...] = ()


#: The participants table's whole contract (the owner, 2026-11-07): six columns, every one plain
#: text (a String, never a reference), in this order. ``u_user`` (a reference to ``sys_user``) is
#: gone - the person's name is the text ``u_name`` - and so are the order, the planned times, the
#: status and the free description the demonstration instance used to carry. (``u_change``, the
#: link to the activity, is the table's parent and not a column the section shows.)
#:
#: ``u_name`` name | ``u_facility`` the facility to report at | ``u_number_mobile`` mobile phone |
#: ``u_role`` role | ``u_seniority`` seniority / experience (did they do this activity before) |
#: ``u_team`` team / company.
PARTICIPANT_FIELDS: tuple[str, ...] = (
    "u_name",
    "u_facility",
    "u_number_mobile",
    "u_role",
    "u_seniority",
    "u_team",
)


#: In the order the modal shows them.
SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(
        "participants",
        "u_list_activity_promotions",
        "משתתפי הפעילות",
        "ListActivityPromotions",
        "full",
        fields=PARTICIPANT_FIELDS,
    ),
    SectionSpec(
        "preparations",
        "u_preliminary_actions_preparations",
        "פעולות מקדימות והכנות",
        "Preliminary actions - preparations",
        "full",
        renames=(("u_coments", "u_comments"),),
    ),
    SectionSpec("execution", "u_perform_change", "שלבי ביצוע הפעילות", "perform changes", "full"),
    # The rollback steps and their total share a card: the total is the sum of those
    # steps, and reads under them after a divider - not beside the risk table, which is
    # about something else and has a card of its own.
    SectionSpec("rollback", "u_roll_back", "שלבי חזרה לאחור", "Roll Backs", "full"),
    SectionSpec(
        "rollback_total",
        "u_total_roll_back",
        "סהכ זמן חזרה לאחור",
        "total roll backs",
        "attached",
    ),
    SectionSpec(
        "risk",
        "u_risk_management",
        "ניהול סיכונים",
        "risk managements",
        "full",
        renames=(("u_caise_responses", "u_cases_responses"),),
    ),
)

SECTIONS_BY_KEY = {spec.key: spec for spec in SECTIONS}


@dataclass(frozen=True)
class RelatedRow:
    sys_id: str
    cells: list[FieldValue]


@dataclass(frozen=True)
class SectionResult:
    spec: SectionSpec
    state: str
    reason: str | None = None
    parent_field: str | None = None
    relationship_source: str | None = None
    columns: list[metadata.FieldMeta] = field(default_factory=list)
    rows: list[RelatedRow] = field(default_factory=list)
    #: The source's own count for the whole relationship, or None if unknown.
    total: int | None = None
    offset: int = 0
    limit: int = DEFAULT_PAGE_SIZE


def order_clause(columns: dict[str, metadata.FieldMeta]) -> str:
    """Operational step order where the table has one, else creation order.

    Execution and rollback steps are a sequence; showing them in any other
    order would misstate the plan. ``sys_id`` breaks ties so paging is stable.
    """
    if "u_order" in columns:
        return "^ORDERBYu_order^ORDERBYsys_id"
    return "^ORDERBYsys_created_on^ORDERBYsys_id"


def load_meta(
    client: ServiceNowClient, spec: SectionSpec, ttl_seconds: float
) -> metadata.RelatedTableMeta:
    """What the instance says about one related table, cached for its lifetime."""
    return metadata.cached(
        (client.host, "related", spec.table),
        ttl_seconds,
        lambda: metadata.read_related_table(
            client, spec.table, renames=spec.renames, fields=spec.fields
        ),
    )


def read_section(
    client: ServiceNowClient,
    spec: SectionSpec,
    change_sys_id: str,
    *,
    offset: int,
    limit: int,
    ttl_seconds: float,
) -> SectionResult:
    if not _SYS_ID.match(change_sys_id):
        raise ValueError("change sys_id must be 32 lowercase hex characters")
    try:
        meta = load_meta(client, spec, ttl_seconds)
    except ServiceNowAuthorizationError:
        return SectionResult(spec, "forbidden", "metadata_forbidden", offset=offset, limit=limit)
    except ServiceNowError:
        return SectionResult(spec, "error", "metadata_read_failed", offset=offset, limit=limit)

    if not meta.exists:
        return SectionResult(
            spec, "unavailable", meta.unresolved_reason, offset=offset, limit=limit
        )
    if meta.parent_field is None:
        return SectionResult(
            spec,
            "unmapped",
            meta.unresolved_reason,
            columns=list(meta.columns),
            offset=offset,
            limit=limit,
        )

    columns = {column.name: column for column in meta.columns}
    try:
        records, total = client.get_records_page(
            spec.table,
            query=f"{meta.parent_field}={change_sys_id}{order_clause(columns)}",
            fields=["sys_id", *columns],
            limit=limit,
            offset=offset,
            display_value="all",
        )
    except ServiceNowAuthorizationError:
        return _mapped(spec, meta, "forbidden", "rows_forbidden", offset, limit)
    except ServiceNowError:
        return _mapped(spec, meta, "error", "rows_read_failed", offset, limit)

    rows = [
        RelatedRow(
            sys_id=identity(record.get("sys_id")),
            cells=[convert(record.get(name), column) for name, column in columns.items()],
        )
        for record in records
    ]
    return SectionResult(
        spec,
        "loaded",
        parent_field=meta.parent_field,
        relationship_source=meta.relationship_source,
        columns=list(meta.columns),
        rows=rows,
        total=total,
        offset=offset,
        limit=limit,
    )


def identity(raw: object) -> str:
    """The raw half of a field as the Table API returns it (``display_value=all``)."""
    if isinstance(raw, dict):
        raw = raw.get("value")
    return "" if raw is None else str(raw)


def _mapped(
    spec: SectionSpec,
    meta: metadata.RelatedTableMeta,
    state: str,
    reason: str,
    offset: int,
    limit: int,
) -> SectionResult:
    return SectionResult(
        spec,
        state,
        reason,
        parent_field=meta.parent_field,
        relationship_source=meta.relationship_source,
        columns=list(meta.columns),
        offset=offset,
        limit=limit,
    )


def read_related(
    settings: Settings, spec: SectionSpec, change_sys_id: str, *, offset: int, limit: int
) -> SectionResult:
    """One section, with an unconfigured instance reported rather than raised."""
    try:
        client = open_client(settings)
    except ServiceNowConfigurationError:
        return SectionResult(
            spec, "not_configured", "servicenow_not_configured", offset=offset, limit=limit
        )
    with client:
        return read_section(
            client,
            spec,
            change_sys_id,
            offset=offset,
            limit=limit,
            ttl_seconds=settings.activity_coordination_metadata_ttl_seconds,
        )


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "PARTICIPANT_FIELDS",
    "SECTIONS",
    "SECTIONS_BY_KEY",
    "RelatedRow",
    "SectionResult",
    "SectionSpec",
    "identity",
    "load_meta",
    "order_clause",
    "read_related",
    "read_section",
]
