"""The verified mapping of the activity record's related data.

The synchronisation reads *only* what is stored in ``activity_child_sources``. That
is the point of this module: the six related tables are the company's own, the
development instance has none of them, and the old record resolved which column
links a row to its Change - from the form's related lists, from the dictionary, or
by a name - every time somebody opened an activity. A synchronisation that did the
same on every cycle could change what it reads between two cycles without anyone
having decided so.

So the work is split in two:

**Discovery** (:func:`discover`) asks the instance's own metadata and *proposes* a
mapping per section - the table, the parent column, the columns kept and what they
are called. It is run when a mapping is first needed and nightly, never per record.

**The stored mapping** is what the synchronisation uses. Discovery adopts a proposal
on its own only where nothing was decided yet or where the new answer is the same
decision, and otherwise refuses to move:

* the parent column or a kept column's type changed, or the table vanished - the
  section is marked ``changed``, its publication stops, and the proposal is stored
  for an operator to read and accept (``--accept``);
* columns were added or removed - they are *not* picked up: the list of what is kept
  is explicit, so a column an administrator adds is not suddenly shown. The proposal
  is stored for an operator;
* nothing resolved a parent column (none, or several, and no configured override) -
  the section stays ``unmapped``. It is never read on a guess, and it is never
  presented as an empty table.

Everything here is GET, through the client whose transport refuses every other verb.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.activity_children import (
    KEY_FILES,
    KEY_FORM,
    SOURCE_CHANGED,
    SOURCE_ERROR,
    SOURCE_FORBIDDEN,
    SOURCE_MAPPED,
    SOURCE_UNAVAILABLE,
    SOURCE_UNMAPPED,
    ActivityChildSource,
)
from app.services.activity_coordination import metadata, related
from app.services.activity_coordination.record import FORM_FIELDS
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowAuthorizationError, ServiceNowError

logger = get_logger(__name__)

#: What the synchronisation's rows, runs and cursors are filed under, apart from the
#: Change mirror's own: the sync-status API reads the other name and must not meet
#: these.
SOURCE_NAME = "servicenow_activity_children"

#: The attachment stream's key in the cursor table. A real table name.
STREAM_ATTACHMENTS = "sys_attachment"


@dataclass(frozen=True)
class SectionMapping:
    key: str
    table: str
    state: str
    reason: str | None = None
    parent_field: str | None = None
    relationship_source: str | None = None
    order_field: str | None = None
    columns: tuple[metadata.FieldMeta, ...] = ()
    mapping_version: int = 1
    verified_at: datetime | None = None
    proposed: dict[str, Any] | None = None
    #: The instance the mapping was verified against; ``None`` when it was not recorded.
    instance_host: str | None = None

    @property
    def readable(self) -> bool:
        """Whether the synchronisation may read this table."""
        return self.state == SOURCE_MAPPED and self.parent_field is not None

    def column_map(self) -> dict[str, metadata.FieldMeta]:
        return {column.name: column for column in self.columns}


def _columns_to_json(columns: tuple[metadata.FieldMeta, ...]) -> list[dict[str, Any]]:
    return [
        {
            "name": column.name,
            "label": column.label,
            "internal_type": column.internal_type,
            "reference": column.reference,
        }
        for column in columns
    ]


def _columns_from_json(raw: list[dict[str, Any]] | None) -> tuple[metadata.FieldMeta, ...]:
    return tuple(
        metadata.FieldMeta(
            name=item["name"],
            label=item.get("label") or item["name"],
            internal_type=item.get("internal_type") or "",
            reference=item.get("reference") or None,
        )
        for item in (raw or [])
    )


def _from_row(row: ActivityChildSource) -> SectionMapping:
    return SectionMapping(
        key=row.section_key,
        table=row.table_name,
        state=row.state,
        reason=row.reason,
        parent_field=row.parent_field,
        relationship_source=row.relationship_source,
        order_field=row.order_field,
        columns=_columns_from_json(row.columns),
        mapping_version=row.mapping_version,
        verified_at=row.verified_at,
        proposed=row.proposed,
        instance_host=row.instance_host,
    )


def foreign_sections(mappings: Mapping[str, SectionMapping], host: str) -> list[str]:
    """The sections whose mapping was verified against a *different* instance than ``host``.

    A mapping is a statement about one instance's schema. Read against another - the
    company's after the demo's - it is a guess, so nothing is read under it: an operator
    verifies it against the new instance (``--discover --accept``) first.
    """
    return sorted(
        key
        for key, mapping in mappings.items()
        if mapping.instance_host and mapping.instance_host != host
    )


def load_mappings(session: Session) -> dict[str, SectionMapping]:
    """Every stored mapping by section key (plus ``form`` and ``files``)."""
    rows = session.execute(select(ActivityChildSource)).scalars()
    return {row.section_key: _from_row(row) for row in rows}


def required_version(mappings: Mapping[str, SectionMapping]) -> int:
    """The newest mapping version in force: an activity read under an older one is stale."""
    versions = [m.mapping_version for m in mappings.values() if m.readable or m.key == KEY_FILES]
    return max(versions, default=1)


# --- proposals ----------------------------------------------------------------


@dataclass(frozen=True)
class Proposal:
    key: str
    table: str
    state: str
    reason: str | None = None
    parent_field: str | None = None
    relationship_source: str | None = None
    order_field: str | None = None
    columns: tuple[metadata.FieldMeta, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "state": self.state,
            "reason": self.reason,
            "parent_field": self.parent_field,
            "relationship_source": self.relationship_source,
            "order_field": self.order_field,
            "columns": _columns_to_json(self.columns),
        }


def _propose_section(
    client: ServiceNowClient, spec: related.SectionSpec, overrides: Mapping[str, str]
) -> Proposal:
    """What the instance says about one related table. Raises on a transient failure."""
    try:
        meta = metadata.read_related_table(
            client, spec.table, renames=spec.renames, fields=spec.fields
        )
    except ServiceNowAuthorizationError:
        return Proposal(spec.key, spec.table, SOURCE_FORBIDDEN, "metadata_forbidden")
    if not meta.exists:
        return Proposal(spec.key, spec.table, SOURCE_UNAVAILABLE, "table_not_found")

    parent = meta.parent_field
    source = meta.relationship_source
    columns = meta.columns
    reason = meta.unresolved_reason
    if parent is not None and spec.table in overrides:
        # An explicit configuration is a decision, and the instance's own metadata is
        # the check on it: when they name different columns nothing is read.
        if overrides[spec.table] != parent:
            return Proposal(
                spec.key,
                spec.table,
                SOURCE_UNMAPPED,
                "override_disagrees_with_metadata",
                columns=columns,
            )
        source = "configured_override"
    if parent is None and spec.table in overrides:
        named = overrides[spec.table]
        candidate = next((c for c in meta.columns if c.name == named), None)
        if (
            candidate is not None
            and candidate.internal_type == "reference"
            and candidate.reference == metadata.CHANGE_TABLE
        ):
            parent, source, reason = named, "configured_override", None
            columns = tuple(c for c in meta.columns if c.name != named)
        else:
            reason = "override_not_a_change_reference"
    if parent is None:
        return Proposal(spec.key, spec.table, SOURCE_UNMAPPED, reason, columns=columns)

    order = "u_order" if any(c.name == "u_order" for c in columns) else None
    return Proposal(
        spec.key,
        spec.table,
        SOURCE_MAPPED,
        None,
        parent_field=parent,
        relationship_source=source,
        order_field=order,
        columns=columns,
    )


def _same_decision(stored: SectionMapping, proposal: Proposal) -> bool:
    """Whether the proposal keeps what the stored mapping depends on."""
    return (
        proposal.state == SOURCE_MAPPED
        and stored.table == proposal.table
        and stored.parent_field == proposal.parent_field
    )


def _types_changed(stored: SectionMapping, proposal: Proposal) -> list[str]:
    now = {c.name: c.internal_type for c in proposal.columns}
    return [c.name for c in stored.columns if c.name in now and now[c.name] != c.internal_type]


def _column_difference(stored: SectionMapping, proposal: Proposal) -> dict[str, list[str]]:
    kept = {c.name for c in stored.columns}
    seen = {c.name for c in proposal.columns}
    return {"added": sorted(seen - kept), "removed": sorted(kept - seen)}


# --- discovery -----------------------------------------------------------------


@dataclass
class DiscoveryResult:
    key: str
    action: str
    state: str
    detail: str | None = None


@dataclass
class DiscoveryReport:
    results: list[DiscoveryResult] = field(default_factory=list)

    @property
    def needs_review(self) -> list[DiscoveryResult]:
        return [r for r in self.results if r.action in {"changed", "proposal_kept"}]


def _upsert(
    session: Session,
    key: str,
    proposal: Proposal,
    *,
    host: str | None,
    version: int,
    proposed: dict[str, Any] | None = None,
    state: str | None = None,
) -> None:
    row = session.get(ActivityChildSource, key)
    if row is None:
        row = ActivityChildSource(section_key=key)
        session.add(row)
    row.table_name = proposal.table
    row.state = state or proposal.state
    row.reason = proposal.reason
    row.parent_field = proposal.parent_field
    row.relationship_source = proposal.relationship_source
    row.order_field = proposal.order_field
    row.columns = _columns_to_json(proposal.columns)
    row.mapping_version = version
    row.instance_host = host
    row.proposed = proposed
    row.verified_at = datetime.now(UTC)


def _mark(
    session: Session,
    key: str,
    *,
    state: str | None = None,
    proposed: dict[str, Any] | None,
    reason: str | None = None,
) -> None:
    row = session.get(ActivityChildSource, key)
    if row is None:  # pragma: no cover - callers check
        return
    if state is not None:
        row.state = state
        row.reason = reason
    row.proposed = proposed
    row.verified_at = datetime.now(UTC)


def _discover_section(
    session: Session,
    stored: SectionMapping | None,
    proposal: Proposal,
    *,
    host: str | None,
    accept: bool,
) -> DiscoveryResult:
    key = proposal.key
    if stored is None or accept:
        version = 1 if stored is None else stored.mapping_version + 1
        _upsert(session, key, proposal, host=host, version=version)
        return DiscoveryResult(key, "created" if stored is None else "adopted", proposal.state)

    if stored.state == SOURCE_CHANGED:
        # Waiting for an operator. The proposal is kept up to date for them to read;
        # the section only comes back by itself if the instance returns to exactly
        # the decision that was in force.
        proposed_like_stored = _same_decision(stored, proposal) and not _types_changed(
            stored, proposal
        )
        if proposed_like_stored:
            _mark(session, key, state=SOURCE_MAPPED, proposed=None)
            return DiscoveryResult(key, "restored", SOURCE_MAPPED)
        _mark(session, key, proposed=proposal.as_json())
        return DiscoveryResult(key, "changed", SOURCE_CHANGED, "awaiting an operator")

    if stored.state != SOURCE_MAPPED:
        # Nothing was in force: a table that appeared, or a parent that was named, is
        # simply adopted. A mapping that was *unmapped* stays so until it resolves.
        if proposal.state == SOURCE_MAPPED:
            _upsert(session, key, proposal, host=host, version=stored.mapping_version + 1)
            return DiscoveryResult(key, "adopted", SOURCE_MAPPED)
        _upsert(session, key, proposal, host=host, version=stored.mapping_version)
        return DiscoveryResult(key, "unchanged", proposal.state, proposal.reason)

    # A mapping is in force.
    if not _same_decision(stored, proposal):
        _mark(
            session,
            key,
            state=SOURCE_CHANGED,
            reason="mapping_changed",
            proposed=proposal.as_json(),
        )
        return DiscoveryResult(
            key,
            "changed",
            SOURCE_CHANGED,
            f"parent {stored.parent_field!r} -> {proposal.parent_field!r}, state {proposal.state}",
        )
    retyped = _types_changed(stored, proposal)
    if retyped:
        _mark(
            session,
            key,
            state=SOURCE_CHANGED,
            reason="column_type_changed",
            proposed=proposal.as_json(),
        )
        return DiscoveryResult(key, "changed", SOURCE_CHANGED, f"retyped: {', '.join(retyped)}")
    difference = _column_difference(stored, proposal)
    if difference["added"] or difference["removed"]:
        _mark(session, key, proposed=proposal.as_json())
        return DiscoveryResult(
            key,
            "proposal_kept",
            SOURCE_MAPPED,
            f"columns added {difference['added']}, removed {difference['removed']}",
        )
    _mark(session, key, proposed=None)
    return DiscoveryResult(key, "unchanged", SOURCE_MAPPED)


def discover(
    client: ServiceNowClient,
    session_factory: sessionmaker[Session],
    *,
    overrides: Mapping[str, str] | None = None,
    accept: bool = False,
) -> DiscoveryReport:
    """Read the instance's metadata and reconcile it with the stored mapping.

    A transient failure to read one section's metadata leaves its stored mapping as
    it was: not being able to ask is not a change.
    """
    report = DiscoveryReport()
    host = client.host
    with session_factory() as session:
        stored = load_mappings(session)
        session.commit()

    proposals: list[Proposal] = []
    for spec in related.SECTIONS:
        try:
            proposals.append(_propose_section(client, spec, overrides or {}))
        except ServiceNowError as error:
            logger.warning(
                "activity_children_discovery_failed",
                extra={"component": "activity_children", "section": spec.key, "error": str(error)},
            )
            report.results.append(
                DiscoveryResult(
                    spec.key,
                    "read_failed",
                    stored[spec.key].state if spec.key in stored else SOURCE_ERROR,
                )
            )

    form: Proposal | None = None
    files: Proposal | None = None
    try:
        record_meta = metadata.read_record_meta(client, metadata.CHANGE_TABLE, FORM_FIELDS)
        form = Proposal(
            KEY_FORM,
            metadata.CHANGE_TABLE,
            SOURCE_MAPPED,
            columns=tuple(record_meta.fields.values()),
        )
        files = Proposal(
            KEY_FILES,
            metadata.CHANGE_TABLE,
            SOURCE_MAPPED,
            columns=record_meta.attachment_fields,
        )
    except ServiceNowError as error:
        logger.warning(
            "activity_children_form_discovery_failed",
            extra={"component": "activity_children", "error": str(error)},
        )
        report.results.append(DiscoveryResult(KEY_FORM, "read_failed", SOURCE_ERROR))

    with session_factory() as session:
        for proposal in proposals:
            report.results.append(
                _discover_section(
                    session, stored.get(proposal.key), proposal, host=host, accept=accept
                )
            )
        # The form's labels only ever change what is *called* what; they are taken
        # as they come. The file columns decide which attachment belongs to which
        # column, so a change there is a new mapping version: every activity is read
        # again under it.
        if form is not None:
            _upsert(
                session,
                KEY_FORM,
                form,
                host=host,
                version=stored[KEY_FORM].mapping_version if KEY_FORM in stored else 1,
            )
            report.results.append(DiscoveryResult(KEY_FORM, "refreshed", SOURCE_MAPPED))
        if files is not None:
            previous = stored.get(KEY_FILES)
            changed = previous is None or [c.name for c in previous.columns] != [
                c.name for c in files.columns
            ]
            version = 1 if previous is None else previous.mapping_version + (1 if changed else 0)
            _upsert(session, KEY_FILES, files, host=host, version=version)
            report.results.append(
                DiscoveryResult(KEY_FILES, "adopted" if changed else "unchanged", SOURCE_MAPPED)
            )
        session.commit()
    return report


__all__ = [
    "SOURCE_NAME",
    "STREAM_ATTACHMENTS",
    "DiscoveryReport",
    "DiscoveryResult",
    "Proposal",
    "SectionMapping",
    "discover",
    "foreign_sections",
    "load_mappings",
    "required_version",
]
