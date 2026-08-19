"""Shared column conventions for CloudVision-local tables.

ServiceNow mirror tables deliberately do *not* use these mixins: their
timestamps are source facts and must never be overwritten by local audit
values.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

#: Timezone-aware timestamp. Every absolute time in the schema uses this.
TimestampTZ = DateTime(timezone=True)

#: Source system identifiers used across provenance tables.
SOURCE_SERVICENOW = "servicenow"
SOURCE_WHATSAPP = "whatsapp"
SOURCE_GRAFANA = "grafana"


def utc_now_column(**kwargs: Any) -> Mapped[datetime]:
    """A NOT NULL timestamptz defaulted by the database clock."""
    return mapped_column(TimestampTZ, nullable=False, server_default=func.now(), **kwargs)


def metadata_column() -> Mapped[dict[str, Any]]:
    """Supplementary JSONB payload.

    The database column is named ``metadata``; the Python attribute is named
    ``extra`` because ``metadata`` is reserved by SQLAlchemy's declarative
    base. JSONB is for supplementary detail only - anything queried routinely
    gets a real column.
    """
    return mapped_column("metadata", JSONB, nullable=False, server_default="{}", default=dict)


class TimestampMixin:
    """``created_at`` / ``updated_at`` audit columns for local tables."""

    created_at: Mapped[datetime] = mapped_column(
        TimestampTZ, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TimestampTZ, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ValidityMixin:
    """Validity window for organisational structure.

    Organisation rows are closed off rather than deleted, so historical
    reporting lines stay reconstructable.
    """

    valid_from: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)


__all__ = [
    "SOURCE_GRAFANA",
    "SOURCE_SERVICENOW",
    "SOURCE_WHATSAPP",
    "TimestampMixin",
    "TimestampTZ",
    "ValidityMixin",
    "metadata_column",
    "utc_now_column",
]
