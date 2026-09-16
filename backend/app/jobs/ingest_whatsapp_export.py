"""Ingest a WhatsApp chat export into PostgreSQL.

    python -m app.jobs.ingest_whatsapp_export --dry-run
    python -m app.jobs.ingest_whatsapp_export --confirm
    python -m app.jobs.ingest_whatsapp_export --confirm --file input-export/chat.txt

Manual and local. It reads one ``.txt`` export from ``input-export/`` and
writes canonical messages and their occurrences. It contacts nothing: no
ServiceNow, no Grafana, no model, no network at all.

Files are never deleted. The newest eligible export is processed and every
file stays exactly where it was, because "the import worked" and "it is safe
to remove the source" are different claims and only the first is established
here.

Exit codes:

==  ============================================================
0   imported, or the exact file had already been imported
1   the import failed
2   confirmation missing - nothing was read or written
3   no eligible export, or the file is not a supported export
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select, text

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.paths import resolve_export_directory
from app.db.session import get_session_factory
from app.models.whatsapp import (
    DEFAULT_STREAM,
    MONITOR_STAGE_IMPORTED,
    MONITOR_STAGE_PROJECTED,
    WhatsAppMonitorState,
    WhatsAppSyncState,
)
from app.services.sync.locking import (
    WHATSAPP_CORRELATION_LOCK_KEY,
    advisory_lock,
    whatsapp_writer_lock,
)
from app.services.whatsapp import repository, selector
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportDecodeError,
    ExportPathError,
    NoEligibleExportError,
    UnsupportedExportError,
    WhatsAppIngestionError,
)
from app.services.whatsapp.importer import (
    DEFAULT_BATCH_SIZE,
    ImportResult,
    WhatsAppExportImporter,
)
from app.services.whatsapp.monitor import OUTCOME_IMPORTED, OUTCOME_REINTERPRETING
from app.services.whatsapp.semantics import semantics_from_settings
from app.services.whatsapp.source_key import EMPTY_WATERMARK
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.service import WhatsAppCorrelationService
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION, GroupingConfig

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_NO_INPUT = 3

NOT_CONFIRMED_MESSAGE = """\
Importing a WhatsApp export writes canonical messages and provenance to
PostgreSQL.

It reads one local file and the database only - no ServiceNow, no Grafana, no
AI, no network. No export file is ever deleted.

Re-run with --confirm to import, or --dry-run to parse and report without
writing.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.ingest_whatsapp_export",
        description="Import a WhatsApp chat export (local files and PostgreSQL only).",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to write. Without it nothing is read or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse, derive identities and report without writing anything.",
    )
    parser.add_argument(
        "--file",
        metavar="PATH",
        help="Import this export instead of the newest one. Must be inside the "
        "canonical export directory.",
    )
    parser.add_argument(
        "--from-start",
        action="store_true",
        help="Ignore the stored watermark and process the whole export. For a "
        "deliberate reprocessing under new parser semantics; an ordinary run is "
        "incremental and starts from where the last one committed.",
    )
    # `--allow-fingerprint-migration` was here. It acknowledged importing under
    # a canonical fingerprint scheme different from the one already stored,
    # because two schemes in one table meant the same message could exist twice.
    # Identity is structural now (`whatsapp_messages.source_key`), so a message
    # yields one row under every scheme and there is nothing to acknowledge.
    parser.add_argument(
        "--reinterpret",
        action="store_true",
        help="Resolve a semantics drift: reprocess the whole export under the "
        "CURRENT interpretation and republish. Destructive and deliberate - see "
        "the warning it prints. Requires --confirm and a backup.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        metavar="N",
        help=f"Messages per database batch. Defaults to {DEFAULT_BATCH_SIZE}.",
    )
    return parser


def resolve_export(args: argparse.Namespace, settings: Settings) -> Path:
    # The shared resolver, so this command and the scheduler cannot disagree
    # about which directory `input-export` names.
    directory = resolve_export_directory(settings.whatsapp_export_dir)
    if args.file:
        return selector.resolve_explicit(Path(args.file), directory)
    chosen = selector.select_newest(directory)
    selector.reject_unsupported(chosen)
    return chosen


