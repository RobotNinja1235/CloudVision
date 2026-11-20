"""Say whether this installation is ready to connect, and what is not (brief #2, section 35).

    python -m app.jobs.cloudvision_doctor
    python -m app.jobs.cloudvision_doctor --json
    python -m app.jobs.cloudvision_doctor --ports 8100 5273

A read-only status of the installation, in the order a first connection needs things: the runtime,
the configuration (no secret is printed, only whether it is set), the database and its migrations,
the identity and the handoff of the ServiceNow instance, the first load of every table, the time
zones, and the last runs. It opens one connection to *this* database and, with ``--ports``, tries to
connect to local ports; it makes **no** request to ServiceNow and writes nothing. Safe to run any
number of times.

Each check is ``ok``, ``warn`` (works, but read the detail), ``fail`` (the installation cannot
do the next step), or ``info``. Exit codes: ``0`` no ``fail``; ``1`` at least one ``fail``.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.paths import BACKEND_DIR, REPO_ROOT
from app.db.session import get_session_factory
from app.services.servicenow import registry, time_evidence, timebase
from app.services.servicenow.config import configured_instance
from app.services.servicenow.registry import get_registry
from app.services.sync import handoff, instance_identity, servicenow_queries
from app.services.sync.slots import read_anchor

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"

#: Tables the first connection loads, with their bootstrap rows (see ``servicenow_bootstrap``).
FIRST_LOAD_TABLES = (
    "incident",
    "problem",
    "sc_req_item",
    "change_request",
    "cmdb_ci_service",
    "sys_user_group",
)

#: A canary older than this no longer speaks for the account it was run with.
CANARY_MAX_AGE = timedelta(days=30)


@dataclass
class Check:
    group: str
    name: str
    status: str
    detail: str


def _secret_state(value: object) -> str:
    if value is None:
        return "not set"
    getter = getattr(value, "get_secret_value", None)
    text_value = getter() if getter else str(value)
    return "set" if text_value else "not set"


def runtime_checks(settings: Settings) -> list[Check]:
    checks = [
        Check("runtime", "python", INFO, sys.version.split()[0]),
        Check("runtime", "repository", INFO, str(REPO_ROOT)),
    ]
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(settings.app_timezone)
        checks.append(Check("runtime", "tzdata", OK, "IANA zones resolve offline"))
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        checks.append(
            Check("runtime", "tzdata", FAIL, f"zones do not resolve ({type(exc).__name__})")
        )
    return checks


def config_checks(settings: Settings) -> list[Check]:
    instance = configured_instance(settings)
    checks = [
        Check("config", "deployment profile", INFO, str(settings.deployment_profile)),
        Check("config", "registry profile", INFO, get_registry().profile),
        Check(
            "config",
            "ServiceNow instance",
            OK if instance else FAIL,
            instance or "SERVICENOW_URL is not set",
        ),
        Check(
            "config",
            "ServiceNow credentials",
            OK
            if _secret_state(settings.servicenow_username) == "set"
            and _secret_state(settings.servicenow_password) == "set"
            else FAIL,
            f"user {_secret_state(settings.servicenow_username)}, "
            f"password {_secret_state(settings.servicenow_password)}",
        ),
        Check(
            "config",
            "request budget",
            OK if settings.servicenow_dispatch_gate == "enforce" else WARN,
            f"gate={settings.servicenow_dispatch_gate}, "
            f"interval={settings.servicenow_sync_interval_minutes} min, "
            f"strict single request={settings.servicenow_sync_strict_single_request}",
        ),
        Check(
            "config",
            "instance guard",
            OK if settings.servicenow_instance_guard else WARN,
            f"on={settings.servicenow_instance_guard}",
        ),
        Check(
            "config",
            "handoff required",
            INFO,
            f"{settings.servicenow_handoff_required} (a new installation on an instance another "
            "database already reads sets it true)",
        ),
    ]
    return checks


def zone_checks(settings: Settings) -> list[Check]:
    zones = timebase.current_zones()
    checks = [
        Check(
            "time",
            "zones",
            INFO,
            f"canonical=UTC, query literal={zones.literal}, instance={zones.instance}, "
            f"api account={zones.account}, viewer={zones.viewer}",
        )
    ]
    one_hour = zones.instance == zones.viewer and zones.account == zones.viewer
    checks.append(
        Check(
            "time",
            "one hour in both systems",
            OK if one_hour else WARN,
            f"the ServiceNow screen and this application both show {zones.viewer}"
            if one_hour
            else f"the instance shows {zones.instance} (account {zones.account}) and this "
            f"application {zones.viewer}: one instant reads as two hours. Stored and queried "
            "instants are UTC and unaffected",
        )
    )
    if zones.literal != "UTC":
        # The address carries this zone's wall clock in a gs.dateGenerate, which the instance
        # reads in the zone of the API account: the two must be one zone. The answers themselves
        # prove it round after round (the next two checks, and the client's zone guard).
        agree = zones.account == zones.literal
        checks.append(
            Check(
                "time",
                "address time zone is the account's",
                OK if agree else FAIL,
                f"the address carries the {zones.literal} wall clock and the API account is in "
                f"{zones.account}"
                if agree
                else f"the address carries the {zones.literal} wall clock, which the instance "
                f"reads in the API account's zone, and the account is configured in "
                f"{zones.account}: a window would be read hours away from where it is written",
            )
        )
    evidence = REPO_ROOT / ".runtime" / "evidence" / "time_canary.json"
    if not evidence.exists():
        checks.append(
            Check(
                "time",
                "query literal canary",
                WARN,
                "never run on this installation: that the instance reads plain text as UTC (the "
                "form used for the one repeated hour of a year) is an assumption (python -m "
                "app.jobs.servicenow_time_canary --table incident --send, after the first "
                "load)",
            )
        )
        return checks
    try:
        proof = json.loads(evidence.read_text(encoding="utf-8"))
        verdict = proof["verdict"]["verdict"]
        asked = datetime.fromisoformat(proof["asked_at"])
    except (OSError, ValueError, KeyError):
        return [*checks, Check("time", "query literal canary", FAIL, "evidence file unreadable")]
    stale = datetime.now(UTC) - asked > CANARY_MAX_AGE
    status = OK if verdict == "literal_is_utc" and not stale else WARN
    checks.append(
        Check("time", "query literal canary", status, f"{verdict} at {asked.isoformat()}")
    )
    return checks


def database_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    factory = get_session_factory()
    try:
        with factory() as session:
            name = session.execute(text("SELECT current_database()")).scalar_one()
            checks.append(Check("database", "connection", OK, f"database {name}"))
            vector = session.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()
            checks.append(
                Check("database", "pgvector", OK, "extension present")
                if vector
                else Check("database", "pgvector", FAIL, "extension missing")
            )
            current = None
            if session.execute(text("SELECT to_regclass('public.alembic_version')")).scalar_one():
                current = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
            head = ScriptDirectory.from_config(
                Config(str(BACKEND_DIR / "alembic.ini"))
            ).get_current_head()
            if current is None:
                checks.append(
                    Check("database", "migrations", FAIL, "none applied: alembic upgrade head")
                )
            else:
                checks.append(
                    Check(
                        "database",
                        "migrations",
                        OK if current == head else FAIL,
                        f"at {current}, head is {head}",
                    )
                )
            if current != head:
                return checks
            return (
                checks
                + sync_checks(settings, session)
                + general_sync_checks(settings, session)
                + first_response_checks(settings, session)
                + names_checks(session)
                + time_checks(settings, session)
            )
    except SQLAlchemyError as exc:
        checks.append(
            Check("database", "connection", FAIL, f"cannot connect ({type(exc).__name__})")
        )
    return checks


def sync_checks(settings: Settings, session) -> list[Check]:  # type: ignore[no-untyped-def]
    checks: list[Check] = []
    instance = configured_instance(settings)
    stored = instance_identity.stored_instances(session)
    if not stored:
        checks.append(
            Check(
                "source", "database belongs to", INFO, "no instance yet (adopted by the first read)"
            )
        )
    elif instance and stored == (instance,):
        checks.append(Check("source", "database belongs to", OK, ", ".join(stored)))
    else:
        checks.append(
            Check(
                "source",
                "database belongs to",
                FAIL,
                f"{', '.join(stored)} but SERVICENOW_URL is {instance or 'not set'}",
            )
        )
    anchor = read_anchor(session)
    checks.append(
        Check(
            "source", "slot grid anchor", INFO, anchor.isoformat() if anchor else "not created yet"
        )
    )
    row = session.execute(
        text(
            "SELECT not_before, previous_reader, previous_reader_stopped_at "
            "FROM servicenow_handoff WHERE source_instance = :i"
        ),
        {"i": instance},
    ).first()
    now = datetime.now(UTC)
    if row is None:
        checks.append(
            Check(
                "source",
                "handoff",
                FAIL if settings.servicenow_handoff_required else INFO,
                "not declared"
                + (
                    ": nothing will be read (python -m app.jobs.servicenow_handoff --plan)"
                    if settings.servicenow_handoff_required
                    else ""
                ),
            )
        )
    else:
        state = handoff.STATE_OPEN if now >= row.not_before else handoff.STATE_PENDING
        checks.append(
            Check(
                "source",
                "handoff",
                OK if state == handoff.STATE_OPEN else WARN,
                f"{state}: from {row.not_before.isoformat()}, after "
                f"{row.previous_reader!r} stopped "
                f"at {row.previous_reader_stopped_at.isoformat()}",
            )
        )
    loads = {
        r.source_table: r
        for r in session.execute(
            text(
                "SELECT source_table, state, rows_written, expected_rows "
                "FROM servicenow_bootstrap WHERE source_instance = :i"
            ),
            {"i": instance},
        )
    }
    # The first sync of 2026-11-10 (the general sync) loads a table without any staged load of its
    # own: a table it has handed over to the hourly sync is a first load that is done.
    handed_over = {
        row.source_table: row
        for row in session.execute(
            text(
                "SELECT DISTINCT ON (t.source_table) t.source_table, t.rows_written, "
                "t.handed_over_at FROM servicenow_general_sync_tables t "
                "JOIN servicenow_general_syncs s ON s.id = t.run_id "
                "WHERE s.source_instance = :i AND t.status = 'handed_over' "
                "ORDER BY t.source_table, s.id DESC"
            ),
            {"i": instance},
        )
    }
    for table in FIRST_LOAD_TABLES:
        if not registry.table_enabled(table):
            continue  # not read from the instance (the group names come with the records)
        load = loads.get(table)
        by_the_general_sync = handed_over.get(table)
        if load is None and by_the_general_sync is not None:
            since = by_the_general_sync.handed_over_at
            continues = (
                f", the hourly sync continues from {since:%Y-%m-%d %H:%M} UTC" if since else ""
            )
            checks.append(
                Check(
                    "first load",
                    table,
                    OK,
                    f"loaded by the general sync, {by_the_general_sync.rows_written} written"
                    f"{continues}",
                )
            )
        elif load is None:
            checks.append(
                Check(
                    "first load",
                    table,
                    WARN,
                    "no first load recorded: python -m app.jobs.servicenow_general_sync --dry-run, "
                    "then --confirm (a table that must be loaded in batches: "
                    "servicenow_bootstrap --plan)",
                )
            )
        else:
            checks.append(
                Check(
                    "first load",
                    table,
                    OK if load.state == "VERIFIED" else WARN,
                    f"{load.state}, {load.rows_written} written of "
                    f"{load.expected_rows or '?'} expected",
                )
            )
    failed = session.execute(
        text(
            "SELECT source_table, count(*) AS n FROM sync_runs "
            "WHERE status NOT IN ('succeeded', 'running') "
            "AND started_at > now() - interval '24 hours' "
            "GROUP BY 1 ORDER BY 1"
        )
    ).all()
    checks.append(
        Check(
            "runs",
            "failed runs, last 24 h",
            OK if not failed else WARN,
            "none" if not failed else ", ".join(f"{r.source_table}: {r.n}" for r in failed),
        )
    )
    latest = session.execute(text("SELECT max(started_at) FROM sync_runs")).scalar()
    checks.append(Check("runs", "latest run", INFO, latest.isoformat() if latest else "no run yet"))
    return checks


def first_response_checks(settings: Settings, session) -> list[Check]:  # type: ignore[no-untyped-def]
    """The company's first answer, read from the ticket's SLA: the definitions, and what was kept.

    Nothing for a profile that does not read it. Without the definitions' ids the read is not
    built at all (it would ask for every SLA of the instance), and this says so.
    """
    from app.services.sync import sla_response

    source = registry.get_registry().sources.get(sla_response.SOURCE_KEY)
    if source is None or not source.enabled:
        return []
    ids = settings.first_response_sla_ids
    if not ids:
        journal = registry.get_registry().sources.get("first_response")
        if journal is not None and journal.enabled:
            # The demonstration: the journal is its source until the definitions are named.
            return [
                Check(
                    "first response",
                    "SLA definitions",
                    INFO,
                    "FIRST_RESPONSE_SLA_SYS_IDS names none: the first answer comes from the "
                    "ticket's journal (write the sys_ids of the four Priority SLA "
                    "definitions to read it from the SLAs, as the company does)",
                )
            ]
        return [
            Check(
                "first response",
                "SLA definitions",
                WARN,
                "FIRST_RESPONSE_SLA_SYS_IDS names none: the first answer is not read "
                "(write the sys_ids of the four Priority SLA definitions)",
            )
        ]
    checks = [Check("first response", "SLA definitions", OK, f"{len(ids)} named")]
    # A first sync that read nothing is not a quiet success: twelve months of tickets have completed
    # SLA rows, so none means the ids or the stage value are not what the instance has.
    first = session.execute(
        text(
            "SELECT t.rows_received FROM servicenow_general_sync_tables t "
            "JOIN servicenow_general_syncs s ON s.id = t.run_id "
            "WHERE t.source_table = 'task_sla' AND t.status = 'handed_over' "
            "ORDER BY s.id DESC LIMIT 1"
        )
    ).first()
    if first is not None and first.rows_received == 0:
        checks.append(
            Check(
                "first response",
                "first sync",
                WARN,
                "the first sync read no completed SLA row of the named definitions: check the "
                "sys_ids, and that the instance's stage value for a completed SLA is "
                "'completed' (servicenow_general_sync --dry-run prints the request)",
            )
        )
    kept = session.execute(
        text("SELECT count(*), max(first_response_at) FROM incident_sla_responses")
    ).one()
    newest = kept[1].isoformat() if kept[1] else "none"
    checks.append(
        Check("first response", "answers kept", INFO, f"{kept[0]} tickets, newest answer {newest}")
    )
    last = session.execute(
        text(
            "SELECT status, finished_at, metadata FROM sync_runs "
            "WHERE run_type = 'feed_sync' AND source_table = 'task_sla' ORDER BY id DESC LIMIT 1"
        )
    ).first()
    if last is None:
        checks.append(Check("first response", "last read", INFO, "none yet"))
        return checks
    # The run's supplementary payload: ``metadata`` in the database, ``extra`` on the model.
    extra = last._mapping["metadata"] or {}
    seen = ", ".join(
        f"{key}={extra[key]}"
        for key in (
            "rows",
            "incidents",
            "stored",
            "later_cycle",
            "multi_definition_cycles",
            "skipped_invalid",
        )
        if key in extra
    )
    finished = last.finished_at.isoformat() if last.finished_at else "not finished"
    checks.append(
        Check(
            "first response",
            "last read",
            OK if last.status == "succeeded" else WARN,
            f"{last.status} {finished}" + (f": {seen}" if seen else ""),
        )
    )
    return checks


_NAMES_OF_RECORDS = """
SELECT count(*) FILTER (WHERE assignment_group IS NOT NULL) AS with_group,
       count(*) FILTER (
           WHERE assignment_group IS NOT NULL AND attributes ? 'assignment_group_ref'
       ) AS with_name
  FROM (
        SELECT assignment_group, attributes FROM incident
        UNION ALL SELECT assignment_group, attributes FROM problem
        UNION ALL SELECT assignment_group, attributes FROM sc_req_item
       ) records
