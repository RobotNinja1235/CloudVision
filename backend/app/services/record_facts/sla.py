"""Which SLA does each ticket carry?

The Tickets dashboard's False Urgent card counts the tickets that carry one particular SLA - by
the definition's *name* - and are not marked Urgent. The mirror holds neither the SLAs attached to
a ticket (``task_sla``, a table of its own: one row per SLA instance, pointing at the ticket and at
its definition) nor the definitions (``contract_sla``), so this step reads them, in batches and
never one ticket at a time, into three small tables:

``sla_definitions``    every definition's identity and name, refreshed a few times a day (a
                       catalogue of SLAs changes rarely, and a few dozen rows is one request) -
                       and at once, every run, while the definition the card is about is missing,
                       so one created after the last read is found on the next cycle;
``incident_slas``      one row per SLA a ticket carries - the ticket, and which definition;
``incident_sla_checks`` a ticket was looked at, and when. "Carries none" and "not looked at yet"
                       are different facts, and only the second is a reason to say the figure is
                       incomplete.

A ticket is read when it has never been looked at, when it changed after it was last looked at
(a new SLA attaches when a ticket's priority or category moves, and moving them is a change), and
until a look has been made an hour after it was opened - the SLA engine attaches a ticket's first
SLAs a little after the ticket exists, so a look at the second it was created would find none
and be believed.

**A new SLA does not touch its ticket.** The SLA engine inserts a ``task_sla`` row and leaves the
ticket's own ``sys_updated_on`` where it was, so "read it when it changed" alone would never see an
SLA attached to a ticket after it was looked at - which is exactly how a ticket that carries the
wanted SLA came to be counted as one that does not. So every run also asks for the ``task_sla``
rows *created* in the last few days (one small GET, nothing when none) and reads again the tickets
among them that were last looked at before the row appeared.

The ticket's SLAs are replaced as a set each time it is read: an SLA the instance removed is no
longer carried. Only these facts are written, GET only; nothing here touches ServiceNow's data.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, false, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.record_facts import IncidentSla, IncidentSlaCheck, SlaDefinition
from app.models.servicenow import Incident
from app.services.record_facts.results import STEP_FAILED, StepResult
from app.services.record_facts.source import (
    PAGE_SIZE,
    chunked,
    in_clause,
    reference_value,
    text_value,
)
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import parse_servicenow_datetime
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowError,
)
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

STEP = "sla_matches"

#: The SLA engine attaches a ticket's first SLAs shortly after the ticket is created; the ticket is
#: read once more this long after it was opened to catch them.
SETTLE_AFTER_OPENING = timedelta(hours=1)

#: How often the list of definitions is read again.
DEFINITIONS_REFRESH = timedelta(hours=6)

#: How far back newly attached SLAs are looked for, every run. A cycle that missed a few runs
#: still finds what was attached while it was away.
ATTACHED_WINDOW = timedelta(days=3)

#: The most tickets one run reads. A first fill is several runs, not one that never ends.
MAX_PER_RUN = 500


class SlaMatchesService:
    """Reads the SLAs of each ticket that needs it, and the names of the definitions."""

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        *,
        lookback_days: int,
        batch_size: int,
        wanted_name: str | None = None,
        wanted_sys_id: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        #: The definition the False Urgent card is about. When it is not among the definitions held
        #: the list is read again at once - a definition created after the last read must not wait
        #: out the refresh interval and be reported as "not found".
        self._wanted_name = wanted_name
        self._wanted_sys_id = wanted_sys_id
        self._session_factory = session_factory
        self._lookback = timedelta(days=lookback_days)
        self._batch_size = batch_size
        self._clock = clock
        self._definitions_read: datetime | None = None

    # -- the definitions ------------------------------------------------------

    def _wanted_is_held(self) -> bool:
        """Whether the definition the card is about is already in the table."""
        if not self._wanted_name and not self._wanted_sys_id:
            return True
        with self._session_factory() as session:
            query = select(SlaDefinition.sys_id)
            if self._wanted_sys_id:
                query = query.where(SlaDefinition.sys_id == self._wanted_sys_id)
            else:
                query = query.where(SlaDefinition.name == self._wanted_name)
            return session.execute(query.limit(1)).first() is not None

    def _refresh_definitions(self, now: datetime) -> int:
        fresh = self._definitions_read and now - self._definitions_read < DEFINITIONS_REFRESH
        if fresh and self._wanted_is_held():
            return 0
        rows: dict[str, str | None] = {}
        for record in self._client.iter_records(
            "contract_sla",
            query="ORDERBYsys_id",
            fields=["sys_id", "name"],
            page_size=PAGE_SIZE,
        ):
            identity = reference_value(record.get("sys_id"))
            if identity:
                name = text_value(record.get("name"))
                rows[identity] = name.strip() if name else None
        if rows:
            values = [
                {"sys_id": identity, "name": name, "checked_at": now}
                for identity, name in rows.items()
            ]
            with self._session_factory() as session, session.begin():
                statement = pg_insert(SlaDefinition).values(values)
                session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[SlaDefinition.sys_id],
                        set_={
                            "name": statement.excluded.name,
                            "checked_at": statement.excluded.checked_at,
                        },
                    )
                )
                # A definition the instance no longer has is not one any more.
                session.execute(delete(SlaDefinition).where(SlaDefinition.checked_at < now))
        self._definitions_read = now
        return len(rows)

    # -- what is owed ---------------------------------------------------------

    def attached_since_read(self, now: datetime) -> dict[str, datetime]:
        """``ticket sys_id -> when an SLA was last attached to it``, for recent attachments."""
        since = (now - ATTACHED_WINDOW).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        attached: dict[str, datetime] = {}
        for record in self._client.iter_records(
            "task_sla",
            query=f"sys_created_on>={since}^ORDERBYsys_id",
            fields=["task", "sys_created_on"],
            page_size=PAGE_SIZE,
        ):
            ticket = reference_value(record.get("task"))
            created = parse_servicenow_datetime(text_value(record.get("sys_created_on")))
            if ticket and created:
                attached[ticket] = max(created, attached.get(ticket, created))
        return attached

    def _stale_by_attachment(
        self, session: Session, attached: dict[str, datetime]
    ) -> frozenset[str]:
        """The tickets among ``attached`` last looked at before the SLA appeared."""
        if not attached:
            return frozenset()
        rows = session.execute(
            select(IncidentSlaCheck.incident_sys_id, IncidentSlaCheck.checked_at).where(
                IncidentSlaCheck.incident_sys_id.in_(list(attached))
            )
        ).all()
        return frozenset(row[0] for row in rows if row[1] < attached[row[0]])

    def _candidates(
        self, session: Session, now: datetime, attached: frozenset[str] = frozenset()
    ) -> list[Any]:
        owed = or_(
            IncidentSlaCheck.incident_sys_id.is_(None),
            IncidentSlaCheck.source_updated_at < Incident.sys_updated_on,
            IncidentSlaCheck.checked_at < Incident.opened_at + SETTLE_AFTER_OPENING,
            Incident.sys_id.in_(attached) if attached else false(),
        )
        return list(
            session.execute(
                select(Incident.sys_id, Incident.sys_updated_on)
                .select_from(Incident.__table__)
                .outerjoin(
                    IncidentSlaCheck.__table__,
                    IncidentSlaCheck.incident_sys_id == Incident.sys_id,
                )
                .where(Incident.opened_at >= now - self._lookback, owed)
                .order_by(Incident.opened_at.desc(), Incident.sys_id)
                .limit(MAX_PER_RUN)
            ).all()
        )

    # -- the step -------------------------------------------------------------

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        now = self._clock()
        try:
            with access.purpose(access.PURPOSE_SLA_MATCHES):
                result.detail["definitions"] = self._refresh_definitions(now)
                attached = self.attached_since_read(now)
                with self._session_factory() as session:
                    stale = self._stale_by_attachment(session, attached)
                    candidates = self._candidates(session, now, stale)
                result.detail["attached_since_read"] = len(stale)
                result.considered = len(candidates)
                carried = 0
                for batch in chunked(candidates, self._batch_size):
                    carried += self._read_batch(list(batch), now, result)
                result.detail["slas"] = carried
        except ServiceNowError as exc:
            # What was already written stays: every batch is its own transaction. The reason says
            # which kind of failure it was, because the card tells the owner what to fix.
            result.status = STEP_FAILED
            result.reason = (
                "servicenow_forbidden"
                if isinstance(exc, (ServiceNowAuthorizationError, ServiceNowAuthenticationError))
                else "servicenow_unavailable"
            )
            logger.warning(
                "record_facts_sla_matches_failed",
                extra={"component": "record_facts", "error": sanitize_message(exc)},
            )
        return result

    def _read_batch(self, batch: list[Any], now: datetime, result: StepResult) -> int:
        ids = [row.sys_id for row in batch]
        found: list[dict[str, Any]] = []
        for record in self._client.iter_records(
            "task_sla",
            query=f"{in_clause('task', ids)}^ORDERBYsys_id",
            fields=["sys_id", "task", "sla"],
            page_size=PAGE_SIZE,
        ):
            task_sla = reference_value(record.get("sys_id"))
            ticket = reference_value(record.get("task"))
            definition = reference_value(record.get("sla"))
            if task_sla and ticket in ids and definition:
                found.append(
                    {
                        "task_sla_sys_id": task_sla,
                        "incident_sys_id": ticket,
                        "sla_sys_id": definition,
                        "checked_at": now,
                    }
                )

        with self._session_factory() as session, session.begin():
            session.execute(delete(IncidentSla).where(IncidentSla.incident_sys_id.in_(ids)))
            if found:
                session.execute(pg_insert(IncidentSla).values(found))
            checks = [
                {
                    "incident_sys_id": row.sys_id,
                    "source_updated_at": row.sys_updated_on,
                    "checked_at": now,
                }
                for row in batch
            ]
            statement = pg_insert(IncidentSlaCheck).values(checks)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[IncidentSlaCheck.incident_sys_id],
                    set_={
                        "source_updated_at": statement.excluded.source_updated_at,
                        "checked_at": statement.excluded.checked_at,
                    },
                )
            )
        result.written += len(batch)
        return len(found)


__all__ = ["ATTACHED_WINDOW", "MAX_PER_RUN", "SETTLE_AFTER_OPENING", "STEP", "SlaMatchesService"]
