"""Orchestration: file in, canonical messages and occurrences out.

The shape of the flow is dictated by one requirement - a partially completed
import must be safely resumable. So batches commit as they go, the import row
is keyed on the file's content digest, and success is recorded only after every
parsed message has an occurrence row.

**A retry does not replay the committed rows.** It used to: every position was
re-read and re-offered, and ``ON CONFLICT DO NOTHING`` absorbed the duplicates,
which is correct and costs a full pass over the export every time. Since
incremental ingestion the watermark decides first - a crash commits its batches
*and* advances ``last_source_key`` with them, so the retry skips everything at
or below it before normalising anything or touching the database, and
``skipped_historical`` counts what it skipped. The uniqueness on
``(source_import_id, source_message_index)`` is still there and still enforced;
it is a guard against a bug now, not the mechanism resumption rests on.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.whatsapp import (
    BATCH_STATUS_FAILED,
    BATCH_STATUS_PUBLISHED,
    BATCH_STATUS_RUNNING,
    WhatsAppIngestBatch,
)
from app.services.sync.locking import whatsapp_writer_lock
from app.services.whatsapp import noise, repository, selector, sync_state
from app.services.whatsapp.exceptions import ExportDecodeError, SemanticsDriftError
from app.services.whatsapp.parser import WhatsAppExportParser
from app.services.whatsapp.semantics import (
    current_semantics,
    semantics_difference,
    semantics_drifted,
)
from app.services.whatsapp.source_key import EMPTY_WATERMARK, OrdinalAssigner
from app.services.whatsapp.types import (
    MESSAGE_VERSION,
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
    #: The batch row this run wrote under, so a caller can report the boundary
    #: it moved without re-deriving it.
    ingest_batch_id: int | None = None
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
    successfully, look plausible, and stay in the corpus as a message nobody
    wrote.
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
        conversation_gap_minutes: int | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        parser_version: str = PARSER_VERSION,
        message_version: str = MESSAGE_VERSION,
    ) -> None:
        self._session_factory = session_factory
        self._date_order = date_order
        self._timezone = timezone
        #: Not used to import anything - the importer does not group. It is
        #: carried because it is part of the *interpretation identity* stamped
        #: on the watermark, and an identity that omitted it would let the
        #: conversation gap change without the boundary noticing.
        self._conversation_gap_minutes = conversation_gap_minutes
        self._batch_size = max(batch_size, 1)
        #: Injectable so a semantic parser bump is exercisable, rather than
        #: being a code change nothing can test until it happens.
        self._parser_version = parser_version
        #: Still meaningful, and only here: it is part of the *import
        #: identifier*, which is how the projection selector decides which
        #: snapshot is current. It is no longer a property of a message - see
        #: the note where the scheme guard used to be.
        self._message_version = message_version

    def import_export(
        self, export: ExportFile, *, dry_run: bool = False, watermark: int | None = None
    ) -> ImportResult:
        """Parse and persist one export, from ``watermark`` onward.

        ``watermark`` is the highest ``source_key`` whose database publication
        has already committed. Everything at or below it is history this system
        already holds, and is skipped before any work is done on it - see
        :meth:`_ingest`.

        **Left unset, it is read from the stored watermark**, which is the
        normal path and the one that makes ingestion incremental: an operator
        running the command twice does not reprocess a million messages because
        they forgot an argument. Pass it explicitly only to override the stored
        boundary deliberately; :data:`EMPTY_WATERMARK` reprocesses the whole
        file, which is what a parser-version reprocessing wants.

        A dry run does everything except write, so it reports exactly what a
        real run would do - including how much of the export it would skip.
        """
        parser = WhatsAppExportParser(date_order=self._date_order, timezone=self._timezone)
        stats = ImportStats(parser=parser.stats)
        result = ImportResult(export=export, stats=stats, dry_run=dry_run)

        if dry_run:
            # A dry run writes nothing, so it neither needs the writer lock nor
            # should queue behind a real import to report what it would do.
            return self._run(parser, export, stats, result, dry_run=True, watermark=watermark)

        # **Every mutating path holds the one writer lock**, taken here so the
        # CLI, the monitor's recovery and the upload cannot disagree about it.
        # Re-entrant: the upload already holds it across a wider transition that
        # includes promoting the candidate file, and this is a no-op inside that.
        with self._session_factory() as probe:
            engine = probe.get_bind()
        with whatsapp_writer_lock(engine, component="whatsapp_ingestion"):
            return self._run(parser, export, stats, result, dry_run=False, watermark=watermark)

    def _run(
        self,
        parser: WhatsAppExportParser,
        export: ExportFile,
        stats: ImportStats,
        result: ImportResult,
        *,
        dry_run: bool,
        watermark: int | None,
    ) -> ImportResult:
        """The import itself, with the writer lock already held where it matters."""

        if dry_run:
            self._parse_only(parser, export, stats, watermark=self._floor(watermark))
            with self._session_factory() as session:
                existing = repository.find_import(
                    session,
                    export.sha256,
                    parser_version=self._parser_version,
                    message_version=self._message_version,
                )
            result.already_imported = (
                existing is not None and existing.status == repository.STATUS_SUCCEEDED
            )
            return result

        # **The interpretation is checked first, before anything at all.**
        #
        # An independent review found this living only in the upload route, so
        # the CLI, the monitor's recovery and the bootstrap could all ingest
        # under changed rules. A drift is a property of the stored rows, not of
        # the entrypoint: under a corrected `date_order` or timezone the same
        # lines denote different instants, so every message takes a different
        # `source_key` and would be stored *beside* the old reading rather than
        # replacing it - silently doubling the corpus.
        #
        # Nothing is written, no import row is started, and the recorded
        # identity is left exactly as it was.
        self._refuse_drifted_semantics()

        # Source order is proved before anything is started, written or
        # recorded. It cannot be left to the ingest loop: that loop publishes a
        # page at a time, so a regression eight hundred messages in would be
        # discovered with eight hundred rows already committed and the watermark
        # already moved - a candidate half-accepted under an identity scheme
        # that had just been shown not to hold. One extra streaming pass with no
        # database contact is the price of never being in that state.
        self._validate_source_order(export)

        with self._session_factory() as session:
            existing = repository.find_import(
                session,
                export.sha256,
                parser_version=self._parser_version,
                message_version=self._message_version,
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
                message_version=self._message_version,
                metadata=self._metadata(),
            )
            session.commit()
            result.source_import_id = record.id

        floor = self._floor(watermark)
        batch_id = self._open_batch(export, floor)
        result.ingest_batch_id = batch_id

        try:
            self._ingest(
                parser,
                export,
                stats,
                result.source_import_id,
                watermark=floor,
                batch_id=batch_id,
            )
            selector.verify_unchanged(export)
        except Exception as exc:
            # The batch fails; the watermark stays wherever committed work left
            # it. Rows already published by earlier batches of this run are
            # real and are not rolled back - they are ingested messages, and the
            # watermark names them, so the next run resumes after them rather
            # than reprocessing or re-inserting them.
            self._close_batch(batch_id, BATCH_STATUS_FAILED, stats, reason=type(exc).__name__)
            self._finish(result.source_import_id, repository.STATUS_FAILED, stats)
            result.status = repository.STATUS_FAILED
            raise

        if not stats.reconciles():
            # Belt and braces: every parsed message must have an occurrence
            # row before this import may claim to be complete.
            self._close_batch(
                batch_id, BATCH_STATUS_FAILED, stats, reason="counters did not reconcile"
            )
            self._finish(result.source_import_id, repository.STATUS_FAILED, stats)
            result.status = repository.STATUS_FAILED
            return result

        self._close_batch(batch_id, BATCH_STATUS_PUBLISHED, stats)
        self._finish(result.source_import_id, repository.STATUS_SUCCEEDED, stats)
        return result

    def _refuse_drifted_semantics(self) -> None:
        """Refuse to ingest into rows produced under different rules.

        Compared field-wise against the identity stored beside the watermark, so
        an identity written by an older build - fewer fields, same meaning - is
        recognised as *less specific* rather than as different.

        Raises :class:`SemanticsDriftError`. Deliberately not "reprocess
        automatically": reinterpreting is a migration, not a retry, and the
        operator command that performs it is
        `ingest_whatsapp_export --confirm --reinterpret`.
        """
        with self._session_factory() as session:
            recorded = sync_state.current(session).semantics

        current = self._semantics()
        if not semantics_drifted(recorded, current):
            return

        differences = semantics_difference(recorded, current)
        logger.warning(
            "whatsapp_import_semantics_drift",
            extra={
                "component": "whatsapp_ingestion",
                "changed": ",".join(sorted(differences)),
            },
        )
        raise SemanticsDriftError(recorded=recorded, current=current, differences=differences)

    def _validate_source_order(self, export: ExportFile) -> None:
        """Prove the export is a well-ordered source before ingesting any of it.

        The only rule is that message timestamps never go backwards, and it is
        not a stylistic preference: a message's identity is its second plus its
        position within that second, counted from the start of the file. A step
        backwards re-enters a second that has already been numbered and restarts
        the numbering, so the first message of the revisited second is handed
        the identity of a message already stored. The upsert then treats a new
        message as a repeat of an old one and the watermark skips it for ever -
        a silently lost line, which is the one failure this system must not
        have.

        Raises :class:`~app.services.whatsapp.source_key.NonMonotonicTimestampError`
        naming the position and both instants. The export is refused whole;
        nothing is started, written, or recorded against it.

        Streams and holds nothing: one assigner is a handful of scalars, and the
        parsed message is discarded immediately.

        **Its own parser instance, deliberately.** `ImportStats` wraps the
        parser's counters by reference, and `reconciles()` - the belt-and-braces
        check that every parsed message got an occurrence row - compares them
        against what was written. Validating with the ingesting parser counted
        every message twice, so a perfectly good import reconciled to half and
        was recorded as failed. A throwaway parser keeps the counters describing
        exactly one pass over the file.
        """
        counting = WhatsAppExportParser(date_order=self._date_order, timezone=self._timezone)
        assigner = OrdinalAssigner()
        for parsed in counting.parse(read_lines(Path(export.path))):
            assigner.assign(parsed.timestamp)

    def _floor(self, watermark: int | None) -> int:
        """The boundary this run starts from.

        ``None`` means "use the stored one", which is what makes an ordinary run
        incremental without the caller having to remember anything. An explicit
        value overrides it, including :data:`EMPTY_WATERMARK` to reprocess a
        whole export deliberately.
        """
        if watermark is not None:
            return watermark
        with self._session_factory() as session:
            return sync_state.current(session).last_source_key

    def _open_batch(self, export: ExportFile, floor: int) -> int:
        """Record that an ingestion started, before any row is written.

        Opened first so a crash leaves a `running` batch naming the export it
        was reading, rather than no trace at all.
        """
        with self._session_factory() as session:
            batch = WhatsAppIngestBatch(
                status=BATCH_STATUS_RUNNING,
                watermark_before=floor or None,
                source_file_name=export.name,
                source_file_size=export.size,
                source_sha256=export.sha256,
            )
            session.add(batch)
            session.commit()
            return int(batch.id)

    def _close_batch(
        self, batch_id: int, status: str, stats: ImportStats, *, reason: str | None = None
    ) -> None:
        """Record how the batch ended, and where it left the boundary.

        `watermark_after` is read back from the sync state rather than from this
        run's arithmetic: the boundary is whatever *committed*, and a failed
        batch that published three of its five pages should say so.
        """
        with self._session_factory() as session:
            batch = session.get(WhatsAppIngestBatch, batch_id)
            if batch is None:  # pragma: no cover - defensive
                return
            batch.status = status
            batch.finished_at = datetime.now(UTC)
            batch.watermark_after = sync_state.current(session).last_source_key or None
            batch.messages_inserted = stats.canonical_inserted
            batch.messages_skipped_historical = stats.skipped_historical
            batch.failure_reason = reason
            session.commit()

    # `_guard_fingerprint_scheme` and `mixed_fingerprint_versions` were here,
    # together with the `--allow-fingerprint-migration` acknowledgement they
    # gated, and the hazard they defended against no longer exists.
    #
    # The hazard was this: message identity *was* a SHA-256 fingerprint, so
    # importing under a new fingerprint scheme beside rows written under an old
    # one meant the same real-world message existed twice - once per scheme -
    # and every count of operational events silently doubled.
    #
    # `source_key` is structural: `(epoch_seconds << 20) | ordinal`, computed
    # from what the export says rather than from a hashing rule. The same
    # message yields the same key under every fingerprint version, so two
    # schemes cannot produce two rows, and there is nothing for an operator to
    # acknowledge. The guard is removed rather than left returning "no
    # competing schemes" for ever: a check that can never fire reads as a
    # protection that is still in force.

    # -- internals ---------------------------------------------------------

    def _metadata(self) -> dict[str, Any]:
        return {
            "parser_version": self._parser_version,
            "message_version": self._message_version,
            "date_order": self._date_order,
            "export_timezone": self._timezone,
        }

    def _parse_only(
        self,
        parser: WhatsAppExportParser,
        export: ExportFile,
        stats: ImportStats,
        *,
        watermark: int | None = None,
    ) -> None:
        """Everything the real path does, minus the writing.

        The watermark skip is applied here too, deliberately: a dry run that
        reported a million messages while the real run would process seven
        hundred would be answering a different question from the one an operator
        asked.
        """
        floor = watermark if watermark is not None else EMPTY_WATERMARK
        assigner = OrdinalAssigner()

        for parsed in parser.parse(read_lines(Path(export.path))):
            key = assigner.assign(parsed.timestamp)
            if key <= floor:
                stats.skipped_historical += 1
                continue
            # The same exclusion the real path applies, so a dry run reports
            # the counts the real run would produce rather than a larger set.
            category = noise.classify(parsed)
            if category is not None:
                stats.record_filtered(category)
                continue
        selector.verify_unchanged(export)

    def _ingest(
        self,
        parser: WhatsAppExportParser,
        export: ExportFile,
        stats: ImportStats,
        source_import_id: int,
        *,
        watermark: int | None = None,
        batch_id: int | None = None,
    ) -> None:
        """Stream the export, skipping everything at or before the watermark.

        **This is where "incremental" is actually decided.** A successor export
        repeats the whole conversation, so the overwhelming majority of what
        this loop sees is history that is already stored. For those messages the
        only work done is assigning a key - two integer operations - and
        comparing it. They are never normalised, never given an identity to
        compare, never batched and never offered to the database.

        The comparison is `key > watermark` rather than `timestamp > watermark`,
        and that difference is the whole point: several messages can share one
        second, and a timestamp comparison cannot put a boundary between them.
        Because the within-second ordinal is inside the key, the boundary falls
        between two messages rather than through a group of them.

        The ordinal assigner starts from the beginning of the file, every time.
        It briefly did the opposite - resuming after the watermark's own
        ordinal, on the reasoning that the tail of one export and the head of
        the next can share a second - and that was wrong for a cumulative
        export: the first message read in the watermark's second is the one
        already stored under ordinal 0, and resuming at 1 gave it a new key, put
        it above the watermark, and stored it twice. See
        `source_key.OrdinalAssigner`.
        """
        batch: list[tuple[ParsedWhatsAppMessage, int]] = []
        floor = watermark if watermark is not None else EMPTY_WATERMARK
        assigner = OrdinalAssigner()

        for parsed in parser.parse(read_lines(Path(export.path))):
            key = assigner.assign(parsed.timestamp)

            if key <= floor:
                # Already accepted by an earlier batch. Skipped before noise
                # classification, before normalisation and before any database
                # contact - the cheapest possible path, taken by ~100% of a
                # successor export.
                stats.skipped_historical += 1
                continue

            # Before persistence: a noise line must never acquire a canonical
            # identity, because a row that exists is a row a group membership or
            # a correlation can already point at.
            category = noise.classify(parsed)
            if category is not None:
                stats.record_filtered(category)
                continue

            batch.append((parsed, key))
            if len(batch) >= self._batch_size:
                self._write_batch(batch, stats, source_import_id, batch_id)
                batch.clear()

        if batch:
            self._write_batch(batch, stats, source_import_id, batch_id)

    def _write_batch(
        self,
        batch: list[tuple[ParsedWhatsAppMessage, int]],
        stats: ImportStats,
        source_import_id: int,
        batch_id: int | None = None,
    ) -> None:
        """One page of new messages, one transaction, one watermark move.

        **The watermark advances inside this transaction**, to the highest key
        the page carries, and that is the whole of R04's atomicity guarantee.
        The alternative - publish every page, then advance once at the end -
        has two failure modes this does not: a crash after the rows commit but
        before the boundary moves leaves the next run reprocessing messages it
        already holds, and a boundary that moved without its rows would declare
        messages ingested that are not there and skip them for ever.

        Because pages are written in ascending key order, a boundary at the last
        committed page is always exactly true: everything at or below it is
        durable, and nothing above it is. A run that dies halfway through a large
        export therefore resumes from where it got to rather than from the start.

        Canonical rows are deduplicated *within* the page before the insert:
        offering the same key twice in one statement would make PostgreSQL raise
        rather than resolve the conflict. With positional ordinals that cannot
        currently happen, and it is kept because the cost is a dictionary and the
        failure it prevents is a whole page refusing to write.

        Only new messages reach here. A successor export's historical portion
        was skipped upstream, so this writes ~700 rows rather than 1,000,700.
        """
        unique_rows: dict[int, dict[str, Any]] = {}
        for parsed, key in batch:
            unique_rows.setdefault(
                key,
                repository.build_message_row(parsed, source_key=key, ingest_batch_id=batch_id),
            )

        with self._session_factory() as session:
            ids, inserted = repository.upsert_messages(session, list(unique_rows.values()))
            stats.canonical_inserted += inserted
            stats.canonical_reused += len(unique_rows) - inserted

            occurrences = [
                repository.build_occurrence_row(
                    parsed,
                    message_id=ids[key],
                    source_import_id=source_import_id,
                )
                for parsed, key in batch
            ]
            added, existing = repository.insert_occurrences(session, occurrences)
            stats.occurrences_inserted += added
            stats.occurrences_existing += existing

            # Same transaction as the rows above. `advance` is conditional, so a
            # concurrent run that published further ahead is not dragged back.
            sync_state.advance(
                session,
                to_source_key=max(unique_rows),
                batch_id=batch_id,
                semantics=self._semantics(),
            )
            session.commit()

    def _semantics(self) -> str:
        """The interpretation this run's boundary was produced under.

        Stored beside the watermark so a boundary computed by different rules is
        visible as such rather than silently comparable with one that was not.

        **This used to be a shorter string than the monitor's**, and that was the
        defect an independent review found. It carried parser, fingerprint and
        noise, and nothing else - so the two settings that decide what instant a
        line denotes, `date_order` and the timezone, were absent from the
        identity stamped on the ingestion boundary itself. Correcting a wrong
        `WHATSAPP_EXPORT_DATE_ORDER` moves every message by months and therefore
        changes every `source_key`, and the boundary would have claimed to be
        the same kind of number as before.

        There is one definition now, shared with the monitor and the upload API.
        """
        return current_semantics(
            date_order=self._date_order,
            timezone=self._timezone,
            conversation_gap_minutes=self._conversation_gap_minutes,
            parser_version=self._parser_version,
            message_version=self._message_version,
        )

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
