"""The general sync: the system's first sync - the last twelve months, once, then the hourly sync.

    python -m app.jobs.servicenow_general_sync --status
    python -m app.jobs.servicenow_general_sync --dry-run
    python -m app.jobs.servicenow_general_sync --confirm
    python -m app.jobs.servicenow_general_sync --confirm --table incident     (go on with one table)
    python -m app.jobs.servicenow_general_sync --confirm --new-run     (another pass, on purpose)

The hourly sync reads what *changed* since a position and so cannot begin on an empty database.
This reads, of every table the system reads, every record **created** in the last twelve months -
not the ``sys_updated_on`` windows of the hourly rounds - once, in pages, and then gives the hourly
sync its position: the moment the pass read up to (its *anchor*), because what changed while it
read is what the hourly sync reads next. See :mod:`app.services.sync.general_sync.service`.

* ``--dry-run`` asks every table for the **count** of its window (one request per table, one row of
  answer) and writes nothing: the figures to compare with a list view before the pass is begun.
* ``--confirm`` makes the pass. Without it nothing is contacted or written, because a first sync is
  many requests to an instance other people use - an operator's deliberate act, not something a
  restart starts. It is resumable: an interrupted pass, or a table that failed, goes on with the
  same window where it stopped when the command is run again.
* ``--status`` reads the database only.

Read-only toward ServiceNow: every request is a GET (the transport refuses anything else), recorded
as unbudgeted, and asked gently (``SERVICENOW_GENERAL_SYNC_PAGE_SIZE``,
``SERVICENOW_GENERAL_SYNC_PAUSE_SECONDS``).

Exit codes: ``0`` every table loaded and handed over; ``1`` some did not (run it again); ``2``
``--confirm`` missing; ``3`` the last pass already succeeded (``--new-run``); ``4`` preflight
failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_engine, get_session_factory
from app.jobs.manual_context import manual_context
from app.models.servicenow_general_sync import RUN_SUCCEEDED, TABLE_PENDING
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig, configured_instance
from app.services.servicenow.exceptions import ServiceNowConfigurationError, ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.general_sync import view
from app.services.sync.general_sync.service import (
    STATUS_ALREADY_RUNNING,
    AlreadyCompleted,
    GeneralSyncError,
    GeneralSyncService,
    RunResult,
)

EXIT_OK = 0
EXIT_INCOMPLETE = 1
EXIT_NOT_CONFIRMED = 2
EXIT_ALREADY_COMPLETED = 3
EXIT_PREFLIGHT_FAILED = 4

NOT_CONFIRMED_MESSAGE = """\
The general sync is the system's first sync, and an operator's deliberate act.

It reads every record created in the last twelve months of every table the system reads, in pages,
and then the hourly sync carries on from where it read up to. ServiceNow itself is never modified -
only GET requests are made.

Run it with --dry-run to see the count of each table first, or with --confirm to make the pass.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_general_sync",
        description="The system's first sync: the last twelve months, once, then the hourly sync.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--confirm", action="store_true", help="Make the pass.")
    action.add_argument(
        "--dry-run",
        action="store_true",
        help="Ask every table for the count of its window (one request each); write nothing.",
    )
    action.add_argument(
        "--status", action="store_true", help="Where the last pass stands (no request)."
    )
    parser.add_argument("--months", type=int, help="How many months back (default: the setting).")
    parser.add_argument(
        "--table",
        action="append",
        metavar="TABLE",
        help="Only this table (repeatable): to go on with one that failed.",
    )
    parser.add_argument("--page-size", type=int, help="Rows per request (at most 10000).")
    parser.add_argument("--pause", type=float, help="Seconds between two requests.")
    parser.add_argument(
        "--new-run",
        action="store_true",
        help="Begin another pass although the last one succeeded.",
    )
    return parser


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _status() -> int:
    settings = get_settings()
    with get_session_factory()() as session:
        payload = view.as_dict(view.read(session, instance=configured_instance(settings)))
    _print(payload)
    return EXIT_OK


def _service(args: argparse.Namespace, client: ServiceNowClient) -> GeneralSyncService:
    settings = get_settings()
    return GeneralSyncService(
        client,
        get_session_factory(),
        load_resolved_schema(),
        settings,
        engine=get_engine(),
        page_limit=args.page_size,
        pause_seconds=args.pause,
    )


