"""Prove how the instance reads a time literal, with one read (brief #2, section 34).

    python -m app.jobs.servicenow_time_canary --table incident                  # show, send nothing
    python -m app.jobs.servicenow_time_canary --table incident --send           # the one GET

The synchronisation writes every window as UTC text and assumes the instance reads it as UTC
(:mod:`app.services.servicenow.timebase`). This tool asks the instance, once, whether that is
true for the account CloudVision reads with: see :mod:`app.services.servicenow.time_canary` for
the question.

* Without ``--send`` it prints the query it would send, the two mirror rows it chose, and every
  configured zone - and makes no request.
* With ``--send`` it makes **one** GET, on the hourly budget (it claims the table's request in the
  current slot, so that table is not read again by the schedule in the same hour), writes nothing to
  ServiceNow or to the mirror, and keeps the verdict in ``.runtime/evidence/time_canary.json``.

It needs two rows already mirrored for the table (three for the check of today's instant), so on
a new database it is run after the first load.

The answer is also used to put the clock of the instance beside ours: the ``Date`` header of the
reply is the instance's own clock, in GMT, and is shown in the zone this application shows people.

Exit codes: ``0`` the literal is read as UTC (or the dry run); ``1`` it is not, or inconclusive;
``2`` bad usage or nothing to ask about.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.paths import REPO_ROOT
from app.db.base import Base
from app.db.session import get_session_factory
from app.jobs.manual_context import manual_context
from app.models.servicenow_plans import CLAIM_COMPLETED, CLAIM_FAILED
from app.services.servicenow import timebase
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig, configured_instance
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.time_canary import (
    FIELDS,
    VERDICT_UTC,
    Probe,
    build_query,
    judge,
)
from app.services.sync.source_round import build_slot_budget

EXIT_OK = 0
EXIT_NOT_PROVEN = 1
EXIT_USAGE = 2

SOURCE = "time_canary"
EVIDENCE = REPO_ROOT / ".runtime" / "evidence" / "time_canary.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_time_canary",
        description="Prove, with one read, how the instance reads a sysparm_query time literal.",
    )
    # Not sys_user_group (the default until 2026-11-07): its rows are filled from the records now
    # and carry the record's clock, not the group's own, so the instance could not find them.
    parser.add_argument("--table", default="incident", help="A mirrored table (two rows).")
    parser.add_argument(
        "--send", action="store_true", help="Make the one GET (default: show only)."
    )
    return parser


def pick_rows(table: str) -> tuple[Probe, Probe, Probe | None] | None:
    """The two oldest mirrored rows of the table - the least likely to have changed since - and,
    when the table holds a third, the newest: how the account writes an instant of today.
    """
    if table not in Base.metadata.tables or "sys_updated_on" not in Base.metadata.tables[table].c:
        return None
    oldest = text(
        f"SELECT sys_id, sys_updated_on FROM {table} "  # noqa: S608 - a validated mirror name
        "WHERE sys_updated_on IS NOT NULL ORDER BY sys_updated_on, sys_id LIMIT 2"
    )
    newest = text(
        f"SELECT sys_id, sys_updated_on FROM {table} "  # noqa: S608 - a validated mirror name
        "WHERE sys_updated_on IS NOT NULL ORDER BY sys_updated_on DESC, sys_id DESC LIMIT 1"
    )
    with get_session_factory()() as session:
        rows = session.execute(oldest).all()
        latest = session.execute(newest).first()
    if len(rows) < 2:
        return None
    first, second = (Probe(str(row[0]), row[1].astimezone(UTC)) for row in rows)
    recent = None
    if latest is not None and str(latest[0]) not in (first.sys_id, second.sys_id):
        recent = Probe(str(latest[0]), latest[1].astimezone(UTC))
    return first, second, recent


def clocks_of(
    server_date: datetime | None, asked: datetime, answered: datetime
) -> dict[str, object]:
    """The instance's clock (the reply's ``Date``) against ours, with the error it cannot beat.

    ``Date`` has whole-second resolution and the reply took time to travel, so the two clocks can
    only be said to agree within half the round trip plus a second.
    """
    if server_date is None:
        return {"instance_clock_utc": None, "note": "the reply carried no Date header"}
    ours = asked + (answered - asked) / 2
    tolerance = (answered - asked).total_seconds() / 2 + 1
    difference = (server_date - ours).total_seconds()
    zone = timebase.current_zones().viewer
    return {
        "instance_clock_utc": server_date.isoformat(),
        "instance_clock_in_viewer_zone": timebase.show(server_date, zone),
        "our_clock_utc": ours.isoformat(timespec="seconds"),
        "our_clock_in_viewer_zone": timebase.show(ours, zone),
        "instance_minus_ours_seconds": round(difference, 1),
        "tolerance_seconds": round(tolerance, 1),
        "within_tolerance": abs(difference) <= tolerance,
    }


def _evidence(payload: dict[str, object]) -> None:
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), "utf-8")


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    chosen = pick_rows(args.table)
    if chosen is None:
        print(
            f"{args.table}: needs two mirrored rows with sys_updated_on; load the table first.",
            file=sys.stderr,
        )
        return EXIT_USAGE
    subject, control, recent = chosen
    query = build_query(subject, control, recent)
    plan = {
        "table": args.table,
        "instance": configured_instance(settings) or None,
        "query": query,
        "zones": timebase.describe(),
        "trace": timebase.trace_of(query),
        "sends_a_request": args.send,
    }
    if not args.send:
        print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
        return EXIT_OK

    factory = get_session_factory()
    with manual_context("servicenow_time_canary", unbudgeted=False):
        budget = build_slot_budget(factory, settings)
        claim = budget.claim(args.table, source_name=SOURCE)
        if not claim.granted:
            print(
                f"{args.table} was already requested in this hourly slot; try again next hour.",
                file=sys.stderr,
            )
            return EXIT_USAGE
        client = ServiceNowClient(ServiceNowConfig.from_settings(settings))
        asked = datetime.now(UTC)
        try:
            with client:
                rows = client.get_records(
                    args.table, query=query, fields=FIELDS, limit=5, display_value="all"
                )
        except ServiceNowError as exc:
            budget.finish(args.table, CLAIM_FAILED, slot=claim.slot, source_name=SOURCE)
            print(sanitize_message(exc), file=sys.stderr)
            return EXIT_NOT_PROVEN
        budget.finish(args.table, CLAIM_COMPLETED, slot=claim.slot, source_name=SOURCE)

    answered = datetime.now(UTC)
    verdict = judge(
        rows,
        subject,
        control,
        account_zone=timebase.current_zones().account,
    )
    result = {
        **plan,
        "asked_at": asked.isoformat(),
        "rows_returned": len(rows),
        "clocks": clocks_of(client.server_date, asked, answered),
        "verdict": verdict.as_dict(),
    }
    _evidence(result)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK if verdict.verdict == VERDICT_UTC else EXIT_NOT_PROVEN


def main(argv: list[str] | None = None) -> int:
    return _main(argv)


__all__ = ["EVIDENCE", "build_parser", "clocks_of", "main", "pick_rows"]

if __name__ == "__main__":
    raise SystemExit(main())
