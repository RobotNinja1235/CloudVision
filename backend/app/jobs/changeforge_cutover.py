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
        stage: verify the ChangeForge schema is present
        stage: synchronize the authoritative one-year population
        stage: remove Changes outside the frozen window   (batched)
        stage: reset baseline db_* to NULL        (once, ever)
        stage: retire legacy classifications
        verify the population is exactly the frozen window
        stage: rebuild and activate the Change search generation
        verify invariants
      persist state COMPLETED   (refused unless every declared stage landed)
    release the lock

Every stage commits on its own and records itself. An interrupted run leaves
``IN_PROGRESS`` behind, which fences the scheduler until someone resumes it -
and a resume skips whatever is already durably recorded, so the one-time reset
cannot run twice.

**COMPLETED is enforced, not merely intended.** ``cutover.complete`` reads the
declared stage list and refuses to leave ``IN_PROGRESS`` while any member is
unrecorded, so the guarantee holds for every caller rather than for this one.

**COMPLETED depends on every stage.** Two of them were originally left out, on
the reasoning that each already had a job of its own that an operator could run
afterwards. That reasoning was wrong in the same way both times: it made the
cutover able to declare a baseline authoritative without having fetched it, and
able to declare itself finished while search still answered from a generation
containing removed Changes and removed fields. A cutover that cannot do these
stages does not finish - it stays ``IN_PROGRESS``, which keeps normal writers
fenced, and says why.

What this job still does **not** do: it does not migrate the schema, which is
``0013``/``0014``'s work and must already be applied.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine
from app.jobs.manual_context import manual_context
from app.models.changeforge import (
    STAGE_BASELINE_RESET,
    STAGE_LEGACY_CLASSIFICATIONS_RETIRED,
    STAGE_MAINTENANCE_ENTERED,
    STAGE_OUT_OF_BASELINE_REMOVED,
    STAGE_POPULATION_SYNCHRONIZED,
    STAGE_SCHEMA_PREPARED,
    STAGE_SEARCH_RECONCILED,
)
from app.services.changeforge import cutover, population
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import require_embedding_backend
from app.services.search.generations import GenerationBuilder
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.importer import ImportWindow, InitialServiceNowImporter
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema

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
    if row.cutover_at is not None and row.baseline_cutoff_at is not None:
        invariants.update(population.bootstrap_window_invariants(session, cutover.window_of(row)))
    for name, value in invariants.items():
        print(f"{name}: {value}")

    problems = cutover.schema_problems(session)
    print(f"schema prepared: {'yes' if not problems else 'NO'}")
    for problem in problems:
        print(f"  - {problem}")

    missing = cutover.missing_required_stages(row)
    print(f"stages still required: {', '.join(missing) if missing else '(none)'}")
    return EXIT_OK


