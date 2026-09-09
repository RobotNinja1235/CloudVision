"""The company's cloud, as a graph: services, who uses them, what we know about them.

CloudVision's operational tables record what *happened* - a change, a fault, a
ticket. This module records what things *are*: that a customer's billing
platform rests on PostgreSQL, that SSO needs it too, and that the platform team
keeps a page explaining how it is run here. Those are the facts behind "if
PostgreSQL is affected, who is hit" - a question no amount of incident history
answers on its own.

**Service identity is not here, and that is the point.**
:class:`~app.models.servicenow.CmdbCiService` mirrors ``cmdb_ci_service``, the
company's authoritative catalogue, and every relation below hangs off its
``sys_id``. CloudVision reads that catalogue and never writes it: there is no
local service table, no local service key, and no way to invent a service the
company does not have. An earlier version of this module carried a
``cloud_services`` table with a ``source`` column that permitted locally created
placeholder services, and that is the defect this file exists to have corrected
- two catalogues of the same real things, free to drift, with no way for a
reader to tell which one the company actually runs.

**Everything else here is CloudVision's own.** Customers, their systems, which
services those systems consume, how services depend on each other, and the
knowledge written about a service: none of it exists in ServiceNow, and none of
it is ever written back.

**Deletes never cross the source boundary.** Ownership cascades downward within
CloudVision - remove a customer and its systems go, remove a system and its
service links go - because those rows have no meaning without their owner.
Every foreign key *into* the mirror restricts instead. Synchronisation is
upsert-only and removes no mirror row, so the rule costs nothing in practice;
what it buys is that no local relation can ever be the reason a source fact
disappears, and no human-written service knowledge evaporates as a side effect
of something happening to the catalogue.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.source_types import SYS_ID_LENGTH
from app.models.common import TimestampMixin, metadata_column
from app.models.servicenow import SERVICE_TABLE

#: What a knowledge profile describes.
#:
#: Only one value exists in this phase, and it exists *as* a value rather than
#: as an assumption: everything written here is knowledge about how a service
#: works inside this company. General knowledge about a technology comes from
#: somewhere else entirely and must never be mistaken for it - so the column is
#: here to keep the two separable when the second kind arrives, and no ingestion
#: path for it is built.
KNOWLEDGE_SCOPE_COMPANY = "company_internal"
KNOWLEDGE_SCOPES: tuple[str, ...] = (KNOWLEDGE_SCOPE_COMPANY,)


def _service_reference(*, ondelete: str) -> Mapped[str]:
    """A foreign key to the mirrored service catalogue.

    ``VARCHAR(32)`` because that is what a ``sys_id`` is, and the mirror's
    primary key is the source identity itself. Pointing at the source row -
    rather than at a local surrogate that merely records a ``sys_id`` - is what
    makes it impossible to attach CloudVision knowledge to a service the
    company does not have.
    """
    return mapped_column(
        String(SYS_ID_LENGTH),
        ForeignKey(f"{SERVICE_TABLE}.sys_id", ondelete=ondelete),
        nullable=False,
    )


class Customer(Base, TimestampMixin):
    """A customer or project the cloud serves.

    CloudVision-owned entirely. ServiceNow's ``company`` and ``account`` fields
    describe who raised a ticket; this describes who the cloud is *for*, which
    is a different list maintained by different people.
    """

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("customer_key", name="uq_customers_key"),
        Index("ix_customers_name", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: The canonical identifier. Names are prose and get edited; this is what
    #: systems are filed under and what uniqueness is enforced on.
    customer_key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class CustomerSystem(Base, TimestampMixin):
    """An application or platform a customer runs on the cloud.

    Exactly one customer owns it, and the foreign key is ``NOT NULL``: a system
    nobody owns cannot be chased when the service under it fails, which is the
    only reason the row is worth storing.

    Naming is unique *within* a customer, not globally. Two customers each
    calling something "Billing" is ordinary; the same customer having two is a
    mistake worth refusing.
    """

    __tablename__ = "customer_systems"
    __table_args__ = (
        UniqueConstraint("customer_id", "name", name="uq_customer_systems_name_per_customer"),
        Index("ix_customer_systems_customer", "customer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: ``CASCADE``: a system has no meaning without the customer that owns it.
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Free text on purpose. The person to call about this system is often not
    #: a CloudVision user, and inventing a directory for them here would be a
    #: second people model beside ``people``.
    owner_contact: Mapped[str | None] = mapped_column(String(256), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class CustomerSystemService(Base, TimestampMixin):
    """One customer system consuming one cloud service.

    The many-to-many that answers the blast-radius question in both directions:
    which services a system rests on, and which systems an affected service
    carries.

    The two delete rules differ deliberately. ``system_id`` cascades, because a
    link is part of the system that declared it. ``service_id`` restricts,
    because it points into the source catalogue and nothing CloudVision owns may
    be the reason a source row goes.
    """

    __tablename__ = "customer_system_services"
    __table_args__ = (
        UniqueConstraint("system_id", "service_id", name="uq_customer_system_services_pair"),
        Index("ix_customer_system_services_system", "system_id"),
        Index("ix_customer_system_services_service", "service_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    system_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customer_systems.id", ondelete="CASCADE"), nullable=False
    )
    #: The mirrored ServiceNow service. Source identity, not a local surrogate.
    service_id: Mapped[str] = _service_reference(ondelete="RESTRICT")
    #: How this system uses this service - "primary datastore", "session cache".
    #: The relation alone says *that* it depends; this says what breaks.
    usage_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class CloudServiceDependency(Base, TimestampMixin):
    """One mirrored service requiring another.

    Directional, and not made symmetric: SSO requiring PostgreSQL says nothing
    about PostgreSQL requiring SSO, and storing the reverse edge automatically
    would invent a dependency nobody declared. Both directions are indexed
    instead, so "what does this need" and "what needs this" are each one lookup.

    Two constraints do the integrity work. A service cannot require itself - a
    self-edge is always a data-entry slip and it makes any traversal cycle
    trivially. And a directed pair appears once, so re-declaring a dependency
    cannot make it look twice as real to anything counting.

    The edge is CloudVision's; both endpoints are ServiceNow's. ServiceNow does
    model CI relationships of its own, and this is deliberately not those: this
    is what the cloud teams know about how their services depend on each other,
    which the catalogue does not record.
    """

    __tablename__ = "cloud_service_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "dependent_service_id",
            "required_service_id",
            name="uq_cloud_service_dependencies_edge",
        ),
        CheckConstraint(
            "dependent_service_id <> required_service_id",
            name="ck_cloud_service_dependencies_not_self",
        ),
        Index("ix_cloud_service_dependencies_dependent", "dependent_service_id"),
        Index("ix_cloud_service_dependencies_required", "required_service_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: The service that needs something.
    dependent_service_id: Mapped[str] = _service_reference(ondelete="RESTRICT")
    #: The service it needs.
    required_service_id: Mapped[str] = _service_reference(ondelete="RESTRICT")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class CloudServiceKnowledge(Base, TimestampMixin):
    """What the company knows about running one of its services.

    One profile per mirrored service, enforced by a unique key rather than left
    to convention: a service with two competing internal descriptions is one
    nobody can quote with confidence, and "what is PostgreSQL here" has one
    answer.

    Named fields rather than one prose blob, because each answers a different
    question and they are asked separately - an assistant retrieving "how do
    customers use this" should not have to find that paragraph inside a page
    about failover. Every field is optional: a half-written profile is more
    useful than none, and requiring all of them would mean nobody starts.

    ``RESTRICT`` on the service rather than ``CASCADE``. This is the most
    expensive content in the schema - somebody sat down and wrote it - and it
    must not evaporate as a side effect of anything happening to the catalogue
    row it describes.

    Nothing here is generic knowledge about the technology. ``knowledge_scope``
    exists so that stays true when a general-knowledge source arrives: "how
    Redis works" and "how Redis is run here" fail differently and are trusted
    differently.
    """

    __tablename__ = "cloud_service_knowledge"
    __table_args__ = (
        UniqueConstraint("service_id", name="uq_cloud_service_knowledge_service"),
        CheckConstraint(
            "knowledge_scope IN ('" + "', '".join(KNOWLEDGE_SCOPES) + "')",
            name="ck_cloud_service_knowledge_scope",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    service_id: Mapped[str] = _service_reference(ondelete="RESTRICT")
    #: What the service is for, in a sentence.
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How it works in this company's cloud specifically.
    internal_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What customers actually do with it.
    customer_usage: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The patterns it is asked for, so a reader can recognise their own case.
    common_use_cases: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Running it: capacity, backups, the things that page somebody.
    operational_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How it is put together and how it behaves when it is not well.
    architecture_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Who supports it and how they are reached.
    support_context: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Where this came from - a person, a wiki page, a review. Human-entered
    #: knowledge without provenance is unattributable the moment it is disputed.
    source_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    knowledge_scope: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=KNOWLEDGE_SCOPE_COMPANY
    )
    extra: Mapped[dict[str, Any]] = metadata_column()


__all__ = [
    "KNOWLEDGE_SCOPES",
    "KNOWLEDGE_SCOPE_COMPANY",
    "CloudServiceDependency",
    "CloudServiceKnowledge",
    "Customer",
    "CustomerSystem",
    "CustomerSystemService",
]
