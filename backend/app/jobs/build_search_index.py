"""Build a full search index generation, and activate it once it is proven.

    python -m app.jobs.build_search_index --dry-run
    python -m app.jobs.build_search_index --confirm
    python -m app.jobs.build_search_index --confirm --no-activate
    python -m app.jobs.build_search_index --activate 7
    python -m app.jobs.build_search_index --rollback

Local PostgreSQL plus the configured embedding backend. It contacts no
ServiceNow instance and writes nothing to one: Phase 10 reads the mirror that
Phase 05 already populated, and the GET-only policy is untouched because there
is no ServiceNow call here at all.

This is never run automatically. A rebuild re-embeds every record, which on a
real backend is the most expensive thing CloudVision does, so it happens when
an operator decides it should: the first build, a change of embedding model, or
a change to how documents are constructed.

The generation being built is not retrievable while it fills. Whatever was
answering queries before this command started keeps answering them until the
new generation has been proven complete against its frozen boundary - and if
it cannot be, keeps answering them afterwards too.

Exit codes:

==  ============================================================
0   completed successfully
1   the build failed, or the generation could not be proven complete
2   confirmation missing - nothing was read or written
3   no embedding backend is configured
4   another rebuild or cutover holds a lock; the generation may be
    complete but is NOT active
==  ============================================================
"""

from __future__ import annotations

import argparse

from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.search import repository
from app.services.search.exceptions import (
    ActivationBusyError,
    EmbeddingBackendError,
    GenerationStateError,
    SearchIndexError,
)
from app.services.search.factory import require_embedding_backend
from app.services.search.generations import BuildOutcome, GenerationBuilder
from app.services.search.locks import SEARCH_REBUILD_LOCK_KEY, advisory_lock

logger = get_logger(__name__)

COMPONENT = "search_index"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_NO_BACKEND = 3
EXIT_LOCKED = 4

NOT_CONFIRMED_MESSAGE = """\
Building a search index generation embeds every eligible ServiceNow record and
every conversation of the current WhatsApp projection. On the company backend
that is the most expensive operation in CloudVision.

Nothing retrievable changes until the new generation is proven complete. The
generation currently answering queries keeps answering them throughout, and
keeps answering them if this build fails.

No ServiceNow or WhatsApp source row is ever modified.

Run `python -m app.jobs.reconcile_search_index --status` to see what is
currently active.

Re-run with --confirm to build, or --dry-run to see how much work it would do.\
"""

