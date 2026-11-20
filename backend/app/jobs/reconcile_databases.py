"""Compare an old and a new CloudVision database, every table, column and record (section 33).

    python -m app.jobs.reconcile_databases --old-env OLD_DATABASE_URL --new-env DATABASE_URL \\
        --run-dir .runtime/reconcile/run-1 --old-frozen-at 2026-10-19T17:10:18+00:00

The two connection strings are read from the *named environment variables*, never from the command
line, and are never printed. Both sides are read in read-only transactions; the tool writes only
into
``--run-dir``. It makes no request to ServiceNow and copies nothing between the databases.

``--resume`` continues a run whose inputs are unchanged (and refuses one whose inputs moved);
``--assume-same-instance`` lets legacy data with no recorded instance be compared with the new side.

Exit codes: ``0`` complete and no open finding; ``1`` complete with open findings; ``2``
incomplete or refused.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine

from app.core.paths import BACKEND_DIR, REPO_ROOT
from app.services.reconcile import engine, policy, report, run
from app.services.servicenow import registry

EXIT_CLEAN = 0
EXIT_OPEN = 1
EXIT_INCOMPLETE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.reconcile_databases",
        description="Read-only reconciliation of two CloudVision databases.",
    )
    parser.add_argument(
        "--old-env", required=True, help="Environment variable holding the old DSN."
    )
    parser.add_argument(
        "--new-env", required=True, help="Environment variable holding the new DSN."
    )
    parser.add_argument("--old-schema", default="public")
    parser.add_argument("--new-schema", default="public")
    parser.add_argument("--old-label", default="old")
    parser.add_argument("--new-label", default="new")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--policy", type=Path, default=None)
    parser.add_argument(
        "--tables", nargs="*", default=None, help="Only these tables (the run is then partial)."
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--assume-same-instance", action="store_true")
    parser.add_argument(
        "--old-frozen-at", default=None, help="ISO-8601: when the old side stopped changing."
    )
    parser.add_argument("--sample", type=int, default=5)
    parser.add_argument("--batch", type=int, default=500)
    return parser


def _dsn(variable: str) -> str:
    value = os.environ.get(variable)
    if not value:
        raise SystemExit(f"environment variable {variable} is not set")
    return value


def _contract_keys() -> dict[str, frozenset[str]]:
    """The keys the registry declares inside ``attributes``, by mirror table."""
    live = registry.get_registry()
    keys: dict[str, frozenset[str]] = {}
    for source in live.sources.values():
        names = frozenset(item.store_name for item in source.fields if item.is_attribute)
        if names:
            keys[source.table] = names
    return keys


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    frozen = None
    if args.old_frozen_at:
        frozen = datetime.fromisoformat(args.old_frozen_at)
        if frozen.tzinfo is None:
            raise SystemExit("--old-frozen-at needs a timezone")
        frozen = frozen.astimezone(UTC)
    pol = policy.load_policy(args.policy)
    options = {"options": "-c default_transaction_read_only=on"}
    old = engine.Side(
        "old",
        create_engine(_dsn(args.old_env), connect_args=options),
        args.old_schema,
        args.old_label,
    )
    new = engine.Side(
        "new",
        create_engine(_dsn(args.new_env), connect_args=options),
        args.new_schema,
        args.new_label,
    )
    try:
        manifest = run.run(
            old,
            new,
            pol,
            args.run_dir,
            source_roots=[BACKEND_DIR / "app"],
            only_tables=args.tables,
            resume=args.resume,
            assume_same_instance=args.assume_same_instance,
            old_frozen_at=frozen,
            sample_limit=args.sample,
            batch_rows=args.batch,
            contract_keys=_contract_keys(),
        )
    except (run.ResumeRefused, run.SameSideError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_INCOMPLETE
    text = report.build(manifest)
    (args.run_dir / "report.md").write_text(text, encoding="utf-8")
    open_findings = sum(
        count
        for item in manifest.tables.values()
        if item.get("status") == run.STATUS_DONE
        for key, count in item["result"]["classifications"].items()
        if key in engine.OPEN_CLASSES
    )
    print(
        f"run {manifest.run_id}: {'complete' if manifest.complete else 'INCOMPLETE'}, "
        f"{open_findings} open finding(s); report: {args.run_dir / 'report.md'}"
    )
    _ = REPO_ROOT
    if not manifest.complete:
        return EXIT_INCOMPLETE
    return EXIT_OPEN if open_findings else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
