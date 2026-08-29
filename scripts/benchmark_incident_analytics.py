"""Query-plan evidence for the Incident dashboard.

Development only. This exists so the `resolved_at` index decision in
`docs/phases/14/PHASE_14_IMPLEMENTATION.md` §28-29 can be *repeated* rather
than believed: an independent reviewer runs this and sees the same plans, or
sees different ones and says so.

Same shape as `benchmark_change_analytics.py`, against the incident table. It
builds a disposable database, migrates it to head, loads a synthetic corpus,
then runs **the six real service functions** and captures the SQL off the
SQLAlchemy engine before explaining it — so what is measured is the SQL that
ships, not a hand-written approximation.

Safety. The target database name must contain "perf", "scratch" or "bench",
and the script creates and drops it itself. It will not run against
`cloudvision`, and it adds no migration: the candidate index is created
directly and dropped in a `finally` block, so `alembic/` is untouched either
way.

Usage:

    python scripts/benchmark_incident_analytics.py --rows 500000 --compare-index
    python scripts/benchmark_incident_analytics.py --rows 5000 --show-plan summary
"""

from __future__ import annotations

import argparse
import os
import random
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from app.schemas.time_range import TimeRange
from app.services.analytics import incident_activity as ia
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

#: The index the decision is about. Created and dropped by this script only.
CANDIDATE_INDEX = "ix_benchmark_incident_resolved_at"
CANDIDATE_SQL = f"CREATE INDEX {CANDIDATE_INDEX} ON incident (resolved_at)"

TZ = "Asia/Jerusalem"

SCAN_KINDS = (
    "Seq Scan on",
    "Parallel Seq Scan on",
    "Index Scan using",
    "Index Only Scan using",
    "Bitmap Heap Scan on",
    "Bitmap Index Scan on",
)


def endpoints(range_: TimeRange):
    """The six endpoints, as the calls the routes actually make."""
    return [
        ("summary", lambda s: ia.summary(s, range_)),
        ("by-team", lambda s: ia.opened_by_team(s, range_)),
        ("by-priority", lambda s: ia.opened_by_priority(s, range_)),
        ("trend", lambda s: ia.opened_resolved_trend(s, range_)),
        ("open", lambda s: ia.open_by_state(s)),
        ("open/oldest", lambda s: ia.oldest_open(s, limit=10)),
    ]


def guard(database: str) -> None:
    """Refuse anything that is not obviously disposable."""
    if not any(token in database.lower() for token in ("perf", "scratch", "bench")):
        raise SystemExit(
            f"refusing to use {database!r}: name a disposable database "
            "containing 'perf', 'scratch' or 'bench'"
        )


def recreate(admin_url: str, database: str) -> None:
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        conn.execute(text(f'CREATE DATABASE "{database}"'))
    engine.dispose()


def migrate(url: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": url},
        check=True,
        capture_output=True,
    )


def seed(url: str, rows: int, seed_value: int = 14) -> None:
    """Load a corpus shaped like the real one.

    Three properties matter for the plans: half the rows are resolved (so the
    resolved-axis filter is selective rather than a no-op), groups outnumber
    teams, and a small share carries the invalid intervals the contributor rule
    has to exclude - the planner sees the same predicate shape either way.
    """
    random.seed(seed_value)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE incident CASCADE"))

    groups = [f"grp{index:04d}" for index in range(120)]
    states_open = [1, 2, 3]
    base = datetime(2024, 1, 1, tzinfo=UTC)
    batch: list[dict[str, object]] = []

    for index in range(rows):
        opened = base + timedelta(minutes=random.randint(0, 60 * 24 * 700))
        resolved: datetime | None = None
        active = True
        state = random.choice(states_open)
        if random.random() > 0.5:
            active = False
            state = 7
            resolved = opened + timedelta(minutes=random.randint(5, 60 * 24 * 30))
            # A small share of impossible intervals, so the contributor rule is
            # exercised at scale rather than only in unit tests.
            if random.random() < 0.02:
                resolved = opened - timedelta(minutes=random.randint(1, 600))
        batch.append(
            {
                "sys_id": f"inc{index:029d}",
                "number": f"INC{index:08d}",
                "assignment_group": random.choice(groups),
                "short_description": f"ticket {index}",
                "sys_updated_on": opened,
                "sys_created_on": opened,
                "state": state,
                "active": active,
                "priority": random.randint(1, 5),
                "opened_at": opened,
                "resolved_at": resolved,
            }
        )

    statement = text(
        "INSERT INTO incident (sys_id, number, assignment_group, short_description,"
        " sys_updated_on, sys_created_on, state, active, priority, opened_at, resolved_at)"
        " VALUES (:sys_id, :number, :assignment_group, :short_description, :sys_updated_on,"
        " :sys_created_on, :state, :active, :priority, :opened_at, :resolved_at)"
    )
    with engine.begin() as conn:
        for offset in range(0, len(batch), 5000):
            conn.execute(statement, batch[offset : offset + 5000])
        conn.execute(text("ANALYZE incident"))

    with engine.connect() as conn:
        loaded, resolved_rows = conn.execute(
            text("SELECT count(*), count(resolved_at) FROM incident")
        ).one()
    print(f"  loaded {loaded:,} rows, {resolved_rows:,} with a resolution timestamp")
    engine.dispose()


def measure(url: str, range_: TimeRange, show_plan: str | None) -> dict[str, dict]:
    """Run every endpoint, capture its SQL, and explain each statement."""
    engine = create_engine(url)
    captured: list[tuple[str, object]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        # `WITH` as well as `SELECT`: the snapshot endpoints are single CTE
        # statements, and filtering on SELECT alone silently measured them as
        # zero work while still reporting a whole-page total.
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

        results[name] = {"statements": len(statements), "ms": total, "scans": sorted(scans)}
        if show_plan == name:
            print("\n".join(plans))

    engine.dispose()
    return results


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
    parser.add_argument("--database", default="cloudvision_incident_perf")
    parser.add_argument(
        "--admin-url",
        default="postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/postgres",
    )
    parser.add_argument(
        "--compare-index",
        action="store_true",
        help="measure again with a candidate index on resolved_at, then drop it",
    )
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--show-plan", help="print the full plans for one endpoint")
    parser.add_argument("--keep", action="store_true", help="do not drop the database at the end")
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
        without = [
            report(
                f"WITHOUT the candidate index (run {n + 1})", measure(url, range_, args.show_plan)
            )
            for n in range(args.repeats)
        ]

        if args.compare_index:
            with engine.begin() as conn:
                conn.execute(text(CANDIDATE_SQL))
                conn.execute(text("ANALYZE incident"))
            with_index = [
                report(
                    f"WITH the candidate index (run {n + 1})", measure(url, range_, args.show_plan)
                )
                for n in range(args.repeats)
            ]
            print("\nSummary")
            print(f"  without index: {min(without):.1f}-{max(without):.1f} ms")
            print(f"  with index:    {min(with_index):.1f}-{max(with_index):.1f} ms")
            print(
                "\n  An index here is a write cost on every ServiceNow upsert, forever.\n"
                "  Judge the difference against that, not against zero."
            )
    finally:
        # The candidate index never outlives the measurement, whatever happened.
        with engine.begin() as conn:
            conn.execute(text(f"DROP INDEX IF EXISTS {CANDIDATE_INDEX}"))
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
