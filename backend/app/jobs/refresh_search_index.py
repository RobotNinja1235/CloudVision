"""Bring the active search index generation up to date.

    python -m app.jobs.refresh_search_index --dry-run
    python -m app.jobs.refresh_search_index --confirm

Local PostgreSQL plus the configured embedding backend. No ServiceNow call, no
Grafana call, no source row modified.

This is the cheap, frequent path. It asks the index which records have no
proven current representation, rebuilds their documents, and embeds only the
ones whose hash actually moved. A ServiceNow cycle that touched two hundred
records but changed nothing anybody would search costs zero embedding calls and
two hundred version updates.

It does not remove anything. Retiring a representation needs the whole picture
rather than a candidate list, so that lives in
``python -m app.jobs.reconcile_search_index``.

Exit codes:

==  ============================================================
0   the refresh ran and completed
1   the refresh failed
2   confirmation missing - nothing was read or written
3   no embedding backend, or no active generation to refresh into
4   another refresh holds the lock - nothing was written
5   the refresh ran, and some records could not be indexed
==  ============================================================
"""

from __future__ import annotations

import argparse

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
    SearchIndexError,
)
from app.services.search.factory import require_embedding_backend
from app.services.search.locks import SEARCH_REFRESH_LOCK_KEY, advisory_lock
from app.services.search.service import RefreshOutcome, SearchIndexService

logger = get_logger(__name__)

COMPONENT = "search_index"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIRMED = 2
EXIT_UNAVAILABLE = 3
EXIT_LOCKED = 4
#: The pass ran and persisted everything it could, but some records are still
#: not indexed. Distinct from EXIT_FAILED, which means the pass itself did not
#: run: here the work that succeeded is committed and the rest is retryable.
EXIT_PARTIAL = 5

NOT_CONFIRMED_MESSAGE = """\
Refreshing the search index rebuilds searchable documents for records whose
source version has advanced and re-embeds only those whose searchable content
actually changed.

It reads local PostgreSQL and calls the configured embedding backend. No
ServiceNow, Grafana or network source is contacted, and no source row is
modified.

Re-run with --confirm to refresh, or --dry-run to see what is outstanding.\
"""

LOCKED_MESSAGE = """\
Another search index refresh is already running; nothing was written.

The second run would embed the same records the first one is embedding.\
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.refresh_search_index",
        description="Incrementally refresh the active search index generation.",
    )
    parser.add_argument("--confirm", action="store_true", help="Required to write.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count outstanding work without building documents or embedding.",
    )
    parser.add_argument(
        "--batch-size", type=int, metavar="N", help="Documents per embedding batch."
    )
    return parser


def print_outcome(outcome: RefreshOutcome) -> None:
    heading = (
        "Search index refresh - DRY RUN (nothing embedded, nothing written)"
        if outcome.dry_run
        else "Search index refresh completed"
    )
    print(heading)
    print()
    print(f"  generation: {outcome.generation_id}")
    print()
    if outcome.dry_run:
        if not outcome.pending_work:
            print("  nothing outstanding - every eligible record has a current representation")
        for source, count in sorted(outcome.pending_work.items()):
            print(f"  {source:<20} {count} record(s) to examine")
        print()
        print("A record counted here still may not need embedding: the document is")
        print("rebuilt and compared first, and an unchanged hash costs nothing.")
        return

    for name, value in outcome.counters.as_dict().items():
        print(f"  {name:<20} {value}")
    if outcome.counters.failed:
        print()
        print(f"{outcome.counters.failed} record(s) could not be indexed.")
        print("They stay visible and are retried by the next run. The ServiceNow")
        print("mirror is unaffected - it was committed before any indexing began.")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if not args.confirm and not args.dry_run:
        print(NOT_CONFIRMED_MESSAGE)
        return EXIT_NOT_CONFIRMED

    try:
        backend = require_embedding_backend(settings)
    except EmbeddingBackendError as exc:
        print(str(exc))
        return EXIT_UNAVAILABLE

    service = SearchIndexService(
        get_session_factory(), backend, batch_size=args.batch_size, engine=get_engine()
    )

    if args.dry_run:
        return _execute(service, dry_run=True)

    with advisory_lock(get_engine(), SEARCH_REFRESH_LOCK_KEY, component=COMPONENT) as acquired:
        if not acquired:
            print(LOCKED_MESSAGE)
            return EXIT_LOCKED
        return _execute(service, dry_run=False)


def _completion_status(outcome: RefreshOutcome, *, dry_run: bool) -> int:
    """Zero only when the requested work actually finished.

    Everything already committed stays committed - the failed records keep
    their retryable state, the successful ones keep their vectors, and the
    ServiceNow mirror was never in question because it committed long before
    any of this ran. What changes is only what the exit code claims.

    An operator running this from cron or a scheduler sees the exit code and
    nothing else. Reporting success while records remain unindexed makes the
    one signal they have say the opposite of what happened, and the failure
    then surfaces days later as an answer that quietly lacks a source.

    A dry run reports success whenever it managed to report: it was asked what
    is outstanding, and outstanding work is the answer, not a failure.
    """
    if dry_run:
        return EXIT_OK
    return EXIT_PARTIAL if outcome.counters.failed else EXIT_OK


def _execute(service: SearchIndexService, *, dry_run: bool) -> int:
    try:
        outcome = service.refresh(dry_run=dry_run)
    except (NoActiveGenerationError, IncompatibleGenerationError) as exc:
        print(str(exc))
        return EXIT_UNAVAILABLE
    except SearchIndexError as exc:
        print(f"Refresh failed: {exc}")
        return EXIT_FAILED

    print_outcome(outcome)
    logger.info(
        "search_index_refresh_finished",
        extra={"component": COMPONENT, **outcome.as_dict()},
    )
    return _completion_status(outcome, dry_run=dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
