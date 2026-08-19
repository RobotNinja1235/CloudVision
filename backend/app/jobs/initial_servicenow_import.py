"""One-time ServiceNow historical import command.

    python -m app.jobs.initial_servicenow_import --dry-run
    python -m app.jobs.initial_servicenow_import --confirm

Manual only. It is never called from application startup, a migration, the
scheduler, a container entrypoint, or the test suite. ``--confirm`` exists
because the alternative - an interactive prompt - silently fails in a
non-interactive shell, which is exactly where an accidental run is most
likely.

Read-only toward ServiceNow: every request is a GET, enforced by the Phase 02
transport guard.

Exit codes:

==  ============================================================
0   completed successfully
1   import failed or partially failed
2   confirmation missing - nothing was contacted or written
3   a successful initial import already exists (use --allow-rerun)
4   preflight failed (configuration, schema, or migrations)
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_session_factory
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowError,
)
from app.services.servicenow.importer import (
    IMPORT_ORDER,
    ImportRunResult,
    InitialImportAlreadyCompletedError,
    InitialImportPreflightError,
    InitialServiceNowImporter,
    resolve_initial_import_window,
)
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync import audit

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_ALREADY_COMPLETED = 3
EXIT_PREFLIGHT_FAILED = 4

NOT_CONFIRMED_MESSAGE = """\
Initial ServiceNow historical import is a manual operation.

It reads the previous year of ServiceNow records into PostgreSQL. ServiceNow
itself is never modified - only GET requests are made.

Re-run with --confirm to proceed, or --dry-run to validate without writing.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.initial_servicenow_import",
        description="One-time historical ServiceNow import (read-only toward ServiceNow).",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to actually import. Without it nothing is contacted or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration, window, query and conversion against the first "
        "page of each table. Writes nothing.",
    )
    parser.add_argument(
        "--allow-rerun",
        action="store_true",
        help="Proceed even though a successful initial import already exists. "
        "Records are upserted by sys_id, so a rerun cannot duplicate them.",
    )
    parser.add_argument(
        "--table",
        action="append",
        metavar="DATASET",
        help="Import only this dataset (problems, changes, incidents, request_items) "
        "or its internal ServiceNow table name. Repeatable.",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        metavar="N",
        help="Records per ServiceNow request. Defaults to SERVICENOW_IMPORT_PAGE_SIZE.",
    )
    return parser


def resolve_datasets(
    requested: list[str] | None, schema_tables: dict[LogicalDataset, str]
) -> tuple[LogicalDataset, ...]:
    """Map ``--table`` values to logical datasets.

    Accepts either the logical name or the internal ServiceNow table name, so
    an operator reading a failure log can paste back what they saw.
    """
    if not requested:
        return IMPORT_ORDER

    by_internal = {internal: dataset for dataset, internal in schema_tables.items()}
    selected: list[LogicalDataset] = []
    for value in requested:
        key = value.strip()
        matched: LogicalDataset | None = None
        for dataset in LogicalDataset:
            if key == dataset.value:
                matched = dataset
                break
        if matched is None:
            matched = by_internal.get(key)
        if matched is None:
            known = ", ".join(d.value for d in LogicalDataset)
            internals = ", ".join(sorted(by_internal))
            raise SystemExit(
                f"Unknown --table {value!r}. Logical datasets: {known}. "
                f"Internal tables: {internals}."
            )
        if matched not in selected:
            selected.append(matched)
    # Preserve the deterministic import order regardless of flag order.
    return tuple(d for d in IMPORT_ORDER if d in selected)


