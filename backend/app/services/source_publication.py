"""The barrier between authoritative publication and search cutover.

One lock, two modes, three participants. It exists to remove a single class of
bug: an authoritative commit that lands in the window where a new search
generation is going live, and is therefore represented in neither the old
generation nor the new one.

**Who takes it shared.** Every transaction that publishes authoritative source
state - the Phase 05 ServiceNow mirror page, the Phase 09 WhatsApp projection
replacement. They take it *transaction-scoped*, which is the whole reason this
module exists rather than reusing :func:`advisory_lock`: the lock is released
by the commit itself, so "held" means exactly "this commit has not landed yet".
No release path can be forgotten, and a crashed process releases it too.

**Who takes it exclusive.** The Phase 10 generation cutover, and only while it
does the final catch-up, proof and activation. Holding it means no authoritative
commit can land underneath the activation.

**Why not simply prove afterwards.** Phase 10 does prove again after activating,
and that proof repairs anything visible to it. But visibility is not the only
requirement: a source commit landing after that proof relies on its own
post-commit index hook to reach the new generation, and that hook is
best-effort by design - a process can die between the commit and the hook, and
Phase 09 has no such hook at all. The barrier is what turns "usually indexed
promptly" into an invariant:

    every authoritative commit either happens-before the activation and is
    therefore visible to the final proof, or happens-after it and is therefore
    discoverable as work owed to the generation that is now active.

There is no third case, and neither case depends on a hook surviving.

**Global lock order.** One order, everywhere, no exceptions:

    source publication  ->  search writer barrier  ->  row locks

Cutover is the only caller that holds two of these, and it takes them in that
order. Authoritative publishers take the source barrier and then row locks, and
they never take the search writer barrier while holding it - their index hooks
run *after* the commit that released it. Search publishers take the writer
barrier and then row locks, and never take the source barrier at all. No cycle
exists because nothing acquires the source barrier while holding either of the
other two.

**Why blocking rather than polling.** ``pg_try_advisory_lock`` never queues, so
a stream of shared publishers can starve an exclusive waiter indefinitely - and
a ServiceNow cycle publishes pages back to back, which is exactly that stream.
The blocking forms queue in the lock manager, so a waiting exclusive request
also holds off the shared requests behind it. ``lock_timeout`` keeps that bounded:
an operator sees a clear failure instead of a process wedged forever.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.sync.locking import advisory_lock_key

logger = get_logger(__name__)

SOURCE_PUBLICATION_LOCK_NAME = "cloudvision:source:publication"
SOURCE_PUBLICATION_LOCK_KEY = advisory_lock_key(SOURCE_PUBLICATION_LOCK_NAME)

COMPONENT = "source_publication"

#: How long an authoritative publisher waits for a cutover to finish. A cutover
#: holds this only across a final catch-up, a proof and one row update, so a
#: wait longer than this means something is wedged rather than busy.
DEFAULT_PUBLISH_WAIT_SECONDS = 30.0

#: How long a cutover waits for in-flight authoritative commits. Longer than the
#: publisher side: a ServiceNow page is short, but several can be queued ahead,
#: and making the cutover the first to give up would mean rebuilds never
#: complete on a busy deployment.
DEFAULT_CUTOVER_WAIT_SECONDS = 60.0


class SourcePublicationBusyError(RuntimeError):
    """Raised when the source-publication barrier could not be taken in time.

    For an authoritative publisher this aborts the transaction, which is the
    safe direction: the source commit simply has not happened, and the next
    cycle re-reads the same records from the source of truth.
    """


def _timeout_clause(seconds: float) -> str:
    return f"'{max(1, int(seconds * 1000))}ms'"


def join_source_publication(
    session: Session, *, wait_seconds: float = DEFAULT_PUBLISH_WAIT_SECONDS
) -> None:
    """Enrol the caller's transaction in the source-publication barrier.

    Call this inside the transaction that publishes authoritative state, before
    its first write, and then simply commit. The lock is transaction-scoped, so
    it is released by that commit and by nothing else - there is no release call
    to forget and no path where an exception leaves it held.

    Deliberately *not* held across derived work. Classification and indexing run
    after the commit that releases this, because making an authoritative source
    commit wait on a model call is precisely the dependency this codebase
    refuses to have.
    """
    session.execute(text(f"SET LOCAL lock_timeout = {_timeout_clause(wait_seconds)}"))
    try:
        session.execute(
            text("SELECT pg_advisory_xact_lock_shared(:key)"),
            {"key": SOURCE_PUBLICATION_LOCK_KEY},
        )
    except DBAPIError as exc:
        logger.warning(
            "source_publication_barrier_busy",
            extra={"component": COMPONENT, "lock_key": SOURCE_PUBLICATION_LOCK_KEY},
        )
        raise SourcePublicationBusyError(
            "a search index cutover is in progress; this publication was not committed "
            "and will be retried on the next cycle"
        ) from exc


@contextmanager
def source_publication_barrier(
    engine: Engine | None, *, wait_seconds: float = DEFAULT_CUTOVER_WAIT_SECONDS
) -> Iterator[None]:
    """Hold the barrier exclusively: no authoritative commit may land.

    Taken by the Phase 10 cutover around its final catch-up, proof and
    activation, and by nothing else. On release, every authoritative commit in
    the deployment either landed before the proof or has yet to begin.

    Session-scoped on a dedicated connection, so the caller's own sessions open,
    commit and close underneath it freely - the cutover needs several.

    ``None`` engine means no lock is available, which happens in unit tests that
    have no engine. The row-level guards remain the guarantee that matters; this
    barrier turns a race into a wait.
    """
    if engine is None:
        yield
        return

    connection = engine.connect()
    acquired = False
    try:
        connection.execute(text(f"SET lock_timeout = {_timeout_clause(wait_seconds)}"))
        try:
            connection.execute(
                text("SELECT pg_advisory_lock(:key)"), {"key": SOURCE_PUBLICATION_LOCK_KEY}
            )
        except DBAPIError as exc:
            logger.warning(
                "source_publication_cutover_busy",
                extra={"component": COMPONENT, "lock_key": SOURCE_PUBLICATION_LOCK_KEY},
            )
            raise SourcePublicationBusyError(
                "authoritative source publication did not settle in time; "
                "the cutover was abandoned and nothing was activated"
            ) from exc
        acquired = True
        connection.commit()
        yield
    finally:
        if acquired:
            connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": SOURCE_PUBLICATION_LOCK_KEY}
            )
            connection.commit()
        connection.close()


__all__ = [
    "COMPONENT",
    "DEFAULT_CUTOVER_WAIT_SECONDS",
    "DEFAULT_PUBLISH_WAIT_SECONDS",
    "SOURCE_PUBLICATION_LOCK_KEY",
    "SOURCE_PUBLICATION_LOCK_NAME",
    "SourcePublicationBusyError",
    "join_source_publication",
    "source_publication_barrier",
]
