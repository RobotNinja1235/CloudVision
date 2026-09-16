"""Choosing which WhatsApp import a correlation run is attributed to.

**Not which messages it groups.** That used to be the same question - one
import was the snapshot and its occurrence order was authoritative - and under
incremental ingestion it stopped being: an import writes occurrences only for
the messages it introduced, so the newest import is the last upload's tail.
Grouping reads the canonical stream ordered by ``source_key`` instead, and what
this module picks is the run the projection is *recorded against* and the
interpretation it ran under.

Eligibility is a version question as much as a status one. ``parser_version``
decides what the messages are and ``message_version`` decides how a parsed line
becomes a stored message, so an import written under either of them differently
describes messages this build no longer recognises. Those rows stay in the
database - they are history - but they do not name the current projection.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.sync import SourceImport
from app.services.whatsapp import repository as ingestion
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.exceptions import (
    ImportNotEligibleError,
    NoEligibleImportError,
)

#: Provenance keys this repository has written, newest name first.
#:
#: `message_version` was `fingerprint_version` until the fingerprint
#: architecture was retired. The rows written under the old key are still in
#: `source_imports.extra` and still true - the value never changed, only its
#: name - so reading both is what keeps the cross-check below working on them
#: instead of silently finding nothing and approving.
_VERSION_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "message_version": ("message_version", "fingerprint_version"),
}


def _metadata_version(record: SourceImport, key: str) -> Any:
    extra = record.extra or {}
    for candidate in _VERSION_KEY_ALIASES.get(key, (key,)):
        if candidate in extra:
            return extra[candidate]
    return None


def select_snapshot(
    session: Session,
    *,
    parser_version: str = PARSER_VERSION,
    message_version: str = MESSAGE_VERSION,
    source_import_id: int | None = None,
) -> SourceImport:
    """The one import this run correlates.

    Without an override: the most recently finished successful WhatsApp
    import written under the active semantics. With one: that import, if it
    passes exactly the same checks - an override chooses among valid
    snapshots, it is not a way past validation.
    """
    if source_import_id is not None:
        return _validate_explicit(
            session,
            source_import_id,
            parser_version=parser_version,
            message_version=message_version,
        )

    record = session.execute(
        select(SourceImport)
        .where(
            SourceImport.source_name == ingestion.SOURCE_WHATSAPP,
            SourceImport.status == ingestion.STATUS_SUCCEEDED,
            # Compatible *identities*, not identical semantics. An import made
            # under an older ingestion-noise policy holds valid canonical
            # identities and stays eligible; only a different parser or message
            # version is disqualifying, which is what this check has always been
            # about.
            ingestion.identity_semantics_clause(
                SourceImport.source_identifier, parser_version, message_version
            ),
        )
        # Most recently *completed*, not most recently started: a long import
        # that began first can finish second, and the later conversation is
        # the one an operator means by "the newest export".
        .order_by(SourceImport.finished_at.desc().nullslast(), SourceImport.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    if record is None:
        raise NoEligibleImportError(
            "No successful WhatsApp import was written under the active ingestion "
            f"semantics (parser {parser_version}, message {message_version}). "
            "Import an export first, or bump the correlation run to the semantics "
            "the stored imports actually used."
        )
    return record


def _validate_explicit(
    session: Session,
    source_import_id: int,
    *,
    parser_version: str,
    message_version: str,
) -> SourceImport:
    record = session.get(SourceImport, source_import_id)
    if record is None:
        raise ImportNotEligibleError(f"Source import {source_import_id} does not exist.")

    if record.source_name != ingestion.SOURCE_WHATSAPP:
        raise ImportNotEligibleError(
            f"Source import {source_import_id} belongs to source "
            f"'{record.source_name}', not WhatsApp."
        )
    if record.status != ingestion.STATUS_SUCCEEDED:
        raise ImportNotEligibleError(
            f"Source import {source_import_id} has status '{record.status}'. Only a "
            "successful import is a complete conversation; correlating a failed or "
            "in-flight one would group whatever happened to be committed."
        )

    if not ingestion.identifier_has_identity_semantics(
        record.source_identifier, parser_version, message_version
    ):
        raise ImportNotEligibleError(
            f"Source import {source_import_id} was written under different ingestion "
            f"semantics ({record.source_identifier}); this run uses parser "
            f"{parser_version} and message {message_version}. Correlating across "
            "interpretations would mix incompatible message identities."
        )

    # The identifier is the authority, but a disagreeing metadata copy means
    # one of the two is wrong and neither should be trusted silently.
    for key, active in (
        ("parser_version", parser_version),
        ("message_version", message_version),
    ):
        recorded = _metadata_version(record, key)
        if recorded is not None and recorded != active:
            raise ImportNotEligibleError(
                f"Source import {source_import_id} records {key}='{recorded}' but its "
                f"identifier claims '{active}'. Provenance disagrees with itself; "
                "resolve that before correlating."
            )

    return record


__all__ = ["select_snapshot"]
