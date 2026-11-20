"""Classify change activities through the shared LiteLLM gateway.

    python -m app.jobs.classify_changes --dry-run
    python -m app.jobs.classify_changes --confirm
    python -m app.jobs.classify_changes --confirm --force
    python -m app.jobs.classify_changes --confirm --include-baseline

Local PostgreSQL plus the configured LLM gateway. ServiceNow is never
contacted, no sync run is written and no watermark moves - classification is
enrichment, not synchronisation.

By default it only asks the model about changes whose classification-relevant
text, prompt version or classifier version has actually moved. Everything else
is skipped without inference, so a re-run over a settled table costs almost
nothing. ``--force`` overrides that, which is the escape hatch after swapping
the underlying model: the model identifier is provenance rather than part of
the currentness key, so a swap needs a deliberate operator decision.

A Change loaded before ChangeForge (the retained baseline) has no classification row, and the
specification keeps it out of inference until a live edit of its text: the model is never asked
about it, and the product shows it as the default type. ``--include-baseline`` is the operator's
explicit decision to classify that history too, as at the first connection of a model: each such
Change is made eligible (its type is the default until the model answers) and is classified in the
same run. A ``--dry-run`` with it counts them and writes nothing.

Exit codes:

==  ============================================================
0   the requested classification ran and completed
1   the run failed, or a bad flag
2   confirmation missing - nothing was read or written
3   no LLM gateway or classifier model is configured - nothing to run
4   another classification run holds the lock - this one did nothing
5   the run completed, but the gateway failed for some records
==  ============================================================

Zero means the run this operator asked for actually happened. That is a
narrower claim than "the process did not crash", and the difference is the
point of codes 4 and 5.

**4 is not success.** A run that could not take the lock classified nothing.
Under a scheduler the previous exit code is often the only signal anybody
sees, and reporting zero there means a backfill that never once ran looks
identical to one that finished.

**5 is not failure either.** The gateway was unreachable for some records, so
the work they were queued for did not happen - but every record that did
classify is committed, no previous label was overwritten, and the fingerprint
still marks the rest as owed. Re-running is the whole remedy.

What counts as a completed outcome rather than a failure is the documented
Phase 07 contract, and it does not simply mean "accepted":

============================  =====================================
``accepted``                  classified, label written
``low_confidence``            the model answered and was not certain
                              enough; recorded as a rejection, the
                              previous label is left alone
``invalid_response``          the model answered with something
                              outside the taxonomy; recorded, and
                              the record stays owed
``empty_input``               nothing classifiable in the record
``skipped_current``           already classified at this fingerprint
``skipped_locked``            another worker holds the row
``failed_transport``          the gateway did not answer - the only
                              one that is an execution failure
============================  =====================================

A model that answers "I am not sure" has done its job; a gateway that does not
answer has not. Only the last row moves the exit code.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.change_classification import repository
from app.services.change_classification.factory import build_classification_service
from app.services.change_classification.prompt import classifier_fingerprint
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.types import ClassificationOutcome
from app.services.changeforge import classification as eligibility
from app.services.changeforge import cutover
from app.services.sync.locking import advisory_lock_key, servicenow_sync_lock

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_NOT_CONFIGURED = 3
#: The requested run did not happen: another one holds the lock.
EXIT_LOCKED = 4
#: The run happened and committed what it could, but the gateway failed for
#: some records, so the work they were queued for is still owed.
EXIT_PARTIAL = 5

DEFAULT_BATCH_SIZE = 100

#: Its own lock, separate from the synchronisation one. A backfill must not
#: block a sync cycle, and two backfills must not send the same record to the
#: model twice.
CLASSIFICATION_LOCK_NAME = "cloudvision:change_classification:rebuild"
CLASSIFICATION_LOCK_KEY = advisory_lock_key(CLASSIFICATION_LOCK_NAME)

NOT_CONFIRMED_MESSAGE = """\
Classifying changes calls the configured LLM gateway and writes
change_request.db_change_type.

It reads local PostgreSQL and calls the gateway only - ServiceNow is never
contacted, and no watermark or sync run is touched.

Re-run with --confirm to proceed, or --dry-run to see what would be classified.\
"""

CUTOVER_MESSAGE = """\
The ChangeForge cutover is in progress, so nothing was made eligible and nothing was classified.
Run this again when the cutover has finished.\
"""

NOT_CONFIGURED_MESSAGE = """\
No LLM gateway is configured, so there is nothing to classify.

Set AI_LLM_BASE_URL to the approved LiteLLM gateway and
AI_CLASSIFIER_MODEL to the model alias it should classify with.

In company mode a public inference endpoint is rejected outright:
CloudVision runs in a closed network and change descriptions are customer
data.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.classify_changes",
        description="Classify change activities through the configured LLM gateway.",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to write. Without it nothing is read or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be classified without writing anything.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reclassify even when the stored fingerprint and versions still "
        "match. Use after swapping the underlying model.",
    )
    parser.add_argument(
        "--include-baseline",
        action="store_true",
        help="Also classify the retained baseline: Changes loaded before ChangeForge, which have "
        "no classification row and are otherwise never offered to the model. They are made "
        "eligible (the default type until the model answers) and classified in this run. With "
        "--dry-run they are only counted.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        metavar="N",
        help=f"Changes per batch. Defaults to {DEFAULT_BATCH_SIZE}.",
    )
    return parser


