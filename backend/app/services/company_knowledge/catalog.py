"""Browsing the service catalogue, and the dependency edges CloudVision draws on it.

The catalogue itself is ServiceNow's. Everything in this module that reads
``cmdb_ci_service`` reads it and stops - there is no create, no update, no
delete, and no code path anywhere in CloudVision that writes a service row.
That is not a policy this module enforces with a check; it is enforced by the
absence of any function that could.

What *is* editable here is the dependency edge: one service requiring another,
declared by the cloud teams because the catalogue does not record it. The edge
is CloudVision's; both of its endpoints are ServiceNow's.

Directional, and never made symmetric. SSO requiring PostgreSQL says nothing
about PostgreSQL requiring SSO, and storing the reverse automatically would
invent a dependency nobody declared. Both directions are read separately
instead, which is also how an operator asks about them: "what does this need"
and "what breaks if this does" are different questions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.models.knowledge import (
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.servicenow import CmdbCiService
from app.services.company_knowledge import publication
from app.services.company_knowledge.exceptions import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
)

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class ServicePage:
    services: Sequence[CmdbCiService]
    total: int


@dataclass(frozen=True)
class ConsumingSystem:
    """A customer system that depends on this service."""

    system_id: int
    system_name: str
    customer_id: int
    customer_name: str
    usage_note: str | None


@dataclass(frozen=True)
class DependencyEdge:
    """One declared dependency, from the reading service's point of view."""

    service: CmdbCiService
    description: str | None


@dataclass(frozen=True)
class ServiceDetail:
    """Everything one service page shows, gathered in a fixed number of queries."""

    service: CmdbCiService
    knowledge: CloudServiceKnowledge | None
    consumers: Sequence[ConsumingSystem]
    requires: Sequence[DependencyEdge]
    required_by: Sequence[DependencyEdge]