def print_summary(result: ImportResult) -> None:
    """Operator-facing summary. Counters and identifiers, never chat content."""
    export = result.export
    if result.already_imported and not result.dry_run:
        print("This exact export has already been imported; nothing to do.")
        print()
        print(f"  file:        {export.name}")
        print(f"  sha256:      {export.hash_prefix}...")
        print(f"  import id:   {result.source_import_id}")
        print()
        print("Identity is the file's content, not its name - a renamed copy of an")
        print("already-imported export is the same conversation.")
        return

    heading = (
        "WhatsApp export ingestion - DRY RUN (nothing was written)"
        if result.dry_run
        else "WhatsApp export ingestion completed"
    )
    print(heading)
    print()
    print(f"  file:        {export.name}")
    print(f"  size:        {export.size} bytes")
    print(f"  sha256:      {export.hash_prefix}...")
    if result.source_import_id is not None:
        print(f"  import id:   {result.source_import_id}")
    print(f"  parser:      {PARSER_VERSION}")
    print(f"  message:     {MESSAGE_VERSION}")
    print()

    parser_stats = result.stats.parser
    print("Parsed:")
    print(f"  physical_lines:      {parser_stats.physical_lines}")
    print(f"  logical_messages:    {parser_stats.logical_messages}")
    print(f"  authored_messages:   {parser_stats.authored_messages}")
    print(f"  system_events:       {parser_stats.system_events}")
    print(f"  orphan_lines:        {parser_stats.orphan_lines}")
    print(f"  malformed_headers:   {parser_stats.malformed_headers}")

    # The number that makes "this run was incremental" checkable rather than
    # claimed. For a successor export it should be nearly the whole file.
    print(f"  skipped_historical:  {result.stats.skipped_historical}")

    if not result.dry_run:
        print()
        # Canonical counts logical identities; occurrence counts appearances.
        # Overlapping exports make the first smaller than the second, which is
        # the whole point of the split.
        print("Stored:")
        print(f"  canonical_inserted:  {result.stats.canonical_inserted}")
        print(f"  canonical_reused:    {result.stats.canonical_reused}")
        print(f"  occurrences_inserted:{result.stats.occurrences_inserted}")
        print(f"  occurrences_existing:{result.stats.occurrences_existing}")
        if result.ingest_batch_id is not None:
            print(f"  ingest_batch_id:     {result.ingest_batch_id}")

    if result.dry_run and result.already_imported:
        print()
        print("This exact export has already been imported; a real run would be a no-op.")

    if parser_stats.diagnostics:
        print()
        print("Lines not used (line number and reason code only):")
        for diagnostic in parser_stats.diagnostics[:10]:
            detail = f"  {diagnostic.detail}" if diagnostic.detail else ""
            print(f"  line {diagnostic.line_number}: {diagnostic.reason}{detail}")
        if len(parser_stats.diagnostics) > 10:
            print(f"  ... and {len(parser_stats.diagnostics) - 10} more")

    print()
    print("ServiceNow / Grafana / AI / network requests: 0")
    print("No export file was moved or deleted.")