"""

_PARENTS_OF_REQUESTS = """
SELECT count(*) FILTER (WHERE assignment_group IS NOT NULL) AS with_group,
       count(*) FILTER (
           WHERE assignment_group IS NOT NULL AND attributes ? 'group_parent'
       ) AS carried,
       count(*) FILTER (
           WHERE assignment_group IS NOT NULL
             AND coalesce(attributes -> 'group_parent' ->> 'label', '') <> ''
       ) AS with_parent
  FROM sc_req_item
"""


def general_sync_checks(settings: Settings, session) -> list[Check]:  # type: ignore[no-untyped-def]
    """The system's first sync (the general sync): where it stands, and whether rounds wait."""
    from app.services.sync.general_sync import view

    instance = configured_instance(settings)
    if not instance:
        return []
    found = view.read(session, instance=instance)
    if found.state == view.STATE_NOT_RUN:
        if found.waiting:
            return [
                Check(
                    "first sync",
                    "general sync",
                    WARN,
                    "not run, and the hourly rounds wait for it: "
                    "python -m app.jobs.servicenow_general_sync --dry-run, then --confirm",
                )
            ]
        return [
            Check(
                "first sync",
                "general sync",
                INFO,
                "not run (the database was loaded another way: the hourly sync has its positions)",
            )
        ]
    checks = []
    window = (
        f"{found.window_from:%Y-%m-%d %H:%M} .. {found.anchor_at:%Y-%m-%d %H:%M} UTC"
        if found.window_from and found.anchor_at
        else "no window"
    )
    status = {"succeeded": OK, "running": INFO}.get(found.state, FAIL)
    detail = f"{found.state}, {window}"
    if found.handover_at:
        detail += f", the hourly sync continues from {found.handover_at:%Y-%m-%d %H:%M} UTC"
    if found.state in ("partial", "failed"):
        detail += ": python -m app.jobs.servicenow_general_sync --confirm goes on where it stopped"
    checks.append(Check("first sync", "general sync", status, detail))
    unfinished = [
        item.query.table for item in found.tables if item.status not in ("handed_over", "skipped")
    ]
    if unfinished and found.state != "running":
        checks.append(Check("first sync", "tables not loaded", WARN, ", ".join(sorted(unfinished))))
    # A row that could not be converted is counted and kept apart, never dropped without a word.
    unread = [f"{item.query.table} {item.rows_failed}" for item in found.tables if item.rows_failed]
    if unread:
        checks.append(Check("first sync", "rows not loaded", WARN, ", ".join(sorted(unread))))
    return checks


