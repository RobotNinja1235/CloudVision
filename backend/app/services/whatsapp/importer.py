"""Orchestration: file in, canonical messages and occurrences out.

The shape of the flow is dictated by one requirement - a partially completed
import must be safely resumable. So batches commit as they go, the import row
is keyed on the file's content digest, and success is recorded only after
every parsed message has an occurrence row. A crash leaves committed work in
place and the row marked failed; the retry replays the same positions, which
``ON CONFLICT DO NOTHING`` absorbs.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.services.whatsapp import noise, repository, selector
from app.services.whatsapp.exceptions import (
    ExportDecodeError,
    FingerprintVersionMismatchError,
)
from app.services.whatsapp.normalization import (
    message_fingerprint,
    normalize_body,
    normalize_sender,
)
from app.services.whatsapp.parser import WhatsAppExportParser
from app.services.whatsapp.types import (
    FINGERPRINT_VERSION,
    PARSER_VERSION,
    ExportFile,
    ImportStats,
    ParsedWhatsAppMessage,
)

logger = get_logger(__name__)

#: Messages per database batch. Bounded so a very large export never holds
#: the whole conversation in memory, and so a failure loses at most one batch.
DEFAULT_BATCH_SIZE = 500


@dataclass
class ImportResult:
    """Outcome of one ingestion attempt."""

    export: ExportFile
    stats: ImportStats
    source_import_id: int | None = None
    status: str = repository.STATUS_SUCCEEDED
    already_imported: bool = False
    dry_run: bool = False

    @property
    def succeeded(self) -> bool:
        return self.status == repository.STATUS_SUCCEEDED


def read_lines(path: Path) -> Iterator[str]:
    """Stream decoded lines, refusing anything that is not valid UTF-8.

    ``utf-8-sig`` drops a byte-order mark if the exporting platform wrote one.
    Errors are **not** replaced: a mangled Hebrew message would import
    successfully, look plausible, and carry a wrong fingerprint forever.
    """
    try:
        with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as handle:
            yield from handle
    except UnicodeDecodeError as exc:
        raise ExportDecodeError(
            f"{path.name} is not valid UTF-8 (byte offset {exc.start}). The export was "
            "not imported. Re-export the chat, or convert the file to UTF-8."
        ) from None


class WhatsAppExportImporter:
    """Imports one export file into canonical messages and occurrences."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        date_order: str = "DMY",
        timezone: str = "UTC",
        batch_size: int = DEFAULT_BATCH_SIZE,
        parser_version: str = PARSER_VERSION,
        fingerprint_version: str = FINGERPRINT_VERSION,
        allow_fingerprint_migration: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._date_order = date_order
        self._timezone = timezone
        self._batch_size = max(batch_size, 1)
        #: Injectable so a semantic parser bump is exercisable, rather than
        #: being a code change nothing can test until it happens.
        self._parser_version = parser_version
        self._fingerprint_version = fingerprint_version
        #: Operator acknowledgement that mixing fingerprint schemes is
        #: intended. Never the default: see `_guard_fingerprint_scheme`.
        self._allow_fingerprint_migration = allow_fingerprint_migration

    def import_export(self, export: ExportFile, *, dry_run: bool = False) -> ImportResult:
        """Parse and persist one export.

        A dry run does everything except write: it still hashes, decodes,
        parses, normalises and fingerprints, so it reports exactly what a real
        run would do.
        """
        parser = WhatsAppExportParser(date_order=self._date_order, timezone=self._timezone)
        stats = ImportStats(parser=parser.stats)
        result = ImportResult(export=export, stats=stats, dry_run=dry_run)

        if dry_run:
            self._parse_only(parser, export, stats)
            with self._session_factory() as session:
                existing = repository.find_import(
                    session,
                    export.sha256,
                    parser_version=self._parser_version,
                    fingerprint_version=self._fingerprint_version,
                )
            result.already_imported = (
                existing is not None and existing.status == repository.STATUS_SUCCEEDED
            )
            return result

        with self._session_factory() as session:
            self._guard_fingerprint_scheme(session)
            existing = repository.find_import(
                session,
                export.sha256,
                parser_version=self._parser_version,
                fingerprint_version=self._fingerprint_version,
            )
            if existing is not None and existing.status == repository.STATUS_SUCCEEDED:
                # Byte-identical content already imported. A no-op, not an
                # error: re-running the command after a copy is a normal
                # operator action.
                result.already_imported = True
                result.source_import_id = existing.id
                return result

            record = repository.start_import(
                session,
                export,
                parser_version=self._parser_version,
                fingerprint_version=self._fingerprint_version,
                metadata=self._metadata(),
            )
            session.commit()
            result.source_import_id = record.id

        try:
            self._ingest(parser, export, stats, result.source_import_id)
            selector.verify_unchanged(export)
        except Exception:
            self._finish(result.source_import_id, repository.STATUS_FAILED, stats)
            result.status = repository.STATUS_FAILED
            raise

        if not stats.reconciles():
            # Belt and braces: every parsed message must have an occurrence
            # row before this import may claim to be complete.
            self._finish(result.source_import_id, repository.STATUS_FAILED, stats)
            result.status = repository.STATUS_FAILED
            return result

        self._finish(result.source_import_id, repository.STATUS_SUCCEEDED, stats)
        return result

    def _guard_fingerprint_scheme(self, session) -> None:  # noqa: ANN001
        """Refuse to add to a table holding a different fingerprint scheme.

        Message identity *is* the fingerprint. Importing under a new scheme
        beside rows written under an old one means the same real-world
        message exists twice - once per scheme - and every count of
        operational events silently doubles. `fingerprint_version` makes the
        two distinguishable after the fact, but nothing would have warned
        anybody at the time.

        So the reconciliation is made an explicit decision. An operator who
        genuinely intends the migration passes the acknowledgement flag; the
        default is to stop.
        """
        if self._allow_fingerprint_migration:
            return
        stored = repository.distinct_fingerprint_versions(session)
        foreign = stored - {self._fingerprint_version}
        if not foreign:
            return
        raise FingerprintVersionMismatchError(
            f"Stored WhatsApp messages use fingerprint scheme(s) "
            f"{', '.join(sorted(foreign))}, but this import would write "
            f"{self._fingerprint_version}. Two schemes in one table means the same "
            "message can exist twice and every message count doubles. Reconcile "
            "first - re-fingerprint or archive the existing rows - or re-run with "
            "--allow-fingerprint-migration to accept the mixture deliberately."
        )

    def mixed_fingerprint_versions(self, session) -> set[str]:  # noqa: ANN001
        """Fingerprint schemes present that are not the current one."""
        return repository.distinct_fingerprint_versions(session) - {self._fingerprint_version}

    # -- internals ---------------------------------------------------------

    def _metadata(self) -> dict[str, Any]:
        return {
            "parser_version": self._parser_version,
            "fingerprint_version": self._fingerprint_version,
            "date_order": self._date_order,
            "export_timezone": self._timezone,
        }

    def _parse_only(
        self, parser: WhatsAppExportParser, export: ExportFile, stats: ImportStats
    ) -> None:
        seen: set[str] = set()
        for parsed in parser.parse(read_lines(Path(export.path))):
            # The same exclusion the real path applies, so a dry run reports
            # the counts the real run would produce rather than a larger set.
            category = noise.classify(parsed)
            if category is not None:
                stats.record_filtered(category)
                continue
            fingerprint = self._fingerprint(parsed)[0]
            if fingerprint in seen:
                stats.same_import_fingerprint_repeats += 1
            seen.add(fingerprint)
        selector.verify_unchanged(export)

    def _ingest(
        self,
        parser: WhatsAppExportParser,
        export: ExportFile,
        stats: ImportStats,
        source_import_id: int,
    ) -> None:
        batch: list[tuple[ParsedWhatsAppMessage, str, str | None, str]] = []
        # Fingerprints only, never message objects: enough to count
        # within-import repeats without holding the conversation in memory.
        seen: set[str] = set()

        for parsed in parser.parse(read_lines(Path(export.path))):
            # Before persistence, and before fingerprinting: a noise line must
            # never acquire a canonical identity, because a row that exists is a
            # row a group membership or a correlation can already point at.
            category = noise.classify(parsed)
            if category is not None:
                stats.record_filtered(category)
                continue

            fingerprint, sender, body = self._fingerprint(parsed)
            if fingerprint in seen:
                stats.same_import_fingerprint_repeats += 1
            seen.add(fingerprint)

            batch.append((parsed, fingerprint, sender, body))
            if len(batch) >= self._batch_size:
                self._write_batch(batch, stats, source_import_id)
                batch.clear()

        if batch:
            self._write_batch(batch, stats, source_import_id)

    def _fingerprint(self, parsed: ParsedWhatsAppMessage) -> tuple[str, str | None, str]:
        sender = normalize_sender(parsed.sender_raw)
        body = normalize_body(parsed.body)
        fingerprint = message_fingerprint(
            timestamp=parsed.timestamp,
            kind=parsed.kind,
            sender_normalized=sender,
            body_normalized=body,
        )
        return fingerprint, sender, body

    def _write_batch(
        self,
        batch: list[tuple[ParsedWhatsAppMessage, str, str | None, str]],
        stats: ImportStats,
        source_import_id: int,
    ) -> None:
        """One batch, one transaction.

        Canonical rows are deduplicated *within* the batch before the insert:
        offering the same fingerprint twice in one statement would make
        PostgreSQL raise rather than resolve the conflict.
        """
        unique_rows: dict[str, dict[str, Any]] = {}
        for parsed, fingerprint, sender, body in batch:
            unique_rows.setdefault(
                fingerprint,
                repository.build_message_row(
                    parsed,
                    fingerprint=fingerprint,
                    sender_normalized=sender,
                    body_normalized=body,
                    fingerprint_version=self._fingerprint_version,
                ),
            )

        with self._session_factory() as session:
            ids, inserted = repository.upsert_messages(session, list(unique_rows.values()))
            stats.canonical_inserted += inserted
            stats.canonical_reused += len(unique_rows) - inserted

            occurrences = [
                repository.build_occurrence_row(
                    parsed,
                    message_id=ids[fingerprint],
                    source_import_id=source_import_id,
                )
                for parsed, fingerprint, _sender, _body in batch
            ]
            added, existing = repository.insert_occurrences(session, occurrences)
            stats.occurrences_inserted += added
            stats.occurrences_existing += existing
            session.commit()

    def _finish(self, source_import_id: int | None, status: str, stats: ImportStats) -> None:
        if source_import_id is None:
            return
        with self._session_factory() as session:
            record = repository.find_import_by_id(session, source_import_id)
            if record is None:  # pragma: no cover - defensive
                return
            repository.finish_import(
                session,
                record,
                status,
                metadata={
                    "physical_lines": stats.parser.physical_lines,
                    "logical_messages": stats.parser.logical_messages,
                    "authored_messages": stats.parser.authored_messages,
                    "system_events": stats.parser.system_events,
                    "orphan_lines": stats.parser.orphan_lines,
                    "malformed_headers": stats.parser.malformed_headers,
                    "canonical_inserted": stats.canonical_inserted,
                    "canonical_reused": stats.canonical_reused,
                    "occurrences_inserted": stats.occurrences_inserted,
                    "occurrences_existing": stats.occurrences_existing,
                    "same_import_fingerprint_repeats": stats.same_import_fingerprint_repeats,
                    # The noise arithmetic, per category, so
                    # parsed = retained + filtered is checkable from the audit
                    # row alone rather than by re-reading the export.
                    "noise_version": noise.NOISE_VERSION,
                    "filtered_total": stats.filtered_total,
                    "filtered_by_category": dict(stats.filtered),
                },
            )
            session.commit()


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "ImportResult",
    "WhatsAppExportImporter",
    "read_lines",
]