REINTERPRET_WARNING = """\
--reinterpret resolves a semantics drift, and it is destructive.

The stored messages were produced under a different interpretation. This is not
"import it again": under corrected settings the same lines mean different
instants, so every message gets a different `source_key`. Importing normally
would store the new reading BESIDE the old one and silently double the corpus,
which is exactly why the scheduler refuses to do this on its own.

What this command does, holding the WhatsApp writer lock from the first step to
the last, so no upload, scheduler cycle or second CLI run can interleave:

  0. resolves the export FIRST and refuses if there is none. Deleting a corpus
     and then discovering there is nothing to rebuild it from is not a recovery;
  1. records that a reinterpretation is owed, and COMMITS that before deleting
     anything, so a crash at any later point is visible and recoverable;
  2. DELETES every stored WhatsApp message, occurrence and conversation group,
     along with the Phase 09 correlation links derived from them. Under the new
     settings those rows have the wrong identities, and leaving them would put
     two readings of the same conversation in one table;
  3. resets the ingestion, publication and search boundaries to empty;
  4. reprocesses the WHOLE export from the beginning under the CURRENT settings;
  5. regroups and republishes the projection, so the pages are correct when this
     returns;
  6. clears the owed marker.

The search index is NOT rebuilt here: that needs the embedding service, and it
is the scheduler's next cycle that does it. Until then the index is behind the
projection, which the watermark says and the monitor acts on.

**If this fails or is interrupted** after step 1, the corpus is empty or
partial, the owed marker is still set, and the command says so on the next run.
Recovery is to run it again - the steps are idempotent. The ordinary scheduler
also recovers it on its own, because the monitor's recorded content hash was
cleared and that is the one condition under which a cycle reads the export.

**This deletes data.** Everything it deletes is derived from the export file and
is reconstructed from it in step 4, so nothing is lost that the export still
contains - but anything the export no longer contains is gone, and a hand-edited
correlation is gone. That is why the backup below is not optional.

Before running it:

  * take a database backup and verify it restores;
  * confirm the settings are the ones you actually want -
    WHATSAPP_EXPORT_DATE_ORDER, WHATSAPP_TIMEZONE,
    WHATSAPP_CONVERSATION_GAP_MINUTES;
  * expect the search index to be rebuilt on the following scheduler cycle.

Re-run with --confirm --reinterpret to proceed.
"""


def mark_reinterpretation_owed(session_factory: Any, path: Path) -> None:
    """Record that a destructive reinterpretation has started. Committed first.

    The whole point is the ordering: this commits **before** anything is
    deleted, so every later failure - a crash, a killed process, a disk error
    mid-import - leaves a durable statement that the corpus is mid-transition
    rather than an empty database that looks like a fresh deployment.

    Two fields carry it, and they do different jobs. ``last_outcome`` is the
    *explanation*, read by the next CLI run and by an operator looking at the
    row. ``content_hash`` being NULL is the *mechanism*: it is the one condition
    under which an ordinary scheduler cycle reads the export, so recovery
    happens on its own even if nobody runs the command again.

    ``stage`` stays ``imported``. It is constrained to three values and none of
    them means "in transition"; what the row actually says is carried by the two
    fields above, and inventing a fourth stage would mean a migration for a
    state that lasts seconds.
    """
    with session_factory() as session:
        state = session.execute(
            select(WhatsAppMonitorState).where(WhatsAppMonitorState.monitored_path == str(path))
        ).scalar_one_or_none()
        if state is None:
            state = WhatsAppMonitorState(monitored_path=str(path))
            session.add(state)
        state.content_hash = None
        state.semantics = None
        state.source_import_id = None
        state.stage = MONITOR_STAGE_IMPORTED
        state.last_outcome = OUTCOME_REINTERPRETING
        state.verified_at = None
        session.commit()


def reinterpretation_is_owed(session_factory: Any) -> bool:
    """Whether a previous reinterpretation did not finish."""
    with session_factory() as session:
        found = session.execute(
            select(WhatsAppMonitorState.id).where(
                WhatsAppMonitorState.last_outcome == OUTCOME_REINTERPRETING
            )
        ).first()
    return found is not None


def clear_reinterpretation_marker(
    session_factory: Any,
    path: Path,
    settings: Settings,
    *,
    projected: bool,
    digest: str | None,
) -> None:
    """The transition finished. Say what state it finished in.

    The recorded interpretation is written here, and it is the new one - that is
    what the whole command was for. Leaving it absent would make the next cycle
    bootstrap it from settings, which happens to produce the same string today
    and would be a coincidence rather than a record.

    The stage is the truth about how far this got: ``projected`` when the
    republication succeeded, ``imported`` when it did not, so the scheduler
    resumes exactly the stage that is owed.
    """
    with session_factory() as session:
        state = session.execute(
            select(WhatsAppMonitorState).where(WhatsAppMonitorState.monitored_path == str(path))
        ).scalar_one_or_none()
        if state is None:  # pragma: no cover - created by the marker above
            return
        state.content_hash = digest
        state.semantics = semantics_from_settings(settings)
        state.stage = MONITOR_STAGE_PROJECTED if projected else MONITOR_STAGE_IMPORTED
        state.last_outcome = OUTCOME_IMPORTED
        state.verified_at = datetime.now(UTC)
        session.commit()


