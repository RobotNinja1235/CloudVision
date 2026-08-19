"""ServiceNow internal type -> PostgreSQL column type.

The mapping is explicit and total: an unrecognised ServiceNow type raises
rather than silently degrading to JSONB or TEXT, so a schema change on the
instance surfaces as a loud failure instead of a quietly wrong column.

Reference fields deliberately become ``VARCHAR(32)`` holding the referenced
``sys_id``. Storing the display label instead would tie CloudVision to a
mutable string rather than a stable identity.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Date, DateTime, Integer, Interval, String, Text
from sqlalchemy.types import TypeEngine

#: Width of a ServiceNow sys_id.
SYS_ID_LENGTH = 32

#: CloudVision is an analytics system: durations must support SUM, AVG,
#: comparison and timestamp arithmetic. A glide_duration arrives encoded as an
#: offset from 1970-01-01 00:00:00 ("1970-01-08 06:55:44" is 7 days 6:55:44),
#: so it is decoded at the boundary and stored as a real INTERVAL. Storing the
#: raw string, or a TIMESTAMP, would make every duration aggregate wrong.
#:
#: This is independent of CloudVision's own duration semantics, which derive
#: from columns rather than from any source duration field:
#:     planned duration = end_date - start_date
#:     actual duration  = date_end_actual_db - date_start_actual_db


class UnknownServiceNowType(ValueError):
    """A discovered field uses a type CloudVision has no mapping for."""


def _text() -> TypeEngine[str]:
    return Text()


#: Total map from ServiceNow internal type to a SQLAlchemy type factory.
SERVICENOW_TYPE_MAP: dict[str, object] = {
    # Identity
    "GUID": lambda: String(SYS_ID_LENGTH),
    # A reference stores the sys_id of the referenced record.
    "reference": lambda: String(SYS_ID_LENGTH),
    # An instant: stored timezone-aware. The raw value is UTC.
    "glide_date_time": lambda: DateTime(timezone=True),
    # A calendar date carries no instant, so it gets no timezone.
    "glide_date": Date,
    # Scalars
    "integer": Integer,
    "boolean": Boolean,
    # Free text. PostgreSQL stores TEXT and VARCHAR identically, and TEXT
    # removes any risk of truncating a source value on import.
    "string": _text,
    "html": _text,
    "journal_input": _text,
    "translated_text": _text,
    # An elapsed duration, decoded from its epoch-offset encoding.
    "glide_duration": Interval,
}


def column_type(servicenow_type: str | None) -> TypeEngine[object]:
    """Return the SQLAlchemy type for a ServiceNow internal type.

    Raises :class:`UnknownServiceNowType` for anything unmapped: guessing a
    column type for an unfamiliar source type is exactly the kind of silent
    assumption this project forbids.
    """
    if not servicenow_type:
        raise UnknownServiceNowType(
            "Cannot map a field with no discovered ServiceNow internal type."
        )
    factory = SERVICENOW_TYPE_MAP.get(servicenow_type)
    if factory is None:
        raise UnknownServiceNowType(
            f"No PostgreSQL mapping for ServiceNow type {servicenow_type!r}. "
            "Add it to SERVICENOW_TYPE_MAP after deciding the correct type."
        )
    return factory()  # type: ignore[operator]


__all__ = [
    "SERVICENOW_TYPE_MAP",
    "SYS_ID_LENGTH",
    "UnknownServiceNowType",
    "column_type",
]
