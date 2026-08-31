"""Query-plan evidence for the Request dashboard.

Development only. This exists so the index decision in
`docs/phases/15/PHASE_15_PROMPT.implementation.md` §21 can be *repeated* rather
than believed: an independent reviewer runs this and sees the same plans, or
sees different ones and says so.

Same shape as `benchmark_incident_analytics.py`, against `sc_req_item`. It
builds a disposable database, migrates it to head, loads a synthetic corpus,
then runs **the seven real service functions** and captures the SQL off the
SQLAlchemy engine before explaining it - so what is measured is the SQL that
ships, not a hand-written approximation.

**Each candidate is its own complete experiment.** Phase 15 has three, and
creating all of them and attributing an improvement to one would prove nothing
about any of them. Each candidate gets a *fresh baseline* measured immediately
before it, then the index, then `ANALYZE`, then its own measurements, then a
drop - so no candidate is ever judged against a baseline taken minutes earlier
under different cache state.

**Every comparison is a distribution, not a number.** `--repeats` defaults to 5.
A single timing on a warm database says almost nothing at these scales, and the
report prints the individual runs and the median so a reader can tell noise from
a consistent effect rather than being handed one figure to trust.

Safety. The target database name must contain "perf", "scratch" or "bench", and
the script creates and drops it itself. It will not run against `cloudvision`,
and it adds no migration: candidate indexes are created directly and dropped in
a `finally` block, so `alembic/` is untouched either way.

Usage:

    python scripts/benchmark_request_analytics.py --rows 500000 --compare-index
    python scripts/benchmark_request_analytics.py --rows 5000 --show-plan open/oldest
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

import subprocess

from app.schemas.time_range import TimeRange
from app.services.analytics import request_activity as ra
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

#: The three accepted candidates, exactly as §21 specifies them. Each is
#: created and dropped by this script only, one at a time.
CANDIDATES: dict[str, tuple[str, str]] = {
    "A": (
        "ix_bench_req_assignment_group",
        "CREATE INDEX ix_bench_req_assignment_group ON sc_req_item (assignment_group)",
    ),
    "B": (
        "ix_bench_req_open_state",
        "CREATE INDEX ix_bench_req_open_state ON sc_req_item (state) WHERE active IS TRUE",
    ),
    "C": (
        "ix_bench_req_open_ranked",
        "CREATE INDEX ix_bench_req_open_ranked ON sc_req_item (opened_at, sys_id)"
        " WHERE active IS TRUE AND opened_at IS NOT NULL",
    ),
}

#: Which endpoint each candidate is supposed to help. Reported so a reader can
#: see whether an improvement landed where it was predicted.
CANDIDATE_TARGETS = {"A": "by-team", "B": "open", "C": "open/oldest"}

TZ = "Asia/Jerusalem"

SCAN_KINDS = (
    "Seq Scan on",
    "Parallel Seq Scan on",
    "Index Scan using",
    "Index Only Scan using",
    "Bitmap Heap Scan on",
    "Bitmap Index Scan on",
)


def endpoints(range_: TimeRange):  # noqa: ANN201
    """The seven service calls the routes actually make."""
    return [
        ("summary", lambda s: ra.summary(s, range_)),
        ("by-team", lambda s: ra.opened_by_team(s, range_)),
        ("by-urgency", lambda s: ra.opened_by_urgency(s, range_)),
        ("by-priority", lambda s: ra.opened_by_priority(s, range_)),
        ("trend", lambda s: ra.opened_trend(s, range_)),
        ("open", lambda s: ra.open_by_state(s)),
        ("open/oldest", lambda s: ra.oldest_open(s, limit=10)),
    ]


def guard(database: str) -> None:
    """Refuse to touch anything that is not obviously a scratch database."""
    if not any(token in database.lower() for token in ("perf", "scratch", "bench")):
        raise SystemExit(
            f"refusing to use {database!r}: the name must contain perf, scratch or bench"
        )


def recreate(admin_url: str, database: str) -> None:
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        conn.execute(text(f'CREATE DATABASE "{database}"'))
    admin.dispose()


def migrate(url: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        check=True,
        env={**dict(__import__("os").environ), "DATABASE_URL": url},
        capture_output=True,
    )


def seed(url: str, rows: int, seed_value: int = 15) -> None:
    """Load a corpus shaped like the real one.

    Four properties matter for the plans: groups outnumber teams; roughly half
    the rows are still open, so `active IS TRUE` is selective rather than a
    no-op; `active IS NULL` appears, so the unknown branch is exercised; and a
    small share carries a missing or future `opened_at`, so S2's exclusion
    counts do real work at scale rather than only in unit tests.
    """
    random.seed(seed_value)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE sc_req_item CASCADE"))

    groups = [f"grp{index:04d}" for index in range(120)]
    base = datetime(2024, 1, 1, tzinfo=UTC)
    future = datetime(2099, 1, 1, tzinfo=UTC)
    batch: list[dict[str, object]] = []

    for index in range(rows):
        opened: datetime | None = base + timedelta(
            minutes=random.randint(0, 60 * 24 * 700)
        )
        active: bool | None = random.random() < 0.5
        state = random.choice([-5, 1, 2, 3, 7])
        roll = random.random()
        if roll < 0.01:
            # No opening timestamp: excluded from every range metric, and
            # counted by S2 rather than silently dropped.
            opened = None
        elif roll < 0.015:
            # Invalid source data: excluded and counted, never clamped.
            opened = future
        if random.random() < 0.02:
            active = None
        batch.append(
            {
                "sys_id": f"req{index:029d}",
                "number": f"RITM{index:07d}",
                "assignment_group": random.choice(groups),
                "short_description": f"request {index}",
                # Never a business axis. Deliberately set to a constant so a
                # metric that mistakenly read it would be visibly wrong.
                "sys_updated_on": datetime(2025, 1, 1, tzinfo=UTC),
                "sys_created_on": opened,
                "state": state,
                "active": active,
                "priority": random.randint(1, 5),
                "urgency": random.randint(1, 3),
                "opened_at": opened,
            }
        )

    statement = text(
        "INSERT INTO sc_req_item (sys_id, number, assignment_group, short_description,"
        " sys_updated_on, sys_created_on, state, active, priority, urgency, opened_at)"
        " VALUES (:sys_id, :number, :assignment_group, :short_description, :sys_updated_on,"
        " :sys_created_on, :state, :active, :priority, :urgency, :opened_at)"
    )
    with engine.begin() as conn:
        for offset in range(0, len(batch), 5000):
            conn.execute(statement, batch[offset : offset + 5000])
        conn.execute(text("ANALYZE sc_req_item"))

    with engine.connect() as conn:
        loaded, opened_rows, open_rows = conn.execute(
            text(
                "SELECT count(*), count(opened_at),"
                " count(*) FILTER (WHERE active IS TRUE) FROM sc_req_item"
            )
        ).one()
    print(
        f"  loaded {loaded:,} rows, {opened_rows:,} with opened_at, {open_rows:,} currently open"
    )
    engine.dispose()


def measure(url: str, range_: TimeRange, show_plan: str | None) -> dict[str, dict]:
    """Run every endpoint, capture its SQL, and explain each statement."""
    engine = create_engine(url)
    captured: list[tuple[str, object]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        # `WITH` as well as `SELECT`: the snapshot endpoints are single CTE
        # statements, and filtering on SELECT alone silently measured them as
        # zero work while still reporting a whole-page total. That was a real
        # Phase 14 defect and this is where it is not repeated.
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            captured.append((statement, parameters))

    results: dict[str, dict] = {}
    for name, call in endpoints(range_):
        captured.clear()
        with Session(engine) as session:
            call(session)
        statements = list(captured)

        total = 0.0
        scans: set[str] = set()
        plans: list[str] = []
        with engine.connect() as conn:
            for statement, params in statements:
                explained = conn.exec_driver_sql(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + statement, params
                )
                plan = "\n".join(row[0] for row in explained)
                plans.append(plan)
                for line in plan.splitlines():
                    token = line.strip().removeprefix("->").strip()
                    for kind in SCAN_KINDS:
                        if token.startswith(kind):
                            scans.add(token.split(" (")[0].strip())
                    if "Execution Time:" in line:
                        total += float(line.split(":")[1].strip().split()[0])

        results[name] = {
            "statements": len(statements),
            "ms": total,
            "scans": sorted(scans),
        }
        if show_plan == name:
            print("\n".join(plans))

    engine.dispose()
    return results


def median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def spread(values: list[float]) -> str:
    """Individual runs, then the median. The runs are the evidence."""
    runs = ", ".join(f"{value:.1f}" for value in values)
    return f"[{runs}] median {median(values):.1f} ms"


def report(title: str, results: dict[str, dict]) -> float:
    print(f"\n{title}")
    grand = 0.0
    for name, data in results.items():
        grand += data["ms"]
        print(f"  /{name}: {data['statements']} statements, {data['ms']:.1f} ms")
        for scan in data["scans"]:
            print(f"      {scan}")
    print(f"  whole page: {grand:.1f} ms")
    return grand


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--database", default="cloudvision_request_perf")
    parser.add_argument(
        "--admin-url",
        default="postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/postgres",
    )
    parser.add_argument(
        "--compare-index",
        action="store_true",
        help="measure each candidate index independently, then drop it",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=5,
        # One run is not a measurement at these scales. Five is enough for a
        # median to mean something without making a 500k sweep unbearable.
        help="measurements per baseline and per candidate (default 5)",
    )
    parser.add_argument("--show-plan", help="print the full plans for one endpoint")
    parser.add_argument(
        "--keep", action="store_true", help="do not drop the database at the end"
    )
    args = parser.parse_args()

    guard(args.database)
    url = args.admin_url.rsplit("/", 1)[0] + "/" + args.database

    print(f"Building {args.database} with {args.rows:,} rows")
    recreate(args.admin_url, args.database)
    migrate(url)
    seed(url, args.rows)

    zone = ZoneInfo(TZ)
    range_ = TimeRange(
        start=datetime(2024, 6, 1, tzinfo=zone),
        end=datetime(2024, 9, 1, tzinfo=zone),
        timezone=TZ,
    )

    engine = create_engine(url)
    try:
        if not args.compare_index:
            for n in range(args.repeats):
                report(f"BASELINE (run {n + 1})", measure(url, range_, args.show_plan))
            return 0

        for key, (name, ddl) in CANDIDATES.items():
            target = CANDIDATE_TARGETS[key]
            print(f"\n{'=' * 70}\nCandidate {key}: {ddl}\n  target endpoint: /{target}")

            # A fresh baseline for *this* candidate, measured immediately
            # before it. Reusing one global baseline across A, B and C would
            # compare each against a different cache state and call the
            # difference an index effect.
            base_page: list[float] = []
            base_target: list[float] = []
            base_scans: list[str] = []
            for n in range(args.repeats):
                results = measure(url, range_, None)
                base_page.append(report(f"  baseline for {key} (run {n + 1})", results))
                base_target.append(results[target]["ms"])
                base_scans = results[target]["scans"]

            with engine.begin() as conn:
                conn.execute(text(ddl))
                conn.execute(text("ANALYZE sc_req_item"))
            try:
                cand_page: list[float] = []
                cand_target: list[float] = []
                cand_scans: list[str] = []
                for n in range(args.repeats):
                    results = measure(url, range_, args.show_plan)
                    cand_page.append(report(f"  with {key} (run {n + 1})", results))
                    cand_target.append(results[target]["ms"])
                    cand_scans = results[target]["scans"]

                used = any(name in scan for scan in cand_scans)
                delta = median(cand_target) - median(base_target)
                print(f"\n  Candidate {key} summary  (target /{target})")
                print(f"    baseline target : {spread(base_target)}")
                print(f"    candidate target: {spread(cand_target)}")
                print(f"    delta (median)  : {delta:+.1f} ms")
                print(f"    baseline page   : {spread(base_page)}")
                print(f"    candidate page  : {spread(cand_page)}")
                print(f"    index used by target plan: {'YES' if used else 'NO'}")
                # Both plans, so a reader can see whether the access path
                # actually changed - a candidate the planner ignores explains a
                # null result better than any timing does.
                print(f"    baseline target scans : {base_scans}")
                print(f"    candidate target scans: {cand_scans}")
            finally:
                # Dropped before the next candidate, so no measurement can
                # ever be attributed to the wrong index.
                with engine.begin() as conn:
                    conn.execute(text(f"DROP INDEX IF EXISTS {name}"))
                    conn.execute(text("ANALYZE sc_req_item"))

        print(
            "\n  An index here is a write cost on every ServiceNow upsert, forever.\n"
            "  Judge each difference against that, not against zero - and judge it\n"
            "  against the spread above, not against a single run."
        )
    finally:
        # No candidate index ever outlives the measurement, whatever happened.
        with engine.begin() as conn:
            for name, _ in CANDIDATES.values():
                conn.execute(text(f"DROP INDEX IF EXISTS {name}"))
        engine.dispose()
        if not args.keep:
            admin = create_engine(args.admin_url, isolation_level="AUTOCOMMIT")
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{args.database}"'))
            admin.dispose()
            print(f"\nDropped {args.database}.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
