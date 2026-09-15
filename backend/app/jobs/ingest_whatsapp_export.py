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
from pathlib import Path

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.paths import resolve_export_directory
from app.db.session import get_session_factory
from app.services.whatsapp import selector
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportDecodeError,
    ExportPathError,
    FingerprintVersionMismatchError,
    NoEligibleExportError,
    UnsupportedExportError,
    WhatsAppIngestionError,
)
from app.services.whatsapp.importer import (
    DEFAULT_BATCH_SIZE,
    ImportResult,
    WhatsAppExportImporter,
)
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION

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
        help="Parse, fingerprint and report without writing anything.",
    )
    parser.add_argument(
        "--file",
        metavar="PATH",
        help="Import this export instead of the newest one. Must be inside the "
        "canonical export directory.",
    )
    parser.add_argument(
        "--allow-fingerprint-migration",
        action="store_true",
        help="Accept importing under a canonical fingerprint scheme different "
        "from the one already stored. Two schemes in one table means the same "
        "message can exist twice, so this is never the default.",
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
    print(f"  fingerprint: {FINGERPRINT_VERSION}")
    print()

    parser_stats = result.stats.parser
    print("Parsed:")
    print(f"  physical_lines:      {parser_stats.physical_lines}")
    print(f"  logical_messages:    {parser_stats.logical_messages}")
    print(f"  authored_messages:   {parser_stats.authored_messages}")
    print(f"  system_events:       {parser_stats.system_events}")
    print(f"  orphan_lines:        {parser_stats.orphan_lines}")
    print(f"  malformed_headers:   {parser_stats.malformed_headers}")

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
    print(f"  same-import repeats: {result.stats.same_import_fingerprint_repeats}")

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

    if result.stats.same_import_fingerprint_repeats:
        print()
        print("Some messages were identical in timestamp, sender and text. Each kept its")
        print("own occurrence row; they share one canonical message. Exports record")
        print("minute precision, so this is source ambiguity rather than duplication.")

    print()
    print("ServiceNow / Grafana / AI / network requests: 0")
    print("No export file was moved or deleted.")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    batch_size = DEFAULT_BATCH_SIZE if args.batch_size is None else args.batch_size
    if batch_size < 1:
        print("--batch-size must be at least 1", file=sys.stderr)
        return EXIT_FAILED

    try:
        path = resolve_export(args, settings)
    except (NoEligibleExportError, UnsupportedExportError, ExportPathError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_NO_INPUT

    importer = WhatsAppExportImporter(
        get_session_factory(),
        date_order=settings.whatsapp_export_date_order,
        timezone=settings.whatsapp_timezone,
        batch_size=batch_size,
        allow_fingerprint_migration=args.allow_fingerprint_migration,
    )

    try:
        export = selector.describe(path)
        result = importer.import_export(export, dry_run=args.dry_run)
    except FingerprintVersionMismatchError as exc:
        # A migration decision, not an ingestion failure - so it says what to
        # do rather than just refusing.
        print(str(exc), file=sys.stderr)
        return EXIT_FAILED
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