def names_checks(session) -> list[Check]:  # type: ignore[no-untyped-def]
    """Do the records carry what the team names and the customers-and-supporters split come from?

    Since 2026-11-07 ``sys_user_group`` is not read from the instance: the step ``team_names``
    builds it from each record's ``assignment_group_ref`` and from a request's ``group_parent``.
    Two things can be quietly missing - records not read since those fields were added, and a
    parent the integration user may not read (every request would then be a customer's) - and
    nothing else reports either. No request is made.
    """
    if registry.table_enabled("sys_user_group"):
        return []  # the group table is read from the instance: nothing is built from the records
    names = session.execute(text(_NAMES_OF_RECORDS)).one()
    groups = session.execute(text("SELECT count(*) FROM sys_user_group")).scalar_one()
    if names.with_group == 0:
        found = Check("names", "team names", INFO, "no record names a group yet")
    elif names.with_name == 0:
        found = Check(
            "names",
            "team names",
            WARN,
            f"none of {names.with_group} records carries its group's name: python -m "
            "app.jobs.initial_servicenow_import --confirm --refresh-existing --table incident "
            "(and problem, sc_req_item), then python -m app.jobs.refresh_record_facts "
            "--only team_names",
        )
    elif names.with_name < names.with_group:
        found = Check(
            "names",
            "team names",
            INFO,
            f"{names.with_name} of {names.with_group} records carry their group's name "
            f"({groups} groups in the dictionary); the rest are filled as they change",
        )
    else:
        found = Check(
            "names",
            "team names",
            OK,
            f"all {names.with_group} records carry their group's name "
            f"({groups} groups in the dictionary)",
        )
    parents = session.execute(text(_PARENTS_OF_REQUESTS)).one()
    if parents.with_group == 0:
        split = Check("names", "customers and supporters", INFO, "no request names a group yet")
    elif parents.carried == 0:
        split = Check(
            "names",
            "customers and supporters",
            WARN,
            "no request carries its group's parent yet: python -m "
            "app.jobs.initial_servicenow_import --confirm --refresh-existing --table sc_req_item",
        )
    elif parents.with_parent == 0:
        split = Check(
            "names",
            "customers and supporters",
            WARN,
            f"none of {parents.carried} requests has a group parent, so every request would be a "
            "customer's: check that the integration user may read the group's parent "
            "(assignment_group.parent) on the instance",
        )
    else:
        split = Check(
            "names",
            "customers and supporters",
            OK,
            f"{parents.with_parent} of {parents.carried} requests have a group parent",
        )
    return [found, split]


