"""DCI sites, links and observations.

Grafana becomes the authoritative source in a later phase; this is only the
shape the data will land in.

The important modelling decision is that a site pair does **not** identify a
link. Two data centres routinely have several parallel connections - two data
links and an OOB link, say - so uniqueness is on ``link_key``, the identity
the source itself provides. A ``UNIQUE(site_a_id, site_b_id)`` here would
silently collapse real, separately monitored circuits into one.

``status`` includes ``unknown`` on purpose: when Grafana is unreachable the
UI must show that the state is unknown rather than invent an up or down.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, TimestampTZ, metadata_column, utc_now_column

#: Physical/logical link kinds the project distinguishes.
DCI_LINK_TYPES = ("data", "OOB")

#: `unknown` is a first-class state, not a missing value.
DCI_STATUSES = ("up", "down", "unknown")


class DciSite(Base, TimestampMixin):
    """A data centre."""

    __tablename__ = "dci_sites"
    __table_args__ = (UniqueConstraint("site_key", name="uq_dci_sites_site_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    site_key: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class DciLink(Base, TimestampMixin):
    """One DCI circuit between two sites.

    ``site_a_id`` / ``site_b_id`` preserve the orientation the source
    reported; ``link_key`` is what actually identifies the circuit. No
    ``site_a_id < site_b_id`` rule is imposed, because the source has not yet
    been shown to be undirected.
    """

    __tablename__ = "dci_links"
    __table_args__ = (
        UniqueConstraint("link_key", name="uq_dci_links_link_key"),
        CheckConstraint(
            "link_type IN ('" + "', '".join(DCI_LINK_TYPES) + "')",
            name="link_type_allowed",
        ),
        CheckConstraint("site_a_id <> site_b_id", name="sites_differ"),
        Index("ix_dci_links_site_a_id", "site_a_id"),
        Index("ix_dci_links_site_b_id", "site_b_id"),
        Index("ix_dci_links_link_type", "link_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    link_key: Mapped[str] = mapped_column(String(128), nullable=False)
    site_a_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("dci_sites.id", ondelete="RESTRICT"), nullable=False
    )
    site_b_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("dci_sites.id", ondelete="RESTRICT"), nullable=False
    )
    link_type: Mapped[str] = mapped_column(String(8), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class DciObservation(Base):
    """A timestamped status reading for one link.

    ``UNIQUE(dci_link_id, observed_at)`` makes re-polling an overlapping
    window idempotent. When Grafana turns out to expose a stable observation
    id, the partial unique index on ``source_observation_key`` takes over as
    the stronger identity.
    """

    __tablename__ = "dci_observations"
    __table_args__ = (
        UniqueConstraint("dci_link_id", "observed_at", name="uq_dci_observation_point"),
        CheckConstraint("status IN ('" + "', '".join(DCI_STATUSES) + "')", name="status_allowed"),
        Index(
            "uq_dci_observations_source_key",
            "source_name",
            "source_observation_key",
            unique=True,
            postgresql_where="source_observation_key IS NOT NULL",
        ),
        Index("ix_dci_observations_observed_at", "observed_at"),
        Index("ix_dci_observations_link_status", "dci_link_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dci_link_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("dci_links.id", ondelete="CASCADE"), nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_observation_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()
    created_at: Mapped[datetime] = utc_now_column()


__all__ = [
    "DCI_LINK_TYPES",
    "DCI_STATUSES",
    "DciLink",
    "DciObservation",
    "DciSite",
]
