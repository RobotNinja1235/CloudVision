"""Keeping the hourly pull alive through a sleep, a lost network and a database that is not back.

The scheduler is a process on the owner's own machine. The machine sleeps; the network takes a few
seconds (sometimes minutes) to come back after it wakes; the database is a container that may be a
little behind. None of that may cost the pull anything it cannot get back, and none of it may need a
person to start anything again (the owner's rule, 2026-11-06: "if I put the machine to sleep, it
returns to work; no more problems in the ServiceNow sync").

What was already true, and stays: the schedule fires late jobs once (``coalesce``, no misfire
limit), and every window starts at the table's own position, so a round that runs after a night
asleep reads the whole gap. What this adds:

* **A resume is noticed** (:class:`ResumeWatch`): a heartbeat on the wall clock sees a gap that no
  busy process explains - the machine was asleep - and says so once. The scheduler then drops every
  pooled database connection (they died with the machine's connections) and wakes the schedule, so
  what fell due while asleep runs now and not when the process's own timer happens to wake.
* **A round waits for what it needs** (:func:`wait_until_ready`): the database answers ``SELECT 1``
  and the ServiceNow host accepts a TCP connection (no request is made - nothing reaches the
  instance's transaction log). A round that cannot get both within a short wait does not start, and
  does not spend the slot's budget: the budget is claimed *before* a request leaves, so a request
  sent into a network that was not back would have used up the hour for nothing. It is tried again
  in a couple of minutes, inside the same slot.

Nothing here reads or writes ServiceNow, and nothing here changes what a round reads.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine, text

from app.core.logging import get_logger

logger = get_logger(__name__)

COMPONENT = "cloudvision_resilience"

#: What a missing piece is called in a log line and in a skipped job's reason.
MISSING_DATABASE = "database"
MISSING_NETWORK = "network"


@dataclass(frozen=True)
class Readiness:
    """Whether a round may start now, and what it was waiting for when it may not."""

    ready: bool
    waited_seconds: float = 0.0
    missing: str | None = None


def database_answers(engine: Engine) -> bool:
    """Whether the database answers a trivial query (a fresh connection is made if need be)."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - any failure to ask is "not ready"
        return False
    return True


def host_answers(host: str, port: int = 443, *, timeout: float = 3.0) -> bool:
    """Whether a TCP connection to the host opens: the name resolves and something answers.

    No HTTP request is made - the connection is closed unused - so this never appears in the
    instance's log as a transaction and never counts against the hourly budget.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_until_ready(
    *,
    database: Callable[[], bool],
    network: Callable[[], bool],
    wait_seconds: float,
    poll_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Readiness:
    """Poll until both answer, or until ``wait_seconds`` have passed (then say what was missing)."""
    started = clock()
    while True:
        database_ok = database()
        network_ok = network() if database_ok else False
        if database_ok and network_ok:
            return Readiness(True, clock() - started)
        waited = clock() - started
        if waited >= wait_seconds:
            return Readiness(
                False, waited, MISSING_DATABASE if not database_ok else MISSING_NETWORK
            )
        sleep(min(poll_seconds, max(wait_seconds - waited, 0.0)))


class ResumeWatch:
    """Notices that the process was frozen - the machine slept - and calls ``on_resume`` once.

    A heartbeat on the **wall** clock: a sleeping machine stops every clock a process could use to
    time itself, but the wall clock is set right on waking, so the gap between two beats is the
    sleep
    (plus the beat). A gap above ``gap_seconds`` beyond the beat is a resume; a loaded process does
    not produce one. ``on_resume`` is given the length of the gap in seconds and must not raise (an
    error in it is logged and the watch goes on).
    """

    def __init__(
        self,
        on_resume: Callable[[float], None],
        *,
        beat_seconds: float = 15.0,
        gap_seconds: float = 60.0,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._on_resume = on_resume
        self._beat = beat_seconds
        self._gap = gap_seconds
        self._clock = wall_clock
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self, last: float) -> float:
        """One heartbeat: the time of this beat, after calling ``on_resume`` if a sleep was seen."""
        now = self._clock()
        away = now - last
        if away - self._beat > self._gap:
            try:
                self._on_resume(away)
            except Exception:  # noqa: BLE001 - the watch must outlive a failure in its handler
                logger.exception(
                    "cloudvision_resume_handler_failed", extra={"component": COMPONENT}
                )
        return now

    def _run(self) -> None:
        last = self._clock()
        while not self._stopped.wait(self._beat):
            last = self.beat(last)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="cloudvision-resume-watch", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


__all__ = [
    "COMPONENT",
    "MISSING_DATABASE",
    "MISSING_NETWORK",
    "Readiness",
    "ResumeWatch",
    "database_answers",
    "host_answers",
    "wait_until_ready",
]