def clear_previous_reading(session_factory: Any, settings: Settings) -> dict[str, Any]:
    """Remove the reading produced under the old interpretation.

    **It used to clear only the recorded identity**, which was not a
    reinterpretation at all. The import that followed reprocessed the whole
    export under the new settings, every message took a *different*
    ``source_key``, and the rows written under the old reading stayed exactly
    where they were - so the table ended up holding both, the corpus silently
    doubled, and the projection covered a mixture. The warning admitted this in
    prose, which is not the same as it being safe.

    Order matters: conversation groups have no foreign key to messages, so they
    go explicitly; occurrences, group memberships and Phase 09 links cascade
    from the canonical messages.

    Idempotent, so re-running an interrupted reinterpretation is safe: deleting
    from tables the previous attempt already emptied is a no-op, and the
    boundaries are set rather than decremented.
    """
    with session_factory() as session:
        state = session.execute(
            select(WhatsAppSyncState).where(WhatsAppSyncState.stream_name == DEFAULT_STREAM)
        ).scalar_one_or_none()
        previous = state.semantics if state is not None else None

        groups = session.execute(
            text("DELETE FROM conversation_groups WHERE group_type = :t"),
            {"t": GROUP_TYPE},
        ).rowcount
        messages = session.execute(text("DELETE FROM whatsapp_messages")).rowcount

        # The import rows go too, and forgetting them is what made the first
        # version of this command a no-op: an import is identified by
        # `parser+interpretation:sha256`, none of which a timezone change
        # touches, so the reprocess found the old row, said "already imported"
        # and returned having written nothing. They describe ingestions of a
        # reading that no longer exists in this database.
        imports = session.execute(
            text("DELETE FROM source_imports WHERE source_name = :s"),
            {"s": repository.SOURCE_WHATSAPP},
        ).rowcount
        session.execute(text("DELETE FROM whatsapp_ingest_batches"))

        if state is not None:
            state.semantics = None
            state.last_source_key = None
            state.published_source_key = None
            state.published_at = None
            state.search_acked_source_key = None
            state.last_batch_id = None
        session.commit()

    return {
        "messages": messages,
        "groups": groups,
        "imports": imports,
        "previous": previous,
        "current": semantics_from_settings(settings),
    }


def republish_projection(session_factory: Any, settings: Settings) -> bool:
    """Regroup the rebuilt corpus and publish it.

    Part of the transition rather than something left for later, because the
    warning promises it and because the alternative is a window in which the
    messages are ingested and invisible: every reader resolves the published
    boundary, and after the clear that boundary is empty.

    Under the correlation lock, inside the writer lock the caller already holds.
    The two are different keys on purpose - the writer lock serialises mutating
    paths against each other, the correlation lock serialises grouping runs -
    and taking both is what the upload path does for the same reason.

    Returns whether a projection is now published. A failure leaves the marker
    set and is reported; it does not raise, because the messages are stored and
    durable and the honest report is "ingested, not yet projected".
    """
    service = WhatsAppCorrelationService(
        session_factory,
        config=GroupingConfig(
            gap=timedelta(minutes=settings.whatsapp_conversation_gap_minutes),
            grouping_version=GROUPING_VERSION,
        ),
    )
    with session_factory() as probe:
        engine = probe.get_bind()
    try:
        with advisory_lock(
            engine, WHATSAPP_CORRELATION_LOCK_KEY, component="whatsapp_ingestion"
        ) as acquired:
            if not acquired:
                return False
            outcome = service.run()
    except Exception as exc:  # noqa: BLE001 - reported, not fatal to stored rows
        logger.warning(
            "whatsapp_reinterpret_projection_failed",
            extra={"component": "whatsapp_ingestion", "reason": type(exc).__name__},
        )
        return False
    return outcome.no_op or outcome.published_source_key is not None


