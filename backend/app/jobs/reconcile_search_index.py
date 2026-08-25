"""Reconcile the active search index generation with its sources, both ways.

    python -m app.jobs.reconcile_search_index --dry-run
    python -m app.jobs.reconcile_search_index --confirm
    python -m app.jobs.reconcile_search_index --status

Local PostgreSQL plus the configured embedding backend. No ServiceNow call, no
source row modified.

This is the correctness backstop. The post-sync hook and the incremental
refresh are optimisations - they make the index current quickly - but neither
can notice something that stopped being eligible, and neither runs at all if
the process that would have run them died. Reconciliation asks both questions
against the database rather than against anything remembered in memory:

    eligible source with no current representation   -> index it
    indexed representation no longer eligible        -> retire it

The second direction is what keeps the index from being an append-only log. A
newer WhatsApp export moves the selected projection, and the conversations of
the previous one must stop being retrievable - nothing about the new export
mentions them, so only this pass will ever find them.

Exit codes:

==  ============================================================
0   the reconciliation ran and completed
1   reconciliation failed
2   confirmation missing - nothing was read or written
3   no embedding backend, or no active generation
4   another reconciliation holds the lock - nothing was written
5   it ran, and some records could not be repaired
==  ============================================================

Retiring an orphan and failing to index a record are separate outcomes, so a
successful reverse pass does not cancel a forward repair failure: if anything
is still unindexed at the end, the exit code says so.
"""

from __future__ import annotations

import argparse
import json

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
    SearchIndexError,
)
from app.services.search.factory import require_embedding_backend
from app.services.search.locks import SEARCH_RECONCILE_LOCK_KEY, advisory_lock
from app.services.search.service import RefreshOutcome, SearchIndexService
from app.services.search.status import failed_documents, index_status

logger = get_logger(__name__)

COMPONENT = "search_index"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_UNAVAILABLE = 3
EXIT_LOCKED = 4
#: Reconciliation ran and repaired what it could, but forward repairs remain
#: failed. Successful reverse retirement does not cancel this: retiring an
#: orphan and failing to index a record are separate outcomes, and the run only
#: did half of what it was asked to do.
EXIT_PARTIAL = 5

NOT_CONFIRMED_MESSAGE = """\
Reconciliation indexes eligible records that have no current representation and
retires indexed representations that no longer belong to the accepted source
projection.

Retiring removes vectors from retrieval. It never touches a ServiceNow or
WhatsApp source row - the mirror and the Phase 09 projection are authority, and
this only makes the derived index agree with them.

Re-run with --confirm to reconcile, --dry-run to see outstanding work, or
--status for the current index state.\
"""

LOCKED_MESSAGE = """\
Another reconciliation is already running; nothing was written.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.reconcile_search_index",
        description="Forward and reverse reconciliation of the active search index.",
    )
    parser.add_argument("--confirm", action="store_true", help="Required to write.")
    parser.add_argument(
        "--dry-run", action="store_true", help="Count outstanding work without changing anything."
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print index status and stop. Counters and versions only.",
    )
    parser.add_argument(
        "--batch-size", type=int, metavar="N", help="Documents per embedding batch."
    )
    return parser


def print_status() -> int:
    with get_session_factory()() as session:
        status = index_status(session)
        payload = status.as_dict()
        if status.active:
            payload["failed_documents"] = failed_documents(session, status.active.generation_id)
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    return EXIT_OK


def print_outcome(outcome: RefreshOutcome) -> None:
    heading = (
        "Search index reconciliation - DRY RUN (nothing changed)"
        if outcome.dry_run
        else "Search index reconciliation completed"
    )
    print(heading)
    print()
    print(f"  generation: {outcome.generation_id}")
    print()
    if outcome.dry_run:
        if not outcome.pending_work:
            print("  forward: nothing outstanding")
        for source, count in sorted(outcome.pending_work.items()):
            print(f"  forward: {source:<18} {count} record(s) to examine")
        print()
        print("  reverse: run with --confirm to evaluate and retire orphans")
        return

    for name, value in outcome.counters.as_dict().items():
        print(f"  {name:<20} {value}")
    if outcome.counters.failed:
        print()
        print(f"{outcome.counters.failed} record(s) could not be repaired.")
        print("They stay visible and are retried by the next run.")
    if outcome.reconciliation is not None:
        print()
        print(f"  retired              {outcome.reconciliation.retired}")
        print(f"  orphaned_tables      {outcome.reconciliation.orphaned_tables}")
        if outcome.reconciliation.retired:
            print()
            print("Retired representations are no longer retrievable. Their source rows")
            print("were not touched: retirement means the index stopped claiming them,")
            print("not that anything was deleted from ServiceNow or WhatsApp.")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if args.status:
        return print_status()

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    try:
        backend = require_embedding_backend(settings)
    except EmbeddingBackendError as exc:
        print(str(exc))
        return EXIT_UNAVAILABLE

    service = SearchIndexService(
        get_session_factory(), backend, batch_size=args.batch_size, engine=get_engine()
    )

    if args.dry_run:
        return _execute(service, dry_run=True)

    with advisory_lock(get_engine(), SEARCH_RECONCILE_LOCK_KEY, component=COMPONENT) as acquired:
        if not acquired:
            print(LOCKED_MESSAGE)
            return EXIT_LOCKED
        return _execute(service, dry_run=False)


def _completion_status(outcome: RefreshOutcome, *, dry_run: bool) -> int:
    """Zero only when the requested work actually finished.

    Everything already committed stays committed - the failed records keep
    their retryable state, the successful ones keep their vectors, and the
    ServiceNow mirror was never in question because it committed long before
    any of this ran. What changes is only what the exit code claims.

    An operator running this from cron or a scheduler sees the exit code and
    nothing else. Reporting success while records remain unindexed makes the
    one signal they have say the opposite of what happened, and the failure
    then surfaces days later as an answer that quietly lacks a source.

    A dry run reports success whenever it managed to report: it was asked what
    is outstanding, and outstanding work is the answer, not a failure.
    """
    if dry_run:
        return EXIT_OK
    return EXIT_PARTIAL if outcome.counters.failed else EXIT_OK


def _execute(service: SearchIndexService, *, dry_run: bool) -> int:
    try:
        outcome = service.reconcile(dry_run=dry_run)
    except (NoActiveGenerationError, IncompatibleGenerationError) as exc:
        print(str(exc))
        return EXIT_UNAVAILABLE
    except SearchIndexError as exc:
        print(f"Reconciliation failed: {exc}")
        return EXIT_FAILED

    print_outcome(outcome)
    logger.info(
        "search_index_reconciliation_finished",
        extra={"component": COMPONENT, **outcome.as_dict()},
    )
    return _completion_status(outcome, dry_run=dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