LOCKED_MESSAGE = """\
Another search index rebuild is already running; nothing was written.

Two rebuilds would each freeze their own boundary and spend the whole cost of
a full re-embed producing a generation the other is about to supersede.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.build_search_index",
        description="Build and activate a search index generation (local PostgreSQL "
        "and the configured embedding backend only).",
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to build. Without it nothing is read or written.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report how much work a build would do. Calls no embedding backend.",
    )
    parser.add_argument(
        "--no-activate",
        action="store_true",
        help="Build and prove the generation but leave the current one active. "
        "Activate it later with --activate.",
    )
    parser.add_argument(
        "--activate",
        type=int,
        metavar="ID",
        help="Bring an existing generation current and activate it, instead of "
        "building one. Not a status flip: it catches up, proves completeness and "
        "cuts over exactly as a build does.",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Return retrieval to the previous compatible generation, after "
        "catching it up and proving it current. A superseded generation is "
        "stale by design, so it is never promoted as-is.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        metavar="N",
        help="Documents embedded and published per batch.",
    )
    return parser


def print_outcome(outcome: BuildOutcome) -> None:
    """Operator summary. Counters, identifiers and versions only."""
    heading = (
        "Search index build - DRY RUN (nothing was written, nothing was embedded)"
        if outcome.dry_run
        else f"Search index build - {outcome.status}"
    )
    print(heading)
    print()
    print(f"  generation:        {outcome.generation_id}")
    print(f"  compatibility:     {outcome.compatibility_key}")
    print(f"  dimension:         {outcome.dimension}")
    print()
    print("Frozen source boundary:")
    for table, value in sorted((outcome.boundary.get("servicenow") or {}).items()):
        print(f"  {table:<18} {value or '(no rows)'}")
    whatsapp = outcome.boundary.get("whatsapp")
    if whatsapp:
        print(
            f"  whatsapp import    {whatsapp['source_import_id']} ({whatsapp['grouping_version']})"
        )
    else:
        print("  whatsapp import    (none eligible)")
    print()
    print("Indexing:")
    for name, value in outcome.counters.as_dict().items():
        print(f"  {name:<20} {value}")
    if not outcome.dry_run:
        print()
        print("Reverse reconciliation inside the generation:")
        for name, value in outcome.reconciliation.as_dict().items():
            print(f"  {name:<20} {value}")

    if outcome.completeness is not None:
        print()
        print("Completeness against the frozen boundary:")
        if outcome.completeness.is_complete:
            print("  every eligible record at the boundary has a current representation")
        else:
            for source, count in sorted(outcome.completeness.missing.items()):
                print(f"  missing {source:<18} {count}")
            print(f"  unfinished documents      {outcome.completeness.unfinished}")

    print()
    if outcome.activated:
        print(f"Activated generation {outcome.generation_id}.")
        if outcome.superseded_generation_id:
            print(
                f"Generation {outcome.superseded_generation_id} is superseded and kept "
                "as a rollback candidate."
            )
    elif outcome.failure_reason:
        print(f"Not activated: {outcome.failure_reason}")
    elif not outcome.dry_run:
        print("Not activated (--no-activate).")

    print()
    print("ServiceNow requests: 0. No ServiceNow or WhatsApp source row was modified.")


def _promote(builder: GenerationBuilder, generation_id: int) -> int:
    """Manual activation - the same cutover a build uses, never a status flip."""
    try:
        outcome = builder.promote(generation_id)
    except ActivationBusyError as exc:
        print(str(exc))
        return EXIT_LOCKED
    except IntegrityError:
        print("Another generation was activated first; nothing changed.")
        return EXIT_LOCKED
    except (GenerationStateError, SearchIndexError) as exc:
        print(f"Activation refused: {exc}")
        return EXIT_FAILED

    print_outcome(outcome)
    if not outcome.activated:
        print()
        print(
            f"Generation {generation_id} was NOT activated. It could not be brought "
            "current against the database as it is now, so the generation that was "
            "answering queries still is."
        )
        return EXIT_FAILED
    return EXIT_OK


def _rollback(builder: GenerationBuilder) -> int:
    try:
        outcome = builder.roll_back()
    except ActivationBusyError as exc:
        print(str(exc))
        return EXIT_LOCKED
    except IntegrityError:
        print("Another generation was activated first; nothing changed.")
        return EXIT_LOCKED
    except (GenerationStateError, SearchIndexError) as exc:
        print(f"Rollback refused: {exc}")
        return EXIT_FAILED

    if outcome is None:
        print(
            "No compatible superseded generation exists. Rollback only ever moves to a "
            "generation built by the same embedding model and document framework - "
            "anything else would compare vectors from two different spaces."
        )
        return EXIT_FAILED

    print_outcome(outcome)
    if not outcome.activated:
        print()
        print(
            "Rollback did NOT happen. The previous generation could not be brought "
            "current - a superseded generation receives no incremental work, so it "
            "drifts - and the generation that was answering queries still is."
        )
        return EXIT_FAILED
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if args.activate is not None or args.rollback:
        # Both need a backend: promotion catches the generation up against the
        # database as it is now, and catching up means embedding.
        try:
            backend = require_embedding_backend(settings)
        except EmbeddingBackendError as exc:
            print(str(exc))
            print()
            print(
                "Activation and rollback both bring the generation current before "
                "promoting it, which needs the embedding backend. Neither is a "
                "status change."
            )
            return EXIT_NO_BACKEND
        builder = GenerationBuilder(
            get_session_factory(), backend, batch_size=args.batch_size, engine=get_engine()
        )
        if args.activate is not None:
            return _promote(builder, args.activate)
        return _rollback(builder)

    if not args.confirm and not args.dry_run:
        # Nothing is read here, not even the current index state. An
        # unconfirmed run should be inert in the literal sense the message
        # below claims; the status report lives in
        # `reconcile_search_index --status`, which is a command an operator
        # ran on purpose.
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    try:
        backend = require_embedding_backend(settings)
    except EmbeddingBackendError as exc:
        print(str(exc))
        return EXIT_NO_BACKEND

    builder = GenerationBuilder(
        get_session_factory(), backend, batch_size=args.batch_size, engine=get_engine()
    )

    if args.dry_run:
        outcome = builder.build(dry_run=True)
        print_outcome(outcome)
        return EXIT_OK

    wanted_activation = not args.no_activate
    with advisory_lock(get_engine(), SEARCH_REBUILD_LOCK_KEY, component=COMPONENT) as acquired:
        if not acquired:
            print(LOCKED_MESSAGE)
            return EXIT_LOCKED
        outcome = builder.build(activate=wanted_activation)

    print_outcome(outcome)
    logger.info(
        "search_index_build_finished",
        extra={
            "component": COMPONENT,
            "generation_id": outcome.generation_id,
            "status": outcome.status,
            "activated": outcome.activated,
            **outcome.counters.as_dict(),
        },
    )
    if outcome.status == repository.STATUS_FAILED:
        return EXIT_FAILED
    if wanted_activation and not outcome.activated:
        # The build succeeded and the cutover did not. Exiting 0 here would
        # tell a deployment script the switch happened while retrieval is
        # still answering from the previous generation - the one outcome an
        # operator most needs to know about, reported as success.
        print()
        print(
            f"The generation is complete but NOT active. Promote it with "
            f"--activate {outcome.generation_id} once the other cutover has finished."
        )
        return EXIT_LOCKED
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
