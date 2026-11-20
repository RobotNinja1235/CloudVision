"""What the hourly sync cost and kept, measured from the database - never from ServiceNow.

    python -m app.jobs.servicenow_metrics                 # the last 24 hours, as text
    python -m app.jobs.servicenow_metrics --hours 168 --json

A read-only report for the owner and the operator. It asks PostgreSQL and nothing else: it makes
no request to ServiceNow (counting the rows of a table there would be a request), so a figure that
would need one is reported as **not measured**, not estimated into a number.

**Requests.** Two different things, kept apart. A *claim* (``servicenow_request_claims``, one row
per instance, table and slot) is what a service **reserved** before it planned a request; it says
nothing about what was sent - a crash after the claim leaves a claim and no request, and a second
request to a claimed table leaves no second claim. What was **sent** is counted from
``servicenow_dispatches``, the transport's own record: one row per physical GET that was admitted
(budgeted against a claim, or recorded as an operator's explicit unbudgeted action) and per GET
refused before it left. The "most requests to one table in one slot" figure is measured from those
rows - it can exceed one, and the report says so - and is not asserted. A figure the record cannot
give (a window that began before the record did) is reported as not measured. ``sync_runs`` adds,
per table, what each run saw, wrote and left unchanged. A table that was blocked
(``blocked_capacity``, ``incomplete_response``), found in the wrong shape
(``capability_missing``) or already claimed in the slot is listed with that reason.

**Storage.** Rows and ``pg_total_relation_size`` of what the plans keep, and the size of the JSONB
``attributes`` of the three mirrors on a sample of rows, so the cost of "a field added to the
registry" is visible before it is added.

**Avoided.** The tables that are *not* read and not kept: ``sc_item_option`` and ``item_option_new``
(read through the one dot-walked request) and ``sys_journal_field`` (the journal of the Urgent
tickets is read once and only the result is kept). Their sizes on the instance are **not measured
here**; the figure the owner gave for ``sc_item_option`` ("hundreds of thousands of rows") is
reproduced as the owner's, labelled so.

**People.** ``servicenow_users`` is not a mirror of ``sys_user``: only the users the local records
name. The report says how many are named, resolved, not found, still pending, and how old the
oldest check is (the user clock's lag). **First loads.** The state of each table's bootstrap
(``servicenow_bootstrap``), so a table that is loading, blocked or not yet verified is visible.

**Classification.** A problem is asked once and again only when what the model reads changes (its
title, its description or a registry classification input) or the classifier version moves. The
report counts the problems whose *mirror row moved after* they were classified - each is a record
the model would have been asked about again by a design that re-asked on every update, and was not,
unless its text changed too. That is an upper bound on the calls avoided, and is labelled an
estimate.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory

EXIT_OK = 0

#: What the plans keep, and the mirrors that carry registry fields.
KEPT = (
    "request_variables",
    "servicenow_users",
    "servicenow_feed_rows",
    "incident_first_responses",
    "record_classifications",
    "servicenow_request_claims",
)
MIRRORS = ("incident", "problem", "sc_req_item")

#: Tables an earlier design read or staged and this one does not. Their size on the instance is not
#: measured (that would be a request); ``owner_figure`` is what the owner said, when they said one.
AVOIDED = (
    {
        "table": "sc_item_option",
        "why": "read through the one dot-walked request of sc_item_option_mtom; no copy kept",
        "owner_figure": "hundreds of thousands of rows",
    },
    {
        "table": "item_option_new",
        "why": "its name arrives dot-walked with the answer; no copy kept",
        "owner_figure": None,
    },
    {
        "table": "sys_journal_field",
        "why": "the Urgent tickets' journal is read once per round; only the result is kept",
        "owner_figure": None,
    },
)


def _rows(session: Session, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row._mapping) for row in session.execute(text(sql), params)]


def _one(session: Session, sql: str, **params: Any) -> Any:
    return session.execute(text(sql), params).scalar_one()


def _exists(session: Session, table: str) -> bool:
    return bool(_one(session, "SELECT to_regclass(:name) IS NOT NULL", name=f"public.{table}"))


def dispatched(session: Session, since: datetime) -> dict[str, Any]:
    """What the transport admitted and refused in the window - the requests that really left."""
    if not _exists(session, "servicenow_dispatches"):
        return {"measured_since": None, "note": "the dispatch record does not exist yet"}
    first = _one(session, "SELECT min(dispatched_at) FROM servicenow_dispatches")
    if first is None:
        return {
            "measured_since": None,
            "note": "not measured: the transport has recorded nothing yet",
        }
    counted_from = max(since, first)
    window = {"since": counted_from}
    by_table: dict[str, dict[str, int]] = {}
    for row in _rows(
        session,
        "SELECT source_table, budgeted, count(*) FILTER (WHERE admitted) AS sent, "
        "count(*) FILTER (WHERE NOT admitted) AS refused FROM servicenow_dispatches "
        "WHERE resource = 'table' AND dispatched_at >= :since "
        "GROUP BY source_table, budgeted ORDER BY source_table, budgeted",
        **window,
    ):
        entry = by_table.setdefault(row["source_table"], {"budgeted": 0, "unbudgeted": 0})
        entry["budgeted" if row["budgeted"] else "unbudgeted"] += int(row["sent"])
        entry["refused"] = entry.get("refused", 0) + int(row["refused"])
    most = _rows(
        session,
        "SELECT coalesce(max(budgeted), 0) AS budgeted, "
        "coalesce(max(everything), 0) AS all_requests "
        "FROM (SELECT count(*) FILTER (WHERE budgeted) AS budgeted, count(*) AS everything "
        "FROM servicenow_dispatches "
        "WHERE resource = 'table' AND admitted AND dispatched_at >= :since "
        "GROUP BY source_instance, source_table, slot_start) AS per_slot",
        **window,
    )[0]
    unbudgeted = _rows(
        session,
        "SELECT context, coalesce(purpose, '') AS purpose, count(*) AS n "
        "FROM servicenow_dispatches "
        "WHERE admitted AND NOT budgeted AND dispatched_at >= :since "
        "GROUP BY context, purpose ORDER BY context, purpose",
        **window,
    )
    refused = _rows(
        session,
        "SELECT refusal, count(*) AS n FROM servicenow_dispatches "
        "WHERE NOT admitted AND dispatched_at >= :since GROUP BY refusal ORDER BY refusal",
        **window,
    )
    # How each request that left ended: the HTTP status it was answered with, the class of the error
    # that ended it without an answer (a timeout, a refused connection), or - for one the
    # process never saw the end of - "unfinished". An attempt is counted whatever it ended in.
    outcomes = _rows(
        session,
        "SELECT coalesce(status_code::text, error, 'unfinished') AS outcome, count(*) AS n "
        "FROM servicenow_dispatches WHERE admitted AND resource = 'table' "
        "AND dispatched_at >= :since GROUP BY 1 ORDER BY 1",
        **window,
    )
    never_sent = int(
        _one(
            session,
            "SELECT count(*) FROM servicenow_request_claims WHERE dispatch_count = 0 "
            "AND claimed_at >= :since",
            **window,
        )
    )
    return {
        "measured_since": counted_from.isoformat(),
        "table_requests_sent": sum(t["budgeted"] + t["unbudgeted"] for t in by_table.values()),
        "table_requests_budgeted": sum(t["budgeted"] for t in by_table.values()),
        "table_requests_unbudgeted": sum(t["unbudgeted"] for t in by_table.values()),
        "file_downloads": int(
            _one(
                session,
                "SELECT count(*) FROM servicenow_dispatches WHERE resource = 'binary' "
                "AND admitted AND dispatched_at >= :since",
                **window,
            )
        ),
        "most_budgeted_requests_to_one_table_in_one_slot": int(most["budgeted"]),
        "most_requests_to_one_table_in_one_slot": int(most["all_requests"]),
        "by_table": by_table,
        "unbudgeted_actions": [
            {"context": row["context"], "purpose": row["purpose"], "requests": int(row["n"])}
            for row in unbudgeted
        ],
        "refused_before_leaving": {row["refusal"]: int(row["n"]) for row in refused},
        "table_request_outcomes": {row["outcome"]: int(row["n"]) for row in outcomes},
        "claimed_but_never_sent": never_sent,
    }


def requests(session: Session, since: datetime) -> dict[str, Any]:
    claims = _rows(
        session,
        "SELECT source_table, state, count(*) AS n FROM servicenow_request_claims "
        "WHERE slot_start >= :since GROUP BY source_table, state ORDER BY source_table, state",
        since=since,
    )
    by_table: dict[str, dict[str, int]] = {}
    for row in claims:
        by_table.setdefault(row["source_table"], {})[row["state"]] = int(row["n"])
    runs = _rows(
        session,
        "SELECT source_table, run_type, status, coalesce(metadata->>'blockage', '') AS blockage, "
        "count(*) AS runs, sum((metadata->>'http_requests')::int) AS http_attempts, "
        "coalesce(sum(records_seen), 0) AS seen, coalesce(sum(records_inserted), 0) AS inserted, "
        "coalesce(sum(records_updated), 0) AS updated, "
        "coalesce(sum(records_unchanged), 0) AS unchanged "
        "FROM sync_runs WHERE started_at >= :since AND run_type IN "
        "('initial_import', 'incremental_sync', 'manual_sync', 'feed_sync', 'variables_sync', "
        "'first_response_sync', 'user_contacts_sync', 'activity_children_sync') "
        "GROUP BY source_table, run_type, status, blockage "
        "ORDER BY source_table, run_type, status, blockage",
        since=since,
    )
    return {
        # What the services reserved - not what was sent (see ``dispatched``).
        "claims_by_table": by_table,
        "claims_in_window": sum(sum(states.values()) for states in by_table.values()),
        "dispatched": dispatched(session, since),
        "runs": [
            {
                # ``http_attempts`` stays None for runs that did not record it (made before the
                # figure was stored): "not recorded" is not "none".
                key: (
                    int(value)
                    if value is not None
                    and key in ("runs", "http_attempts", "seen", "inserted", "updated", "unchanged")
                    else value
                )
                for key, value in row.items()
            }
            for row in runs
        ],
    }


def storage(session: Session) -> dict[str, Any]:
    kept = {}
    for table in KEPT:
        if not _exists(session, table):
            kept[table] = None
            continue
        kept[table] = {
            "rows": int(_one(session, f"SELECT count(*) FROM {table}")),  # noqa: S608 - a fixed list
            "bytes": int(
                _one(session, "SELECT pg_total_relation_size(CAST(:name AS regclass))", name=table)
            ),
        }
    attributes = {}
    for table in MIRRORS:
        if not _exists(session, table):
            continue
        sample = _rows(
            session,
            "SELECT count(*) AS rows, "  # noqa: S608
            f"coalesce(avg(pg_column_size(attributes)), 0)::float AS avg_bytes, "
            f"coalesce(max(pg_column_size(attributes)), 0) AS max_bytes FROM "
            f"(SELECT attributes FROM {table} ORDER BY sys_updated_on DESC LIMIT 1000) AS recent",
        )[0]
        attributes[table] = {
            "sampled_rows": int(sample["rows"]),
            "avg_attribute_bytes": round(float(sample["avg_bytes"]), 1),
            "max_attribute_bytes": int(sample["max_bytes"]),
        }
    return {"kept": kept, "mirror_attributes_sample": attributes}


def data_quality(session: Session) -> dict[str, Any]:
    """Registry attributes kept as text because their declared type could not read them.

    One odd value never stops a table (see ``registry.extract_attributes``), so the place to see it
    is here: per mirror table and attribute, how many rows hold a value flagged ``unreadable``.
    Values are never listed - only the key and the count.
    """
    found: dict[str, dict[str, int]] = {}
    for table in MIRRORS:
        if not _exists(session, table):
            continue
        rows = _rows(
            session,
            "SELECT e.key AS attribute, count(*) AS n "  # noqa: S608 - a fixed list
            f"FROM {table} t, jsonb_each(t.attributes) AS e "
            "WHERE jsonb_typeof(e.value) = 'object' AND e.value->>'quality' = 'unreadable' "
            "GROUP BY e.key ORDER BY e.key",
        )
        if rows:
            found[table] = {row["attribute"]: int(row["n"]) for row in rows}
    return {"unreadable_attributes": found}


def variables(session: Session) -> dict[str, Any]:
    if not _exists(session, "request_variables"):
        return {}
    row = _rows(
        session,
        "SELECT count(*) AS variables, count(DISTINCT request_sys_id) AS requests, "
        "count(*) FILTER (WHERE masked) AS masked, count(*) FILTER (WHERE is_empty) AS empty "
        "FROM request_variables",
    )[0]
    return {key: int(value) for key, value in row.items()}


def people(session: Session) -> dict[str, Any]:
    """The users the records name, and how far the people plan has got with them."""
    if not _exists(session, "servicenow_users"):
        return {}
    from app.services.sync.user_contacts_plan import RELEVANT_IDS_SQL

    named = int(_one(session, f"SELECT count(*) FROM ({RELEVANT_IDS_SQL}) AS named"))  # noqa: S608
    states = {
        f"{row['resolution']}/{row['phone_state']}": int(row["n"])
        for row in _rows(
            session,
            "SELECT resolution, phone_state, count(*) AS n FROM servicenow_users "
            "GROUP BY 1, 2 ORDER BY 1, 2",
        )
    }
    resolved = int(
        _one(session, "SELECT count(*) FROM servicenow_users WHERE resolution = 'resolved'")
    )
    not_found = int(
        _one(session, "SELECT count(*) FROM servicenow_users WHERE resolution = 'not_found'")
    )
    oldest = _one(
        session,
        "SELECT extract(epoch FROM (now() - min(checked_through))) "
        "FROM servicenow_users WHERE resolution = 'resolved'",
    )
    return {
        "named_by_records": named,
        "resolved": resolved,
        "not_found": not_found,
        "pending_resolution_count": max(
            named
            - int(
                _one(
                    session,
                    f"SELECT count(*) FROM ({RELEVANT_IDS_SQL}) AS named "  # noqa: S608
                    "JOIN servicenow_users u ON u.sys_id = named.uid",
                )
            ),
            0,
        ),
        "by_resolution_and_phone": states,
        "oldest_check_age_seconds": None if oldest is None else int(oldest),
    }


def first_loads(session: Session) -> list[dict[str, Any]]:
    """The first load of each table: its state, and how far it has got."""
    if not _exists(session, "servicenow_bootstrap"):
        return []
    return [
        {
            **row,
            "rows_received": int(row["rows_received"]),
            "rows_failed": int(row["rows_failed"]),
        }
        for row in _rows(
            session,
            "SELECT source_table, state, strategy, pass_number, batches, rows_received, "
            "rows_failed, expected_rows, anchor_at, blockage FROM servicenow_bootstrap "
            "ORDER BY source_table",
        )
    ]


def first_responses(session: Session) -> dict[str, Any]:
    found: dict[str, Any] = {}
    if _exists(session, "incident_first_responses"):
        found["by_cohort_and_coverage"] = [
            {**row, "n": int(row["n"])}
            for row in _rows(
                session,
                "SELECT coalesce(cohort, '') AS cohort, coalesce(coverage, '') AS coverage, "
                "(first_response_at IS NOT NULL) AS answered, count(*) AS n "
                "FROM incident_first_responses GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
            )
        ]
    if _exists(session, "incident_sla_responses"):
        # The company's source: one row per ticket, the end of its first SLA cycle.
        [row] = _rows(
            session,
            "SELECT count(*) AS n, min(first_response_at) AS oldest, "
            "max(first_response_at) AS newest FROM incident_sla_responses",
        )
        found["sla_responses"] = {**row, "n": int(row["n"])}
    return found


def classification(session: Session) -> dict[str, Any]:
    if not _exists(session, "record_classifications"):
        return {}
    by_status = {
        f"{row['task']}:{row['status']}": int(row["n"])
        for row in _rows(
            session,
            "SELECT task, status, count(*) AS n FROM record_classifications "
            "GROUP BY task, status ORDER BY task, status",
        )
    }
    moved = int(
        _one(
            session,
            "SELECT count(*) FROM record_classifications c JOIN problem p "
            "ON p.sys_id = c.source_sys_id WHERE c.source_table = 'problem' "
            "AND c.task = 'problem_nature' AND p.sys_updated_on > c.source_updated_at",
        )
    )
    return {
        "by_task_and_status": by_status,
        "problems_whose_row_moved_after_classification": moved,
        "estimate_of_model_calls_avoided_upper_bound": moved,
        "estimate_note": (
            "an upper bound: each of these would have been asked again by a design that re-asked "
            "on every update; one whose text also changed was asked again and is counted here"
        ),
    }


def build_report(session: Session, *, hours: int, now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now(UTC)
    since = moment - timedelta(hours=hours)
    return {
        "window": {"hours": hours, "from": since.isoformat(), "to": moment.isoformat()},
        "measured_from": "PostgreSQL only; no request was made to ServiceNow",
        "requests": requests(session, since),
        "storage": storage(session),
        "data_quality": data_quality(session),
        "request_variables": variables(session),
        "people": people(session),
        "first_loads": first_loads(session),
        "first_response": first_responses(session),
        "classification": classification(session),
        "avoided_tables": {
            "count": len(AVOIDED),
            "tables": list(AVOIDED),
            "size_on_the_instance": "not measured: counting them would be a request to ServiceNow",
        },
    }


def render_text(report: dict[str, Any]) -> str:
    sent = report["requests"]["dispatched"]
    out = [
        f"Window: last {report['window']['hours']} hours ({report['measured_from']})",
        "",
        f"Reserved in the window (claims - not what was sent): "
        f"{report['requests']['claims_in_window']}",
    ]
    for table, states in report["requests"]["claims_by_table"].items():
        out.append(f"  {table}: " + ", ".join(f"{state}={n}" for state, n in states.items()))
    out.append("")
    if sent.get("measured_since") is None:
        out.append(f"Sent (the transport's record): {sent['note']}")
    else:
        out += [
            f"Sent (the transport's record, from {sent['measured_since']}): "
            f"{sent['table_requests_sent']} table requests "
            f"({sent['table_requests_budgeted']} budgeted, "
            f"{sent['table_requests_unbudgeted']} unbudgeted), "
            f"{sent['file_downloads']} file downloads",
            "  most requests to one table in one slot: "
            f"{sent['most_budgeted_requests_to_one_table_in_one_slot']} budgeted, "
            f"{sent['most_requests_to_one_table_in_one_slot']} including unbudgeted",
            f"  claimed but never sent: {sent['claimed_but_never_sent']}",
        ]
        for table, counts in sent["by_table"].items():
            out.append(
                f"  {table}: budgeted {counts['budgeted']}, unbudgeted {counts['unbudgeted']}, "
                f"refused {counts.get('refused', 0)}"
            )
        if sent["table_request_outcomes"]:
            out.append(
                "  how table requests ended: "
                + ", ".join(f"{how}={n}" for how, n in sent["table_request_outcomes"].items())
            )
        if sent["refused_before_leaving"]:
            out.append(
                "  refused before leaving: "
                + ", ".join(f"{why}={n}" for why, n in sent["refused_before_leaving"].items())
            )
        for action in sent["unbudgeted_actions"]:
            out.append(
                f"  unbudgeted: {action['context']} {action['purpose'] or '-'}: "
                f"{action['requests']} requests"
            )
    out += [
        "",
        "Runs (what each table run asked, saw and wrote; a reason when it did not advance):",
    ]
    for run in report["requests"]["runs"]:
        reason = f" [{run['blockage']}]" if run["blockage"] else ""
        attempts = "not recorded" if run["http_attempts"] is None else run["http_attempts"]
        out.append(
            f"  {run['source_table']} {run['run_type']} {run['status']}{reason}: "
            f"{run['runs']} runs, http attempts: {attempts}, seen {run['seen']}, "
            f"inserted {run['inserted']}, updated {run['updated']}, unchanged {run['unchanged']}"
        )
    out += ["", "Kept locally:"]
    for table, info in report["storage"]["kept"].items():
        out.append(
            f"  {table}: "
            + ("(table absent)" if info is None else f"{info['rows']} rows, {info['bytes']} bytes")
        )
    crowd = report["people"]
    if crowd:
        age = crowd["oldest_check_age_seconds"]
        out += [
            "",
            f"People: {crowd['named_by_records']} named by the records, {crowd['resolved']} "
            f"resolved, {crowd['not_found']} not found, "
            f"{crowd['pending_resolution_count']} pending; oldest check "
            f"{'-' if age is None else age} s ago",
        ]
    if report["first_loads"]:
        out += ["", "First loads (bootstrap):"]
        for load in report["first_loads"]:
            reason = f" [{load['blockage']}]" if load["blockage"] else ""
            out.append(
                f"  {load['source_table']}: {load['state']}{reason} pass {load['pass_number']}, "
                f"{load['rows_received']} rows in {load['batches']} batches"
                f" of {load['expected_rows'] if load['expected_rows'] is not None else '?'}, "
                f"{load['rows_failed']} failed"
            )
    quality = report["data_quality"]["unreadable_attributes"]
    out += ["", "Values kept as text because their type could not read them (flagged, not failed):"]
    if quality:
        for table, keys in quality.items():
            out.append(f"  {table}: " + ", ".join(f"{key}={n} rows" for key, n in keys.items()))
    else:
        out.append("  none")
    out += ["", "Tables not read and not kept (size on the instance not measured):"]
    out += [f"  {item['table']}: {item['why']}" for item in AVOIDED]
    cls = report["classification"]
    if cls:
        out += [
            "",
            "Classification (estimate, upper bound): "
            f"{cls['estimate_of_model_calls_avoided_upper_bound']} model calls avoided",
        ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.jobs.servicenow_metrics")
    parser.add_argument("--hours", type=int, default=24, help="Window to report (default 24)")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")
    args = parser.parse_args(argv)
    if args.hours < 1:
        parser.error("--hours must be at least 1")
    configure_logging(get_settings())
    with get_session_factory()() as session:
        report = build_report(session, hours=args.hours)
    if args.json:
        sys.stdout.buffer.write(
            (json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8")
        )
    else:
        sys.stdout.buffer.write(render_text(report).encode("utf-8"))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
