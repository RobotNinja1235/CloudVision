"""Importing a validated pack: what changed, what did not, and what was withdrawn.

Four outcomes per document, and the whole design is about telling them apart:

``added``       a key nobody has imported before.
``unchanged``   the same content hash and the same editorial hash (title, topic,
                technology, sources, licence, aliases, role) as the current
                version. Nothing written.
``superseded``  different content, or different editorial metadata. A new version
                becomes current; the old one keeps its row and stops being current.
``retired``     the pack withdrew the key explicitly. No version is current.

The distinction between *unchanged* and *superseded* is the reason content
hashes exist here at all. Re-importing an identical pack is something an
operator does routinely - after a restore, on a second environment, when they
are not sure whether it took - and it must not manufacture a new version of
every document, because a version history full of identical entries tells
nobody anything.

**One transaction, and it is the caller's.** This module writes and never
commits: a pack that fails halfway through must leave nothing behind, and the
job that owns the session is what decides the write actually happened.

**Retirement is explicit.** A key absent from a manifest is not retired. Packs
get split, renamed and rebuilt, and treating absence as withdrawal would delete
a library because somebody reorganised a folder.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.offline_knowledge import (
    KNOWLEDGE_IMPORT_FAILED,
    KNOWLEDGE_IMPORT_RUNNING,
    KNOWLEDGE_IMPORT_SUCCEEDED,
    KNOWLEDGE_SOURCE_GENERAL,
    KnowledgeDocument,
    KnowledgeImport,
)
from app.services.knowledge.pack import KnowledgePack, PackDocument, editorial_hash


@dataclass
class ImportOutcome:
    """What one import did, in terms an operator can check."""

    pack_id: str
    pack_version: str
    manifest_hash: str
    import_id: int | None = None
    seen: int = 0
    added: int = 0
    unchanged: int = 0
    superseded: int = 0
    retired: int = 0
    #: True when this exact pack had already been imported successfully.
    already_imported: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def changed(self) -> int:
        return self.added + self.superseded + self.retired


def previously_imported(session: Session, manifest_hash: str) -> KnowledgeImport | None:
    """The successful import of this exact pack, if there was one."""
    return session.execute(
        select(KnowledgeImport)
        .where(
            KnowledgeImport.manifest_hash == manifest_hash,
            KnowledgeImport.status == KNOWLEDGE_IMPORT_SUCCEEDED,
        )
        .order_by(KnowledgeImport.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def current_versions(session: Session, keys: list[str]) -> dict[str, KnowledgeDocument]:
    """The in-use version of each key, in one query."""
    if not keys:
        return {}
    rows = (
        session.execute(
            select(KnowledgeDocument).where(
                KnowledgeDocument.canonical_key.in_(keys),
                KnowledgeDocument.is_current.is_(True),
            )
        )
        .scalars()
        .all()
    )
    return {row.canonical_key: row for row in rows}


def _row_for(
    document: PackDocument,
    *,
    version: int,
    import_id: int,
    prepared_at: object,
) -> KnowledgeDocument:
    return KnowledgeDocument(
        canonical_key=document.canonical_key,
        version=version,
        title=document.title,
        topic=document.topic,
        technology=document.technology,
        body=document.body,
        content_hash=document.content_hash,
        source_type=KNOWLEDGE_SOURCE_GENERAL,
        source_title=document.source_title,
        source_reference=document.source_reference,
        author=document.author,
        organization=document.organization,
        license=document.license,
        license_note=document.license_note,
        prepared_at=prepared_at,  # type: ignore[arg-type]
        is_current=True,
        import_id=import_id,
        extra={
            "aliases": list(document.aliases),
            "technology_aliases": list(document.technology_aliases),
            "definition_aliases": list(document.definition_aliases),
            "role": document.role,
            "editorial_hash": document.editorial_hash,
        },
    )


def stored_editorial_hash(row: KnowledgeDocument) -> str:
    """The editorial hash of what is stored, recomputed when it was never recorded.

    Rows imported before aliases and roles existed carry no hash. Recomputing it
    from their columns - with no aliases and the default role - is exactly what the
    hash of an unannotated document would have been, so a pack that adds nothing to
    such a row still reads as unchanged.
    """
    recorded = (row.extra or {}).get("editorial_hash")
    if isinstance(recorded, str) and recorded:
        return recorded
    extra = row.extra or {}
    return editorial_hash(
        title=row.title,
        topic=row.topic,
        technology=row.technology,
        source_title=row.source_title,
        source_reference=row.source_reference,
        author=row.author,
        organization=row.organization,
        license=row.license,
        license_note=row.license_note,
        aliases=list(extra.get("aliases") or ()),
        technology_aliases=list(extra.get("technology_aliases") or ()),
        definition_aliases=list(extra.get("definition_aliases") or ()),
        role=extra.get("role"),
    )


def import_pack(session: Session, pack: KnowledgePack) -> ImportOutcome:
    """Apply a validated pack. Writes, never commits.

    The import row is written first and finished last, so a crash between them
    leaves a ``running`` record rather than silence - which is the difference
    between "this failed" and "nobody ever tried".
    """
    outcome = ImportOutcome(
        pack_id=pack.pack_id,
        pack_version=pack.pack_version,
        manifest_hash=pack.manifest_hash,
        seen=len(pack.documents),
        warnings=pack.warnings,
    )

    existing = previously_imported(session, pack.manifest_hash)
    if existing is not None:
        # Identical bytes, already applied. Reported rather than repeated: a
        # second run must not manufacture a version of every document.
        outcome.already_imported = True
        outcome.import_id = existing.id
        outcome.unchanged = len(pack.documents)
        return outcome

    record = KnowledgeImport(
        pack_id=pack.pack_id,
        pack_version=pack.pack_version,
        manifest_hash=pack.manifest_hash,
        status=KNOWLEDGE_IMPORT_RUNNING,
        prepared_at=pack.prepared_at,
        documents_seen=len(pack.documents),
    )
    session.add(record)
    session.flush()
    outcome.import_id = record.id

    now = datetime.now(tz=UTC)
    keys = [document.canonical_key for document in pack.documents]
    current = current_versions(session, [*keys, *pack.retired_keys])

    for document in pack.documents:
        live = current.get(document.canonical_key)
        if live is None:
            session.add(
                _row_for(document, version=1, import_id=record.id, prepared_at=pack.prepared_at)
            )
            outcome.added += 1
            continue

        if (
            live.content_hash == document.content_hash
            and stored_editorial_hash(live) == document.editorial_hash
        ):
            outcome.unchanged += 1
            continue

        # Superseded. The old row keeps everything it said and stops being the
        # one in use; the unique index guarantees only one of them is current,
        # so this order matters.
        live.is_current = False
        live.superseded_at = now
        session.flush()
        session.add(
            _row_for(
                document,
                version=live.version + 1,
                import_id=record.id,
                prepared_at=pack.prepared_at,
            )
        )
        outcome.superseded += 1

    for key in pack.retired_keys:
        live = current.get(key)
        if live is None:
            # Retiring something that is not there is not an error: a pack
            # carried to two environments may find the key present in one.
            continue
        live.is_current = False
        live.retired_at = now
        outcome.retired += 1

    record.status = KNOWLEDGE_IMPORT_SUCCEEDED
    record.imported_at = now
    record.documents_added = outcome.added
    record.documents_superseded = outcome.superseded
    record.documents_unchanged = outcome.unchanged
    record.documents_retired = outcome.retired
    session.flush()
    return outcome


def record_failure(session: Session, pack_id: str, version: str, reason: str) -> None:
    """Leave a record that an import was attempted and did not land.

    Called on its own session by the job, after the failed one was rolled back.
    Without it a malformed pack is indistinguishable from a pack nobody ran.
    """
    session.add(
        KnowledgeImport(
            pack_id=pack_id[:128] or "unknown",
            pack_version=version[:64] or "unknown",
            manifest_hash="",
            status=KNOWLEDGE_IMPORT_FAILED,
            error_summary=reason[:2000],
        )
    )


__all__ = [
    "ImportOutcome",
    "current_versions",
    "import_pack",
    "previously_imported",
    "record_failure",
]
