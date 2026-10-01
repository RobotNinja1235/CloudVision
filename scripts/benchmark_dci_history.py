"""Timing and query-plan evidence for the DCI read model at a chosen volume.

Development only. It exists so the volume figures in
`docs/phases/19/PHASE_19_IMPLEMENTATION_NOTES.md` §9 can be *repeated* rather
than believed, and re-run at the company's real circuit count before anyone
chooses rollups, an index or a retention period.

It loads a synthetic inventory - `--circuits` circuits over five site pairs,
one observation per circuit every five minutes for `--days` days - and then
runs **the production read functions** (`app.services.dci.read`): topology,
pair detail and history at several ranges. Everything happens inside ONE
transaction that is rolled back at the end, so nothing is left behind and no
migration or index is created.

What the numbers are, and are not:

* **Warm cache.** The data was just written, so it is largely in shared
  buffers. The first run of each read is reported separately from the median of
  the rest; neither is a cold-disk figure.
* **One client.** No concurrent load is simulated.
* **Distributions, not one figure.** `--repeats` runs per read, all printed.

Safety: the target database name must contain "test", "perf", "scratch" or
"bench", and the script refuses anything else. It deletes the DCI rows *inside
its own transaction* to start from a known state, and rolls that back too.

Usage (from the repository root, with the backend virtualenv's Python):

    python scripts/benchmark_dci_history.py --circuits 200 --days 93
    python scripts/benchmark_dci_history.py --circuits 20 --days 93 --show-plan

The URL comes from `--database-url` or `TEST_DATABASE_URL`.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import Connection, bindparam, create_engine, make_url, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.schemas.time_range import TimeRange  # noqa: E402
from app.services.dci import identity, read  # noqa: E402

ZONE = "Asia/Jerusalem"
SITES = ("s1", "s2", "s3", "s4")
PAIRS = (("s1", "s2"), ("s1", "s3"), ("s1", "s4"), ("s2", "s3"), ("s2", "s4"))
PLAN_LINES = ("Execution Time", "Planning Time", "Sort Method", "Scan", "WindowAgg", "Aggregate")


def guard(url: str) -> None:
    database = make_url(url).database or ""
    if not any(token in database.lower() for token in ("test", "perf", "scratch", "bench")):
        raise SystemExit(
            f"refusing to use {database!r}: the name must contain test, perf, scratch or bench"
        )


def load(connection: Connection, *, circuits: int, days: int, end: datetime) -> int:
    """The synthetic inventory. Mostly UP; each circuit DOWN for an hour a week."""
    for table in ("dci_observations", "dci_links", "dci_sites"):
        connection.execute(text(f"DELETE FROM {table}"))
    connection.execute(text("DELETE FROM sync_state WHERE source_name = 'grafana'"))
    site_ids = {
        key: connection.execute(
            text("INSERT INTO dci_sites (site_key, display_name) VALUES (:k, :k) RETURNING id"),
            {"k": key},
        ).scalar_one()
        for key in SITES
    }
    per_pair = max(1, circuits // len(PAIRS))
    for a, b in PAIRS:
        for n in range(per_pair):
            line = f"L{n:04d}"
            connection.execute(
                text(
                    "INSERT INTO dci_links (link_key, site_a_id, site_b_id, link_type, "
                    "display_name, metadata) VALUES (:key, :a, :b, :t, :line, "
                    "'{\"missing_runs\": 0}')"
                ),
                {
                    "key": identity.link_key(a, b, line),
                    "a": site_ids[a],
                    "b": site_ids[b],
                    "t": "data" if n % 2 == 0 else "OOB",
                    "line": line,
                },
            )
    polls = days * 288
    connection.execute(
        text(
            """
            INSERT INTO dci_observations (dci_link_id, observed_at, status, source_name, metadata)
            SELECT l.id, :start + i * interval '5 minutes',
                   CASE WHEN (i + l.id * 97) % 2016 < 12 THEN 'down' ELSE 'up' END,
                   'grafana', '{}'::jsonb
            FROM dci_links l CROSS JOIN generate_series(0, :last) AS i
            """
        ),
        {"start": end - timedelta(minutes=5 * polls), "last": polls - 1},
    )
    connection.execute(text("ANALYZE dci_observations"))
    connection.execute(
        text(
            "INSERT INTO sync_state (source_name, source_table, last_successful_watermark) "
            "VALUES ('grafana', 'dci', :at)"
        ),
        {"at": end - timedelta(minutes=5)},
    )
    return int(connection.execute(text("SELECT count(*) FROM dci_observations")).scalar_one())


def measure(label: str, action: Callable[[], Any], repeats: int) -> Any:
    runs: list[float] = []
    result = None
    for _ in range(repeats):
        started = time.perf_counter()
        result = action()
        runs.append((time.perf_counter() - started) * 1000)
    rest = runs[1:] or runs
    print(
        f"{label:<44} first {runs[0]:9.1f} ms   median of rest {statistics.median(rest):9.1f} ms"
        f"   runs {', '.join(f'{run:.0f}' for run in runs)}"
    )
    return result


def show_plans(connection: Connection, span: TimeRange, link_ids: list[int]) -> None:
    lookback = span.start_utc - timedelta(seconds=900)
    for name, statement, params in (
        (
            "bucket counts",
            read._DAILY_COUNTS,
            {"lookback": lookback, "start": span.start_utc, "end": span.end_utc, "zone": ZONE},
        ),
        (
            "outage events",
            read._EVENTS,
            {
                "lookback": lookback,
                "start": span.start_utc,
                "end": span.end_utc,
                "gap": 900,
                "cap": read.MAX_EVENTS + 1,
            },
        ),
    ):
        explain = text("EXPLAIN (ANALYZE, BUFFERS) " + statement.text).bindparams(
            bindparam("ids", expanding=True)
        )
        print(f"--- plan: {name}")
        for (line,) in connection.execute(explain, {"ids": link_ids, **params}).all():
            if any(token in line for token in PLAN_LINES):
                print("   ", line[:160])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", default=os.environ.get("TEST_DATABASE_URL"))
    parser.add_argument("--circuits", type=int, default=200)
    parser.add_argument("--days", type=int, default=93)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--show-plan", action="store_true")
    args = parser.parse_args(argv)
    if not args.database_url:
        raise SystemExit("pass --database-url or set TEST_DATABASE_URL")
    guard(args.database_url)

    end = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)
    engine = create_engine(args.database_url)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("SET LOCAL statement_timeout = '30min'"))
            version = connection.execute(text("SHOW server_version")).scalar_one()
            work_mem = connection.execute(text("SHOW work_mem")).scalar_one()
            shared = connection.execute(text("SHOW shared_buffers")).scalar_one()
            started = time.perf_counter()
            rows = load(connection, circuits=args.circuits, days=args.days, end=end)
            print(
                f"PostgreSQL {version}; work_mem {work_mem}; shared_buffers {shared}\n"
                f"loaded {rows:,} observations ({args.circuits} circuits x {args.days} days)"
                f" in {time.perf_counter() - started:.1f} s - warm cache, one client\n"
            )
            session = Session(bind=connection)
            pair = identity.pair_id(*PAIRS[0])
            measure(
                "topology",
                lambda: read.topology(
                    session, now=end, freshness_seconds=900, expected_site_count=4, configured=True
                ),
                args.repeats,
            )
            measure(
                "pair detail (one pair, full history)",
                lambda: read.pair_detail(
                    session,
                    pair,
                    now=end,
                    freshness_seconds=900,
                    expected_site_count=4,
                    configured=True,
                ),
                args.repeats,
            )
            longest = None
            for days, scope in ((3, None), (30, None), (args.days, None), (args.days, pair)):
                if days > args.days or days > read.MAX_HISTORY_DAYS:
                    continue
                span = TimeRange(start=end - timedelta(days=days), end=end, timezone=ZONE)
                label = f"history {days}d, {'one pair' if scope else 'all circuits'}"
                result = measure(
                    label,
                    lambda span=span, scope=scope: read.history(
                        session, span, pair=scope, freshness_seconds=900
                    ),
                    args.repeats,
                )
                print(
                    f"{'':<44} {result.bucket} buckets={len(result.series)} "
                    f"outages={len(result.outages)} truncated={result.outages_truncated}"
                )
                if scope is None:
                    longest = span
            if args.show_plan and longest is not None:
                link_ids = [
                    row[0] for row in connection.execute(text("SELECT id FROM dci_links")).all()
                ]
                show_plans(connection, longest, link_ids)
        finally:
            transaction.rollback()
            print("\nrolled back - nothing was committed")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
