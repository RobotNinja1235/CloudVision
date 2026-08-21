"""Classify change activities with the configured local model.

    python -m app.jobs.classify_changes --dry-run
    python -m app.jobs.classify_changes --confirm
    python -m app.jobs.classify_changes --confirm --force

Local PostgreSQL plus the configured local model. ServiceNow is never
contacted, no sync run is written and no watermark moves - classification is
enrichment, not synchronisation.

By default it only asks the model about changes whose classification-relevant
text, prompt version or classifier version has actually moved. Everything else
is skipped without inference, so a re-run over a settled table costs almost
nothing. ``--force`` overrides that, which is the escape hatch after swapping
the underlying model: the model identifier is provenance rather than part of
the currentness key, so a swap needs a deliberate operator decision.

Exit codes:

==  ============================================================
0   completed successfully
1   the run failed, or a bad flag
2   confirmation missing - nothing was read or written
3   local AI is not configured, so there was nothing to run
==  ============================================================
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
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.types import ClassificationOutcome
from app.services.sync.locking import advisory_lock_key, servicenow_sync_lock

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_NOT_CONFIGURED = 3

DEFAULT_BATCH_SIZE = 100

#: Its own lock, separate from the synchronisation one. A backfill must not
#: block a sync cycle, and two backfills must not send the same record to the
#: model twice.
CLASSIFICATION_LOCK_NAME = "cloudvision:change_classification:rebuild"
CLASSIFICATION_LOCK_KEY = advisory_lock_key(CLASSIFICATION_LOCK_NAME)

NOT_CONFIRMED_MESSAGE = """\
Classifying changes calls the configured local model and writes
change_request.change_type_db.

It reads local PostgreSQL and the local model only - ServiceNow is never
contacted, and no watermark or sync run is touched.

Re-run with --confirm to proceed, or --dry-run to see what would be classified.\
"""

NOT_CONFIGURED_MESSAGE = """\
Local AI is not enabled, so there is nothing to classify.

Set LOCAL_AI_ENABLED=true together with LOCAL_AI_BASE_URL and LOCAL_AI_MODEL,
pointing at an approved local or private endpoint. A public inference service
is rejected: CloudVision runs in a closed network and change descriptions are
customer data.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.classify_changes",
        description="Classify change activities with the configured local model.",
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
        with session_factory() as session:
            sys_ids = repository.iter_change_batches(session, batch_size=batch_size, after=cursor)
            if not sys_ids:
                return total

            total = total + service.classify_batch(session, sys_ids, force=force, dry_run=dry_run)
            if dry_run:
                # Nothing should have been written, but a stray flush could
                # still emit SQL; rolling back makes it unconditional.
                session.rollback()
            else:
                session.commit()
            cursor = sys_ids[-1]


def print_summary(outcome: ClassificationOutcome, *, dry_run: bool, model_id: str) -> None:
    """Operator-facing summary. Identifiers and counters only."""
    heading = (
        "Change classification - DRY RUN (nothing was written)"
        if dry_run
        else "Change classification completed"
    )
    print(heading)
    print()
    print(f"model: {model_id}")
    print(f"scanned: {outcome.scanned}")
    print()
    # Selection: which records were even considered worth asking about.
    print("Selection:")
    print(f"  eligible:             {outcome.eligible}")
    print(f"  skipped_current:      {outcome.skipped_current}")
    print(f"  skipped_locked:       {outcome.skipped_locked}")
    print(f"  model_called:         {outcome.model_called}")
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
        print("retryable - re-run once the local model is reachable.")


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
            return EXIT_OK

        outcome = classify_all(
            get_session_factory(),
            service,
            dry_run=args.dry_run,
            force=args.force,
            batch_size=batch_size,
        )

    print_summary(outcome, dry_run=args.dry_run, model_id=service.model_id)
    logger.info(
        "change_classification_run_finished",
        extra={
            "component": "change_classification",
            "dry_run": args.dry_run,
            "force": args.force,
            "scanned": outcome.scanned,
            "eligible": outcome.eligible,
            "model_called": outcome.model_called,
            "accepted": outcome.accepted,
            "low_confidence": outcome.low_confidence,
            "failed_transport": outcome.failed_transport,
        },
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
