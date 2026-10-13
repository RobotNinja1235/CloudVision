"""When was each ticket first answered?

The first response is the earliest entry in the ticket's customer-visible journal (``comments``,
the "additional comments" a customer sees) written by someone **other than the caller**. It is
read from ``sys_journal_field`` - the one place the whole journal lives, because the ``comments``
column on ``incident`` holds only the latest entry - and stored as one row per ticket in
``incident_first_responses``.

Three things this step refuses to do, because each would draw a believable number out of
nothing:

* It does not read the ticket's creation time as a response. A ticket with no journal answer has
  ``first_response_at = NULL`` - "looked, and nobody has answered" - and the dashboard leaves it
  out of the average.
* It does not count the caller's own comments. They are the customer talking, not the team
  answering; the caller's ServiceNow user name is read once per batch and their entries skipped.
* It does not read work notes. They are internal and a customer never saw them.

It reads only what it must: tickets with no row yet, and tickets with a row that found nobody
and may have been answered since - an hour later for an open ticket, and once more after it
closes. A ticket that was answered is never read again.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.record_facts import IncidentFirstResponse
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
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

STEP = "first_response"

#: An open ticket that nobody had answered is looked at again after this long.
RECHECK_OPEN_AFTER = timedelta(hours=1)

#: The most tickets one run reads. A first fill is several runs, not one that never ends.
MAX_PER_RUN = 500


class FirstResponseService:
    """Reads the first answer of each ticket that may have one, and stores it."""

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        *,
        lookback_days: int,
        batch_size: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._lookback = timedelta(days=lookback_days)
        self._batch_size = batch_size
        self._clock = clock

    # -- what is owed ---------------------------------------------------------

    def _candidates(self, session: Session, now: datetime) -> list[tuple[str, str | None]]:
        """Tickets to read: ``(sys_id, caller)``, newest first."""
        closed = func.coalesce(Incident.closed_at, Incident.resolved_at)
        owed = or_(
            IncidentFirstResponse.incident_sys_id.is_(None),
            and_(
                IncidentFirstResponse.first_response_at.is_(None),
                or_(
                    # Open (or closed with no closing time): look again after a while.
                    and_(
                        closed.is_(None),
                        IncidentFirstResponse.checked_at < now - RECHECK_OPEN_AFTER,
                    ),
                    # Closed: one last look, after the closing, and then never again.
                    and_(closed.isnot(None), IncidentFirstResponse.checked_at < closed),
                ),
            ),
        )
        rows = session.execute(
            select(Incident.sys_id, Incident.caller_id)
            .select_from(Incident.__table__)
            .outerjoin(
                IncidentFirstResponse.__table__,
                IncidentFirstResponse.incident_sys_id == Incident.sys_id,
            )
            .where(Incident.opened_at >= now - self._lookback, owed)
            .order_by(Incident.opened_at.desc(), Incident.sys_id)
            .limit(MAX_PER_RUN)
        ).all()
        return [(row.sys_id, row.caller_id) for row in rows]

    # -- reading ServiceNow ---------------------------------------------------

    def _user_names(self, user_ids: list[str]) -> dict[str, str]:
        """``sys_id -> user_name`` for the callers of a batch."""
        names: dict[str, str] = {}
        for chunk in chunked(sorted(set(user_ids)), self._batch_size):
            for record in self._client.iter_records(
                "sys_user",
                query=in_clause("sys_id", chunk),
                fields=["sys_id", "user_name"],
                page_size=PAGE_SIZE,
            ):
                identity = reference_value(record.get("sys_id"))
                name = text_value(record.get("user_name"))
                if identity and name:
                    names[identity] = name.strip().lower()
        return names

    def _journal(self, ticket_ids: list[str]) -> list[dict[str, Any]]:
        """Every customer-visible journal entry of these tickets, oldest first."""
        return list(
            self._client.iter_records(
                "sys_journal_field",
                query=(
                    "name=incident^element=comments"
                    f"^{in_clause('element_id', ticket_ids)}"
                    "^ORDERBYsys_created_on^ORDERBYsys_id"
                ),
                fields=["element_id", "sys_created_on", "sys_created_by"],
                page_size=PAGE_SIZE,
            )
        )

    # -- the step -------------------------------------------------------------

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        now = self._clock()
        with self._session_factory() as session:
            candidates = self._candidates(session, now)
        result.considered = len(candidates)
        if not candidates:
            return result

        answered = 0
        try:
            with access.purpose(access.PURPOSE_FIRST_RESPONSE):
                for batch in chunked(candidates, self._batch_size):
                    answered += self._read_batch(list(batch), now, result)
        except ServiceNowError as exc:
            # What was already written stays: every batch is its own transaction.
            result.status = STEP_FAILED
            result.reason = "servicenow_unavailable"
            logger.warning(
                "record_facts_first_response_failed",
                extra={"component": "record_facts", "error": sanitize_message(exc)},
            )
        result.detail["answered"] = answered
        return result

    def _read_batch(
        self, batch: list[tuple[str, str | None]], now: datetime, result: StepResult
    ) -> int:
        ticket_ids = [sys_id for sys_id, _ in batch]
        callers = self._user_names([caller for _, caller in batch if caller])
        caller_of = {sys_id: callers.get(caller) if caller else None for sys_id, caller in batch}

        first: dict[str, tuple[datetime, str | None]] = {}
        for entry in self._journal(ticket_ids):
            ticket = reference_value(entry.get("element_id"))
            written = parse_servicenow_datetime(text_value(entry.get("sys_created_on")))
            author = (text_value(entry.get("sys_created_by")) or "").strip()
            if ticket is None or written is None or ticket in first:
                continue
            # The caller talking is not the team answering.
            if author and author.lower() == caller_of.get(ticket):
                continue
            first[ticket] = (written, author or None)

        rows = [
            {
                "incident_sys_id": sys_id,
                "first_response_at": first[sys_id][0] if sys_id in first else None,
                "responder": first[sys_id][1] if sys_id in first else None,
                "checked_at": now,
            }
            for sys_id in ticket_ids
        ]
        with self._session_factory() as session, session.begin():
            statement = pg_insert(IncidentFirstResponse).values(rows)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[IncidentFirstResponse.incident_sys_id],
                    set_={
                        "first_response_at": statement.excluded.first_response_at,
                        "responder": statement.excluded.responder,
                        "checked_at": statement.excluded.checked_at,
                    },
                )
            )
        result.written += len(rows)
        return len(first)


__all__ = ["MAX_PER_RUN", "RECHECK_OPEN_AFTER", "STEP", "FirstResponseService"]
