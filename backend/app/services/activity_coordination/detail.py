"""One Change, in full: the mirror's summary plus the instance's own form.

Two authorities, deliberately kept apart:

**The summary comes from the local mirror.** It is what the board drew, it is
synchronised and it answers instantly, so the modal can open with the facts the
reader clicked on even when ServiceNow is slow or unreachable.

**The rest of the form is read live, and laid out the way the instance lays it
out.** The mirror holds thirteen fields; the company form holds many more, and
the two instances CloudVision knows do not share a form. So the field list is
not written here: it is the Default-view form layout, read from the instance's
metadata (:mod:`.metadata`), with labels and types from its dictionary.

What is left out, and why, is returned with the form rather than hidden:
activity-stream (journal) fields, secret-typed fields, dot-walked references
and elements the dictionary does not know.

When the live form and the mirror disagree about the planned window, the
response says so. The detail is fresher than the board, and presenting two
different schedules as one snapshot would be the quiet kind of wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.servicenow import (
    CHANGE_U_STATE_LABELS,
    CHANGE_U_TYPE_LABELS,
    ChangeRequest,
)
from app.services.activity_coordination import metadata
from app.services.activity_coordination.values import FieldValue, convert
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowError,
    ServiceNowNotFoundError,
)

#: Fields the summary grid reads from the live record when the instance has
#: them. Standard Change columns; each is used only if the dictionary confirms it.
SUMMARY_SOURCE_FIELDS = ("risk", "impact", "assigned_to", "work_start", "work_end")

#: The narrative block, in reading order, with the product's headings. Standard
#: Change columns again, and again only when the dictionary has them.
NARRATIVE_FIELDS: tuple[tuple[str, str], ...] = (
    ("description", "תיאור"),
    ("implementation_plan", "תוכנית יישום"),
    ("test_plan", "אימות"),
    ("backout_plan", "ביטול (Rollback)"),
)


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


@dataclass(frozen=True)
class FormSectionValues:
    caption: str
    fields: list[FieldValue]


@dataclass(frozen=True)
class LiveForm:
    #: ``loaded`` / ``not_configured`` / ``forbidden`` / ``not_found`` / ``error``.
    state: str
    sections: list[FormSectionValues] = field(default_factory=list)
    narrative: list[FieldValue] = field(default_factory=list)
    extras: dict[str, FieldValue] = field(default_factory=dict)
    #: ``(field, reason)`` for every form element deliberately not shown.
    excluded: list[tuple[str, str]] = field(default_factory=list)
    #: True when the live planned window differs from the mirror's.
    schedule_changed: bool = False
    fetched_at: datetime | None = None


def _seconds(value: timedelta | None) -> int | None:
    return None if value is None else int(value.total_seconds())


def _label(labels: dict[int, str], value: int | None) -> str | None:
    if value is None:
        return None
    return labels.get(value, f"מצב {value}")


def read_summary(session: Session, sys_id: str) -> MirrorSummary | None:
    row = session.execute(
        select(ChangeRequest).where(ChangeRequest.sys_id == sys_id)
    ).scalar_one_or_none()
    if row is None:
        return None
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


def _exclusion(element: str, dictionary: dict[str, metadata.FieldMeta]) -> str | None:
    if "." in element:
        return "dot_walked"
    meta = dictionary.get(element)
    if meta is None:
        return "not_in_dictionary"
    if meta.internal_type in {"journal", "journal_input", "journal_list"}:
        return "activity_stream"
    if meta.internal_type in {"password", "password2"}:
        return "secret"
    return None


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def read_live_form(
    client: ServiceNowClient, sys_id: str, summary: MirrorSummary, *, ttl_seconds: float
) -> LiveForm:
    """The Default-view form of one Change, read from the instance."""
    host = client.host
    table = metadata.CHANGE_TABLE
    try:
        dictionary = metadata.cached(
            (host, "dictionary", table),
            ttl_seconds,
            lambda: metadata.read_dictionary(client, table, inherited=True),
        )
        layout = metadata.cached(
            (host, "form", table), ttl_seconds, lambda: metadata.read_form_layout(client, table)
        )

        excluded: list[tuple[str, str]] = []
        placed: list[tuple[str, list[str]]] = []
        for section in layout:
            names: list[str] = []
            for element in section.elements:
                reason = _exclusion(element, dictionary)
                if reason:
                    excluded.append((element, reason))
                elif element not in names:
                    names.append(element)
            placed.append((section.caption, names))

        wanted: list[str] = []
        for _, names in placed:
            wanted.extend(names)
        extras = [name for name in SUMMARY_SOURCE_FIELDS if name in dictionary]
        narrative = [name for name, _ in NARRATIVE_FIELDS if name in dictionary]
        for name in [*extras, *narrative, "start_date", "end_date"]:
            if name in dictionary and name not in wanted:
                wanted.append(name)

        record: dict[str, Any] = client.get_record(
            table, sys_id, fields=["sys_id", *wanted], display_value="all"
        )
    except ServiceNowNotFoundError:
        return LiveForm(state="not_found")
    except ServiceNowAuthorizationError:
        return LiveForm(state="forbidden")
    except ServiceNowError:
        return LiveForm(state="error")

    sections = [
        FormSectionValues(
            caption=caption,
            fields=[convert(record.get(name), dictionary[name]) for name in names],
        )
        for caption, names in placed
        if names
    ]
    narrative_values = [
        convert(
            record.get(name),
            metadata.FieldMeta(name, heading, dictionary[name].internal_type, None),
        )
        for name, heading in NARRATIVE_FIELDS
        if name in dictionary
    ]
    extra_values = {name: convert(record.get(name), dictionary[name]) for name in extras}

    live_start = (
        _instant(convert(record.get("start_date"), dictionary["start_date"]).value)
        if "start_date" in dictionary
        else None
    )
    live_end = (
        _instant(convert(record.get("end_date"), dictionary["end_date"]).value)
        if "end_date" in dictionary
        else None
    )
    changed = ("start_date" in dictionary and live_start != summary.planned_start) or (
        "end_date" in dictionary and live_end != summary.planned_end
    )

    return LiveForm(
        state="loaded",
        sections=sections,
        narrative=narrative_values,
        extras=extra_values,
        excluded=excluded,
        schedule_changed=bool(changed),
        fetched_at=datetime.now(UTC),
    )


def read_detail_form(settings: Settings, sys_id: str, summary: MirrorSummary) -> LiveForm:
    """The live half, with an unconfigured instance reported rather than raised."""
    try:
        client = open_client(settings)
    except ServiceNowConfigurationError:
        return LiveForm(state="not_configured")
    with client:
        return read_live_form(
            client,
            sys_id,
            summary,
            ttl_seconds=settings.activity_coordination_metadata_ttl_seconds,
        )


__all__ = [
    "NARRATIVE_FIELDS",
    "SUMMARY_SOURCE_FIELDS",
    "FormSectionValues",
    "LiveForm",
    "MirrorSummary",
    "open_client",
    "read_detail_form",
    "read_live_form",
    "read_summary",
]
