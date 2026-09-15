"""Database access for WhatsApp ingestion.

Duplicate protection is PostgreSQL's job, not Python's. Every insert here goes
through ``ON CONFLICT``, because a ``SELECT`` followed by an ``INSERT`` is a
race: two imports of overlapping exports running at once would both see "not
present" and both insert.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.sync import SourceImport
from app.models.whatsapp import WhatsAppMessage, WhatsAppMessageOccurrence
from app.services.whatsapp.noise import NOISE_VERSION
from app.services.whatsapp.types import ExportFile, ParsedWhatsAppMessage

SOURCE_WHATSAPP = "whatsapp"

#: Separator inside the composite import identifier. A colon cannot occur in
#: a hex digest or in a version slug, so the two halves stay unambiguous.
IDENTIFIER_SEPARATOR = ":"

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"


def build_source_identifier(file_sha256: str, parser_version: str, fingerprint_version: str) -> str:
    """Identity of *this content under these ingestion semantics*.

    Two different questions were being answered by one value, and conflating
    them had a real cost:

    ``file_sha256``
        Which bytes are these? Kept separately in ``content_hash``, which is
        what makes a renamed copy of an already-imported export a no-op.
    ``source_identifier``
        Which *interpretation* of those bytes has been imported? The generic
        ``UNIQUE(source_name, source_identifier)`` admits exactly one row per
        value, so keying it on the digest alone would mean a successful
        import under ``whatsapp-parser-v1`` permanently blocked ever
        reprocessing the same file under ``v2`` - the versioning would exist
        but could never be acted on.

    **All three** semantic versions participate. Parsing decides what the
    messages *are*; fingerprinting decides what makes two of them the *same*;
    and the noise policy decides which lines become messages at all. Each can
    change independently, and leaving one out would make that change impossible
    to apply to an already-imported file - the exact-file no-op would win
    forever.

    The noise version joined in Phase 17.1 for exactly that reason. Tightening
    or relaxing the ingestion filter changes which lines an export yields, so an
    export already imported under the old policy has to be re-importable under
    the new one. Without this, the policy could be changed and would then be
    unreachable for every file already processed.

    Composing them keeps every guarantee: the same file under the same
    semantics is still one row (no-op after success, resumable after
    failure), while a deliberate bump of any version becomes a genuinely
    new interpretation that an operator can choose to import.
    """
    return f"{source_identifier_prefix(parser_version, fingerprint_version)}{file_sha256}"


def source_identifier_prefix(
    parser_version: str,
    fingerprint_version: str,
    noise_version: str = NOISE_VERSION,
) -> str:
    """The semantics half of the identifier, digest excluded.

    Lets a consumer ask "which imports were made under these exact
    semantics" without re-deriving the format, which is the sort of
    duplication that drifts.

    ``noise_version`` defaults to the current policy rather than being required,
    so every existing caller keeps working and picks up the correct value; it is
    a parameter at all so a test can pin an older policy without monkeypatching
    a module constant.

    **This is the "exact semantics" prefix, not the eligibility one.** Use
    :func:`identity_semantics_clause` to ask which imports a correlation run may
    read - see the note there for why the two questions are different.
    """
    return f"{parser_version}+{fingerprint_version}+{noise_version}{IDENTIFIER_SEPARATOR}"


def identity_semantics_clause(column: Any, parser_version: str, fingerprint_version: str) -> Any:
    """Which imports carry *compatible message identities*, as a SQL predicate.

    Deliberately a weaker question than "which imports match the current
    semantics exactly", and the difference is the whole point.

    The snapshot selector refuses imports written under a different scheme
    because *"correlating across fingerprint schemes would mix incompatible
    message identities"*. That is a statement about `parser_version` and
    `fingerprint_version`: they decide what a message **is** and what makes two
    of them the **same**. A different **noise** policy does not: an import made
    under an older policy holds perfectly valid canonical identities, it may
    merely also hold a few rows the newer policy would have excluded.

    Conflating the two had a real cost. Adding the noise version to the
    identifier made every previously-imported export stop matching the
    selector's prefix, so an entirely healthy projection was orphaned the moment
    the policy constant changed - and the page reading it went empty without a
    single row moving.

    So the identifier keeps all three versions, which is what lets a deliberate
    policy change produce a genuinely new import of identical bytes, and
    eligibility is matched on the first two. Both the legacy two-part form
    (``parser+fingerprint:digest``) and the current three-part form
    (``parser+fingerprint+noise:digest``) are accepted; the separator is
    required so that a longer version string merely sharing a prefix -
    ``whatsapp-message-v20`` against ``whatsapp-message-v2`` - does not match.
    """
    stem = f"{parser_version}+{fingerprint_version}"
    return or_(
        column.startswith(f"{stem}{IDENTIFIER_SEPARATOR}"),
        column.startswith(f"{stem}+"),
    )


def identifier_has_identity_semantics(
    identifier: str | None, parser_version: str, fingerprint_version: str
) -> bool:
    """The Python half of :func:`identity_semantics_clause`, for one value."""
    stem = f"{parser_version}+{fingerprint_version}"
    rest = (identifier or "")[len(stem) :] if (identifier or "").startswith(stem) else None
    return rest is not None and rest.startswith((IDENTIFIER_SEPARATOR, "+"))


def distinct_fingerprint_versions(session: Session) -> set[str]:
    """Canonical fingerprint schemes present in the message table.

    Empty on a fresh database. Any value that is not the current scheme means
    stored identities were computed under different rules, so the same
    real-world message may already exist more than once.
    """
    rows = session.execute(
        select(WhatsAppMessage.__table__.c.fingerprint_version).distinct()
    ).scalars()
    return {value for value in rows if value}


def find_import(
    session: Session,
    file_sha256: str,
    *,
    parser_version: str,
    fingerprint_version: str,
) -> SourceImport | None:
    """The import row for this content under these ingestion semantics.

    Never keyed on the filename: an export re-downloaded under a new name is
    the same conversation, and treating it as new would duplicate every
    occurrence in it.
    """
    return session.execute(
        select(SourceImport).where(
            SourceImport.source_name == SOURCE_WHATSAPP,
            SourceImport.source_identifier
            == build_source_identifier(file_sha256, parser_version, fingerprint_version),
        )
    ).scalar_one_or_none()


def find_imports_for_content(session: Session, file_sha256: str) -> list[SourceImport]:
    """Every import of these exact bytes, across all ingestion semantics.

    Uses ``content_hash``, which stays the raw digest - so "have we ever seen
    this file" remains answerable independently of how it was interpreted.
    """
    return list(
        session.execute(
            select(SourceImport).where(
                SourceImport.source_name == SOURCE_WHATSAPP,
                SourceImport.content_hash == file_sha256,
            )
        )
        .scalars()
        .all()
    )


def find_import_by_id(session: Session, source_import_id: int) -> SourceImport | None:
    return session.get(SourceImport, source_import_id)


def start_import(
    session: Session,
    export: ExportFile,
    *,
    parser_version: str,
    fingerprint_version: str,
    metadata: dict[str, Any],
) -> SourceImport:
    """Create or reuse the import row for this content under these semantics.

    Reused rather than duplicated on retry: the unique constraint already
    guarantees one row per (source, identifier), so a failed attempt becomes
    the row the retry completes. That is what keeps a failed import retryable
    instead of permanently blocked.
    """
    existing = find_import(
        session,
        export.sha256,
        parser_version=parser_version,
        fingerprint_version=fingerprint_version,
    )
    if existing is not None:
        existing.status = STATUS_RUNNING
        existing.started_at = datetime.now(tz=UTC)
        existing.finished_at = None
        existing.file_name = export.name
        existing.file_size = export.size
        existing.extra = {**(existing.extra or {}), **metadata}
        session.flush()
        return existing

    record = SourceImport(
        source_name=SOURCE_WHATSAPP,
        # Content *and* the semantics it was interpreted under.
        source_identifier=build_source_identifier(
            export.sha256, parser_version, fingerprint_version
        ),
        # The raw bytes, unversioned, so file identity stays answerable alone.
        content_hash=export.sha256,
        status=STATUS_RUNNING,
        file_name=export.name,
        file_size=export.size,
        extra=metadata,
    )
    session.add(record)
    session.flush()
    return record


def finish_import(
    session: Session,
    record: SourceImport,
    status: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> None:
    record.status = status
    record.finished_at = datetime.now(tz=UTC)
    if metadata:
        record.extra = {**(record.extra or {}), **metadata}
    session.flush()


def upsert_messages(session: Session, rows: Sequence[dict[str, Any]]) -> tuple[dict[str, int], int]:
    """Insert canonical messages, reusing any that already exist.

    Returns ``(fingerprint -> id, inserted_count)``.

    ``DO NOTHING`` rather than ``DO UPDATE``: a message that another export
    already contributed is the *same* message, and rewriting its text because
    a second export repeated it would let a later, differently-normalised
    import quietly alter history.
    """
    if not rows:
        return {}, 0

    message = WhatsAppMessage.__table__
    statement = (
        insert(message)
        .values(list(rows))
        .on_conflict_do_nothing(index_elements=["fingerprint"])
        .returning(message.c.id, message.c.fingerprint)
    )
    inserted = {fingerprint: row_id for row_id, fingerprint in session.execute(statement).all()}

    # Anything not returned already existed; fetch those ids in one query.
    missing = [row["fingerprint"] for row in rows if row["fingerprint"] not in inserted]
    reused: dict[str, int] = {}
    if missing:
        reused = {
            fingerprint: row_id
            for row_id, fingerprint in session.execute(
                select(message.c.id, message.c.fingerprint).where(
                    message.c.fingerprint.in_(missing)
                )
            ).all()
        }

    return {**inserted, **reused}, len(inserted)


def insert_occurrences(session: Session, rows: Sequence[dict[str, Any]]) -> tuple[int, int]:
    """Insert occurrence rows, ignoring positions already recorded.

    Returns ``(inserted, already_present)``.

    ``(source_import_id, source_message_index)`` is unique, so replaying a
    partially completed import re-offers the positions it already wrote and
    they are simply skipped. That is what makes a retry safe without tracking
    how far the previous attempt got.
    """
    if not rows:
        return 0, 0

    occurrence = WhatsAppMessageOccurrence.__table__
    statement = (
        insert(occurrence)
        .values(list(rows))
        .on_conflict_do_nothing(index_elements=["source_import_id", "source_message_index"])
        .returning(occurrence.c.id)
    )
    inserted = len(session.execute(statement).scalars().all())
    return inserted, len(rows) - inserted


def build_message_row(
    parsed: ParsedWhatsAppMessage,
    *,
    fingerprint: str,
    sender_normalized: str | None,
    body_normalized: str,
    fingerprint_version: str,
) -> dict[str, Any]:
    return {
        "fingerprint": fingerprint,
        "fingerprint_version": fingerprint_version,
        "message_timestamp": parsed.timestamp,
        "kind": parsed.kind.value,
        "sender_raw": parsed.sender_raw,
        "sender_normalized": sender_normalized,
        "message_text": parsed.body,
        "normalized_text": body_normalized,
        # What the export's own markers said. Both are facts about the message
        # rather than interpretations of it: one says WhatsApp reported an
        # edit, the other says the body opened with the NOC attribution line.
        # Neither is derived from who sent it.
        #
        # Two real columns since Phase 17.1. They were a JSONB payload holding
        # exactly this pair, which is neither queryable nor indexable and was
        # never actually used as a flexible field.
        "edited": parsed.edited,
        "noc_origin": parsed.noc_origin,
    }


def build_occurrence_row(
    parsed: ParsedWhatsAppMessage, *, message_id: int, source_import_id: int
) -> dict[str, Any]:
    return {
        "whatsapp_message_id": message_id,
        "source_import_id": source_import_id,
        "source_message_index": parsed.source_message_index,
        "source_line_start": parsed.source_line_start,
        "source_line_end": parsed.source_line_end,
        "raw_timestamp_text": parsed.timestamp_raw,
        "raw_sender_text": parsed.sender_raw,
    }


__all__ = [
    "IDENTIFIER_SEPARATOR",
    "SOURCE_WHATSAPP",
    "STATUS_FAILED",
    "STATUS_RUNNING",
    "STATUS_SUCCEEDED",
    "build_message_row",
    "build_source_identifier",
    "distinct_fingerprint_versions",
    "build_occurrence_row",
    "find_import",
    "find_import_by_id",
    "find_imports_for_content",
    "finish_import",
    "insert_occurrences",
    "source_identifier_prefix",
    "start_import",
    "upsert_messages",
]
