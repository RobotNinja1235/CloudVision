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
from contextvars import ContextVar

from sqlalchemy import Engine, text

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Namespaces the keys are derived from. Deliberately explicit.
SERVICENOW_SYNC_LOCK_NAME = "cloudvision:servicenow:incremental_sync"
WHATSAPP_CORRELATION_LOCK_NAME = "cloudvision:whatsapp:correlation_rebuild"

#: The **single WhatsApp writer**. Held across the whole state transition that
#: has to be serialised - ingest, project, publish, and the promotion of the
#: staged candidate to the canonical export - not just around one database call.
#:
#: An independent review pointed out why the narrower scope was not enough:
#: upload A and upload B could each take a lock for their own database work,
#: release it, and then race on the *filesystem*, so the later-published
#: boundary could end up beside the earlier file. Whatever is serialised has to
#: include the promotion, because the canonical file and the published boundary
#: are two halves of one fact.
WHATSAPP_WRITER_LOCK_NAME = "cloudvision:whatsapp:writer"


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
def _fenced(engine: Engine, key: int, acquired: bool) -> Iterator[None]:
    """Once the lock is held: take its fencing token and carry it through the block.

    Only inside a ServiceNow synchronisation context (the others - WhatsApp, search - have none),
    and imported here because this module is a leaf the rest of the package imports.
    """
    if not acquired:
        yield
        return
    from app.services.sync import fencing

    with fencing.fenced(engine, key):
        yield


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
        with _fenced(engine, key, acquired):
            yield acquired
    finally:
        if acquired:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()
        connection.close()


WHATSAPP_CORRELATION_LOCK_KEY = advisory_lock_key(WHATSAPP_CORRELATION_LOCK_NAME)
WHATSAPP_WRITER_LOCK_KEY = advisory_lock_key(WHATSAPP_WRITER_LOCK_NAME)


#: Whether *this* execution context already holds the WhatsApp writer lock.
#:
#: The lock is a PostgreSQL advisory lock taken on its own connection, so a
#: second acquire from the same process would be a second *session* and would
#: block against itself. The upload route holds the lock across a transition
#: wider than any single component - ingest, publish, and the filesystem
#: promotion - and calls the importer inside it; the importer must also be safe
#: to call directly from the CLI and from recovery, where nobody holds it yet.
#:
#: A context variable rather than a thread local: the route is async, and the
#: work runs in a worker thread that inherits the context.
_writer_held: ContextVar[bool] = ContextVar("cloudvision_whatsapp_writer_held", default=False)


def writer_lock_is_held() -> bool:
    """Whether this context already holds the WhatsApp writer lock.

    Exposed so a caller that must run *inside* the lock can be shown to. The
    re-entrancy above makes an inner acquisition invisible - which is the point,
    but it also means "did this run under the lock" cannot be observed from the
    outside, and that is exactly the property an independent review found
    missing when the destructive reinterpretation released the lock halfway
    through.
    """
    return _writer_held.get()


@contextmanager
def _hold_writer_lock(
    engine: Engine, *, component: str, blocking: bool, timeout_seconds: float
) -> Iterator[bool]:
    """The one implementation of taking the WhatsApp writer lock.

    **Every path that mutates WhatsApp state takes this**: the upload, the CLI
    importer, the operator's reinterpretation and the monitor's recovery. An
    independent review pointed out that a lock held around one component's
    database work is not a writer lock at all - two uploads could each do their
    own work and then race on the canonical file - so what this guards is the
    whole transition, filesystem promotion included.

    **Re-entrant within one execution context, exclusive across processes.** The
    outermost holder takes the real advisory lock; an inner acquire sees the
    context variable and is a no-op. That re-entrancy is the whole reason this
    exists rather than the generic :func:`advisory_lock`, and taking the same
    key through both is a deadlock: the generic helper does not set the context
    variable, so an inner acquire asks PostgreSQL for a key its own caller is
    already holding *on a different pooled connection*, and waits for itself
    until the timeout. That is exactly what the upload endpoint did - the route
    took the key with the try-helper and the importer inside it took the same
    key with this one - and every confirmed upload stalled for two minutes and
    then failed. **Nothing may take `WHATSAPP_WRITER_LOCK_KEY` except through
    this function.**
    """
    if _writer_held.get():
        yield True
        return

    token = _writer_held.set(True)
    connection = engine.connect()
    acquired = False
    try:
        if blocking:
            # `set_config` rather than `SET`: the latter cannot take a bound
            # parameter, and `SET LOCAL` would additionally need a transaction
            # to be local to. `false` means session scope, which is this
            # connection and lives exactly as long as the lock does.
            connection.execute(
                text("SELECT set_config('lock_timeout', :ms, false)"),
                {"ms": str(int(timeout_seconds * 1000))},
            )
            connection.execute(
                text("SELECT pg_advisory_lock(:key)"), {"key": WHATSAPP_WRITER_LOCK_KEY}
            )
            acquired = True
        else:
            acquired = bool(
                connection.execute(
                    text("SELECT pg_try_advisory_lock(:key)"),
                    {"key": WHATSAPP_WRITER_LOCK_KEY},
                ).scalar()
            )
        connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": WHATSAPP_WRITER_LOCK_KEY}
                )
                connection.commit()
    finally:
        connection.close()
        _writer_held.reset(token)
        logger.debug(
            "whatsapp_writer_lock_released",
            extra={
                "component": component,
                "lock_key": WHATSAPP_WRITER_LOCK_KEY,
                "acquired": acquired,
            },
        )


@contextmanager
def whatsapp_writer_lock(
    engine: Engine, *, component: str, timeout_seconds: float = 120.0
) -> Iterator[None]:
    """Hold the WhatsApp writer lock, queueing briefly if somebody else has it.

    For the paths that must do the work rather than report that they could not:
    the CLI importer, the operator's reinterpretation, the monitor's recovery.
    `lock_timeout` bounds the wait so a stuck holder surfaces as an error rather
    than a hang.
    """
    with _hold_writer_lock(
        engine, component=component, blocking=True, timeout_seconds=timeout_seconds
    ):
        yield


@contextmanager
def try_whatsapp_writer_lock(engine: Engine, *, component: str) -> Iterator[bool]:
    """Take the WhatsApp writer lock if it is free, and say so if it is not.

    For a caller holding an HTTP request open, where "another import is in
    progress, try again" is a better answer than two minutes of silence.

    Yields whether it was acquired, and yields ``True`` when this context
    already holds it - which is what makes an importer called inside this block
    re-entrant rather than deadlocked against its own caller.
    """
    with _hold_writer_lock(
        engine, component=component, blocking=False, timeout_seconds=0.0
    ) as acquired:
        yield acquired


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
        with _fenced(engine, key, acquired):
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
    "WHATSAPP_WRITER_LOCK_KEY",
    "WHATSAPP_WRITER_LOCK_NAME",
    "advisory_lock",
    "advisory_lock_key",
    "try_whatsapp_writer_lock",
    "whatsapp_writer_lock",
    "writer_lock_is_held",
    "servicenow_sync_lock",
]
