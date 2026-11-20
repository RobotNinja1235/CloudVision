"""Manual ServiceNow synchronisation command.

    python -m app.jobs.servicenow_sync --dry-run
    python -m app.jobs.servicenow_sync --once
    python -m app.jobs.servicenow_sync --once --table changes

Runs exactly one cycle and exits. It calls the same
:class:`~app.services.sync.servicenow_sync.ServiceNowSyncService` the
scheduler does, including the advisory lock - so running this by hand while
the scheduler is up cannot produce two overlapping cycles.

Unlike the historical import there is no ``--confirm``: a sync is the routine,
expected operation, and the destructive-sounding step (a year-wide read)
belongs to the import.

Read-only toward ServiceNow: every request is a GET, enforced by the Phase 02
transport guard.

Exit codes:

==  ============================================================
0   the cycle succeeded, or another cycle already held the lock
1   the cycle failed or partially failed
4   preflight failed (configuration or schema artifacts)
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.jobs.dataset_selection import resolve_datasets
from app.jobs.manual_context import manual_context
from app.services.change_classification.factory import build_classification_service
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import build_embedding_backend
from app.services.search.service import SearchIndexService
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowConfigurationError,
    ServiceNowError,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.results import STATUS_ALREADY_RUNNING, STATUS_SLOT_CLAIMED, SyncResult
from app.services.sync.servicenow_sync import SYNC_ORDER, ServiceNowSyncService
from app.services.sync.source_round import build_slot_budget

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PREFLIGHT_FAILED = 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_sync",
        description="Run one incremental ServiceNow synchronisation cycle "
        "(read-only toward ServiceNow).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single cycle. This is the default; the flag exists so the "
        "intent is explicit in scripts and runbooks.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve the window and validate the first page of each table "
        "without writing anything or advancing any watermark.",
    )
    parser.add_argument(
        "--table",
        action="append",
        metavar="DATASET",
        help="Sync only this dataset (problems, changes, incidents, request_items, "
        "services, user_groups) or its internal ServiceNow table name. Repeatable.",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        metavar="N",
        help="Records per ServiceNow request. Defaults to SERVICENOW_IMPORT_PAGE_SIZE.",
    )
    parser.add_argument(
        "--unbudgeted",
        action="store_true",
        help="Read outside the hourly budget: page after page, no claims, as one catch-up after "
        "a long outage. Every request is recorded as unbudgeted. Without it the command shares "
        "the schedule's budget - a table the slot has already asked for is not asked again - "
        "and --dry-run counts as unbudgeted (it asks for a first page the schedule may have).",
    )
    return parser


def print_summary(result: SyncResult) -> None:
    """Operator-facing summary. Never prints a record or a credential."""
    if result.status == STATUS_ALREADY_RUNNING:
        print("Another synchronisation cycle is already running; this one did nothing.")
        print("That is expected when a cycle overruns its interval - no action needed.")
        return

    if result.status == STATUS_SLOT_CLAIMED:
        print("Every table was already requested in this hourly slot; this run asked for nothing.")
        print("The next slot's round (or the claim holder) covers the window - no action needed.")
        return

    heading = (
        "ServiceNow incremental sync - DRY RUN (nothing was written)"
        if result.dry_run
        else "ServiceNow incremental sync completed"
    )
    print(heading)
    print()
    if result.sync_to is not None:
        print(f"Cycle upper bound (sync_to): {result.sync_to.isoformat()}")
    if result.run_id is not None:
        print(f"Run ID: {result.run_id}")
    print()

    for table in result.tables:
        print(f"{table.source_table}  [{table.status}]")
        if table.watermark_from is not None:
            print(f"  watermark read:  {table.watermark_from.isoformat()}")
        if table.query_from is not None:
            print(f"  query from:      {table.query_from.isoformat()}  (watermark - overlap)")
        if table.query:
            print(f"  query:           {table.query}")
        if result.dry_run:
            print(f"  first page:      {table.counts.seen} record(s) fetched and converted")
        else:
            print(f"  pages:           {table.pages}")
            print(f"  seen:            {table.counts.seen}")
            print(f"  inserted:        {table.counts.inserted}")
            print(f"  updated:         {table.counts.updated}")
            print(f"  unchanged:       {table.counts.unchanged}")
            print(f"  stale (ignored): {table.counts.stale}")
            print(f"  transitions:     {table.transitions_recorded}")
            if table.watermark_advanced_to is not None:
                print(f"  watermark now:   {table.watermark_advanced_to.isoformat()}")
            else:
                print("  watermark now:   unchanged (table did not complete)")
        if table.error_summary:
            print(f"  error:           {table.error_summary}")
        print()

    print(f"Overall status: {result.status}")
    if not result.succeeded and not result.dry_run:
        print()
        print("Tables that did not complete kept their previous watermark, so the")
        print("next cycle re-reads the same window. Re-run to recover:")
        print("  python -m app.jobs.servicenow_sync --once")


def build_search_index_service(settings: Settings) -> SearchIndexService | None:
    """The post-commit index refresh, or None when search is switched off.

    None on any configuration problem, deliberately. This hook exists to make
    records searchable sooner; synchronisation is correct without it, and a
    misconfigured embedding backend must not stop the mirror from being
    updated.
    """
    try:
        backend = build_embedding_backend(settings)
    except EmbeddingBackendError:
        logger.warning(
            "search_index_hook_unavailable",
            extra={"component": "servicenow_sync", "reason": "backend_not_configured"},
        )
        return None
    if backend is None:
        return None
    return SearchIndexService(get_session_factory(), backend, engine=get_engine())


def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    configure_logging(settings)

    # Flag validation first: a bad flag is the operator's typo, and reporting
    # it should not depend on the instance being configured.
    # `or` would treat an explicit --page-size 0 as "unset" and silently use
    # the configured default, so the fallback is keyed on None.
    page_size = settings.servicenow_import_page_size if args.page_size is None else args.page_size
    if page_size < 1:
        print("--page-size must be at least 1", file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED

    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
        schema = load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED

    datasets = resolve_datasets(
        args.table, {d: t.internal_name for d, t in schema.tables.items()}, SYNC_ORDER
    )

    # On the budget exactly like the scheduler's own cycle, unless the operator released it.
    budgeted = settings.servicenow_sync_strict_single_request and not is_unbudgeted(args)
    with ServiceNowClient(servicenow_config) as client:
        service = ServiceNowSyncService(
            client,
            get_session_factory(),
            schema,
            engine=get_engine(),
            # None when local AI is disabled, which is the default. The sync
            # is fully correct without it.
            classification_service=build_classification_service(settings),
            # Likewise None by default. Reconciliation is what makes
            # indexing correct; this only makes it prompt.
            search_service=build_search_index_service(settings),
            page_size=page_size,
            overlap_seconds=settings.servicenow_sync_overlap_seconds,
            clock_skew_seconds=settings.servicenow_sync_clock_skew_seconds,
            strict_single_request=budgeted,
            strict_page_limit=settings.servicenow_sync_strict_page_limit,
            slot_budget=build_slot_budget(get_session_factory(), settings) if budgeted else None,
            require_total_count=settings.servicenow_sync_require_total_count,
        )
        try:
            result = service.run_cycle(datasets=datasets, dry_run=args.dry_run)
        except ServiceNowError as exc:
            # The service converts per-table source failures into statuses;
            # anything escaping it is a configuration-level problem.
            print(f"ServiceNow request failed: {sanitize_message(exc)}", file=sys.stderr)
            return EXIT_FAILED
        except KeyboardInterrupt:
            print("\nInterrupted. Committed pages remain valid and no watermark was")
            print("advanced for an incomplete table; re-run to continue:")
            print("  python -m app.jobs.servicenow_sync --once")
            return EXIT_FAILED

    print_summary(result)
    return EXIT_OK if result.succeeded else EXIT_FAILED


def is_unbudgeted(args: argparse.Namespace) -> bool:
    """Whether this run asks outside the hourly budget: released by the operator, or a dry run."""
    return bool(args.unbudgeted or args.dry_run)


def main(argv: list[str] | None = None) -> int:
    """Run the command. Whatever it reads from ServiceNow, it reads as a *manual* execution.

    On the schedule's budget unless ``--unbudgeted`` (or ``--dry-run``) says otherwise; either way
    the transport's gate sees every request (see :mod:`app.jobs.manual_context`).
    """
    args = build_parser().parse_args(argv)
    with manual_context("servicenow_sync", unbudgeted=is_unbudgeted(args)):
        return _main(args)


if __name__ == "__main__":
    raise SystemExit(main())
