"""Cross-process coordination for index work.

Four distinct locks, not one. They protect different invariants and blocking
all index work behind a single key would make a two-hour rebuild stop the
30-minute refresh from ever running.

* **refresh** - one incremental refresh at a time. Two would embed the same
  records twice and race on the same document rows.
* **reconcile** - one reconciliation at a time, for the same reason.
* **rebuild** - one generation build at a time. A second would start against
  its own boundary and spend hours producing a generation the first one is
  about to supersede.
* **activate** - the writer barrier. Not a plain mutex: publishers take it
  *shared* and cutover and retirement take it *exclusive*, so ordinary indexing
  runs concurrently while the two operations that can remove a representation
  or change which generation answers queries get the field to themselves.

Refresh and rebuild are deliberately *not* mutually exclusive: they write to
different generations, and the database constraints - not this lock - are what
keep a build from publishing into the active space.

The names are namespaced strings hashed to bigints by the Phase 05 helper, so
a key cannot collide with sync, classification or correlation unless the name
itself collides.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, text

from app.core.logging import get_logger
from app.services.sync.locking import advisory_lock, advisory_lock_key

logger = get_logger(__name__)

SEARCH_REFRESH_LOCK_NAME = "cloudvision:search:incremental_refresh"
SEARCH_RECONCILE_LOCK_NAME = "cloudvision:search:reconciliation"
SEARCH_REBUILD_LOCK_NAME = "cloudvision:search:generation_rebuild"
SEARCH_ACTIVATION_LOCK_NAME = "cloudvision:search:generation_activation"

SEARCH_REFRESH_LOCK_KEY = advisory_lock_key(SEARCH_REFRESH_LOCK_NAME)
SEARCH_RECONCILE_LOCK_KEY = advisory_lock_key(SEARCH_RECONCILE_LOCK_NAME)
SEARCH_REBUILD_LOCK_KEY = advisory_lock_key(SEARCH_REBUILD_LOCK_NAME)
SEARCH_ACTIVATION_LOCK_KEY = advisory_lock_key(SEARCH_ACTIVATION_LOCK_NAME)

#: Every key Phase 10 owns, in one place so a test can assert they are
#: distinct from each other and from every other phase's.
SEARCH_LOCK_KEYS: dict[str, int] = {
    SEARCH_REFRESH_LOCK_NAME: SEARCH_REFRESH_LOCK_KEY,
    SEARCH_RECONCILE_LOCK_NAME: SEARCH_RECONCILE_LOCK_KEY,
    SEARCH_REBUILD_LOCK_NAME: SEARCH_REBUILD_LOCK_KEY,
    SEARCH_ACTIVATION_LOCK_NAME: SEARCH_ACTIVATION_LOCK_KEY,
}

COMPONENT = "search_index"

#: How long a caller waits for the writer barrier before giving up. Long enough
#: that an ordinary cutover - one catch-up pass, a proof and a row update - is
#: never missed, short enough that a wedged holder surfaces as an error rather
#: than a hang nobody can see.
DEFAULT_BARRIER_WAIT_SECONDS = 30.0

_POLL_SECONDS = 0.05


@contextmanager
def held_barrier(
    engine: Engine,
    *,
    exclusive: bool,
    component: str = COMPONENT,
    key: int = SEARCH_ACTIVATION_LOCK_KEY,
    wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
) -> Iterator[Connection | None]:
    """The barrier, handing back the connection that owns the lock.

    :func:`writer_barrier` answers "did I get it?", which is all most callers
    need. The cutover coordinator needs more: it issues a privileged capability,
    and it issues it *against proof* that the exclusive lock is genuinely held.
    Proof means asking PostgreSQL which backend holds the lock, and that
    question can only be asked on the connection holding it.

    Yields the connection while the lock is held, or ``None`` if it was not
    acquired within the deadline.
    """
    acquire = (
        "SELECT pg_try_advisory_lock(:key)"
        if exclusive
        else "SELECT pg_try_advisory_lock_shared(:key)"
    )
    release = (
        "SELECT pg_advisory_unlock(:key)" if exclusive else "SELECT pg_advisory_unlock_shared(:key)"
    )

    connection = engine.connect()
    acquired = False
    try:
        deadline = time.monotonic() + max(0.0, wait_seconds)
        while True:
            acquired = bool(connection.execute(text(acquire), {"key": key}).scalar_one())
            if acquired or time.monotonic() >= deadline:
                break
            time.sleep(_POLL_SECONDS)
        if not acquired:
            logger.warning(
                "search_writer_barrier_busy",
                extra={"component": component, "lock_key": key, "exclusive": exclusive},
            )
        yield connection if acquired else None
    finally:
        if acquired:
            connection.execute(text(release), {"key": key})
            connection.commit()
        connection.close()


@contextmanager
def writer_barrier(
    engine: Engine,
    *,
    exclusive: bool,
    component: str = COMPONENT,
    key: int = SEARCH_ACTIVATION_LOCK_KEY,
    wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
) -> Iterator[bool]:
    """The reader/writer barrier around the active generation.

    One key, two modes, and the asymmetry is the point.

    **Shared** is what every publisher takes: incremental refresh, the post-sync
    hook, retries, metadata touches. Shared holders do not block each other, so
    ordinary indexing runs at full speed and the barrier costs one round trip
    per publication transaction.

    **Exclusive** is what retirement and cutover take. Acquiring it waits for
    the publishers already in flight and keeps new ones out, which is what makes
    "decide, then act" safe for the two operations that can remove a
    representation or change which generation answers queries.

    The ordering rule is the same for every caller and must stay that way:
    **take the barrier, then touch rows.** A holder that took row locks first
    and then queued for the barrier could deadlock against one doing the
    reverse. Nothing in this package does that, and nothing should start.

    Polling rather than ``pg_advisory_lock``'s indefinite wait: a bounded
    failure an operator can see beats a process that hangs until somebody
    notices indexing has stopped.

    Yields whether it was acquired. What a refusal means is the caller's to
    decide - an error for a cutover, a reason to let the next pass try again
    for a best-effort publisher.
    """
    with held_barrier(
        engine,
        exclusive=exclusive,
        component=component,
        key=key,
        wait_seconds=wait_seconds,
    ) as connection:
        yield connection is not None


__all__ = [
    "COMPONENT",
    "DEFAULT_BARRIER_WAIT_SECONDS",
    "SEARCH_ACTIVATION_LOCK_KEY",
    "SEARCH_ACTIVATION_LOCK_NAME",
    "SEARCH_LOCK_KEYS",
    "SEARCH_REBUILD_LOCK_KEY",
    "SEARCH_REBUILD_LOCK_NAME",
    "SEARCH_RECONCILE_LOCK_KEY",
    "SEARCH_RECONCILE_LOCK_NAME",
    "SEARCH_REFRESH_LOCK_KEY",
    "SEARCH_REFRESH_LOCK_NAME",
    "advisory_lock",
    "held_barrier",
    "writer_barrier",
]
