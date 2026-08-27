"""Query-plan evidence for the Change Activity dashboard.

Development only. This exists so the "no index on ``date_end_actual_db``"
decision in ``docs/phases/13/PHASE_13_IMPLEMENTATION.md`` §25 can be *repeated*
rather than believed: an independent reviewer runs this and sees the same
plans, or sees different ones and says so.

What it does:

1. builds a disposable database, migrates it to head, and loads a synthetic
   change corpus of a requested size;
2. runs the six real service functions, capturing the SQL they actually issue
   off the SQLAlchemy engine - not hand-written approximations of it;
3. re-runs each captured statement under ``EXPLAIN (ANALYZE, BUFFERS)``;
4. optionally repeats the whole measurement with a candidate index on
   ``date_end_actual_db`` present, and drops it again.

Why synthetic data: the development corpus is 75 rows with no execution ends.
PostgreSQL sequentially scans anything that small no matter what indexes
exist, so a plan captured there answers a different question from the one
being asked.

Safety. The target database name must contain "perf" or "scratch", and the
script creates and drops it itself. It will not run against ``cloudvision``,
and it adds no migration - the candidate index is created directly and dropped
in a ``finally`` block, so ``alembic/`` is untouched either way.

Usage:

    python scripts/benchmark_change_analytics.py --rows 500000 --compare-index
    python scripts/benchmark_change_analytics.py --rows 5000 --show-plan by-team
"""

from __future__ import annotations

import argparse
import random
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from app.schemas.time_range import TimeRange
from app.services.analytics import change_activity as ca
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

#: The index the decision is about. Created and dropped by this script only.
CANDIDATE_INDEX = "ix_benchmark_date_end_actual_db"
CANDIDATE_SQL = f"CREATE INDEX {CANDIDATE_INDEX} ON change_request (date_end_actual_db)"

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
        ("summary", lambda s: ca.summary(s, range_)),
        ("by-team", lambda s: ca.team_metrics(s, range_)),
        ("by-type", lambda s: ca.type_counts(s, range_)),
        ("volume", lambda s: ca.volume_by_team(s, range_)),
        ("trend", lambda s: ca.type_trend(s, range_)),
        ("longest-delayed", lambda s: ca.longest_delayed(s, range_, limit=10)),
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
        env={**__import__("os").environ, "DATABASE_URL": url},
        check=True,
        capture_output=True,
    )


def seed(url: str, rows: int, seed_value: int = 13) -> None:
    """Load a corpus shaped like the real one.

    Three properties matter for the plans: a quarter of records never finish
    (so the execution-axis filter is selective rather than a no-op), groups
    outnumber teams, and the derived Phase 06 columns are populated - the
    aggregates read them, and an all-NULL column would change the plan.
    """
    random.seed(seed_value)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE change_request CASCADE"))
        types = [
            row[0] for row in conn.execute(text("SELECT key FROM change_type_values ORDER BY 1"))
        ] + [None]

    groups = [f"grp{index:04d}" for index in range(120)]
    base = datetime(2024, 1, 1, tzinfo=UTC)
    batch: list[dict[str, object]] = []

    for index in range(rows):
        start = base + timedelta(minutes=random.randint(0, 60 * 24 * 700))
        planned = timedelta(hours=random.choice([1, 2, 4, 8, 24]))
        end = start + planned
        record: dict[str, object] = {
            "sys_id": f"sys{index:08d}",
            "number": f"CHG{index:08d}",
            "assignment_group": random.choice(groups),
            "start_date": start,
            "end_date": end,
            "short_description": f"change {index}",
            "sys_updated_on": start,
            "change_type_db": random.choice(types),
            "date_start_actual_db": None,
            "date_end_actual_db": None,
            "duration_actual_db": None,
            "duration_delay_db": None,
            "unused_percent_actual_db": None,
            "exceeded_percent_actual_db": None,
        }
        if random.random() > 0.25:
            actual_start = start + timedelta(minutes=random.randint(-60, 180))
            actual_end = end + timedelta(minutes=random.randint(-120, 600))
            if actual_end < actual_start:
                actual_end = actual_start + timedelta(minutes=random.randint(5, 120))
            duration = actual_end - actual_start
            used = duration.total_seconds() / planned.total_seconds()
            record.update(
                date_start_actual_db=actual_start,
                date_end_actual_db=actual_end,
                duration_actual_db=duration,
                duration_delay_db=max(actual_end - end, timedelta(0)),
                unused_percent_actual_db=round(max(0.0, 1 - used) * 100, 3),
                exceeded_percent_actual_db=round(max(0.0, used - 1) * 100, 3),
            )
        batch.append(record)

    statement = text(
        "INSERT INTO change_request (sys_id, number, assignment_group, start_date,"
        " end_date, short_description, sys_updated_on, change_type_db,"
        " date_start_actual_db, date_end_actual_db, duration_actual_db,"
        " duration_delay_db, unused_percent_actual_db, exceeded_percent_actual_db)"
        " VALUES (:sys_id, :number, :assignment_group, :start_date, :end_date,"
        " :short_description, :sys_updated_on, :change_type_db, :date_start_actual_db,"
        " :date_end_actual_db, :duration_actual_db, :duration_delay_db,"
        " :unused_percent_actual_db, :exceeded_percent_actual_db)"
    )
    with engine.begin() as conn:
        for offset in range(0, len(batch), 5000):
            conn.execute(statement, batch[offset : offset + 5000])
        conn.execute(text("ANALYZE change_request"))

    with engine.connect() as conn:
        loaded, finished = conn.execute(
            text("SELECT count(*), count(date_end_actual_db) FROM change_request")
        ).one()
    print(f"  loaded {loaded:,} rows, {finished:,} with an execution end")
    engine.dispose()


def measure(url: str, range_: TimeRange, show_plan: str | None) -> dict[str, dict]:
    """Run every endpoint, capture its SQL, and explain each statement."""
    engine = create_engine(url)
    captured: list[tuple[str, object]] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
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
    parser.add_argument("--database", default="cloudvision_perf")
    parser.add_argument(
        "--admin-url",
        default="postgresql+psycopg://cloudvision:local-development-only@127.0.0.1:5433/postgres",
    )
    parser.add_argument(
        "--compare-index",
        action="store_true",
        help="measure again with a candidate index on date_end_actual_db, then drop it",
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
                f"WITHOUT the candidate index (run {n + 1})",
                measure(url, range_, args.show_plan),
            )
            for n in range(args.repeats)
        ]

        if args.compare_index:
            with engine.begin() as conn:
                conn.execute(text(CANDIDATE_SQL))
                conn.execute(text("ANALYZE change_request"))
            with_index = [
                report(
                    f"WITH the candidate index (run {n + 1})",
                    measure(url, range_, args.show_plan),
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
            recreate_engine = create_engine(args.admin_url, isolation_level="AUTOCOMMIT")
            with recreate_engine.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{args.database}"'))
            recreate_engine.dispose()
            print(f"\nDropped {args.database}.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