def application_now(settings: Settings) -> datetime:
    """Current time in the configured application timezone."""
    try:
        zone = ZoneInfo(settings.app_timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise SystemExit(
            f"APP_TIMEZONE {settings.app_timezone!r} is not a known timezone: {exc}"
        ) from exc
    return datetime.now(tz=zone)


def print_summary(result: ImportRunResult) -> None:
    """Operator-facing summary. Never prints a record or a credential."""
    heading = (
        "Initial ServiceNow import - DRY RUN (nothing was written)"
        if result.dry_run
        else "Initial ServiceNow import completed"
    )
    print(heading)
    print()
    print("Window (ingestion boundary, not a dashboard filter):")
    print(f"  from: {result.window.from_timestamp.isoformat()}")
    print(f"  to:   {result.window.to_timestamp.isoformat()}")
    print(f"Page size: {result.page_size}")
    if result.parent_run_id is not None:
        print(f"Run ID:    {result.parent_run_id}")
    print()

    for table in result.tables:
        print(f"{table.internal_table}  [{table.status}]")
        print(f"  date field: {table.date_field}")
        print(f"  query:      {table.query}")
        if result.dry_run:
            print(f"  first page: {table.counts.seen} record(s) fetched and converted")
        else:
            print(f"  pages:      {table.pages}")
            print(f"  processed:  {table.counts.seen}")
            print(f"  inserted:   {table.counts.inserted}")
            print(f"  updated:    {table.counts.updated}")
            print(f"  unchanged:  {table.counts.unchanged}")
            if table.watermark is not None:
                print(f"  watermark:  {table.watermark.isoformat()}")
        if table.error:
            print(f"  error:      {table.error}")
        print()

    print(f"Overall status: {result.status}")
    if result.status != audit.STATUS_SUCCEEDED and not result.dry_run:
        print()
        print("Re-run to recover. Records are upserted by sys_id, so tables that")
        print("already succeeded are simply re-confirmed:")
        print("  python -m app.jobs.initial_servicenow_import --confirm --allow-rerun")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
        schema = load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED

    datasets = resolve_datasets(args.table, {d: t.internal_name for d, t in schema.tables.items()})
    # `or` would treat an explicit --page-size 0 as "unset" and silently use
    # the configured default, so the fallback is keyed on None.
    page_size = settings.servicenow_import_page_size if args.page_size is None else args.page_size
    if page_size < 1:
        print("--page-size must be at least 1", file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED

    window = resolve_initial_import_window(
        application_now(settings), years=settings.servicenow_import_years
    )

    logger.info(
        "servicenow_initial_import_started",
        extra={
            "component": "servicenow_initial_import",
            "sn_host": servicenow_config.host,
            "import_from": window.from_timestamp.isoformat(),
            "import_to": window.to_timestamp.isoformat(),
            "page_size": page_size,
            "dry_run": args.dry_run,
            "datasets": [d.value for d in datasets],
        },
    )

    with ServiceNowClient(servicenow_config) as client:
        importer = InitialServiceNowImporter(
            client,
            get_session_factory(),
            schema,
            page_size=page_size,
            safety_overlap_seconds=settings.sync_safety_overlap_seconds,
        )

        try:
            importer.preflight(datasets=datasets, allow_rerun=args.allow_rerun or args.dry_run)
        except InitialImportAlreadyCompletedError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_ALREADY_COMPLETED
        except InitialImportPreflightError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_PREFLIGHT_FAILED

        try:
            result = importer.run(window, datasets=datasets, dry_run=args.dry_run)
        except (ServiceNowAuthenticationError, ServiceNowAuthorizationError) as exc:
            print(f"ServiceNow rejected the credentials: {sanitize_message(exc)}", file=sys.stderr)
            logger.error(
                "servicenow_initial_import_failed",
                extra={"component": "servicenow_initial_import", "reason": "authentication"},
            )
            return EXIT_FAILED
        except ServiceNowError as exc:
            print(f"ServiceNow request failed: {sanitize_message(exc)}", file=sys.stderr)
            return EXIT_FAILED
        except KeyboardInterrupt:
            print("\nInterrupted. Committed pages remain valid; re-run to continue:")
            print("  python -m app.jobs.initial_servicenow_import --confirm --allow-rerun")
            return EXIT_FAILED

    print_summary(result)
    logger.info(
        "servicenow_initial_import_finished",
        extra={
            "component": "servicenow_initial_import",
            "run_id": result.parent_run_id,
            "status": result.status,
            "dry_run": result.dry_run,
        },
    )
    return EXIT_OK if result.succeeded else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
