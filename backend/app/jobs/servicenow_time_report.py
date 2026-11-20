"""Do the clocks of ServiceNow and CloudVision agree? Read from what is already kept - no request.

    python -m app.jobs.servicenow_time_report            # a readable report
    python -m app.jobs.servicenow_time_report --json     # the same, for a program

It compares three things and asks the instance nothing:

* the clock of this machine and of the database with each other, and what they read in the zone
  this application shows people;
* the zones as configured: the instance and the API account show Israel time here, the same as the
  application, so a person reads one hour in both;
* the answers the hourly rounds already received (``servicenow_last_requests``): whether the
  instance showed every date-time in the zone the configuration says (``display_value`` against
  ``value``), and whether it read the text of every query window in the zone the configuration
  says (:mod:`app.services.servicenow.time_evidence`).

An answer that held no rows says nothing about a clock, so a quiet hour gives "no evidence yet" and
the report is run again after a round that returned rows (an hour with edits). The one-request
proof for a new instance is ``servicenow_time_canary``.

Exit codes: ``0`` everything that could be compared agrees; ``1`` something does not; ``2`` nothing
could be compared yet (no kept answer with rows) or the database could not be read.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.servicenow import time_evidence, timebase
from app.services.servicenow.config import configured_instance
from app.services.sync import servicenow_queries
from app.services.sync.general_sync import view as general_sync_view

EXIT_OK = 0
EXIT_DISAGREES = 1
EXIT_NO_EVIDENCE = 2


def _clock(moment: datetime, zone: str) -> str:
    local = timebase.show(moment, zone)  # 2026-11-02T13:14:16+02:00
    return (
        f"{moment.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC = "
        f"{local[:10]} {local[11:19]} in {zone} (UTC{local[19:]})"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_time_report",
        description="Compare the clocks of ServiceNow and CloudVision from kept answers.",
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    return parser


def _windows(
    settings: Any,
    queries: list[servicenow_queries.TableQuery],
    handover_at: datetime | None = None,
) -> dict[str, Any]:
    """What window each table's last request asked for, against the hour and the overlap.

    ``handover_at``: where the general sync handed the hourly sync its position; the first read
    after it begins there, so it is shorter by design and said so (not "shorter").
    """
    interval = float(settings.servicenow_sync_interval_minutes)
    overlap = float(settings.servicenow_sync_overlap_seconds)
    zone = timebase.current_zones().viewer
    # Only the reads of the hourly rhythm have an hour to be judged against: a table filled from the
    # records of others is not asked for, and one read on a period of its own (weekly) asks for it.
    asked_queries = [
        query for query in queries if query.cadence == servicenow_queries.CADENCE_HOURLY
    ]
    bounds = {
        query.table: servicenow_queries.waiting_bound_minutes(settings, query)
        for query in asked_queries
    }
    asked = time_evidence.request_windows(
        (query.table, query.purpose, query.requested_at, query.url, query.result_rows)
        for query in asked_queries
    )
    rows = []
    for window in asked:
        verdict = time_evidence.judge_window(
            window.minutes,
            interval_minutes=interval,
            overlap_seconds=overlap,
            waited_up_to_minutes=bounds.get(window.table),
            low=window.low,
            handover_at=handover_at,
        )
        rows.append(
            {
                "table": window.table,
                "purpose": window.purpose,
                "requested_at": window.requested_at,
                "from_utc": window.low,
                "to_utc": window.high,
                "from_viewer": timebase.show(window.low, zone) if window.low else None,
                "to_viewer": timebase.show(window.high, zone) if window.high else None,
                "minutes": None if window.minutes is None else round(window.minutes, 1),
                "verdict": verdict,
                "rows": window.rows,
            }
        )
    return {
        "interval_minutes": interval,
        "overlap_seconds": overlap,
        "expected_minutes": round(interval + overlap / 60, 1),
        "viewer_zone": zone,
        "requests": rows,
    }


_VERDICT_WORDS = {
    time_evidence.WINDOW_AS_RULED: "the last hour and the overlap",
    time_evidence.WINDOW_LONGER: "LONGER: a round was missed and this one caught up",
    time_evidence.WINDOW_WAITED: "longer on purpose: it waited for its parent (the quiet rule)",
    time_evidence.WINDOW_SHORTER: "SHORTER than the hour and the overlap",
    time_evidence.WINDOW_AFTER_HANDOVER: "the first read after the first sync: it begins at the "
    "hand-over, shorter on purpose",
    time_evidence.WINDOW_NONE: "no time window - a cohort read, not a window",
}


def build_report() -> tuple[dict[str, Any], int]:
    """The report and its exit code. Reads the database; makes no request."""
    settings = get_settings()
    zones = timebase.current_zones()
    machine = datetime.now(UTC)
    report: dict[str, Any] = {
        "zones": {
            "viewer": zones.viewer,
            "instance": zones.instance,
            "account": zones.account,
            "query_literal": zones.literal,
            "instance_shows_the_viewers_hour": zones.instance == zones.viewer
            and zones.account == zones.viewer,
        },
        "machine_clock": _clock(machine, zones.viewer),
    }
    factory = get_session_factory()
    answers: list[tuple[str, str, str]] | None = None
    queries: list[servicenow_queries.TableQuery] = []
    handover_at: datetime | None = None
    try:
        with factory() as session:
            database = session.execute(text("SELECT now()")).scalar_one()
            try:
                instance = configured_instance(settings)
                answers = servicenow_queries.kept_answers(session, instance=instance)
                queries = servicenow_queries.read(session, instance=instance, now=machine)
                handover_at = general_sync_view.read(session, instance=instance).handover_at
            except ProgrammingError:
                session.rollback()  # the table is not in this database: said below, not an error
    except SQLAlchemyError as exc:
        report["database"] = f"cannot be read ({type(exc).__name__})"
        return report, EXIT_NO_EVIDENCE
    report["database_clock"] = _clock(database, zones.viewer)
    report["database_minus_machine_seconds"] = round((database - machine).total_seconds(), 1)
    if answers is None:
        report["note"] = (
            "The answers the rounds kept are not in this database (servicenow_last_requests: "
            "migrations 0054 and 0055 are not applied here), so only the clocks and the zones "
            "can be compared."
        )
        report["verdict"] = "no evidence yet"
        return report, EXIT_NO_EVIDENCE

    summary = time_evidence.summarise(
        answers, account_zone=zones.account, literal_zone=zones.literal
    )
    report["kept_answers"] = len(answers)
    report["evidence"] = summary.as_dict()
    report["windows"] = _windows(settings, queries, handover_at)

    code = EXIT_OK
    if summary.display.agrees is False or summary.literal_as_configured is False:
        code = EXIT_DISAGREES
    elif summary.display.agrees is None and summary.literal_as_configured is None:
        code = EXIT_NO_EVIDENCE
    report["verdict"] = {
        EXIT_OK: "agrees",
        EXIT_DISAGREES: "disagrees",
        EXIT_NO_EVIDENCE: "no evidence yet",
    }[code]
    return report, code


def _readable(report: dict[str, Any]) -> str:
    zones = report["zones"]
    lines = [
        "CloudVision time report (read-only: nothing is asked of ServiceNow)",
        "",
        "Clocks, right now",
        f"  this machine : {report['machine_clock']}",
    ]
    if "database_clock" in report:
        lines.append(
            f"  database     : {report['database_clock']}"
            f"   (differs from this machine by {report['database_minus_machine_seconds']} s)"
        )
    else:
        lines.append(f"  database     : {report['database']}")
    lines += [
        "",
        "Zones as configured",
        f"  this application's viewers : {zones['viewer']}",
        f"  the ServiceNow screen      : {zones['instance']}",
        f"  the API account            : {zones['account']}",
        f"  the text of a query window : {zones['query_literal']}",
        "  ServiceNow shows the same hour as this application: "
        + ("yes" if zones["instance_shows_the_viewers_hour"] else "NO"),
    ]
    evidence = report.get("evidence")
    if evidence is not None:
        display, literal = evidence["display"], evidence["literal"]
        lines += [
            "",
            f"Answers kept from the hourly rounds: {report['kept_answers']} "
            f"({len(evidence['tables_with_rows'])} with rows: "
            f"{', '.join(evidence['tables_with_rows']) or 'none'})",
        ]
        if display["agrees"] is None:
            lines.append("  how ServiceNow shows an instant : no date-time to compare yet")
        else:
            lines.append(
                f"  how ServiceNow shows an instant : {display['date_times_compared']} date-times, "
                f"offsets {', '.join(display['offsets'])} -> "
                + (
                    f"all equal to {display['zone']}"
                    if display["agrees"]
                    else f"{display['disagreed']} DIFFER from {display['zone']}"
                )
            )
            lines += [
                f"      {item['field']}: value {item['value']} shown {item['shown']}, "
                f"{display['zone']} says {item['expected']}"
                for item in display["examples"]
            ]
        if literal["as_configured"] is None:
            lines.append("  how ServiceNow reads query text : no windowed row to compare yet")
        else:
            lines.append(
                f"  how ServiceNow reads query text : {literal['rows_inside_their_window']} rows "
                f"inside their window, {literal['rows_outside_their_window']} outside -> "
                + (
                    f"read as {literal['zone']}, as configured"
                    if literal["as_configured"]
                    else f"NOT read as {literal['zone']}"
                )
            )
            lines += [f"      {item}" for item in literal["examples"]]
    windows = report.get("windows")
    if windows is not None and windows["requests"]:
        lines += [
            "",
            "Windows the last round asked for, on ServiceNow's clock (sys_updated_on of the table)",
            f"  the rule: the hour between two rounds ({windows['interval_minutes']:g} min) "
            f"and the overlap ({windows['overlap_seconds'] / 60:g} min) = "
            f"{windows['expected_minutes']:g} min",
        ]
        for item in windows["requests"]:
            head = f"  {item['table']} [{item['purpose']}]"
            if item["minutes"] is None:
                lines.append(f"{head}: {_VERDICT_WORDS[item['verdict']]}")
                continue
            local = f"{item['from_viewer'][11:19]} -> {item['to_viewer'][11:19]}"
            lines.append(
                f"{head}: {item['from_utc']:%H:%M:%S} -> {item['to_utc']:%H:%M:%S} UTC "
                f"({local} {windows['viewer_zone']}) = {item['minutes']:g} min: "
                f"{_VERDICT_WORDS[item['verdict']]}"
            )
    if report.get("note"):
        lines += ["", report["note"]]
    lines += ["", f"Verdict: {report.get('verdict', 'database cannot be read')}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(get_settings())
    report, code = build_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(_readable(report))
    return code


__all__ = ["build_parser", "build_report", "main"]

if __name__ == "__main__":
    sys.exit(main())
