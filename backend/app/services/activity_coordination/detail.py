"""The mirror's summary of a Change: what the board drew, and what the record opens with.

The summary comes from the local mirror. It is synchronised and it answers
instantly, so the record can open with the facts the reader clicked on even when
ServiceNow is slow or unreachable - and so it can be read for a whole set of
activities in one statement, which is what the background loading of a board's
records needs.

What the instance holds beyond the mirror - the form's own fields, the related
tables, the files - is read live, and is in :mod:`.record`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.change_analysis import ChangeStateHistory
from app.models.servicenow import (
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_LABELS,
    CHANGE_U_TYPE_LABELS,
    ChangeRequest,
)
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig


def open_client(settings: Settings) -> ServiceNowClient:
    """A read-only client. Raises ServiceNowConfigurationError when unconfigured."""
    return ServiceNowClient(ServiceNowConfig.from_settings(settings))


@dataclass(frozen=True)
class MirrorSummary:
    sys_id: str
    number: str | None
    title: str | None
    team: str | None
    service: str | None
    planned_start: datetime | None
    planned_end: datetime | None
    u_state: int | None
    state_label: str | None
    u_type: int | None
    type_label: str | None
    planned_duration_seconds: int | None
    actual_start: datetime | None
    actual_end: datetime | None
    change_type: str | None
    #: What a finished activity overran by: how long it actually took, how late it ended and by what
    #: percentage it exceeded its plan. ``None`` where the instance holds no value.
    actual_duration_seconds: int | None = None
    delay_seconds: int | None = None
    percents_exceeded: float | None = None
    #: When the activity entered the status it has now, as far as CloudVision observed it;
    #: ``None`` when that moment was never seen (see :func:`read_state_since`).
    state_since: datetime | None = None


def _seconds(value: timedelta | None) -> int | None:
    return None if value is None else int(value.total_seconds())


def _label(labels: dict[int, str], value: int | None) -> str | None:
    if value is None:
        return None
    return labels.get(value, f"מצב {value}")


def _summary(row: ChangeRequest) -> MirrorSummary:
    return MirrorSummary(
        sys_id=row.sys_id,
        number=row.number,
        title=row.short_description,
        team=(row.assignment_group or "").strip() or None,
        service=(row.business_service or "").strip() or None,
        planned_start=row.start_date,
        planned_end=row.end_date,
        u_state=row.u_state,
        state_label=_label(CHANGE_U_STATE_LABELS, row.u_state),
        u_type=row.u_type,
        type_label=(
            None
            if row.u_type is None
            else CHANGE_U_TYPE_LABELS.get(row.u_type, f"סוג {row.u_type}")
        ),
        planned_duration_seconds=_seconds(row.db_duration),
        actual_start=row.db_actual_start_date,
        actual_end=row.db_actual_end_date,
        change_type=row.db_change_type,
        actual_duration_seconds=_seconds(row.db_actual_duration),
        delay_seconds=_seconds(row.db_delay_duration),
        percents_exceeded=(
            None
            if row.db_actual_percents_exceeded is None
            else float(row.db_actual_percents_exceeded)
        ),
    )


def read_state_since(session: Session, rows: Sequence[ChangeRequest]) -> dict[str, datetime]:
    """When each of these activities entered the status it has now, in one statement.

    The mirror holds only the latest row, so the moment of a status change is not on it.
    The source of the moment is the transition CloudVision observed: the newest
    ``change_state_history`` entry whose *new* state is the activity's current one, at the
    source's own ``sys_updated_on`` of that update. An activity that was already in its
    state when CloudVision first saw it has no such entry, and neither does one whose
    entry predates the history - for those the moment is **not known** and is left out:
    ``sys_updated_on`` is the last change of *anything*, so using it would state a time
    the activity never entered the status at. The one honest second source is a closed
    activity's ``db_actual_end_date``, which ChangeForge sets to the source time of the
    transition into Closed.
    """
    pairs = [(row.sys_id, row.u_state) for row in rows if row.u_state is not None]
    since: dict[str, datetime] = {}
    if pairs:
        found = session.execute(
            select(
                ChangeStateHistory.change_sys_id,
                func.max(ChangeStateHistory.source_sys_updated_on),
            )
            .where(
                tuple_(ChangeStateHistory.change_sys_id, ChangeStateHistory.new_state).in_(pairs)
            )
            .group_by(ChangeStateHistory.change_sys_id, ChangeStateHistory.new_state)
        ).all()
        since = {sys_id: moment for sys_id, moment in found}
    for row in rows:
        if (
            row.sys_id not in since
            and row.u_state == CHANGE_U_STATE_CLOSED
            and row.db_actual_end_date is not None
        ):
            since[row.sys_id] = row.db_actual_end_date
    return since


def read_summary(session: Session, sys_id: str) -> MirrorSummary | None:
    row = session.execute(
        select(ChangeRequest).where(ChangeRequest.sys_id == sys_id)
    ).scalar_one_or_none()
    if row is None:
        return None
    return replace(_summary(row), state_since=read_state_since(session, [row]).get(sys_id))


def read_summaries(session: Session, sys_ids: Iterable[str]) -> dict[str, MirrorSummary]:
    """Every known activity among `sys_ids`, in one statement. Unknown ones are absent."""
    wanted = list(dict.fromkeys(sys_ids))
    if not wanted:
        return {}
    rows = list(
        session.execute(select(ChangeRequest).where(ChangeRequest.sys_id.in_(wanted))).scalars()
    )
    since = read_state_since(session, rows)
    return {row.sys_id: replace(_summary(row), state_since=since.get(row.sys_id)) for row in rows}


__all__ = [
    "MirrorSummary",
    "open_client",
    "read_state_since",
    "read_summaries",
    "read_summary",
]
