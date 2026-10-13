"""Whether somebody has CloudVision open.

One row. The browser tells the API it is open (``POST /api/presence``, a minute apart) and the
API writes the moment here; the scheduler - a different process - reads it before an interval
synchronisation of ServiceNow, and does not make the requests when nobody has been seen for a
while. It is a timestamp and nothing else: no user, no address, no page.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampTZ

#: The only row there is.
PRESENCE_ROW = 1


class ClientPresence(Base):
    """The last moment a browser had CloudVision open."""

    __tablename__ = "client_presence"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=PRESENCE_ROW)
    last_seen_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