def reinterpret(settings: Settings, *, dry_run: bool) -> int:
    """The destructive half, kept as its own function for the tests that drive it.

    Callers that want the whole transition want :func:`run_reinterpretation`;
    this one only clears, and clearing without rebuilding is exactly the
    committed-empty state the surrounding command exists to avoid.
    """
    if dry_run:
        print("--reinterpret with --dry-run: nothing is cleared, nothing is written.")
        return EXIT_OK

    factory = get_session_factory()
    with factory() as probe:
        engine = probe.get_bind()

    with whatsapp_writer_lock(engine, component="whatsapp_ingestion"):
        counts = clear_previous_reading(factory, settings)

    print("Previous reading removed and boundaries reset.")
    print(f"  messages deleted:   {counts['messages']}")
    print(f"  groups deleted:     {counts['groups']}")
    print(f"  imports cleared:    {counts['imports']}")
    print(f"  interpretation was: {counts['previous'] or '(none)'}")
    print(f"  interpretation now: {counts['current']}")
    logger.warning(
        "whatsapp_reinterpret_requested",
        extra={
            "component": "whatsapp_ingestion",
            "previous_semantics": counts["previous"],
            "messages_deleted": counts["messages"],
            "groups_deleted": counts["groups"],
        },
    )
    return EXIT_OK


def run_reinterpretation(settings: Settings, args: Any, *, batch_size: int) -> int:
    """The whole destructive transition, serialized from first step to last.

    One acquisition of the WhatsApp writer lock covers the marker, the clear,
    the reimport and the republication. The importer takes the same lock and the
    correlation service takes its own; the writer lock is re-entrant, so the
    inner acquisition is a no-op rather than a second window. The previous
    version released the lock after the clear and let the ordinary import path
    take it again, which left a gap in which an upload could import into a
    half-cleared corpus.
    """
    if args.dry_run:
        print("--reinterpret with --dry-run: nothing is cleared, nothing is written.")
        return EXIT_OK

    # Before anything is destroyed. A reinterpretation with no export to rebuild
    # from is not a recovery, it is a deletion, and the previous version
    # discovered that only after the corpus was already gone.
    try:
        path = resolve_export(args, settings)
    except (NoEligibleExportError, UnsupportedExportError, ExportPathError) as exc:
        print(str(exc), file=sys.stderr)
        print("Nothing was deleted: there is no export to reinterpret from.", file=sys.stderr)
        return EXIT_NO_INPUT

    factory = get_session_factory()
    with factory() as probe:
        engine = probe.get_bind()

    if reinterpretation_is_owed(factory):
        print("A previous reinterpretation did not finish; resuming it.")

    with whatsapp_writer_lock(engine, component="whatsapp_ingestion"):
        mark_reinterpretation_owed(factory, path)

        counts = clear_previous_reading(factory, settings)
        print("Previous reading removed and boundaries reset.")
        print(f"  messages deleted:   {counts['messages']}")
        print(f"  groups deleted:     {counts['groups']}")
        print(f"  imports cleared:    {counts['imports']}")
        print(f"  interpretation was: {counts['previous'] or '(none)'}")
        print(f"  interpretation now: {counts['current']}")
        logger.warning(
            "whatsapp_reinterpret_requested",
            extra={
                "component": "whatsapp_ingestion",
                "previous_semantics": counts["previous"],
                "messages_deleted": counts["messages"],
                "groups_deleted": counts["groups"],
            },
        )

        print("Reprocessing the whole export under the current settings.")
        importer = WhatsAppExportImporter(
            factory,
            date_order=settings.whatsapp_export_date_order,
            timezone=settings.whatsapp_timezone,
            conversation_gap_minutes=settings.whatsapp_conversation_gap_minutes,
            batch_size=batch_size,
        )
        try:
            export = selector.describe(path)
            result = importer.import_export(export, watermark=EMPTY_WATERMARK)
        except (ExportDecodeError, ExportChangedError, WhatsAppIngestionError) as exc:
            print(str(exc), file=sys.stderr)
            print(REINTERPRET_INCOMPLETE, file=sys.stderr)
            return EXIT_FAILED

        if not result.succeeded:
            print(REINTERPRET_INCOMPLETE, file=sys.stderr)
            return EXIT_FAILED

        published = republish_projection(factory, settings)
        clear_reinterpretation_marker(
            factory, path, settings, projected=published, digest=export.sha256
        )

    print_summary(result)
    if published:
        print("Projection republished. The search index is rebuilt on the next cycle.")
    else:
        print(
            "Messages are stored, but the projection was not republished; the next "
            "scheduler cycle retries it.",
            file=sys.stderr,
        )
    return EXIT_OK


