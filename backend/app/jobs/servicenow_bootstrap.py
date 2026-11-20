"""Plan, run and prove the first load of a ServiceNow table.

    python -m app.jobs.servicenow_bootstrap --status
    python -m app.jobs.servicenow_bootstrap --plan incident --rows 120000 --changes-per-day 3000
    python -m app.jobs.servicenow_bootstrap --plan incident --rows 120000 --strategy offline_import
    python -m app.jobs.servicenow_bootstrap --start incident
    python -m app.jobs.servicenow_bootstrap --run-batch incident     (one request, on the budget)
    python -m app.jobs.servicenow_bootstrap --import-dir D:\\export --table incident
    python -m app.jobs.servicenow_bootstrap --hand-over incident
    python -m app.jobs.servicenow_bootstrap --verify incident

The delta (the hourly round) reads what changed since a position; it never reads what was there
before it. This is the first load of what was: a table's whole scope, however old, read once, and
handed over to the delta at the moment it began (see :mod:`app.services.sync.bootstrap`). One action
per invocation; nothing runs until it is asked for, and nothing here resets a position or deletes a
row.

``--plan`` makes **no request**: it records the load and what each way in would cost, from the
figures the operator gives (a list view's count, an export's row count). ``--run-batch`` reads one
batch, inside the hourly budget (a table already requested in this slot is not requested again).
``--run`` reads batches without the budget and is refused unless the operator says, deliberately,
that an exception was granted (``--confirm-exception``) and names its ceilings (``--max-batches``,
``--max-rows``); every request it makes is recorded as unbudgeted. ``--import-dir`` reads a snapshot
exported inside the network from disk and sends nothing.

Exit codes: ``0`` done; ``1`` blocked or refused by the state machine; ``2`` bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_engine, get_session_factory
from app.jobs.manual_context import manual_context
from app.models.servicenow_bootstrap import (
    BOOTSTRAP_STRATEGIES,
    STATE_BLOCKED,
    STRATEGY_API_EXCEPTION,
    STRATEGY_OFFLINE_IMPORT,
    STRATEGY_STAGED_API,
)
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig, configured_instance
from app.services.servicenow.importer import InitialServiceNowImporter
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync import bootstrap
from app.services.sync.bootstrap import BootstrapError, BootstrapService
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.source_round import build_slot_budget

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_bootstrap",
        description="Plan, run and prove the first load of a ServiceNow table.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true", help="Every table's load, as JSON.")
    action.add_argument("--plan", metavar="TABLE", help="Record the load and what it would cost.")
    action.add_argument("--start", metavar="TABLE", help="Begin the pass (PLANNED -> RUNNING).")
    action.add_argument("--run-batch", metavar="TABLE", help="One batch, inside the hourly budget.")
    action.add_argument("--run", metavar="TABLE", help="Batches outside the budget (an exception).")
    action.add_argument("--import-dir", metavar="DIR", help="Load a snapshot exported to files.")
    action.add_argument("--pause", metavar="TABLE")
    action.add_argument("--resume", metavar="TABLE")
    action.add_argument(
        "--hand-over", metavar="TABLE", help="Place the delta's position at the anchor."
    )
    action.add_argument("--verify", metavar="TABLE", help="Prove the delta has read the gap.")
    action.add_argument("--new-pass", metavar="TABLE", help="A further pass to carry a catch-up.")
    action.add_argument(
        "--reproject",
        action="store_true",
        help="Derive the Change timing of rows loaded without it (no request).",
    )
    parser.add_argument("--table", help="The table (with --import-dir).")
    parser.add_argument("--rows", type=int, help="With --plan: how many rows the scope holds.")
    parser.add_argument(
        "--since", help="With --plan: ISO-8601 start of the scope (default: whole)."
    )
    parser.add_argument(
        "--strategy",
        choices=BOOTSTRAP_STRATEGIES,
        default=STRATEGY_STAGED_API,
        help="With --plan: how the baseline will arrive.",
    )
    parser.add_argument("--changes-per-day", type=int, help="With --plan: rows changed per day.")
    parser.add_argument("--avg-row-bytes", type=int, default=4096, help="With --plan.")
    parser.add_argument(
        "--page-limit", type=int, help="Rows per batch (default: the strict limit)."
    )
    parser.add_argument("--exported-at", help="With --import-dir: when the snapshot was taken.")
    parser.add_argument("--unbudgeted", action="store_true", help="With --run: outside the budget.")
    parser.add_argument(
        "--confirm-exception",
        action="store_true",
        help="With --run: an exception to the hourly budget was granted for this load.",
    )
    parser.add_argument("--max-batches", type=int, help="With --run: the ceiling on batches.")
    parser.add_argument("--max-rows", type=int, help="With --run: the ceiling on rows.")
    parser.add_argument("--accept-failures", action="store_true", help="With --verify.")
    parser.add_argument("--note", help="Why (kept with the load).")
    return parser


def _instant(text: str | None, flag: str) -> datetime | None:
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise SystemExit(f"{flag} {text!r} is not an ISO-8601 time") from exc
    if moment.tzinfo is None:
        raise SystemExit(f"{flag} needs a timezone (for example +00:00)")
    return moment.astimezone(UTC)


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _state_view(state: bootstrap.LoadState) -> dict[str, Any]:
    return {
        "table": state.source_table,
        "state": state.state,
        "strategy": state.strategy,
        "pass": state.pass_number,
        "anchor_at": state.anchor_at.isoformat() if state.anchor_at else None,
        "lower_bound_at": state.lower_bound_at.isoformat() if state.lower_bound_at else None,
        "continuation": state.continuation,
        "expected_rows": state.expected_rows,
        "batches": state.batches,
        "rows_received": state.rows_received,
        "rows_written": state.rows_written,
        "rows_failed": state.rows_failed,
        "blockage": state.blockage,
        "evidence": state.evidence,
    }


def _service() -> BootstrapService:
    settings = get_settings()
    return BootstrapService(get_session_factory(), instance=configured_instance(settings))


def _client() -> ServiceNowClient:
    return ServiceNowClient(ServiceNowConfig.from_settings(get_settings()))


def _projecting_importer(
    client: ServiceNowClient | None, factory: Any, schema: Any, page_limit: int
) -> InitialServiceNowImporter:
    """The importer whose pages are written and projected exactly like an hourly page.

    The ChangeForge derivation and the observed transitions run in the same transaction as the
    rows; no delta position is moved (the hand-over places it). Classification by a model and search
    indexing are enrichment with jobs of their own and are not run here.
    """
    service = ServiceNowSyncService(
        client,  # type: ignore[arg-type]  # a first load from files has no client; none is used
        factory,
        schema,
        engine=get_engine(),
        page_size=page_limit,
        classification_service=None,
        search_service=None,
    )
    return InitialServiceNowImporter(
        client,  # type: ignore[arg-type]
        factory,
        schema,
        page_size=page_limit,
        page_writer=service.load_page,
    )


def _reproject() -> int:
    """Derive the Change timing of rows loaded before the load was projected. No source read."""
    service = ServiceNowSyncService(
        None,  # type: ignore[arg-type]
        get_session_factory(),
        load_resolved_schema(),
        engine=get_engine(),
        classification_service=None,
        search_service=None,
    )
    _print({"changes_derived": service.reproject_changes()})
    return EXIT_OK


def _plan(args: argparse.Namespace) -> int:
    settings = get_settings()
    if args.rows is None:
        print(
            "--plan needs --rows (the scope's row count, from a list view or an export).",
            file=sys.stderr,
        )
        return EXIT_USAGE
    schema = load_resolved_schema()
    lower = _instant(args.since, "--since")
    contract = 1
    _resolved, columns, fingerprint = bootstrap.scope_of(schema, args.plan, lower, contract)
    page_limit = args.page_limit or settings.servicenow_sync_strict_page_limit
    costs = bootstrap.estimate(
        rows=args.rows,
        page_limit=page_limit,
        avg_row_bytes=args.avg_row_bytes,
        interval_minutes=settings.servicenow_sync_interval_minutes,
        changes_per_day=args.changes_per_day,
    )
    state = _service().plan(
        table=args.plan,
        scope_fingerprint=fingerprint,
        columns=columns,
        lower_bound=lower,
        strategy=args.strategy,
        plan=costs,
        contract_version=contract,
        note=args.note,
    )
    _print({"load": _state_view(state), "plan": costs})
    return EXIT_OK


def _loader(page_limit: int | None, *, budgeted: bool) -> tuple[bootstrap.StagedLoader, Any]:
    settings = get_settings()
    schema = load_resolved_schema()
    factory = get_session_factory()
    limit = page_limit or settings.servicenow_sync_strict_page_limit
    client = _client()
    importer = _projecting_importer(client, factory, schema, limit)
    budget = build_slot_budget(factory, settings) if budgeted else None
    loader = bootstrap.StagedLoader(
        _service(), client, importer, schema, page_limit=limit, budget=budget
    )
    return loader, client


def _run_batch(args: argparse.Namespace) -> int:
    with manual_context("servicenow_bootstrap", unbudgeted=False):
        loader, client = _loader(args.page_limit, budgeted=True)
        with client:
            outcome = loader.run_batch(args.run_batch)
    _print(outcome.__dict__)
    return EXIT_REFUSED if outcome.status == bootstrap.OUTCOME_BLOCKED else EXIT_OK


def _run(args: argparse.Namespace) -> int:
    if not (args.unbudgeted and args.confirm_exception):
        print(
            "--run reads outside the hourly budget. It needs --unbudgeted and "
            "--confirm-exception (an exception was granted), and the ceilings --max-batches and "
            "--max-rows.",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if not (args.max_batches and args.max_rows):
        print("--run needs both ceilings: --max-batches and --max-rows.", file=sys.stderr)
        return EXIT_USAGE
    outcomes: list[dict[str, Any]] = []
    rows = 0
    with manual_context("servicenow_bootstrap", unbudgeted=True):
        loader, client = _loader(args.page_limit, budgeted=False)
        with client:
            for _ in range(args.max_batches):
                outcome = loader.run_batch(args.run)
                outcomes.append(outcome.__dict__)
                rows += outcome.rows
                if outcome.status != bootstrap.OUTCOME_LOADED or rows >= args.max_rows:
                    break
    _print({"batches": outcomes, "rows": rows, "ceilings": [args.max_batches, args.max_rows]})
    return EXIT_REFUSED if outcomes[-1]["status"] == bootstrap.OUTCOME_BLOCKED else EXIT_OK


def _import_dir(args: argparse.Namespace) -> int:
    if not args.table:
        print("--import-dir needs --table.", file=sys.stderr)
        return EXIT_USAGE
    schema = load_resolved_schema()
    factory = get_session_factory()
    importer = _projecting_importer(None, factory, schema, 500)
    outcome = bootstrap.import_directory(
        _service(),
        importer,
        schema,
        args.table,
        Path(args.import_dir),
        exported_at=_instant(args.exported_at, "--exported-at"),
    )
    _print(outcome.__dict__)
    return EXIT_REFUSED if outcome.state == STATE_BLOCKED else EXIT_OK


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(get_settings())
    service = _service()
    try:
        if args.status:
            _print([_state_view(item) for item in service.all()])
        elif args.plan:
            return _plan(args)
        elif args.start:
            _print(_state_view(service.start(args.start)))
        elif args.run_batch:
            return _run_batch(args)
        elif args.run:
            return _run(args)
        elif args.import_dir:
            return _import_dir(args)
        elif args.reproject:
            return _reproject()
        elif args.pause:
            _print(_state_view(service.pause(args.pause, args.note)))
        elif args.resume:
            _print(_state_view(service.resume(args.resume)))
        elif args.hand_over:
            _print(_state_view(service.hand_over(args.hand_over)))
        elif args.verify:
            _print(_state_view(service.verify(args.verify, accept_failures=args.accept_failures)))
        elif args.new_pass:
            _print(_state_view(service.new_pass(args.new_pass)))
    except BootstrapError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_REFUSED
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    return _main(argv)


__all__ = [
    "EXIT_OK",
    "EXIT_REFUSED",
    "EXIT_USAGE",
    "STRATEGY_API_EXCEPTION",
    "STRATEGY_OFFLINE_IMPORT",
    "build_parser",
    "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