def time_checks(settings: Settings, session) -> list[Check]:  # type: ignore[no-untyped-def]
    """What the answers kept from the hourly rounds say about the instance's clock (no request)."""
    zones = timebase.current_zones()
    summary = time_evidence.summarise(
        servicenow_queries.kept_answers(session, instance=configured_instance(settings)),
        account_zone=zones.account,
        literal_zone=zones.literal,
    )
    checks: list[Check] = []
    display = summary.display
    if display.agrees is None:
        detail = "no kept answer holds a shown date-time yet (a round with edits provides one)"
        checks.append(Check("time", "how the instance shows an instant", INFO, detail))
    elif display.agrees:
        offsets = ", ".join(sorted(time_evidence.offset_text(s) for s in display.offsets))
        checks.append(
            Check(
                "time",
                "how the instance shows an instant",
                OK,
                f"{display.checked} date-times, offsets {offsets}, all equal to {display.zone}",
            )
        )
    else:
        first = display.examples[0]
        checks.append(
            Check(
                "time",
                "how the instance shows an instant",
                WARN,
                f"{display.disagreed} of {display.checked} differ from {display.zone}: "
                f"{first.field} value {first.value} is shown {first.shown}, "
                f"{display.zone} says {first.expected} (python -m app.jobs.servicenow_time_report)",
            )
        )
    as_configured = summary.literal_as_configured
    if as_configured is None:
        checks.append(
            Check(
                "time",
                "how the instance reads query text",
                INFO,
                "no kept answer holds a windowed row yet (a round with edits provides one)",
            )
        )
    elif as_configured:
        checks.append(
            Check(
                "time",
                "how the instance reads query text",
                OK,
                f"{summary.rows_inside} rows inside their window, none outside: read as "
                f"{zones.literal}, as configured",
            )
        )
    else:
        checks.append(
            Check(
                "time",
                "how the instance reads query text",
                FAIL,
                f"{summary.rows_outside} rows came back outside the window the text names: the "
                f"instance does not read it as {zones.literal} "
                "(python -m app.jobs.servicenow_time_report)",
            )
        )
    checks.append(_window_check(settings, session))
    return checks