def print_result(result: RunResult) -> None:
    run = result.run
    if run is not None:
        print("General sync")
        print(f"  window:   {run.window.lower.isoformat()} .. {run.window.anchor.isoformat()}")
        print(f"  months:   {run.window.months}")
        if result.handover_at is not None:
            print(f"  the hourly sync continues from: {result.handover_at.isoformat()}")
        if run.finished_at is not None:
            print(f"  ended:    {run.finished_at.isoformat()}")
        print(f"  status:   {result.status}")
        print()
    for table in result.tables:
        expected = "" if table.expected_rows is None else f" of {table.expected_rows}"
        print(
            f"{table.table:<28} [{table.status}] {table.rows_written} rows written "
            f"({table.rows_received}{expected} received, {table.requests} requests)"
        )
        if table.error:
            print(f"    error: {table.error}")
        if table.detail.get("reason"):
            label = "waiting" if table.status == TABLE_PENDING else "skipped"
            print(f"    {label}: {table.detail['reason']}")
        if table.rows_failed:
            print(f"    {table.rows_failed} rows could not be converted and were not loaded:")
            for failure in table.detail.get("failures", []):
                print(f"      {failure}")
    for note in result.notes:
        print(f"note: {note}")
    if result.status != RUN_SUCCEEDED:
        print()
        print("Not every table is loaded. Run the command again to go on where it stopped:")
        print("  python -m app.jobs.servicenow_general_sync --confirm")
    else:
        print()
        print("Next, bring the derived facts and the search index up to date:")
        print("  python -m app.jobs.refresh_record_facts")


def _dry_run(args: argparse.Namespace) -> int:
    with manual_context("servicenow_general_sync", unbudgeted=True):
        client = ServiceNowClient(ServiceNowConfig.from_settings(get_settings()))
        with client:
            window, tables, notes = _service(args, client).dry_run(months=args.months)
    print(
        f"Window: {window.lower.isoformat()} .. {window.anchor.isoformat()} "
        f"({window.months} months)"
    )
    print("Nothing was written. The count is the instance's own, for the window below.")
    print()
    total = 0
    for item in tables:
        if item.skipped:
            print(f"{item.table:<28} skipped: {item.skipped}")
            continue
        if item.error:
            print(f"{item.table:<28} error: {item.error}")
            continue
        total += item.total or 0
        print(f"{item.table:<28} {item.total if item.total is not None else '?':>8} rows")
        print(f"    {item.query}")
    print(f"{'total':<28} {total:>8} rows")
    for note in notes:
        print(f"note: {note}")
    return EXIT_OK


def _run(args: argparse.Namespace) -> int:
    with manual_context("servicenow_general_sync", unbudgeted=True):
        client = ServiceNowClient(ServiceNowConfig.from_settings(get_settings()))
        with client:
            try:
                result = _service(args, client).run(
                    new_run=args.new_run, months=args.months, only=args.table
                )
            except AlreadyCompleted as exc:
                print(str(exc), file=sys.stderr)
                return EXIT_ALREADY_COMPLETED
            except GeneralSyncError as exc:
                print(str(exc), file=sys.stderr)
                return EXIT_PREFLIGHT_FAILED
            except KeyboardInterrupt:
                print("\nInterrupted. What was written stays; run the command again to go on.")
                return EXIT_INCOMPLETE
    if result.status == STATUS_ALREADY_RUNNING:
        print("Another general sync is running; nothing was done.", file=sys.stderr)
        return EXIT_INCOMPLETE
    print_result(result)
    return EXIT_OK if result.succeeded else EXIT_INCOMPLETE


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    if args.status:
        return _status()
    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED
    if args.page_size is not None and not 1 <= args.page_size <= 10_000:
        print("--page-size must be between 1 and 10000", file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED
    try:
        ServiceNowConfig.from_settings(settings)
        load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_PREFLIGHT_FAILED
    try:
        return _dry_run(args) if args.dry_run else _run(args)
    except ServiceNowError as exc:
        print(f"ServiceNow request failed: {sanitize_message(exc)}", file=sys.stderr)
        return EXIT_INCOMPLETE


if __name__ == "__main__":
    raise SystemExit(main())
