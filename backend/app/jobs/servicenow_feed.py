"""Say where a plan starts, look at the plans, or run one round by hand.

    python -m app.jobs.servicenow_feed --status
    python -m app.jobs.servicenow_feed --bootstrap sc_item_option_mtom --from-now
    python -m app.jobs.servicenow_feed --bootstrap sc_item_option_mtom --since 2026-10-01T00:00Z
    python -m app.jobs.servicenow_feed --once

The plans (:mod:`app.services.sync.feeds`) read each source table once per hourly round. A plan that
reads by time with **no baseline is not read at all**, because "everything from now" and
"everything" are both guesses and the wrong one loses data without a sign. ``--bootstrap`` is the
explicit, one-time answer, and it makes **no request to ServiceNow**: it only writes where coverage
starts. The tables that take a baseline are the request variables (``sc_item_option_mtom``) and the
staged SLA feeds (``task_sla``, ``contract_sla``), which are off in the registry. The Urgent journal
read has no baseline: its cohort comes from the mirror.

* ``--from-now``: history is deliberately not covered. Right when only new activity matters; what
  predates the baseline stays unresolved for the steps that read the plan's table.
* ``--since``: the first round reads everything changed from that moment, **in its one request**,
  and the table is blocked (``blocked_capacity``, nothing written) if that is more than one answer
  holds - so pick a start that fits, or raise ``SERVICENOW_SYNC_STRICT_PAGE_LIMIT``.

A baseline is not moved once it exists (rows were read against it). ``--once`` runs one round now,
in the ``manual`` context, under the same lock and the same hourly slot budget the schedule uses: it
is exactly one request per table, like every round, and a table already requested in this slot is
not requested again.

Exit codes: ``0`` done; ``1`` a table failed or was blocked; ``2`` nothing to do or bad usage.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from datetime import datetime

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_engine, get_session_factory
from app.jobs.manual_context import manual_context
from app.models.servicenow_feed import ServiceNowFeedRow
from app.models.servicenow_plans import RequestVariable
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.registry import get_registry
from app.services.sync import feeds, watermark
from app.services.sync.source_round import build_round_service, build_slot_budget

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_feed",
        description="Bootstrap, inspect or run the hourly ServiceNow plans.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--status", action="store_true", help="Show every plan's baseline and position."
    )
    action.add_argument("--bootstrap", metavar="TABLE", help="Write the baseline of one plan.")
    action.add_argument("--once", action="store_true", help="Run one round now.")
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--since", help="ISO-8601 start with a timezone (with --bootstrap).")
    start.add_argument(
        "--from-now", action="store_true", help="History is not covered (with --bootstrap)."
    )
    parser.add_argument("--note", help="Why this baseline (kept with it).")
    return parser


def _status() -> int:
    session_factory = get_session_factory()
    registry = get_registry()
    report: list[dict[str, object]] = []
    with session_factory() as session:
        baselines = feeds.baselines(session)
        for table in feeds.baseline_tables():
            baseline = baselines.get(table)
            try:
                cursor = watermark.require_cursor(
                    session, source_table=table, source_name=feeds.FEED_SOURCE
                )
            except watermark.SyncWatermarkMissingError:
                cursor = None
            if table == "sc_item_option_mtom":
                rows = session.execute(
                    select(func.count()).select_from(RequestVariable)
                ).scalar_one()
                enabled = registry.source("request_variables").enabled
            else:
                rows = session.execute(
                    select(func.count())
                    .select_from(ServiceNowFeedRow)
                    .where(ServiceNowFeedRow.source_table == table)
                ).scalar_one()
                enabled = registry.source(table).enabled
            report.append(
                {
                    "table": table,
                    "enabled_in_registry": enabled,
                    "baseline": baseline.baseline_at.isoformat() if baseline else None,
                    "baseline_mode": baseline.mode if baseline else None,
                    "read_through": cursor.updated_at.isoformat() if cursor else None,
                    "rows": rows,
                }
            )
    print(json.dumps({"profile": registry.profile, "plans": report}, ensure_ascii=False, indent=2))
    return EXIT_OK


def _bootstrap(table: str, since: str | None, from_now: bool, note: str | None) -> int:
    if table not in feeds.baseline_tables():
        print(
            f"{table!r} takes no baseline. Tables that do: {', '.join(feeds.baseline_tables())}",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if bool(since) == bool(from_now):
        print("Say exactly one of --since or --from-now.", file=sys.stderr)
        return EXIT_USAGE
    moment: datetime | None = None
    if since:
        try:
            moment = datetime.fromisoformat(since)
        except ValueError:
            print(f"{since!r} is not an ISO-8601 time.", file=sys.stderr)
            return EXIT_USAGE
        if moment.tzinfo is None:
            print("--since needs a timezone (for example +00:00).", file=sys.stderr)
            return EXIT_USAGE
    try:
        baseline = feeds.bootstrap(
            get_session_factory(),
            table,
            since=moment,
            clock_skew_seconds=get_settings().servicenow_sync_clock_skew_seconds,
            note=note,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    print(
        json.dumps(
            {
                "table": table,
                "baseline": baseline.baseline_at.isoformat(),
                "mode": baseline.mode,
                "requests_made": 0,
            },
            indent=2,
        )
    )
    return EXIT_OK


def _once() -> int:
    settings = get_settings()
    try:
        config = ServiceNowConfig.from_settings(settings)
    except ServiceNowConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_USAGE
    session_factory = get_session_factory()
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(ServiceNowClient(config))
        service = build_round_service(
            client,
            session_factory,
            settings,
            engine=get_engine(),
            slot_budget=build_slot_budget(session_factory, settings),
        )
        with (
            manual_context("servicenow_feed", unbudgeted=False),
            access.purpose(access.PURPOSE_FEEDS),
        ):
            result = service.run_round(trigger="manual")
    print(
        json.dumps(
            {
                "status": result.status,
                "tables_planned": result.planned,
                "tables_fetched": result.fetched,
                "http_requests": result.requests,
                "duplicate_request_prevented": result.duplicate_request_prevented,
                "tables": [
                    {
                        "table": table.table,
                        "status": table.status,
                        "blockage": table.blockage,
                        "requests": table.requests,
                        "received": table.received,
                        "written": table.written,
                    }
                    for table in result.tables
                ],
            },
            indent=2,
        )
    )
    ok = (feeds.STATUS_ALREADY_RUNNING, feeds.STATUS_IDLE, "succeeded")
    return EXIT_OK if result.status in ok else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(get_settings())
    if args.status:
        return _status()
    if args.bootstrap:
        return _bootstrap(args.bootstrap, args.since, args.from_now, args.note)
    return _once()


if __name__ == "__main__":
    raise SystemExit(main())