def list_services(
    session: Session,
    *,
    query: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> ServicePage:
    """A page of the catalogue, ordered by name.

    Paginated rather than returned whole, because the selector this feeds
    types-to-search against a catalogue that is only small in development.
    Matching covers name, number and short description: an operator searches
    with whichever of the three they happen to remember.
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    statement = select(CmdbCiService)
    total_statement = select(func.count()).select_from(CmdbCiService)

    if query:
        pattern = f"%{query.strip()}%"
        predicate = or_(
            CmdbCiService.name.ilike(pattern),
            CmdbCiService.number.ilike(pattern),
            CmdbCiService.short_description.ilike(pattern),
        )
        statement = statement.where(predicate)
        total_statement = total_statement.where(predicate)

    services = (
        session.execute(
            statement.order_by(CmdbCiService.name, CmdbCiService.sys_id)
            .limit(limit)
            .offset(max(0, offset))
        )
        .scalars()
        .all()
    )
    return ServicePage(services=services, total=int(session.execute(total_statement).scalar_one()))


def get_service(session: Session, service_id: str) -> CmdbCiService:
    service = session.get(CmdbCiService, service_id)
    if service is None:
        raise NotFoundError("that service is not in the ServiceNow catalogue")
    return service


def service_detail(session: Session, service_id: str) -> ServiceDetail:
    """One service with everything hanging off it. Four queries, not four per row."""
    service = get_service(session, service_id)

    knowledge = session.execute(
        select(CloudServiceKnowledge).where(CloudServiceKnowledge.service_id == service_id)
    ).scalar_one_or_none()

    consumers = [
        ConsumingSystem(
            system_id=system_id,
            system_name=system_name,
            customer_id=customer_id,
            customer_name=customer_name,
            usage_note=note,
        )
        for system_id, system_name, customer_id, customer_name, note in session.execute(
            select(
                CustomerSystem.id,
                CustomerSystem.name,
                Customer.id,
                Customer.name,
                CustomerSystemService.usage_note,
            )
            .join(CustomerSystem, CustomerSystem.id == CustomerSystemService.system_id)
            .join(Customer, Customer.id == CustomerSystem.customer_id)
            .where(CustomerSystemService.service_id == service_id)
            .order_by(Customer.name, CustomerSystem.name)
        ).all()
    ]

    required = aliased(CmdbCiService)
    requires = [
        DependencyEdge(service=row[0], description=row[1])
        for row in session.execute(
            select(required, CloudServiceDependency.description)
            .join(required, required.sys_id == CloudServiceDependency.required_service_id)
            .where(CloudServiceDependency.dependent_service_id == service_id)
            .order_by(required.name)
        ).all()
    ]

    dependent = aliased(CmdbCiService)
    required_by = [
        DependencyEdge(service=row[0], description=row[1])
        for row in session.execute(
            select(dependent, CloudServiceDependency.description)
            .join(dependent, dependent.sys_id == CloudServiceDependency.dependent_service_id)
            .where(CloudServiceDependency.required_service_id == service_id)
            .order_by(dependent.name)
        ).all()
    ]

    return ServiceDetail(
        service=service,
        knowledge=knowledge,
        consumers=consumers,
        requires=requires,
        required_by=required_by,
    )


def add_dependency(
    session: Session,
    *,
    dependent_service_id: str,
    required_service_id: str,
    description: str | None = None,
) -> CloudServiceDependency:
    """Declare that one service needs another.

    Both endpoints must exist in the catalogue, and a service cannot require
    itself. The self-edge is refused here as well as by the schema because the
    operator deserves a sentence rather than a constraint violation, and
    because it is always a slip - a selector that let it through would be the
    bug, not the data.
    """
    if dependent_service_id == required_service_id:
        raise InvalidRequestError("a service cannot depend on itself")
    get_service(session, dependent_service_id)
    get_service(session, required_service_id)
    publication.enrol(session)

    existing = session.execute(
        select(CloudServiceDependency).where(
            CloudServiceDependency.dependent_service_id == dependent_service_id,
            CloudServiceDependency.required_service_id == required_service_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("that dependency is already declared")

    edge = CloudServiceDependency(
        dependent_service_id=dependent_service_id,
        required_service_id=required_service_id,
        description=description,
    )
    session.add(edge)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("that dependency is already declared") from exc

    # Both ends: one gained a requirement, the other gained a dependant, and
    # both directions are rendered.
    publication.record(
        session,
        publication.closure(session, service_ids=[dependent_service_id, required_service_id]),
    )
    return edge


def remove_dependency(
    session: Session, *, dependent_service_id: str, required_service_id: str
) -> None:
    edge = session.execute(
        select(CloudServiceDependency).where(
            CloudServiceDependency.dependent_service_id == dependent_service_id,
            CloudServiceDependency.required_service_id == required_service_id,
        )
    ).scalar_one_or_none()
    if edge is None:
        raise NotFoundError("that dependency is not declared")
    publication.enrol(session)
    affected = publication.closure(session, service_ids=[dependent_service_id, required_service_id])
    session.delete(edge)
    session.flush()
    publication.record(session, affected)


def upsert_knowledge(
    session: Session, service_id: str, fields: dict[str, str | None]
) -> tuple[CloudServiceKnowledge, bool]:
    """Write the internal profile for a service, creating it if absent.

    One profile per service, so this is an upsert rather than a create and an
    update: "what is PostgreSQL here" has one answer, and two competing
    profiles is a state nobody can quote with confidence.

    Every field is optional and stays optional. A half-written profile is more
    useful than none, and requiring all seven would mean nobody starts one.

    Returns whether it was created, so the caller can answer 201 or 200.
    """
    get_service(session, service_id)
    publication.enrol(session)
    profile = session.execute(
        select(CloudServiceKnowledge).where(CloudServiceKnowledge.service_id == service_id)
    ).scalar_one_or_none()

    created = profile is None
    if profile is None:
        profile = CloudServiceKnowledge(service_id=service_id)
        session.add(profile)

    for name, value in fields.items():
        setattr(profile, name, (value or None) if value is not None else None)

    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("this service already has a knowledge profile") from exc

    publication.record(session, publication.closure(session, service_ids=[service_id]))
    return profile, created


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "ConsumingSystem",
    "DependencyEdge",
    "ServiceDetail",
    "ServicePage",
    "add_dependency",
    "get_service",
    "list_services",
    "remove_dependency",
    "service_detail",
    "upsert_knowledge",
]
