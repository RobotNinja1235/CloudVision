"""The company's cloud, as a graph: services, who owns them, who uses them.

CloudVision's operational tables record what *happened* - a change, a fault, a
ticket. This module records what things *are*: that PostgreSQL is a service the
Software team owns, that a customer's billing platform depends on it, and that
the platform team keeps a page of notes explaining how it is run here. Those are
the facts an assistant needs to answer "if PostgreSQL is affected, who is hit" -
a question no amount of incident history can answer on its own.

Five tables, and one line runs through all of them.

**Where a service comes from.** ``cmdb_ci_service`` in ServiceNow is the
authoritative catalogue of the company's cloud services, and CloudVision does
not mirror it yet: the mirror's contract is derived from live discovery, and
discovery cannot presently authenticate against the instance. So
:class:`CloudService` is deliberately *not* a catalogue of its own. It is the
landing table that mirror will populate - keyed on ``servicenow_sys_id`` so a
future synchronisation reconciles by source identity and updates these rows
rather than inserting duplicates beside them, and carrying ``source`` so it is
always visible on the row itself whether a service is a confirmed source fact
or something an operator entered while waiting for the mirror.

That is the whole reason this table holds identity and little else. Criticality,
lifecycle, support group, the operational attributes ServiceNow maintains - none
of them are here. Copying them locally would create a second answer to a
question ServiceNow already answers, and the second answer is the one that goes
stale.

**Everything else here is CloudVision's own.** Customers, their systems, which
services those systems consume, how services depend on each other, and the
internal knowledge written about a service: none of it exists in ServiceNow, and
none of it is ever written back. That split is what the ``source`` column, the
foreign key directions and the delete rules below all serve.

**Deletes never cross the source boundary.** Ownership cascades downward within
CloudVision - remove a customer and its systems go, remove a system and its
service links go - because those rows have no meaning without their owner. But
every reference *to* a service restricts: a service that customer systems still
depend on, or that another service requires, cannot be deleted until those
references are cleared. Silently dropping them would erase the answer to the one
question this model exists to answer, at the moment somebody most needs it.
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
from app.models.common import TimestampMixin, metadata_column

#: Where a service row came from.
#:
#: ``servicenow`` - confirmed against the authoritative catalogue.
#: ``local`` - entered by an operator, pending a mirror that can confirm it.
#:
#: Two values, and the distinction is load-bearing: an assistant answering from
#: this graph should be able to say whether the company's own system of record
#: agrees, and a row that cannot express "nobody has confirmed this" would make
#: an operator's placeholder indistinguishable from a source fact.
SERVICE_SOURCE_SERVICENOW = "servicenow"
SERVICE_SOURCE_LOCAL = "local"
SERVICE_SOURCES: tuple[str, ...] = (SERVICE_SOURCE_SERVICENOW, SERVICE_SOURCE_LOCAL)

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


class CloudService(Base, TimestampMixin):
    """One cloud service the company runs.

    Identity, a name, and who owns it. Nothing else, on purpose - see the module
    docstring for why the operational attributes ServiceNow maintains are
    deliberately absent.

    ``servicenow_sys_id`` is nullable and unique. Nullable because an operator
    can describe a service before CloudVision can confirm it against the
    catalogue; unique because once a sys_id is recorded, that service exists
    exactly once here, and a future mirror matching on it cannot produce a
    second row for the same service.

    ``owner_team_id`` reuses the existing :class:`~app.models.organization.Team`
    rather than introducing a second idea of a team. ``teams`` already carries
    ``servicenow_group_sys_id``, so the assignment group that owns a service in
    ServiceNow and the team that owns it here are the same entity, reachable
    from either side.
    """

    __tablename__ = "cloud_services"
    __table_args__ = (
        UniqueConstraint("service_key", name="uq_cloud_services_key"),
        UniqueConstraint("servicenow_sys_id", name="uq_cloud_services_sys_id"),
        CheckConstraint(
            "source IN ('" + "', '".join(SERVICE_SOURCES) + "')",
            name="ck_cloud_services_source",
        ),
        Index("ix_cloud_services_owner_team", "owner_team_id"),
        Index("ix_cloud_services_name", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: A stable handle an operator types and a document can cite - "postgresql",
    #: "openshift". Separate from the display name, which is prose and changes.
    service_key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The owning cloud team. ``SET NULL`` rather than cascade: disbanding a
    #: team does not delete the service it used to run, and a service with no
    #: current owner is a real and reportable state.
    owner_team_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("teams.id", ondelete="SET NULL"), nullable=True
    )
    #: The source identity in ``cmdb_ci_service``. The reconciliation key.
    servicenow_sys_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=SERVICE_SOURCE_LOCAL
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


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

    The two delete rules are deliberately different. ``system_id`` cascades,
    because a link is part of the system that declared it. ``service_id``
    restricts, because deleting a service that customers still depend on would
    quietly erase exactly the answer somebody needs during an incident - and the
    right response to "this service is referenced" is to see the references, not
    to lose them.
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
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cloud_services.id", ondelete="RESTRICT"), nullable=False
    )
    #: How this system uses this service - "primary datastore", "session cache".
    #: The relation alone says *that* it depends; this says what breaks.
    usage_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class CloudServiceDependency(Base, TimestampMixin):
    """One service requiring another.

    Directional, and not made symmetric: SSO requiring PostgreSQL says nothing
    about PostgreSQL requiring SSO, and storing the reverse edge automatically
    would invent a dependency nobody declared. Both directions are indexed
    instead, so "what does this need" and "what needs this" are each one lookup.

    Two constraints do the integrity work. A service cannot require itself - a
    self-edge is always a data-entry slip and it makes any traversal cycle
    trivially. And a directed pair appears once, so re-declaring a dependency
    cannot make it look twice as real to anything counting.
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
    dependent_service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cloud_services.id", ondelete="RESTRICT"), nullable=False
    )
    #: The service it needs.
    required_service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cloud_services.id", ondelete="RESTRICT"), nullable=False
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[dict[str, Any]] = metadata_column()


class CloudServiceKnowledge(Base, TimestampMixin):
    """What the company knows about running one of its services.

    One profile per service, enforced by a unique key rather than left to
    convention: a service with two competing internal descriptions is a service
    nobody can quote with confidence, and the question "what is PostgreSQL here"
    has one answer.

    Named fields rather than one prose blob, because each answers a different
    question and they are asked separately - an assistant retrieving "how do
    customers use this" should not have to find that paragraph inside a page
    about failover. Every field is optional: a half-written profile is more
    useful than none, and requiring all of them would mean nobody starts.

    Nothing here is generic knowledge about the technology. ``knowledge_scope``
    exists so that stays true when a general-knowledge source arrives - the two
    must remain separable, because "how Redis works" and "how Redis is run here"
    fail differently and are trusted differently.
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
    #: ``CASCADE``: a profile describes a service and outlives nothing.
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cloud_services.id", ondelete="CASCADE"), nullable=False
    )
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
    "SERVICE_SOURCES",
    "SERVICE_SOURCE_LOCAL",
    "SERVICE_SOURCE_SERVICENOW",
    "CloudService",
    "CloudServiceDependency",
    "CloudServiceKnowledge",
    "Customer",
    "CustomerSystem",
    "CustomerSystemService",
]
