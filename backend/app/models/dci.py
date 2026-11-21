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
    Integer,
    String,
    Text,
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


#: Whose request a ``grafana_last_requests`` row is: the DCI source's own read (the dashboard and
#: the queries of its panels, every few minutes) or the wider one that reads the whole dashboard
#: once a day.
GRAFANA_PHASE_SYNC = "sync"
GRAFANA_PHASE_INSPECTION = "inspection"
GRAFANA_PHASES = (GRAFANA_PHASE_SYNC, GRAFANA_PHASE_INSPECTION)


class GrafanaLastRequest(Base):
    """The last request that left for Grafana for one purpose, and what Grafana answered.

    One row per (host, phase, purpose): the DCI sync's read of the dashboard and the whole-dashboard
    inspection's read of the same dashboard are two rows, so neither takes the other's place, and
    the table never grows - the next request of a purpose replaces the row.

    It exists so that what Grafana *returns* can be seen (the owner, 2026-11-21): the company's
    Grafana answers differently from the one the source contract was written against, and the first
    step to a mapping is looking at the answer. Nothing here is a credential: the token travels in a
    header, never in the address, and the address and the answer are kept as the client saw them.
    """

    __tablename__ = "grafana_last_requests"
    __table_args__ = (
        CheckConstraint("phase IN ('" + "', '".join(GRAFANA_PHASES) + "')", name="phase_allowed"),
    )

    #: The Grafana host (no scheme, no path, no credential).
    source_host: Mapped[str] = mapped_column(String(255), primary_key=True)
    phase: Mapped[str] = mapped_column(String(16), primary_key=True)
    #: What the request was for: ``health``, ``search``, ``datasources``, ``dashboard`` or
    #: ``panel:<id>`` - stable, so the next request of the same purpose replaces this one.
    purpose: Mapped[str] = mapped_column(String(64), primary_key=True)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    #: The path and query as sent (``/api/search?type=dash-db``); never a host, never a header.
    request_path: Mapped[str] = mapped_column(Text, nullable=False)
    #: The JSON body of a POST (the panel's queries), bounded, with any token redacted.
    request_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    elapsed_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    #: NULL when the request ended without an answer (a timeout, a connection that failed).
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The class of the failure (``timeout``, ``authentication_failed`` ...), or NULL.
    error_kind: Mapped[str | None] = mapped_column(String(48), nullable=True)
    #: Grafana's own short message or ours, redacted and bounded.
    error_message: Mapped[str | None] = mapped_column(String(400), nullable=True)
    #: How many bytes Grafana answered with.
    response_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(96), nullable=True)
    #: What the answer holds, as JSON text: for a dashboard its panels and variables, for a query
    #: its frames with their fields, types and a few rows. Always kept (it is small); the window's
    #: list is drawn from it.
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    #: The answer itself, as text: whole when it fits ``GRAFANA_LAST_ANSWER_BYTES``, otherwise its
    #: first part. NULL: not kept (the setting is 0, or the request ended without an answer).
    #: Deferred: the list never loads it; the output view asks for it by name.
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    output_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )


__all__ = [
    "DCI_LINK_TYPES",
    "DCI_STATUSES",
    "GRAFANA_PHASES",
    "GRAFANA_PHASE_INSPECTION",
    "GRAFANA_PHASE_SYNC",
    "DciLink",
    "DciObservation",
    "DciSite",
    "GrafanaLastRequest",
]