def _window_check(settings: Settings, session) -> Check:  # type: ignore[no-untyped-def]
    """Does each hourly read ask for the last hour and the overlap on ServiceNow's clock?"""
    # Only the reads of the hourly rhythm have an hour to be judged against. A table filled from the
    # records of others is not asked for, and one read on a period of its own (kb_category, weekly)
    # asks for that period: judged against the hour it would be a missed round every week.
    asked = servicenow_queries.read(session, instance=configured_instance(settings))
    queries = [query for query in asked if query.cadence == servicenow_queries.CADENCE_HOURLY]
    on_their_own_period = sorted(
        query.table for query in asked if query.cadence == servicenow_queries.CADENCE_PERIODIC
    )
    bounds = {
        query.table: servicenow_queries.waiting_bound_minutes(settings, query) for query in queries
    }
    interval = float(settings.servicenow_sync_interval_minutes)
    overlap = float(settings.servicenow_sync_overlap_seconds)
    expected = interval + overlap / 60
    windows = time_evidence.request_windows(
        (query.table, query.purpose, query.requested_at, query.url, query.result_rows)
        for query in queries
    )
    if not windows:
        return Check("time", "what window each read asks for", INFO, "no request has been kept yet")
    # The first read after the general sync asks from the hand-over, so it is shorter by design.
    from app.services.sync.general_sync import view as general_sync_view

    handover_at = general_sync_view.read(
        session, instance=configured_instance(settings)
    ).handover_at
    judged = [
        (
            window,
            time_evidence.judge_window(
                window.minutes,
                interval_minutes=interval,
                overlap_seconds=overlap,
                waited_up_to_minutes=bounds.get(window.table),
                low=window.low,
                handover_at=handover_at,
            ),
        )
        for window in windows
    ]
    waited = [w.table for w, v in judged if v == time_evidence.WINDOW_WAITED]
    after_handover = [w.table for w, v in judged if v == time_evidence.WINDOW_AFTER_HANDOVER]
    off = [
        (w, v)
        for w, v in judged
        if v in (time_evidence.WINDOW_SHORTER, time_evidence.WINDOW_LONGER)
    ]
    open_ended = [w.table for w, v in judged if v == time_evidence.WINDOW_NONE]
    if off:
        first, verdict = off[0]
        return Check(
            "time",
            "what window each read asks for",
            WARN,
            f"{len(off)} of {len(windows)} windows are not the hour and the overlap "
            f"({expected:g} min): {first.table} asked for {first.minutes:g} min ({verdict}). "
            "After a change of SERVICENOW_SYNC_OVERLAP_SECONDS the scheduler must be restarted "
            "(python -m app.jobs.servicenow_time_report)",
        )
    as_ruled = len(windows) - len(open_ended) - len(waited) - len(after_handover)
    detail = f"{as_ruled} reads ask for the last {expected:g} min"
    if after_handover:
        detail += (
            f"; {len(after_handover)} are the first read after the first sync and begin at its "
            f"hand-over, shorter on purpose: {', '.join(sorted(after_handover))}"
        )
    if waited:
        detail += (
            f"; {len(waited)} waited for their parent on purpose and ask for the whole gap "
            f"(the quiet rule): {', '.join(sorted(waited))}"
        )
    if open_ended:
        detail += f"; read as cohorts, with no window: {', '.join(sorted(open_ended))}"
    if on_their_own_period:
        detail += (
            "; read on their own period, not judged against the hour: "
            f"{', '.join(on_their_own_period)}"
        )
    return Check("time", "what window each read asks for", OK if not open_ended else INFO, detail)


