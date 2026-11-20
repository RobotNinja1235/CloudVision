"""The people a record's dialog shows: a name and a phone, and what is known about them.

A record names a person - an incident its caller, a request its requester - and the dialog shows
that person's name and phone. Where they come from decides how far they can be believed:

* the **snapshot** that travelled with the record (a dot-walked name and phone, read when the record
  was) is the contact **while the people plan is off** - which it is since 2026-11-06 (the owner
  stopped pulling ``sys_user``): marked as a snapshot, with the record's own last update as the
  moment it was true;
* with the plan **on** (``[sources.sys_user] enabled = true``), the **user's own row**
  (:class:`~app.models.servicenow_plans.ServiceNowUser`), kept by the narrow ``sys_user`` plan with
  a clock of its own, is the authority, and the snapshot stands in only while the person has not
  been read, was not found, or the source did not return their phone at all.

A phone the source returned **empty** is not replaced by an older one: the person cleared it. A
record that names nobody says so (``no_contact``); the first user in a table is never used to fill
the row. Nothing here reaches ServiceNow: the dialog is read from the database.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.servicenow_plans import (
    PHONE_EMPTY,
    PHONE_KNOWN,
    USER_NOT_FOUND,
    ServiceNowUser,
)
from app.services.servicenow.registry import get_registry

#: The person was read: a name, and a phone unless it is stated below.
RESOLVED = "resolved"
#: The person is known but has no phone to show (the source returned none, or it was cleared).
PHONE_UNAVAILABLE = "phone_unavailable"
#: The record names a person who has not been read yet; the record's own snapshot is shown, if any.
PENDING = "pending"
#: The instance returned nobody for this identity.
NOT_FOUND = "not_found"
#: The record names nobody.
NO_CONTACT = "no_contact"

SOURCE_USER = "user"
SOURCE_SNAPSHOT = "snapshot"


@dataclass(frozen=True)
class Contact:
    role: str
    state: str
    name: str | None = None
    phone: str | None = None
    #: Where the name came from, and where the phone did (they can differ).
    name_source: str | None = None
    phone_source: str | None = None
    #: When what is shown was last confirmed against the source (the user's own check, or the
    #: record's last update for a snapshot), as an ISO instant.
    as_of: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def people_are_read() -> bool:
    """Whether the people plan is on: only then is a person's own row the authority."""
    return bool(get_registry().source("sys_user").enabled)


def contact(
    session: Session,
    *,
    role: str,
    user_id: str | None,
    snapshot_name: Any = None,
    snapshot_phone: Any = None,
    snapshot_as_of: datetime | None = None,
    people_read: bool | None = None,
) -> Contact:
    """One person of a record: the record's snapshot, or - with the people plan on - their own row.

    ``people_read`` says whether the plan is on (the registry decides when it is None). With it off
    the person's own row is not looked at, even if an old one is still in the table: it stopped
    being kept, and the snapshot - which moves with the record - is the newer truth.
    """
    name_snapshot, phone_snapshot = _clean(snapshot_name), _clean(snapshot_phone)
    if not (people_are_read() if people_read is None else people_read):
        if user_id is None and name_snapshot is None and phone_snapshot is None:
            return Contact(role=role, state=NO_CONTACT)
        shown = bool(name_snapshot or phone_snapshot)
        return Contact(
            role=role,
            state=RESOLVED if phone_snapshot else PHONE_UNAVAILABLE,
            name=name_snapshot,
            phone=phone_snapshot,
            name_source=SOURCE_SNAPSHOT if name_snapshot else None,
            phone_source=SOURCE_SNAPSHOT if phone_snapshot else None,
            as_of=_iso(snapshot_as_of) if shown else None,
        )
    user = (
        session.execute(
            select(ServiceNowUser).where(ServiceNowUser.sys_id == user_id)
        ).scalar_one_or_none()
        if user_id
        else None
    )
    if user_id is None and name_snapshot is None and phone_snapshot is None:
        return Contact(role=role, state=NO_CONTACT)

    if user is None or user.resolution == USER_NOT_FOUND:
        state = PENDING if user is None else NOT_FOUND
        return Contact(
            role=role,
            state=state,
            name=name_snapshot,
            phone=phone_snapshot,
            name_source=SOURCE_SNAPSHOT if name_snapshot else None,
            phone_source=SOURCE_SNAPSHOT if phone_snapshot else None,
            as_of=_iso(snapshot_as_of) if (name_snapshot or phone_snapshot) else None,
        )

    name = _clean(user.name)
    if user.phone_state == PHONE_KNOWN:
        phone, phone_source, state = _clean(user.mobile_phone), SOURCE_USER, RESOLVED
    elif user.phone_state == PHONE_EMPTY:
        # Cleared at the source: nothing older stands in its place.
        phone, phone_source, state = None, None, PHONE_UNAVAILABLE
    else:
        # Not returned at all (access rules may have omitted it): the record's snapshot, marked.
        phone = phone_snapshot
        phone_source = SOURCE_SNAPSHOT if phone else None
        state = RESOLVED if phone else PHONE_UNAVAILABLE
    if phone is None:
        state = PHONE_UNAVAILABLE
    return Contact(
        role=role,
        state=state,
        name=name or name_snapshot,
        phone=phone,
        name_source=(SOURCE_USER if name else SOURCE_SNAPSHOT) if (name or name_snapshot) else None,
        phone_source=phone_source,
        as_of=_iso(user.checked_through),
    )


__all__ = [
    "NOT_FOUND",
    "NO_CONTACT",
    "PENDING",
    "PHONE_UNAVAILABLE",
    "RESOLVED",
    "SOURCE_SNAPSHOT",
    "SOURCE_USER",
    "Contact",
    "contact",
    "people_are_read",
]
