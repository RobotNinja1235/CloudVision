"""Recompute change timing metrics from already-recorded state history.

    python -m app.jobs.rebuild_change_timing_metrics --dry-run
    python -m app.jobs.rebuild_change_timing_metrics --confirm

Local PostgreSQL only. This command never contacts ServiceNow, never creates
a sync run, and never touches a watermark - a rebuild is not a
synchronisation, and recording it as one would corrupt the meaning of both.

It exists because transition history can predate the timing code: rows
recorded by Phase 05 before Phase 06 existed have no derived values, and the
incremental sync only projects changes it sees again. It uses the same
:class:`~app.services.change_timing.service.ChangeTimingService` as the sync,
so a rebuilt value and a synced value cannot disagree.

**What it cannot do.** It only replays transitions CloudVision actually
observed. The historical import brought in a year of change rows with no
history at all, and no amount of rebuilding invents their past transitions -
those changes keep NULL timing until they move again. The single exception is
the documented planned-start fallback for an observed Closed transition.

Exit codes:

==  ============================================================
0   completed successfully
1   the rebuild failed
2   confirmation missing - nothing was read or written
==  ============================================================
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_session_factory
from app.services.change_timing import repository
from app.services.change_timing.exceptions import ChangeTimingError
from app.services.change_timing.semantics import resolve_change_state_semantics
from app.services.change_timing.service import ChangeTimingService, ProjectionOutcome
from app.services.change_timing.types import REASON_NO_OBSERVED_HISTORY
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.source_schema import load_resolved_schema

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2

DEFAULT_BATCH_SIZE = 500

NOT_CONFIRMED_MESSAGE = """\
Rebuilding change timing metrics rewrites CloudVision-derived columns.

It reads local PostgreSQL only - ServiceNow is never contacted, and no
watermark or sync run is touched.

Re-run with --confirm to proceed, or --dry-run to see what would change.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.rebuild_change_timing_metrics",
        description="Recompute change timing metrics from recorded state history "
        "(local PostgreSQL only).",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to write. Without it nothing is read or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would change without writing anything.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        metavar="N",
        help=f"Changes per batch. Defaults to {DEFAULT_BATCH_SIZE}.",
    )
    return parser


def rebuild(
    session_factory: sessionmaker[Session],
    service: ChangeTimingService,
    *,
    dry_run: bool,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> ProjectionOutcome:
    """Project every change, one bounded keyset batch at a time.

    Batched rather than loaded whole: the change table grows without limit,
    and a rebuild that needs the entire table in memory stops being runnable
    exactly when it is most needed.
    """
    total = ProjectionOutcome()
    cursor: str | None = None

    while True:
        with session_factory() as session:
            sys_ids = repository.iter_change_batches(session, batch_size=batch_size, after=cursor)
            if not sys_ids:
                return total

            total = total + service.project(session, sys_ids, dry_run=dry_run)
            if dry_run:
                # Nothing was written, but a stray flush could still emit
                # SQL; rolling back makes "writes nothing" unconditional.
                session.rollback()
            else:
                session.commit()
            cursor = sys_ids[-1]


def print_summary(outcome: ProjectionOutcome, *, dry_run: bool) -> None:
    """Operator-facing summary. Prints identifiers and counters only."""
    heading = (
        "Change timing rebuild - DRY RUN (nothing was written)"
        if dry_run
        else "Change timing rebuild completed"
    )
    print(heading)
    print()
    print(f"scanned: {outcome.scanned}")
    print()
    # Two independent dimensions. A row can be `unchanged` and
    # `not_computable` at the same time - and for the historical import,
    # every row is.
    print("Persistence (did the database move):")
    print(f"  changed:              {outcome.changed}")
    print(f"  unchanged:            {outcome.unchanged}")
    print()
    print("Projection status (could the timing be derived):")
    print(f"  computable:           {outcome.computable}")
    print(f"  not_computable:       {outcome.not_computable}")
    print(f"  invalid:              {outcome.invalid}")

    if outcome.reasons:
        print()
        print("Status reasons:")
        for reason, total in sorted(outcome.reasons.items(), key=lambda item: -item[1]):
            print(f"  {reason:36} {total}")

    print()
    print("ServiceNow requests: 0 (this command never contacts the source)")

    if outcome.reasons.get(REASON_NO_OBSERVED_HISTORY):
        print()
        print(
            f"{outcome.reasons[REASON_NO_OBSERVED_HISTORY]} change(s) have no observed "
            "state transitions, so NULL is the correct"
        )
        print("result for them. The historical import is a snapshot; only changes that")
        print("move while CloudVision is watching gain derivable timing.")

    if outcome.warnings:
        print()
        print("Anomalies (stable identifiers and reason codes only):")
        for change_sys_id, reason in outcome.warnings[:20]:
            print(f"  {change_sys_id}  {reason}")
        if len(outcome.warnings) > 20:
            print(f"  ... and {len(outcome.warnings) - 20} more")

    if outcome.changed and not dry_run:
        print()
        print("Re-running now reports changed: 0 - the projection is deterministic.")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    batch_size = DEFAULT_BATCH_SIZE if args.batch_size is None else args.batch_size
    if batch_size < 1:
        print("--batch-size must be at least 1", file=sys.stderr)
        return EXIT_FAILED

    try:
        # Only the resolved mapping is loaded - no client, no credentials.
        schema = load_resolved_schema()
        semantics = resolve_change_state_semantics(schema.table(LogicalDataset.CHANGES))
    except (ServiceNowConfigurationError, ChangeTimingError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILED

    logger.info(
        "change_timing_rebuild_started",
        extra={
            "component": "change_timing_rebuild",
            "dry_run": args.dry_run,
            "batch_size": batch_size,
            "implement_state": semantics.implement,
            "closed_state": semantics.closed,
        },
    )

    try:
        outcome = rebuild(
            get_session_factory(),
            ChangeTimingService(semantics),
            dry_run=args.dry_run,
            batch_size=batch_size,
        )
    except ChangeTimingError as exc:
        print(f"Rebuild failed: {exc}", file=sys.stderr)
        return EXIT_FAILED

    print_summary(outcome, dry_run=args.dry_run)
    logger.info(
        "change_timing_rebuild_finished",
        extra={
            "component": "change_timing_rebuild",
            "dry_run": args.dry_run,
            "scanned": outcome.scanned,
            "changed": outcome.changed,
            "unchanged": outcome.unchanged,
            "computable": outcome.computable,
            "not_computable": outcome.not_computable,
            "invalid": outcome.invalid,
        },
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