REINTERPRET_INCOMPLETE = """\
THE REINTERPRETATION DID NOT FINISH.

The previous reading has been deleted and the new one was not written, so the
WhatsApp corpus is empty or partial right now. This is recorded durably: the
monitor row for this export says `reinterpreting` and carries no content hash.

To recover, fix what failed above and run

    python -m app.jobs.ingest_whatsapp_export --confirm --reinterpret

again; every step is idempotent. The ordinary scheduler also recovers it on its
next cycle, because a monitor row with no content hash is the one condition
under which a cycle reads the export."""


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if args.reinterpret and not args.confirm and not args.dry_run:
        # Its own warning, not the generic one: the generic message says "this
        # writes", and this writes far more than an ordinary import.
        print(REINTERPRET_WARNING)
        return EXIT_NOT_CONFIRMED

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    batch_size = DEFAULT_BATCH_SIZE if args.batch_size is None else args.batch_size
    if batch_size < 1:
        print("--batch-size must be at least 1", file=sys.stderr)
        return EXIT_FAILED

    if args.reinterpret:
        # Its own path, not a prefix to the ordinary one. The whole transition -
        # mark, clear, reimport, republish - has to stay inside one acquisition
        # of the writer lock, and falling through to the shared import below
        # would release it in the middle.
        return run_reinterpretation(settings, args, batch_size=batch_size)

    try:
        path = resolve_export(args, settings)
    except (NoEligibleExportError, UnsupportedExportError, ExportPathError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_NO_INPUT

    importer = WhatsAppExportImporter(
        get_session_factory(),
        date_order=settings.whatsapp_export_date_order,
        timezone=settings.whatsapp_timezone,
        conversation_gap_minutes=settings.whatsapp_conversation_gap_minutes,
        batch_size=batch_size,
    )

    try:
        export = selector.describe(path)
        result = importer.import_export(
            export,
            dry_run=args.dry_run,
            # `None` means "use the stored watermark", which is the incremental
            # default. `EMPTY_WATERMARK` is the explicit "start again".
            watermark=EMPTY_WATERMARK if (args.from_start or args.reinterpret) else None,
        )
    except (ExportDecodeError, ExportChangedError) as exc:
        # Both leave the import unmarked: a partially decoded or half-copied
        # conversation must never be recorded as successful.
        print(str(exc), file=sys.stderr)
        return EXIT_FAILED
    except WhatsAppIngestionError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILED

    print_summary(result)
    logger.info(
        "whatsapp_export_ingested",
        extra={
            "component": "whatsapp_ingestion",
            # Identifiers and counters only - never a sender or a message.
            "source_import_id": result.source_import_id,
            "file_sha256_prefix": result.export.hash_prefix,
            "logical_messages": result.stats.parser.logical_messages,
            "canonical_inserted": result.stats.canonical_inserted,
            "occurrences_inserted": result.stats.occurrences_inserted,
            "dry_run": result.dry_run,
            "already_imported": result.already_imported,
            "status": result.status,
        },
    )
    return EXIT_OK if result.succeeded else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
