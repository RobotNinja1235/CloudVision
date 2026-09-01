"""Run the controlled ChangeForge cutover.

Usage::

    python -m app.jobs.changeforge_cutover --dry-run
    python -m app.jobs.changeforge_cutover --confirm

The cutover is destructive and irreversible in one direction: it removes local
Change rows outside the fixed one-year baseline, resets every derived value to
NULL, and demotes every legacy classification. It therefore refuses to do
anything without ``--confirm``, and refuses to start at all if another
ServiceNow cycle holds the global sync lock.

The shape of a run::

    acquire the global SERVICENOW_SYNC_LOCK_KEY   (or stop, and retry later)
      persist state IN_PROGRESS, freeze the window
        stage: retire legacy classifications
        stage: reset baseline db_* to NULL        (once, ever)
        stage: remove out-of-baseline Changes     (batched)
        verify invariants
      persist state COMPLETED
    release the lock

Every stage commits on its own and records itself. An interrupted run leaves
``IN_PROGRESS`` behind, which fences the scheduler until someone resumes it -
and a resume skips whatever is already durably recorded, so the one-time reset
cannot run twice.

What this job does **not** do: it does not migrate the schema, which is
``0013_changeforge_change_contract``'s work and must already be applied; it
does not call ServiceNow; and it does not re-embed the search corpus, which is
the existing reconciliation job's work and runs after ``COMPLETED``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine
from app.models.changeforge import (
    STAGE_BASELINE_RESET,
    STAGE_LEGACY_CLASSIFICATIONS_RETIRED,
    STAGE_MAINTENANCE_ENTERED,
    STAGE_OUT_OF_BASELINE_REMOVED,
)
from app.services.changeforge import cutover, population

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_CONTENDED = 3
EXIT_FAILED = 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.changeforge_cutover",
        description="Run the controlled ChangeForge maintenance cutover.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what the cutover would do. Writes nothing, takes no lock.",
    )
    group.add_argument(
        "--confirm",
        action="store_true",
        help="Actually run the cutover. Destructive.",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=population.DELETE_BATCH,
        help="Rows removed per cleanup statement.",
    )
    return parser


def _dry_run(session: Session) -> int:
    """Report the current state and what a real run would remove.

    Takes no lock, because it writes nothing and blocking a diagnostic behind
    a running cycle would make it unavailable exactly when it is wanted.
    """
    state = cutover.current_state(session)
    row = cutover.load_state(session)
    stages = sorted(cutover.completed_stages(row))
    print(f"state: {state}")
    print(f"completed stages: {', '.join(stages) if stages else '(none)'}")

    if row.baseline_cutoff_at is None:
        moment = cutover.utc_now()
        print(f"cutover_at would be: {moment.isoformat()}")
        print(f"baseline_cutoff_at would be: {(moment - cutover.BASELINE_WINDOW).isoformat()}")
        cutoff = moment - cutover.BASELINE_WINDOW
    else:
        print(f"cutover_at: {row.cutover_at.isoformat() if row.cutover_at else '(unset)'}")
        print(f"baseline_cutoff_at: {row.baseline_cutoff_at.isoformat()}")
        cutoff = row.baseline_cutoff_at

    invariants = population.baseline_invariants(session, cutoff)
    for name, value in invariants.items():
        print(f"{name}: {value}")
    return EXIT_OK


def run(session_factory: sessionmaker[Session], *, batch: int) -> int:
    """Execute the cutover under the global lock, stage by stage."""
    engine = get_engine()
    try:
        with cutover.maintenance_lock(engine):
            with session_factory() as session:
                window = cutover.begin(session)
                cutover.record_stage(session, STAGE_MAINTENANCE_ENTERED)
                session.commit()
                row = cutover.load_state(session)

            # Legacy classifications first. Until they are demoted, a retained
            # baseline Change still carries a *current* classification, and the
            # reset below would leave the column NULL while the metadata went
            # on claiming an answer for it.
            if not cutover.stage_done(row, STAGE_LEGACY_CLASSIFICATIONS_RETIRED):
                with session_factory() as session:
                    demoted = population.retire_legacy_classifications(session)
                    cutover.record_stage(
                        session, STAGE_LEGACY_CLASSIFICATIONS_RETIRED, demoted=demoted
                    )
                    session.commit()
                    logger.info(
                        "changeforge_legacy_classifications_retired",
                        extra={"component": "changeforge_cutover", "demoted": demoted},
                    )

            # The one-time reset. Guarded by the persisted stage rather than by
            # inspecting the data: after live derivation begins, "db_* is
            # populated" no longer distinguishes "already reset" from "never
            # reset", and re-running it would wipe post-cutover values.
            if not cutover.stage_done(row, STAGE_BASELINE_RESET):
                with session_factory() as session:
                    reset = population.reset_baseline_derived(session)
                    cutover.record_stage(session, STAGE_BASELINE_RESET, rows=reset)
                    session.commit()
                    logger.info(
                        "changeforge_baseline_reset",
                        extra={"component": "changeforge_cutover", "rows": reset},
                    )

            if not cutover.stage_done(row, STAGE_OUT_OF_BASELINE_REMOVED):
                with session_factory() as session:
                    counts = population.remove_all_out_of_baseline(
                        session, window.baseline_cutoff_at, batch=batch
                    )
                    cutover.record_stage(session, STAGE_OUT_OF_BASELINE_REMOVED, **counts.__dict__)
                    session.commit()
                    logger.info(
                        "changeforge_population_cleanup_complete",
                        extra={"component": "changeforge_cutover", **counts.__dict__},
                    )

            with session_factory() as session:
                invariants = population.baseline_invariants(session, window.baseline_cutoff_at)
                failed = {name: value for name, value in invariants.items() if value}
                if failed:
                    # COMPLETED is a claim that the population is coherent. A
                    # cutover that cannot prove it stays IN_PROGRESS, which
                    # keeps the scheduler fenced rather than letting normal
                    # writes into a half-cut-over population.
                    logger.error(
                        "changeforge_cutover_invariants_failed",
                        extra={"component": "changeforge_cutover", **failed},
                    )
                    for name, value in failed.items():
                        print(f"FAILED invariant {name}: {value}", file=sys.stderr)
                    return EXIT_FAILED

                cutover.complete(session)
                session.commit()
    except cutover.CutoverContentionError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CONTENDED
    except cutover.CutoverStateError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED

    print("ChangeForge cutover COMPLETED.")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging()
    args = build_parser().parse_args(argv)
    session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)

    if args.dry_run:
        with session_factory() as session:
            return _dry_run(session)
    return run(session_factory, batch=args.batch)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
