"""Import an offline knowledge pack from local disk.

    python -m app.jobs.knowledge_import <path> --dry-run
    python -m app.jobs.knowledge_import <path> --confirm

Manual only. Never called from application startup, a migration, the scheduler
or the test suite, and ``--confirm`` exists because the alternative - an
interactive prompt - fails silently in exactly the non-interactive shells where
an accidental run is most likely.

**Local files and PostgreSQL. Nothing else.** This command opens a directory,
hashes what it finds and writes rows. It makes no HTTP request of any kind: no
documentation fetch, no search API, no download. That is the whole reason packs
exist - production runs disconnected, so general knowledge has to be carried in
rather than looked up, and a job that quietly reached for the network would
work perfectly on the machine that prepared the pack and fail in the only
environment that matters.

**Validated whole, written once.** The pack is read and checked completely
before a single row is written, and the write is one transaction. A malformed
manifest, a missing file, a duplicate key - each aborts with nothing persisted
except a failure record, so a half-imported reference library cannot exist.

Exit codes:

==  ============================================================
0   completed successfully
1   the pack could not be read, validated or imported
2   confirmation missing - nothing was read or written
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_session_factory
from app.services.knowledge.exceptions import KnowledgePackError
from app.services.knowledge.importer import ImportOutcome, import_pack, record_failure
from app.services.knowledge.pack import KnowledgePack, read_pack

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.knowledge_import",
        description=(
            "Import a general-knowledge pack from a local directory. "
            "Reads local files only; makes no network request."
        ),
    )
    parser.add_argument("path", metavar="PATH", help="Directory containing manifest.json")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to write. Without it the pack is validated and nothing is stored.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the pack and report what would change. Writes nothing.",
    )
    return parser


def print_pack(pack: KnowledgePack) -> None:
    print("CloudVision offline knowledge pack")
    print()
    print(f"  pack:      {pack.pack_id} {pack.pack_version}")
    print(f"  prepared:  {pack.prepared_at or 'not stated'}")
    # A prefix, like every other hash this project prints. Enough to compare
    # two runs, not enough to be mistaken for the content.
    print(f"  hash:      {pack.manifest_hash[:12]}...")
    print(f"  documents: {len(pack.documents)}")
    if pack.retired_keys:
        print(f"  retiring:  {len(pack.retired_keys)}")
    print()


def print_outcome(outcome: ImportOutcome, *, dry_run: bool) -> None:
    if outcome.already_imported:
        print("This exact pack was already imported. Nothing changed.")
        print(f"  earlier import id: {outcome.import_id}")
        return

    heading = "Would apply:" if dry_run else "Applied:"
    print(heading)
    print(f"  added:       {outcome.added}")
    print(f"  superseded:  {outcome.superseded}")
    print(f"  unchanged:   {outcome.unchanged}")
    print(f"  retired:     {outcome.retired}")
    if not dry_run:
        print(f"  import id:   {outcome.import_id}")
    print()
    if outcome.warnings:
        print(f"Warnings ({len(outcome.warnings)}):")
        for warning in outcome.warnings:
            print(f"  - {warning}")
        print()
    print("Network requests: 0")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(get_settings())

    if not args.confirm and not args.dry_run:
        print(
            "Refusing to import without --confirm. Pass --dry-run to validate "
            "the pack and see what would change.",
            file=sys.stderr,
        )
        return EXIT_NOT_CONFIRMED

    directory = Path(args.path)

    # Read and validate before anything is opened for writing. A pack that
    # cannot be read has not started an import.
    try:
        pack = read_pack(directory)
    except KnowledgePackError as exc:
        print(f"Pack rejected: {exc}", file=sys.stderr)
        logger.error(
            "knowledge_pack_rejected",
            extra={"component": "knowledge", "reason": type(exc).__name__},
        )
        return EXIT_FAILED

    print_pack(pack)

    factory = get_session_factory()

    if args.dry_run:
        # Applied against a transaction that is deliberately rolled back, so a
        # dry run reports exactly what a real one would do rather than an
        # estimate of it.
        with factory() as session:
            try:
                outcome = import_pack(session, pack)
            finally:
                session.rollback()
        print_outcome(outcome, dry_run=True)
        print("Nothing was written.")
        return EXIT_OK

    try:
        with factory() as session:
            outcome = import_pack(session, pack)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - the record matters more than the type
        with factory() as session:
            record_failure(session, pack.pack_id, pack.pack_version, str(exc))
            session.commit()
        print(f"Import failed and nothing was stored: {exc}", file=sys.stderr)
        logger.error(
            "knowledge_import_failed",
            extra={"component": "knowledge", "pack_id": pack.pack_id},
        )
        return EXIT_FAILED

    print_outcome(outcome, dry_run=False)
    logger.info(
        "knowledge_pack_imported",
        extra={
            "component": "knowledge",
            "pack_id": pack.pack_id,
            "pack_version": pack.pack_version,
            "documents_added": outcome.added,
            "documents_superseded": outcome.superseded,
            "documents_retired": outcome.retired,
            "already_imported": outcome.already_imported,
        },
    )
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
