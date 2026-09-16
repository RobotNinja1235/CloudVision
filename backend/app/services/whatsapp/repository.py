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


def build_source_identifier(file_sha256: str, parser_version: str, message_version: str) -> str:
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
    messages *are*; the message version decides which rules turn a parsed line
    into a stored message; and the noise policy decides which lines become
    messages at all. Each can change independently, and leaving one out would
    make that change impossible to apply to an already-imported file - the
    exact-file no-op would win forever.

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
    return f"{source_identifier_prefix(parser_version, message_version)}{file_sha256}"


def source_identifier_prefix(
    parser_version: str,
    message_version: str,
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
    return f"{parser_version}+{message_version}+{noise_version}{IDENTIFIER_SEPARATOR}"


def identity_semantics_clause(column: Any, parser_version: str, message_version: str) -> Any:
    """Which imports carry *compatible message identities*, as a SQL predicate.

    Deliberately a weaker question than "which imports match the current
    semantics exactly", and the difference is the whole point.

    The snapshot selector refuses imports written under a different
    interpretation, because correlating across interpretations would mix
    incompatible message identities. That is a statement about `parser_version`
    and `message_version`: they decide what a message **is** and which rules
    produced it. A different **noise** policy does not: an import made under an
    older policy holds perfectly valid canonical identities, it may merely also
    hold a few rows the newer policy would have excluded.

    Conflating the two had a real cost. Adding the noise version to the
    identifier made every previously-imported export stop matching the
    selector's prefix, so an entirely healthy projection was orphaned the moment
    the policy constant changed - and the page reading it went empty without a
    single row moving.

    So the identifier keeps all three versions, which is what lets a deliberate
    policy change produce a genuinely new import of identical bytes, and
    eligibility is matched on the first two. Both the legacy two-part form
    (``parser+message:digest``) and the current three-part form
    (``parser+message+noise:digest``) are accepted; the separator is required so
    that a longer version string merely sharing a prefix -
    ``whatsapp-message-v20`` against ``whatsapp-message-v2`` - does not match.
    """
    stem = f"{parser_version}+{message_version}"
    return or_(
        column.startswith(f"{stem}{IDENTIFIER_SEPARATOR}"),
        column.startswith(f"{stem}+"),
    )


def identifier_has_identity_semantics(
    identifier: str | None, parser_version: str, message_version: str
) -> bool:
    """The Python half of :func:`identity_semantics_clause`, for one value."""
    stem = f"{parser_version}+{message_version}"
    rest = (identifier or "")[len(stem) :] if (identifier or "").startswith(stem) else None
    return rest is not None and rest.startswith((IDENTIFIER_SEPARATOR, "+"))


# `distinct_fingerprint_versions` was here. It read
# `SELECT DISTINCT fingerprint_version FROM whatsapp_messages` so the importer
# could refuse to mix canonical identity schemes. (Both the column and the
# concept are gone; the name is left as it was so the history is searchable.)
#
# Migration 0027 dropped that column along with the hash it described. Identity
# is `source_key` - `(epoch_seconds << 20) | ordinal` - which is structural, so
# it cannot be computed two ways and there is no per-row scheme label that could
# disagree with another row's. The function is gone rather than returning an
# empty set for ever, because "no competing schemes" from a function that can
# only ever say that is a guarantee nobody is actually checking.


def find_import(
    session: Session,
    file_sha256: str,
    *,
    parser_version: str,
    message_version: str,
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
            == build_source_identifier(file_sha256, parser_version, message_version),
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
    message_version: str,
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
        message_version=message_version,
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
        source_identifier=build_source_identifier(export.sha256, parser_version, message_version),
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


def upsert_messages(session: Session, rows: Sequence[dict[str, Any]]) -> tuple[dict[int, int], int]:
    """Insert canonical messages, reusing any that already exist.

    Returns ``(source_key -> id, inserted_count)``.

    ``DO NOTHING`` rather than ``DO UPDATE``: a message an earlier export
    already contributed is the *same* message, and rewriting its text because a
    later export repeated it would let a differently-parsed import quietly alter
    history.

    The conflict target is `source_key` - the message's whole identity. It
    replaced a 64-character SHA-256 hex string with an 8-byte ordered integer,
    which at the scale this system is built for is the difference between a
    ~64 MB text index and an 8 MB numeric one.
    """
    if not rows:
        return {}, 0

    message = WhatsAppMessage.__table__
    statement = (
        insert(message)
        .values(list(rows))
        .on_conflict_do_nothing(index_elements=["source_key"])
        .returning(message.c.id, message.c.source_key)
    )
    inserted = {source_key: row_id for row_id, source_key in session.execute(statement).all()}

    # Anything not returned already existed; fetch those ids in one query.
    missing = [row["source_key"] for row in rows if row["source_key"] not in inserted]
    reused: dict[int, int] = {}
    if missing:
        reused = {
            source_key: row_id
            for row_id, source_key in session.execute(
                select(message.c.id, message.c.source_key).where(message.c.source_key.in_(missing))
            ).all()
        }

    return {**inserted, **reused}, len(inserted)


def insert_occurrences(session: Session, rows: Sequence[dict[str, Any]]) -> tuple[int, int]:
    """Insert occurrence rows, ignoring positions already recorded.

    Returns ``(inserted, already_present)``.

    ``(source_import_id, source_message_index)`` is unique, so a position that
    has already been recorded is skipped rather than duplicated.

    **This is no longer how a retry avoids doing the work twice.** It was: a
    partially completed import re-offered every position it had already written
    and the constraint absorbed them, which is safe and costs a full pass. The
    watermark decides first now - a crash advances ``last_source_key`` with the
    batches it committed, and the retry skips everything at or below it before
    reaching this function at all. What remains here is the guarantee that a
    position cannot be recorded twice whatever reaches it, which is worth
    keeping precisely because nothing else enforces it.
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
    source_key: int,
    ingest_batch_id: int | None = None,
) -> dict[str, Any]:
    """One canonical row: identity, who said it, what they said.

    Six columns left this row when the corpus's intended scale became a
    million messages, and each of them was storing something already known:

    * `fingerprint` / `fingerprint_version` - `source_key` is the identity now;
    * `message_timestamp` - the key's high bits, decoded exactly;
    * `kind` - noise never reaches persistence, so every row was `authored`;
    * `sender_normalized` / `normalized_text` - lower-cased copies of
      `sender_raw` and `message_text`; normalisation happens at comparison time.

    `parsed.edited` is deliberately *not* stored. It was false for every row and
    nothing read it, and a WhatsApp export only carries a message's current
    text - so there was never anything to compare an edit against.
    """
    return {
        "source_key": source_key,
        "sender_raw": parsed.sender_raw,
        "message_text": parsed.body,
        # A fact about the body rather than about the sender: in this
        # deployment one person relays everything, so sender identity cannot
        # establish NOC origin and the attribution line is what says it.
        "noc_origin": parsed.noc_origin,
        "ingest_batch_id": ingest_batch_id,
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