def classify_all(
    session_factory: sessionmaker[Session],
    service: ChangeClassificationService,
    *,
    dry_run: bool,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> ClassificationOutcome:
    """Walk the change table in bounded keyset batches."""
    total = ClassificationOutcome()
    cursor: str | None = None

    while True:
        # Enumeration is its own short read. The service opens and closes its
        # own transactions around each phase, so nothing this loop holds spans
        # a model call.
        with session_factory() as session:
            sys_ids = repository.iter_change_batches(session, batch_size=batch_size, after=cursor)
            session.rollback()

        if not sys_ids:
            return total

        total = total + service.classify_batch(
            session_factory, sys_ids, force=force, dry_run=dry_run
        )
        cursor = sys_ids[-1]


def activate_baseline(session_factory: sessionmaker[Session], *, batch_size: int) -> int:
    """Make every Change that has no classification row eligible, a batch at a time.

    Returns how many were made eligible. One short transaction per batch, with the batch's rows
    locked ``SKIP LOCKED``: the synchronisation is never waited on, and a row it holds is picked up
    by the next run. Idempotent - a Change that has a row is not in the page, so a second run finds
    nothing - and a Change that already has a real classification is never touched.
    """
    fingerprint = classifier_fingerprint()
    activated = 0
    cursor: str | None = None
    while True:
        with session_factory() as session, session.begin():
            rows = eligibility.baseline_batch(session, after=cursor, limit=batch_size)
            for row in rows:
                if eligibility.activate(
                    session,
                    row.sys_id,
                    short_description=row.short_description,
                    description=row.description,
                    fingerprint=fingerprint,
                ):
                    activated += 1
        if not rows:
            return activated
        cursor = rows[-1].sys_id


def print_summary(
    outcome: ClassificationOutcome,
    *,
    dry_run: bool,
    model_id: str,
    baseline: int | None = None,
) -> None:
    """Operator-facing summary. Identifiers and counters only."""
    heading = (
        "Change classification - DRY RUN (nothing was written)"
        if dry_run
        else "Change classification completed"
    )
    print(heading)
    print()
    print(f"model: {model_id}")
    if baseline is not None:
        verb = "that would be made eligible" if dry_run else "made eligible"
        print(f"baseline changes {verb}: {baseline}")
    print(f"scanned: {outcome.scanned}")
    print()
    # Selection: which records were even considered worth asking about.
    print("Selection:")
    print(f"  eligible:             {outcome.eligible}")
    print(f"  skipped_current:      {outcome.skipped_current}")
    print(f"  skipped_locked:       {outcome.skipped_locked}")
    print(f"  skipped_ineligible:   {outcome.skipped_ineligible}")
    print(f"  model_called:         {outcome.model_called}")
    if outcome.skipped_ineligible and baseline is None:
        # Not a fault: by the ChangeForge specification these were never offered to the model.
        print("  (the retained baseline; --include-baseline makes it eligible and classifies it)")
    print()
    # Result: what came back. `accepted` splits into the two label counters
    # below it, which overlap with it rather than adding to it.
    print("Result:")
    print(f"  accepted:             {outcome.accepted}")
    print(f"    of which unchanged: {outcome.unchanged_label}")
    print(f"    of which changed:   {outcome.changed_label}")
    print(f"  low_confidence:       {outcome.low_confidence}")
    print(f"  invalid_response:     {outcome.invalid_response}")
    print(f"  empty_input:          {outcome.empty_input}")
    print(f"  failed_transport:     {outcome.failed_transport}")
    print()
    print("ServiceNow requests: 0 (this command never contacts the source)")

    if outcome.rejections:
        print()
        print("Not accepted (stable identifiers and status codes only):")
        for change_sys_id, status in outcome.rejections[:20]:
            print(f"  {change_sys_id}  {status}")
        if len(outcome.rejections) > 20:
            print(f"  ... and {len(outcome.rejections) - 20} more")

    if outcome.failed_transport:
        print()
        print("Transport failures left the previous label untouched and remain")
        print("retryable - re-run once the gateway is reachable.")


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

    # No try/except here any more: the endpoint policy that used to raise
    # lives in settings validation now, so a gateway this profile does not
    # allow stops the process at start-up rather than at the first record.
    service = build_classification_service(settings)
    if service is None:
        print(NOT_CONFIGURED_MESSAGE, file=sys.stderr)
        return EXIT_NOT_CONFIGURED

    engine: Engine = get_engine()
    with servicenow_sync_lock(engine, CLASSIFICATION_LOCK_KEY) as acquired:
        if not acquired:
            print("Another classification run is already in progress; this one did nothing.")
            return EXIT_LOCKED

        session_factory = get_session_factory()
        baseline: int | None = None
        if args.include_baseline:
            with session_factory() as session:
                fenced = not cutover.writes_permitted(session)
                owed = eligibility.count_baseline(session)
            if args.dry_run:
                baseline = owed
            elif fenced:
                print(CUTOVER_MESSAGE)
                return EXIT_FAILED
            else:
                baseline = activate_baseline(session_factory, batch_size=batch_size)

        outcome = classify_all(
            session_factory,
            service,
            dry_run=args.dry_run,
            force=args.force,
            batch_size=batch_size,
        )

    print_summary(outcome, dry_run=args.dry_run, model_id=service.model_id, baseline=baseline)
    logger.info(
        "change_classification_run_finished",
        extra={
            "component": "change_classification",
            "dry_run": args.dry_run,
            "force": args.force,
            "include_baseline": args.include_baseline,
            "baseline_made_eligible": baseline,
            "scanned": outcome.scanned,
            "eligible": outcome.eligible,
            "model_called": outcome.model_called,
            "accepted": outcome.accepted,
            "low_confidence": outcome.low_confidence,
            "failed_transport": outcome.failed_transport,
        },
    )
    # A dry run calls the gateway too, so a transport failure there is just as
    # real: it means the answer this run reported is incomplete.
    return EXIT_PARTIAL if outcome.failed_transport else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
