"""Group WhatsApp messages into conversations and correlate them to ServiceNow.

    python -m app.jobs.build_whatsapp_correlations --dry-run
    python -m app.jobs.build_whatsapp_correlations --confirm
    python -m app.jobs.build_whatsapp_correlations --confirm --source-import-id 12

Local PostgreSQL only. It reads one successful WhatsApp import and the
ServiceNow mirrors and writes conversation groups and correlation links. It
contacts nothing: no ServiceNow, no Grafana, no model, no network. A copied
ServiceNow URL is treated as text that may contain a ``sys_id``; it is never
fetched.

Rerunnable by design. A token that no mirror row answered to today may
resolve tomorrow once the incremental sync has seen the record - running this
again is enough, and no WhatsApp export has to be imported a second time.

There is no schedule. Correlation is a projection of already-stored data, so
it runs when an operator has a reason: a new export, a corrected gap, or a
ServiceNow sync that filled in a record.

Exit codes:

==  ============================================================
0   completed successfully
1   the rebuild failed
2   confirmation missing - nothing was read or written
3   no eligible WhatsApp import, or the requested one is not eligible
4   another rebuild holds the lock - nothing was written
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys
from datetime import timedelta

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.sync.locking import WHATSAPP_CORRELATION_LOCK_KEY, advisory_lock
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.exceptions import (
    ImportNotEligibleError,
    NoEligibleImportError,
    WhatsAppCorrelationError,
)
from app.services.whatsapp_correlation.service import (
    DEFAULT_BATCH_SIZE,
    CorrelationOutcome,
    WhatsAppCorrelationService,
)
from app.services.whatsapp_correlation.types import GROUPING_VERSION, GroupingConfig

logger = get_logger(__name__)

COMPONENT = "whatsapp_correlation"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_NO_INPUT = 3
EXIT_LOCKED = 4

NOT_CONFIRMED_MESSAGE = """\
Building WhatsApp correlations rewrites CloudVision-derived conversation
groups and correlation links.

It reads local PostgreSQL only - no ServiceNow, no Grafana, no AI, no
network. No WhatsApp or ServiceNow source row is ever modified.

Re-run with --confirm to build, or --dry-run to see what would change.\
"""

LOCKED_MESSAGE = """\
Another correlation rebuild is already running; nothing was written.

Two rebuilds publishing at once could interleave their projections, so the
second one stops instead of queueing behind work already in progress.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.build_whatsapp_correlations",
        description="Group WhatsApp messages and correlate them to locally mirrored "
        "ServiceNow records (local PostgreSQL only).",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to write. Without it nothing is read or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and report the projection without writing anything.",
    )
    parser.add_argument(
        "--source-import-id",
        type=int,
        metavar="ID",
        help="Correlate this WhatsApp import instead of the newest eligible one. "
        "It must still be a successful WhatsApp import written under the active "
        "parser and fingerprint versions.",
    )
    parser.add_argument(
        "--gap-minutes",
        type=int,
        metavar="N",
        help="Silence that ends a conversation. Defaults to WHATSAPP_CONVERSATION_GAP_MINUTES.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        metavar="N",
        help=f"Occurrences per database page. Defaults to {DEFAULT_BATCH_SIZE}.",
    )
    return parser


def resolve_gap_minutes(args: argparse.Namespace, settings: Settings) -> int:
    if args.gap_minutes is not None:
        return args.gap_minutes
    return settings.whatsapp_conversation_gap_minutes


