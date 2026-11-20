"""The declared handoff of a ServiceNow instance to this database's readers.

See :mod:`app.services.sync.handoff`: a database that requires a handoff reads nothing until its row
exists and ``not_before`` has passed. At most one row per instance.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ, utc_now_column


class ServiceNowHandoff(Base):
    __tablename__ = "servicenow_handoff"
    __table_args__ = (
        UniqueConstraint("source_instance", name="uq_servicenow_handoff_instance"),
        CheckConstraint("interval_seconds > 0", name="ck_servicenow_handoff_interval"),
        CheckConstraint(
            "previous_reader_stopped_at <= not_before", name="ck_servicenow_handoff_order"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_instance: Mapped[str] = mapped_column(String(255), nullable=False)
    #: A boundary of the hourly grid: from this moment on this database may read the instance.
    not_before: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    grid_anchor: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_reader: Mapped[str] = mapped_column(Text, nullable=False)
    previous_reader_stopped_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    declared_at: Mapped[datetime] = utc_now_column()
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
