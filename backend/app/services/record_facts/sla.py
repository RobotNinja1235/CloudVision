"""Which SLA does each ticket carry?

The Tickets dashboard's False Urgent card counts the tickets that carry one particular SLA - by
the definition's *name* - and are not marked Urgent. The mirror holds neither the SLAs attached to
a ticket (``task_sla``, a table of its own: one row per SLA instance, pointing at the ticket and at
its definition) nor the definitions (``contract_sla``), so they are read by the hourly feeds
(:mod:`app.services.sync.feeds`) - each table **once a round**, by time, for every ticket at once -
and this step turns what the feeds hold into three small tables:

``sla_definitions``    every definition's identity and name;
``incident_slas``      one row per SLA a ticket carries - the ticket, and which definition;
``incident_sla_checks`` a ticket was looked at, and when. "Carries none" and "not looked at yet"
                       are different facts, and only the second is a reason to say the figure is
                       incomplete.

**It does not ask ServiceNow.** Nothing here makes a request: a ticket is not looked up, and a
definition that was created a moment ago is found because the definitions feed reads everything the
source changed since its last round, not because a missing one triggers another read.

**A new SLA does not touch its ticket.** The SLA engine inserts a ``task_sla`` row and leaves the
ticket's own ``sys_updated_on`` where it was. That is why the feed is read by the ``task_sla``
row's own time: an SLA attached to a ticket after the ticket was looked at arrives as a row of its
own, and is matched to the ticket here whenever the ticket is in the mirror - however late that is.

**What counts as "looked at".** A ticket is marked looked at only once the ``task_sla`` feed
covers it: it was opened at or after the feed's baseline, and the feed has read through an hour
after it opened (the engine attaches a ticket's first SLAs a little after the ticket exists, so a
look at the second it was created would find none and be believed). A ticket opened before the
baseline is not marked: the feed never saw what was attached to it before, and "looked at" would
be a claim nobody checked.

SLAs are only ever added or corrected here. An SLA the instance removed from a ticket is not
removed (no deletions are read), and a ticket's SLAs are not replaced as a set. GET only; nothing
here touches ServiceNow at all.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.record_facts.feed_source import REASON_BASELINE_MISSING, coverage
from app.services.record_facts.results import STEP_DISABLED, StepResult
from app.services.servicenow.registry import get_registry
from app.services.sync import sla_response, sla_scope

logger = get_logger(__name__)

STEP = "sla_matches"

#: Why the step did not run when the registry has its sources switched off.
REASON_SOURCE_DISABLED = "source_disabled"

TASK_SLA = "task_sla"
CONTRACT_SLA = "contract_sla"
FEEDS = (TASK_SLA, CONTRACT_SLA)


def required_sources() -> tuple[str, ...]:
    """The SLA tables the hourly feeds have to read.

    With ``FALSE_URGENT_SLA_SYS_ID`` set the wanted definition is known - its id is the setting and
    its name is ``FALSE_URGENT_SLA_NAME`` - so ``contract_sla`` is not read at all: one request an
    hour less, for a table that answers "nothing changed" almost every time. (The second definition,
    ``Resolved Incident``, is named the same way when ``RESOLVED_INCIDENT_SLA_SYS_ID`` is given; it
    does not bring the table back: nothing on the dashboards needs that definition's name.)
    """
    return (TASK_SLA,) if get_settings().false_urgent_sla_sys_id else FEEDS


#: The SLA engine attaches a ticket's first SLAs shortly after the ticket is created; a ticket is
#: called looked at only when the feed has read this long past the moment it opened.
SETTLE_AFTER_OPENING = timedelta(hours=1)


class SlaMatchesService:
    """Turns the feeds' ``task_sla`` and ``contract_sla`` rows into the tickets' SLAs."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        lookback_days: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._lookback = timedelta(days=lookback_days)
        self._clock = clock

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        now = self._clock()
        registry = get_registry()
        needed = required_sources()
        off = [table for table in needed if not registry.source(table).enabled]
        if sla_response.wanted(registry) and not sla_response.combined(registry):
            # ``task_sla`` is read for the first answers alone (one owner per table): the staged
            # feed this step joins is not built, so what it holds is not kept up. (The
            # demonstration's read is the combined one: it stages the card's rows, and this runs.)
            off = sorted({*off, TASK_SLA})
        if off:
            # The owner cancelled pulling task_sla, and this step is a join over it: with it off the
            # step says so (and keeps what it already holds) instead of reporting a quiet success.
            result.status = STEP_DISABLED
            result.reason = REASON_SOURCE_DISABLED
            result.detail["disabled_sources"] = off
            return result
        with self._session_factory() as session:
            task_sla = coverage(session, TASK_SLA)
            missing = [TASK_SLA] if task_sla is None else []
            if CONTRACT_SLA in needed and coverage(session, CONTRACT_SLA) is None:
                missing.append(CONTRACT_SLA)
            if task_sla is None or missing:
                result.status = STEP_DISABLED
                result.reason = REASON_BASELINE_MISSING
                result.detail["missing"] = missing
                return result

        with self._session_factory() as session, session.begin():
            settings = get_settings()
            if settings.false_urgent_sla_sys_id:
                # The definitions are given, not read: their ids and their names are the settings
                # (the Urgent one always; the other when the owner wrote its id).
                definitions = 0
                for sys_id, name in sla_scope.known_ids(settings).items():
                    named = session.execute(
                        text(
                            """
                            INSERT INTO sla_definitions (sys_id, name, checked_at)
                            VALUES (:sys_id, :name, :now)
                            ON CONFLICT (sys_id) DO UPDATE
                              SET name = EXCLUDED.name, checked_at = EXCLUDED.checked_at
                            """
                        ),
                        {"sys_id": sys_id, "name": name, "now": now},
                    )
                    definitions += named.rowcount
            else:
                # Every definition the feed holds, by name. Replayed rows change nothing.
                named = session.execute(
                    text(
                        """
                        INSERT INTO sla_definitions (sys_id, name, checked_at)
                        SELECT sys_id, payload ->> 'name', :now
                        FROM servicenow_feed_rows
                        WHERE source_table = 'contract_sla'
                        ON CONFLICT (sys_id) DO UPDATE
                          SET name = EXCLUDED.name, checked_at = EXCLUDED.checked_at
                        """
                    ),
                    {"now": now},
                )
            result.detail["definitions"] = (
                definitions if settings.false_urgent_sla_sys_id else named.rowcount
            )

            # Every SLA of a ticket that is in the mirror. A ticket that arrives later is matched
            # by the next run: the feed row is kept, and this is a join, not a read.
            attached = session.execute(
                text(
                    """
                    INSERT INTO incident_slas
                      (task_sla_sys_id, incident_sys_id, sla_sys_id, checked_at)
                    SELECT f.sys_id, f.payload ->> 'task', f.payload ->> 'sla', :now
                    FROM servicenow_feed_rows f
                    JOIN incident i ON i.sys_id = f.payload ->> 'task'
                    WHERE f.source_table = 'task_sla' AND f.payload ->> 'sla' IS NOT NULL
                    ON CONFLICT (task_sla_sys_id) DO UPDATE
                      SET sla_sys_id = EXCLUDED.sla_sys_id,
                          incident_sys_id = EXCLUDED.incident_sys_id,
                          checked_at = EXCLUDED.checked_at
                      WHERE incident_slas.sla_sys_id IS DISTINCT FROM EXCLUDED.sla_sys_id
                         OR incident_slas.incident_sys_id IS DISTINCT FROM EXCLUDED.incident_sys_id
                    """
                ),
                {"now": now},
            )
            result.detail["slas"] = attached.rowcount

            # Looked at: only the tickets the task_sla feed can speak for, and only once it has
            # read through an hour past the ticket's opening.
            looked = session.execute(
                text(
                    """
                    INSERT INTO incident_sla_checks (incident_sys_id, source_updated_at, checked_at)
                    SELECT i.sys_id, i.sys_updated_on, :now
                    FROM incident i
                    WHERE i.opened_at >= :since
                      AND i.opened_at >= :baseline
                      AND i.opened_at + :settle <= :read_through
                    ON CONFLICT (incident_sys_id) DO NOTHING
                    """
                ),
                {
                    "now": now,
                    "since": now - self._lookback,
                    "baseline": task_sla.baseline,
                    "settle": SETTLE_AFTER_OPENING,
                    "read_through": task_sla.read_through,
                },
            )
            result.written = looked.rowcount
            result.considered = looked.rowcount
        return result


__all__ = ["FEEDS", "SETTLE_AFTER_OPENING", "STEP", "SlaMatchesService", "required_sources"]
