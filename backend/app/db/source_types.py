"""ServiceNow internal type -> PostgreSQL column type.

The mapping is explicit and total: an unrecognised ServiceNow type raises
rather than silently degrading to JSONB or TEXT, so a schema change on the
instance surfaces as a loud failure instead of a quietly wrong column.

Reference fields deliberately become ``VARCHAR(32)`` holding the referenced
``sys_id``. Storing the display label instead would tie CloudVision to a
mutable string rather than a stable identity.
"""

from __future__ import annotations

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.types import TypeEngine

#: Width of a ServiceNow sys_id.
SYS_ID_LENGTH = 32

#: Raw glide_duration values arrive as an epoch-offset datetime string
#: (for example "1970-01-01 08:00:00"), not as an ISO duration. Converting
#: that to INTERVAL during import would be a transformation, not a mirror, so
#: the raw source text is preserved.
#:
#: No CloudVision duration is derived from a source duration column. Planned
#: duration is end_date - start_date; actual duration is
#: date_end_actual_db - date_start_actual_db.
GLIDE_DURATION_LENGTH = 40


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
    # Timestamps are stored timezone-aware; ServiceNow serves UTC.
    "glide_date_time": lambda: DateTime(timezone=True),
    "glide_date": lambda: DateTime(timezone=True),
    # Scalars
    "integer": Integer,
    "boolean": Boolean,
    # Free text. PostgreSQL stores TEXT and VARCHAR identically, and TEXT
    # removes any risk of truncating a source value on import.
    "string": _text,
    "html": _text,
    "journal_input": _text,
    "translated_text": _text,
    # See GLIDE_DURATION_LENGTH.
    "glide_duration": lambda: String(GLIDE_DURATION_LENGTH),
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
    "GLIDE_DURATION_LENGTH",
    "SERVICENOW_TYPE_MAP",
    "SYS_ID_LENGTH",
    "UnknownServiceNowType",
    "column_type",
]
