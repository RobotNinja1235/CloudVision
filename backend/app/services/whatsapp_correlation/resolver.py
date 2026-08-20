"""Resolving candidate tokens against the local ServiceNow mirrors.

The local database is the only authority. A token that looks exactly like a
change number is not one until a mirror row says so, and this module never
leaves PostgreSQL: no ServiceNow call, no URL fetch, no inference from a
prefix. A copied ServiceNow link is treated as a string containing a
``sys_id``, nothing more.

Three outcomes, and the difference between them matters:

``exactly one`` local record
    Evidence. The reference is unambiguous.
``none``
    Unresolved. Possibly a record the mirror has not synchronised yet - a
    later rerun will find it without re-ingesting WhatsApp.
``more than one``
    Ambiguous, so no automatic link. ``sys_id`` is unique *within* a table
    and ``number`` is not globally unique either; picking one by prefix would
    be a guess dressed as a resolution.

Lookups are batched per table rather than per token: one query for every
candidate in a batch, not one query for every candidate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import Table, func, select, tuple_
from sqlalchemy.orm import Session

from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    ChangeRequest,
    Incident,
    Problem,
    RequestItem,
)
from app.models.sync import SourceRecord
from app.services.whatsapp_correlation.candidates import Candidates
from app.services.whatsapp_correlation.types import ResolvedSourceRecord

#: The four mirrors correlation may point at, by internal ServiceNow name.
MIRROR_TABLES: tuple[tuple[str, Table], ...] = (
    (CHANGE_TABLE, ChangeRequest.__table__),
    (INCIDENT_TABLE, Incident.__table__),
    (PROBLEM_TABLE, Problem.__table__),
    (REQUEST_ITEM_TABLE, RequestItem.__table__),
)


@dataclass
class Resolution:
    """What a batch of candidates resolved to locally."""

    numbers: dict[str, tuple[ResolvedSourceRecord, ...]] = field(default_factory=dict)
    sys_ids: dict[str, tuple[ResolvedSourceRecord, ...]] = field(default_factory=dict)
    #: Mirror rows whose cross-source identity is absent. A data-integrity
    #: problem: reported, never repaired by inventing an identity.
    missing_identities: tuple[tuple[str, str], ...] = ()

    def unique_number(self, candidate: str) -> ResolvedSourceRecord | None:
        return _single(self.numbers.get(candidate, ()))

    def unique_sys_id(self, candidate: str) -> ResolvedSourceRecord | None:
        return _single(self.sys_ids.get(candidate, ()))

    def number_matches(self, candidate: str) -> int:
        return len(self.numbers.get(candidate, ()))

    def sys_id_matches(self, candidate: str) -> int:
        return len(self.sys_ids.get(candidate, ()))


def _single(records: Sequence[ResolvedSourceRecord]) -> ResolvedSourceRecord | None:
    return records[0] if len(records) == 1 else None


def resolve(session: Session, candidates: Candidates) -> Resolution:
    """Resolve every candidate in one batched pass over the local mirrors."""
    resolution = Resolution()
    if not candidates:
        return resolution

    # (table, sys_id) -> number, for every mirror row any candidate hit.
    hits: dict[tuple[str, str], str | None] = {}
    number_hits: dict[str, list[tuple[str, str]]] = {}
    sys_id_hits: dict[str, list[tuple[str, str]]] = {}

    for table_name, table in MIRROR_TABLES:
        if candidates.numbers:
            rows = session.execute(
                select(table.c.sys_id, table.c.number).where(
                    func.upper(table.c.number).in_(candidates.numbers)
                )
            ).all()
            for sys_id, number in rows:
                identity = (table_name, sys_id)
                hits[identity] = number
                number_hits.setdefault((number or "").upper(), []).append(identity)

        if candidates.sys_ids:
            rows = session.execute(
                select(table.c.sys_id, table.c.number).where(table.c.sys_id.in_(candidates.sys_ids))
            ).all()
            for sys_id, number in rows:
                identity = (table_name, sys_id)
                hits[identity] = number
                sys_id_hits.setdefault(sys_id.lower(), []).append(identity)

    if not hits:
        return resolution

    identities = _load_source_records(session, tuple(hits))
    missing = tuple(sorted(identity for identity in hits if identity not in identities))

    resolution.numbers = {
        candidate: _build(found, hits, identities) for candidate, found in number_hits.items()
    }
    resolution.sys_ids = {
        candidate: _build(found, hits, identities) for candidate, found in sys_id_hits.items()
    }
    resolution.missing_identities = missing
    return resolution


def _build(
    found: Sequence[tuple[str, str]],
    numbers: dict[tuple[str, str], str | None],
    identities: dict[tuple[str, str], int],
) -> tuple[ResolvedSourceRecord, ...]:
    """Mirror hits that have a usable cross-source identity.

    A hit without one is dropped here rather than linked under a guessed
    identity; the caller reports it separately.
    """
    return tuple(
        ResolvedSourceRecord(
            source_record_id=identities[identity],
            source_table=identity[0],
            source_sys_id=identity[1],
            number=numbers.get(identity),
        )
        for identity in sorted(found)
        if identity in identities
    )


def _load_source_records(
    session: Session, identities: Sequence[tuple[str, str]]
) -> dict[tuple[str, str], int]:
    """Map table-scoped ServiceNow identities to ``source_records`` ids."""
    rows = session.execute(
        select(
            SourceRecord.source_table,
            SourceRecord.source_record_id,
            SourceRecord.id,
        ).where(
            SourceRecord.source_name == SOURCE_SERVICENOW,
            tuple_(SourceRecord.source_table, SourceRecord.source_record_id).in_(identities),
        )
    ).all()
    return {(table, record_id): row_id for table, record_id, row_id in rows}


__all__ = ["MIRROR_TABLES", "Resolution", "resolve"]