def port_checks(ports: list[int]) -> list[Check]:
    checks = []
    for port in ports:
        try:
            # "localhost" tries both IPv4 and IPv6: a dev server may listen on only one of them.
            socket.create_connection(("localhost", port), timeout=0.5).close()
            listening = True
        except OSError:
            listening = False
        checks.append(Check("ports", str(port), INFO, "in use" if listening else "free"))
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.cloudvision_doctor",
        description="Read-only status of this installation. Makes no ServiceNow request.",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--ports", nargs="*", type=int, default=[])
    args = parser.parse_args(argv)
    try:
        settings = get_settings()
    except Exception as exc:  # noqa: BLE001 - settings errors never echo their input
        print(f"configuration does not load: {type(exc).__name__}", file=sys.stderr)
        return 1
    checks = [
        *runtime_checks(settings),
        *config_checks(settings),
        *zone_checks(settings),
        *database_checks(settings),
        *port_checks(args.ports),
    ]
    if args.json:
        print(json.dumps([asdict(item) for item in checks], ensure_ascii=False, indent=1))
    else:
        group = ""
        for item in checks:
            if item.group != group:
                group = item.group
                print(f"\n[{group}]")
            print(f"  {item.status.upper():4s} {item.name}: {item.detail}")
        failed = [item for item in checks if item.status == FAIL]
        print(f"\n{len(failed)} fail, {sum(i.status == WARN for i in checks)} warn")
    return 1 if any(item.status == FAIL for item in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