def run(
    session_factory: sessionmaker[Session],
    *,
    batch: int,
    importer: Any,
    generation_builder: Any,
) -> int:
    """Execute the cutover under the global lock, stage by stage.

    ``importer`` and ``generation_builder`` are injected rather than built
    here, so a test can drive the whole sequence without a ServiceNow instance
    or an embedding backend - and so ``main`` is the single place that decides
    whether the real ones are available at all.
    """
    engine = get_engine()
    try:
        with cutover.maintenance_lock(engine):
            with session_factory() as session:
                window = cutover.begin(session)
                cutover.record_stage(session, STAGE_MAINTENANCE_ENTERED)
                session.commit()
                row = cutover.load_state(session)

            # The schema is a precondition, not something this job performs:
            # 0013 and 0014 are applied by an operator beforehand. What the
            # cutover owes is a check, because every destructive stage after
            # this one writes to columns the amendment introduced, and finding
            # out otherwise halfway through means failing with the maintenance
            # lock held and the population half-cut.
            #
            # Re-verified on a resume rather than skipped when already
            # recorded. It is a read, so repeating it costs nothing, and a
            # resume is exactly the moment the database might have changed
            # underneath the run.
            with session_factory() as session:
                problems = cutover.schema_problems(session)
                if problems:
                    logger.error(
                        "changeforge_schema_not_prepared",
                        extra={"component": "changeforge_cutover", "problems": problems},
                    )
                    print(
                        "The ChangeForge schema is not prepared; apply the migrations "
                        "before running the cutover:",
                        file=sys.stderr,
                    )
                    for problem in problems:
                        print(f"  - {problem}", file=sys.stderr)
                    return EXIT_REFUSED
                cutover.record_stage(session, STAGE_SCHEMA_PREPARED)
                session.commit()
                logger.info(
                    "changeforge_schema_prepared",
                    extra={"component": "changeforge_cutover"},
                )

            # The authoritative population comes first. Everything after this
            # reasons about "the Changes that belong to the baseline", and
            # doing that against whatever happens to be in the local database
            # would make the word authoritative do no work at all.
            #
            # Selected by sys_created_on, because the Change baseline is a year
            # of Change *history*. GET-only, through the existing import path.
            if not cutover.stage_done(row, STAGE_POPULATION_SYNCHRONIZED):
                result = importer.run(
                    ImportWindow(
                        from_timestamp=window.baseline_cutoff_at,
                        to_timestamp=window.cutover_at,
                    ),
                    datasets=[LogicalDataset.CHANGES],
                )
                if not result.succeeded:
                    logger.error(
                        "changeforge_population_sync_failed",
                        extra={"component": "changeforge_cutover", "status": result.status},
                    )
                    print(
                        "Baseline synchronization failed; the cutover stays IN_PROGRESS.",
                        file=sys.stderr,
                    )
                    return EXIT_FAILED
                with session_factory() as session:
                    cutover.record_stage(session, STAGE_POPULATION_SYNCHRONIZED)
                    session.commit()
                logger.info(
                    "changeforge_population_synchronized",
                    extra={
                        "component": "changeforge_cutover",
                        "baseline_cutoff_at": window.baseline_cutoff_at.isoformat(),
                        "cutover_at": window.cutover_at.isoformat(),
                    },
                )

            if not cutover.stage_done(row, STAGE_OUT_OF_BASELINE_REMOVED):
                with session_factory() as session:
                    counts = population.remove_all_out_of_baseline(session, window, batch=batch)
                    cutover.record_stage(session, STAGE_OUT_OF_BASELINE_REMOVED, **counts.__dict__)
                    session.commit()
                    logger.info(
                        "changeforge_population_cleanup_complete",
                        extra={"component": "changeforge_cutover", **counts.__dict__},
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

            # Retiring the legacy classifications is what makes the NULLs above
            # durable: a demoted row cannot make a baseline Change eligible
            # again on the next fingerprint sweep.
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

            # Checked here, before the generation is built, and again before
            # COMPLETED. The generation is the artifact the finding was really
            # about: an out-of-window Change that survives cleanup does not
            # merely sit in a table, it becomes a document in the corpus the
            # cutover activates. Proving the population is exactly the
            # authoritative window before the build is what makes the corpus
            # correct by construction rather than by inspection afterwards.
            with session_factory() as session:
                outside = population.bootstrap_window_invariants(session, window)
                if outside["changes_outside_the_bootstrap_window"]:
                    logger.error(
                        "changeforge_bootstrap_window_violated",
                        extra={"component": "changeforge_cutover", **outside},
                    )
                    for name, value in outside.items():
                        if value:
                            print(f"FAILED bootstrap window {name}: {value}", file=sys.stderr)
                    print(
                        "The retained population is not the frozen authoritative window; "
                        "the cutover stays IN_PROGRESS.",
                        file=sys.stderr,
                    )
                    return EXIT_FAILED

            # Search last, because it is the only stage that reads the finished
            # population. The builder fills a non-active generation, proves it
            # complete, and activates it in one step - so retrieval either
            # answers from the old corpus or the new one, never from half of
            # each. Removed Changes and removed fields cannot survive into it,
            # because it is built from the population as it now stands.
            if not cutover.stage_done(row, STAGE_SEARCH_RECONCILED):
                outcome = generation_builder.build(activate=True)
                if not outcome.activated:
                    logger.error(
                        "changeforge_search_reconciliation_failed",
                        extra={
                            "component": "changeforge_cutover",
                            "reason": outcome.failure_reason,
                            "generation_id": outcome.generation_id,
                        },
                    )
                    print(
                        "Search reconciliation did not activate a generation; the "
                        "cutover stays IN_PROGRESS.",
                        file=sys.stderr,
                    )
                    return EXIT_FAILED
                with session_factory() as session:
                    cutover.record_stage(
                        session,
                        STAGE_SEARCH_RECONCILED,
                        generation_id=outcome.generation_id,
                    )
                    session.commit()
                logger.info(
                    "changeforge_search_reconciled",
                    extra={
                        "component": "changeforge_cutover",
                        "generation_id": outcome.generation_id,
                    },
                )

            with session_factory() as session:
                invariants = population.baseline_invariants(session, window.baseline_cutoff_at)
                invariants.update(population.bootstrap_window_invariants(session, window))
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


def _main(argv: Sequence[str] | None = None) -> int:
    """Resolve what the cutover needs, then run it - or say what is missing.

    Both collaborators are required, and both are checked before the lock is
    taken. A cutover that starts without them would reach the population stage,
    fail, and leave ``IN_PROGRESS`` behind - fencing synchronisation for a
    reason the operator could have been told about up front.
    """
    settings = get_settings()
    configure_logging(settings)
    args = build_parser().parse_args(argv)
    session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)

    if args.dry_run:
        with session_factory() as session:
            return _dry_run(session)

    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
        schema = load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_REFUSED

    try:
        backend = require_embedding_backend(settings)
    except EmbeddingBackendError as exc:
        print(
            f"{exc}\n\nThe cutover rebuilds the Change search corpus and activates it "
            "before completing, so it cannot run without an embedding backend.",
            file=sys.stderr,
        )
        return EXIT_REFUSED

    with ServiceNowClient(servicenow_config) as client:
        importer = InitialServiceNowImporter(
            client,
            session_factory,
            schema,
            page_size=settings.servicenow_import_page_size,
        )
        builder = GenerationBuilder(session_factory, backend, engine=get_engine())
        return run(
            session_factory,
            batch=args.batch,
            importer=importer,
            generation_builder=builder,
        )


def main(argv: list[str] | None = None) -> int:
    """Run the command. Whatever it reads from ServiceNow, it reads as a *manual* execution."""
    # A tool, not a sync: it reads outside the hourly budget and every request is recorded as such.
    with manual_context("changeforge_cutover", unbudgeted=True):
        return _main(argv)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
