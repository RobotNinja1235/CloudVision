"""One scheduler process, enforced rather than assumed.

The compatibility wrapper delegates to the canonical module, which guarantees
there is only one *implementation* - it does not guarantee there is only one
*process*. Starting

    python -m app.jobs.cloudvision_scheduler
    python -m app.jobs.servicenow_sync_scheduler

in two terminals produced two schedulers, both registering both domains' jobs.
The per-job advisory locks inside each service would have kept the two from
corrupting each other, but they are the wrong tool for this: they make the
second process *skip* work cycle after cycle, so an operator sees a busy
process achieving nothing, doubled connection pools, and a schedule whose
observed cadence is not the configured one.

So ownership is a single cross-process lock, taken once for the whole
scheduler and held for its lifetime.

**Why a PostgreSQL session advisory lock.** It is the same mechanism the rest of
the system already uses for cross-process exclusion, it needs no file to clean
up, and - the property that matters - it is released automatically when the
holding session ends. A scheduler that is killed, crashes or loses its machine
does not leave a lock behind that a later start has to be taught to override,
which is exactly the stale-owner problem a PID file would create.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.logging import get_logger
from app.services.sync.locking import advisory_lock_key

logger = get_logger(__name__)

#: One name for the whole scheduler, whichever entry point started it.
#:
#: Deliberately not per-domain and not per-entry-point: the thing being made
#: exclusive is "a CloudVision scheduler is running here", and both commands
#: start the same one.
SCHEDULER_LOCK_NAME = "cloudvision:scheduler:process"
SCHEDULER_LOCK_KEY = advisory_lock_key(SCHEDULER_LOCK_NAME)


@contextmanager
def scheduler_ownership(engine: Engine) -> Iterator[bool]:
    """Hold the scheduler lock for the duration of the block.

    Yields ``True`` when this process owns the scheduler and ``False`` when
    another process already does. A caller that gets ``False`` must not
    register any jobs.

    ``pg_try_advisory_lock`` rather than ``pg_advisory_lock``: a second
    scheduler must report that it is redundant and exit, not block forever on a
    lock the first one holds until shutdown.

    The connection is held open for the whole block because a *session*
    advisory lock lives exactly as long as its session. Returning it to the pool
    would release the lock while the scheduler was still running.
    """
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(
            connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
            ).scalar()
        )
        if acquired:
            logger.info(
                "scheduler_ownership_acquired",
                extra={"component": "cloudvision_scheduler", "lock": SCHEDULER_LOCK_NAME},
            )
        else:
            logger.warning(
                "scheduler_ownership_declined",
                extra={
                    "component": "cloudvision_scheduler",
                    "lock": SCHEDULER_LOCK_NAME,
                    "reason": "another_scheduler_is_running",
                },
            )
        yield acquired
    finally:
        if acquired:
            try:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )
            except Exception:  # noqa: BLE001 - shutdown must not fail on cleanup
                # Closing the connection releases it anyway; this is only the
                # tidy path.
                logger.warning(
                    "scheduler_ownership_unlock_failed",
                    extra={"component": "cloudvision_scheduler"},
                )
        connection.close()


__all__ = ["SCHEDULER_LOCK_KEY", "SCHEDULER_LOCK_NAME", "scheduler_ownership"]
