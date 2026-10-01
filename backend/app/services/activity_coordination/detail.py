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

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.servicenow import (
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
    )


def read_summary(session: Session, sys_id: str) -> MirrorSummary | None:
    row = session.execute(
        select(ChangeRequest).where(ChangeRequest.sys_id == sys_id)
    ).scalar_one_or_none()
    return None if row is None else _summary(row)


def read_summaries(session: Session, sys_ids: Iterable[str]) -> dict[str, MirrorSummary]:
    """Every known activity among `sys_ids`, in one statement. Unknown ones are absent."""
    wanted = list(dict.fromkeys(sys_ids))
    if not wanted:
        return {}
    rows = session.execute(select(ChangeRequest).where(ChangeRequest.sys_id.in_(wanted))).scalars()
    return {row.sys_id: _summary(row) for row in rows}


__all__ = [
    "MirrorSummary",
    "open_client",
    "read_summaries",
    "read_summary",
]
