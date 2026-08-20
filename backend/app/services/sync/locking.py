"""Cross-process lock preventing overlapping synchronisation cycles.

A Python flag would only guard one process. The scheduler, a manual
``--once`` run and a second machine can all reach the same database, so the
lock has to live there: ``pg_try_advisory_lock`` is held for the duration of
a cycle on one dedicated connection.

Two properties matter:

* **Non-blocking.** A cycle that cannot take the lock returns immediately and
  reports ``already_running``. Queueing behind the active run would just
  stack up work that the active run is already doing.
* **Crash-safe.** An advisory lock is released when its session ends, so a
  killed process cannot leave synchronisation permanently blocked.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Namespaces the keys are derived from. Deliberately explicit.
SERVICENOW_SYNC_LOCK_NAME = "cloudvision:servicenow:incremental_sync"
WHATSAPP_CORRELATION_LOCK_NAME = "cloudvision:whatsapp:correlation_rebuild"


def advisory_lock_key(name: str) -> int:
    """Map a name to a stable 64-bit advisory-lock key.

    Uses blake2b rather than :func:`hash`, whose value is randomised per
    process by PYTHONHASHSEED - two processes would otherwise compute
    different keys and both think they hold the lock.
    """
    digest = hashlib.blake2b(name.encode("utf-8"), digest_size=8).digest()
    unsigned = int.from_bytes(digest, "big")
    # PostgreSQL advisory lock keys are signed bigints.
    return unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned


SERVICENOW_SYNC_LOCK_KEY = advisory_lock_key(SERVICENOW_SYNC_LOCK_NAME)


@contextmanager
def servicenow_sync_lock(engine: Engine, key: int = SERVICENOW_SYNC_LOCK_KEY) -> Iterator[bool]:
    """Try to take the global sync lock for the duration of the block.

    Yields ``True`` if the lock was acquired. The caller must check it - the
    context manager deliberately does not raise, because "another run is
    already in progress" is a normal outcome on a 30-minute schedule, not an
    error.

    The lock is held on its own connection so the sync's own sessions can
    open, commit and close freely underneath it.
    """
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(
            connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar_one()
        )
        if not acquired:
            logger.info(
                "servicenow_sync_lock_busy",
                extra={"component": "servicenow_sync", "lock_key": key},
            )
        yield acquired
    finally:
        if acquired:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()
        connection.close()


WHATSAPP_CORRELATION_LOCK_KEY = advisory_lock_key(WHATSAPP_CORRELATION_LOCK_NAME)


@contextmanager
def advisory_lock(engine: Engine, key: int, *, component: str) -> Iterator[bool]:
    """Try to hold a named PostgreSQL advisory lock for the duration of a block.

    The same two properties as the sync lock, for the same reasons: it is
    non-blocking, so a caller learns immediately that another run owns it
    rather than queueing behind work already being done, and it is released
    when the session ends, so a killed process cannot block the job forever.
    """
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(
            connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar_one()
        )
        if not acquired:
            logger.info(
                "advisory_lock_busy",
                extra={"component": component, "lock_key": key},
            )
        yield acquired
    finally:
        if acquired:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()
        connection.close()


__all__ = [
    "SERVICENOW_SYNC_LOCK_KEY",
    "SERVICENOW_SYNC_LOCK_NAME",
    "WHATSAPP_CORRELATION_LOCK_KEY",
    "WHATSAPP_CORRELATION_LOCK_NAME",
    "advisory_lock",
    "advisory_lock_key",
    "servicenow_sync_lock",
]