def print_summary(outcome: CorrelationOutcome) -> None:
    """Operator-facing summary. Identifiers and counters only, never content."""
    counters = outcome.counters
    heading = (
        "WhatsApp correlation - DRY RUN (nothing was written)"
        if outcome.dry_run
        else "WhatsApp correlation completed"
    )
    print(heading)
    print()
    print(f"  source import:   {outcome.source_import_id}")
    print(f"  identity:        {outcome.source_identifier}")
    print(f"  grouping:        {outcome.grouping_version}")
    print(f"  gap:             {outcome.gap_seconds}s")
    print()
    print("Timeline:")
    # Occurrences count appearances; canonical counts identities. An export
    # that repeats a message makes the second smaller - that is the whole
    # point of Phase 08's split, and adding the two would be meaningless.
    print(f"  occurrences_scanned:      {counters.occurrences_scanned}")
    print(f"  canonical_messages_seen:  {counters.canonical_messages_seen}")
    print(f"  conversations:            {counters.conversations}")
    print(f"  timestamp_regressions:    {counters.timestamp_regressions}")
    print()
    print("Candidates (extraction and resolution are separate stages, so a")
    print("candidate counted here can also be counted as unresolved):")
    print(f"  number_candidates:        {counters.number_candidates}")
    print(f"  sys_id_candidates:        {counters.sys_id_candidates}")
    print(f"  unresolved_candidates:    {counters.unresolved_candidates}")
    print(f"  ambiguous_candidates:     {counters.ambiguous_candidates}")
    print()
    print("Correlation (links counted by the evidence that justified them):")
    print(f"  explicit_unique_links:    {counters.explicit_unique_links}")
    print(f"  context_unique_links:     {counters.context_unique_links}")
    print(f"  multi_record_conversations:         {counters.multi_record_conversations}")
    print(f"  context_skipped_ambiguous:          {counters.context_skipped_ambiguous}")
    print(f"  canonical_repeat_context_conflicts: {counters.canonical_repeat_context_conflicts}")
    print()
    print("Persistence:")
    print(f"  groups_deleted:           {outcome.groups_deleted}")
    print(f"  groups_created:           {outcome.groups_created}")
    print(f"  links_inserted:           {counters.links_inserted}")
    print(f"  links_updated:            {counters.links_updated}")
    print(f"  links_deleted:            {counters.links_deleted}")
    print(f"  evidence_signals_added:   {counters.evidence_signals_added}")
    print(f"  evidence_signals_removed: {counters.evidence_signals_removed}")

    if counters.unresolved_candidates:
        print()
        print("Unresolved candidates are not failures. A record the mirror has not")
        print("synchronised yet resolves on a later rerun - no WhatsApp reimport is")
        print("needed.")

    if counters.warnings:
        print()
        print("Data-integrity notes (stable identities and reason codes only):")
        for subject, reason in counters.warnings[:20]:
            print(f"  {subject}  {reason}")
        if len(counters.warnings) > 20:
            print(f"  ... and {len(counters.warnings) - 20} more")

    print()
    print("ServiceNow / Grafana / AI / network requests: 0")
    print("No WhatsApp or ServiceNow source row was modified.")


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

    gap_minutes = resolve_gap_minutes(args, settings)
    if gap_minutes < 1:
        print("--gap-minutes must be at least 1", file=sys.stderr)
        return EXIT_FAILED

    service = WhatsAppCorrelationService(
        get_session_factory(),
        config=GroupingConfig(
            gap=timedelta(minutes=gap_minutes), grouping_version=GROUPING_VERSION
        ),
        batch_size=batch_size,
    )

    logger.info(
        "whatsapp_correlation_started",
        extra={
            "component": COMPONENT,
            "dry_run": args.dry_run,
            "gap_minutes": gap_minutes,
            "grouping_version": GROUPING_VERSION,
            "parser_version": PARSER_VERSION,
            "fingerprint_version": FINGERPRINT_VERSION,
            "source_import_id": args.source_import_id,
        },
    )

    if args.dry_run:
        # No write lock: a dry run publishes nothing, and refusing it while a
        # rebuild is in flight would remove the diagnostic exactly when an
        # operator most wants it.
        return _execute(service, dry_run=True, source_import_id=args.source_import_id)

    with advisory_lock(
        get_engine(), WHATSAPP_CORRELATION_LOCK_KEY, component=COMPONENT
    ) as acquired:
        if not acquired:
            print(LOCKED_MESSAGE, file=sys.stderr)
            return EXIT_LOCKED
        return _execute(service, dry_run=False, source_import_id=args.source_import_id)


def _execute(
    service: WhatsAppCorrelationService, *, dry_run: bool, source_import_id: int | None
) -> int:
    try:
        outcome = service.run(dry_run=dry_run, source_import_id=source_import_id)
    except (NoEligibleImportError, ImportNotEligibleError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_NO_INPUT
    except WhatsAppCorrelationError as exc:
        print(f"Correlation failed: {exc}", file=sys.stderr)
        return EXIT_FAILED

    print_summary(outcome)
    counters = outcome.counters
    logger.info(
        "whatsapp_correlation_finished",
        extra={
            "component": COMPONENT,
            "dry_run": outcome.dry_run,
            "source_import_id": outcome.source_import_id,
            "occurrences_scanned": counters.occurrences_scanned,
            "conversations": counters.conversations,
            "explicit_unique_links": counters.explicit_unique_links,
            "context_unique_links": counters.context_unique_links,
            "links_inserted": counters.links_inserted,
            "links_updated": counters.links_updated,
            "links_deleted": counters.links_deleted,
        },
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
