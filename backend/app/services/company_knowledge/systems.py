"""Customer systems, and which cloud services they rest on.

A system belongs to exactly one customer - the foreign key is ``NOT NULL``,
because a system nobody owns cannot be chased when the service under it fails.
Its name is unique within that customer and not globally: two customers each
calling something "Billing" is ordinary; one customer having two is a mistake.

The link rows here are the blast-radius answer in both directions - which
services a system depends on, and which systems an affected service carries -
and the service side of every one of them points into the mirrored catalogue.
There is no path in this module that creates a service.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.knowledge import Customer, CustomerSystem, CustomerSystemService
from app.models.servicenow import CmdbCiService
from app.services.company_knowledge import publication
from app.services.company_knowledge.exceptions import ConflictError, NotFoundError


@dataclass(frozen=True)
class SystemServiceRow:
    """One link, with the source facts a reader needs to recognise the service."""

    link: CustomerSystemService
    service: CmdbCiService


@dataclass(frozen=True)
class SystemRow:
    """A system with its customer's name and the services it consumes."""

    system: CustomerSystem
    customer_name: str
    services: Sequence[SystemServiceRow]


def list_systems(
    session: Session, *, customer_id: int | None = None, query: str | None = None
) -> list[SystemRow]:
    """Systems, optionally scoped to one customer.

    Two queries regardless of how many systems come back: one for the systems
    and their customers, one for every link belonging to them. Asking each
    system for its own services would be the N+1 this shape exists to avoid.
    """
    statement = (
        select(CustomerSystem, Customer.name)
        .join(Customer, Customer.id == CustomerSystem.customer_id)
        .order_by(Customer.name, CustomerSystem.name)
    )
    if customer_id is not None:
        statement = statement.where(CustomerSystem.customer_id == customer_id)
    if query:
        statement = statement.where(CustomerSystem.name.ilike(f"%{query.strip()}%"))

    rows = session.execute(statement).all()
    if not rows:
        return []

    links = _links_for(session, [system.id for system, _name in rows])
    return [
        SystemRow(system=system, customer_name=name, services=links.get(system.id, ()))
        for system, name in rows
    ]


def get_system(session: Session, system_id: int) -> SystemRow:
    row = session.execute(
        select(CustomerSystem, Customer.name)
        .join(Customer, Customer.id == CustomerSystem.customer_id)
        .where(CustomerSystem.id == system_id)
    ).first()
    if row is None:
        raise NotFoundError(f"system {system_id} does not exist")
    system, customer_name = row
    links = _links_for(session, [system.id])
    return SystemRow(system=system, customer_name=customer_name, services=links.get(system.id, ()))


def create_system(
    session: Session,
    *,
    customer_id: int,
    name: str,
    description: str | None = None,
    owner_contact: str | None = None,
    active: bool = True,
) -> CustomerSystem:
    if session.get(Customer, customer_id) is None:
        raise NotFoundError(f"customer {customer_id} does not exist")
    _refuse_duplicate_name(session, customer_id, name)
    publication.enrol(session)

    system = CustomerSystem(
        customer_id=customer_id,
        name=name,
        description=description,
        owner_contact=owner_contact,
        active=active,
    )
    session.add(system)
    _flush(session, f"'{name}' already exists for this customer")
    publication.record(session, publication.closure(session, system_ids=[system.id]))
    return system


def update_system(
    session: Session,
    system_id: int,
    *,
    customer_id: int | None = None,
    name: str | None = None,
    description: str | None = None,
    owner_contact: str | None = None,
    active: bool | None = None,
) -> CustomerSystem:
    """Change a system in place, including moving it to another customer.

    Moving is allowed because it happens: a project is reorganised and the
    systems under it go somewhere else. The name check runs against the
    destination customer, since that is where uniqueness applies.
    """
    system = _require_system(session, system_id)
    publication.enrol(session)
    # Before *and* after: a system moving between customers changes the
    # document of the customer it left, and that customer is unreachable from
    # the system once the move has happened.
    affected = publication.closure(session, system_ids=[system_id])

    target_customer = customer_id if customer_id is not None else system.customer_id
    target_name = name if name is not None else system.name

    if customer_id is not None and session.get(Customer, customer_id) is None:
        raise NotFoundError(f"customer {customer_id} does not exist")
    if (target_customer, target_name) != (system.customer_id, system.name):
        _refuse_duplicate_name(session, target_customer, target_name, exclude=system.id)

    system.customer_id = target_customer
    system.name = target_name
    if description is not None:
        system.description = description or None
    if owner_contact is not None:
        system.owner_contact = owner_contact or None
    if active is not None:
        system.active = active
    _flush(session, "a system with that name already exists for this customer")
    publication.record(session, affected | publication.closure(session, system_ids=[system_id]))
    return system


def delete_system(session: Session, system_id: int) -> tuple[int, list[str]]:
    """Remove a system and the links declaring what it used.

    The links cascade because they are part of the system that declared them.
    Nothing in the catalogue moves: the service side of those links restricts,
    so a CloudVision delete can never be the reason a source row goes.

    Returns the customer it belonged to and the services it consumed, because
    both of those documents have to be rebuilt afterwards and neither is
    answerable once the row is gone.
    """
    system = _require_system(session, system_id)
    publication.enrol(session)
    customer_id = system.customer_id
    service_ids = list(system_service_ids(session, system_id))
    affected = publication.closure(session, system_ids=[system_id])

    session.delete(system)
    session.flush()
    publication.record(session, affected, retired={publication.system_key(system_id)})
    return customer_id, service_ids


def system_service_ids(session: Session, system_id: int) -> list[str]:
    return list(
        session.execute(
            select(CustomerSystemService.service_id).where(
                CustomerSystemService.system_id == system_id
            )
        )
        .scalars()
        .all()
    )


def add_service(
    session: Session, *, system_id: int, service_id: str, usage_note: str | None = None
) -> CustomerSystemService:
    """Declare that a system uses a service.

    The service must already exist in the mirror. That is the rule the whole
    selector is built around: a name typed into a box is not a service, and
    accepting one would create a second catalogue beside the authoritative one.
    """
    _require_system(session, system_id)
    _require_service(session, service_id)
    publication.enrol(session)

    existing = session.execute(
        select(CustomerSystemService).where(
            CustomerSystemService.system_id == system_id,
            CustomerSystemService.service_id == service_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("this system already uses that service")

    link = CustomerSystemService(system_id=system_id, service_id=service_id, usage_note=usage_note)
    session.add(link)
    _flush(session, "this system already uses that service")
    publication.record(
        session, publication.closure(session, system_ids=[system_id], service_ids=[service_id])
    )
    return link


def update_service_note(
    session: Session, *, system_id: int, service_id: str, usage_note: str | None
) -> CustomerSystemService:
    """Change what a system says about how it uses a service."""
    link = _require_link(session, system_id, service_id)
    publication.enrol(session)
    link.usage_note = usage_note or None
    session.flush()
    publication.record(
        session, publication.closure(session, system_ids=[system_id], service_ids=[service_id])
    )
    return link


def remove_service(session: Session, *, system_id: int, service_id: str) -> None:
    """Withdraw a declared dependency.

    This is the edit a timestamp-based index refresh cannot see - the row is
    gone, so nothing's ``updated_at`` moves - which is why the affected
    documents are resolved before the delete and their revisions advanced in
    this transaction.
    """
    link = _require_link(session, system_id, service_id)
    publication.enrol(session)
    affected = publication.closure(session, system_ids=[system_id], service_ids=[service_id])

    session.delete(link)
    session.flush()
    publication.record(session, affected)


def _links_for(session: Session, system_ids: Sequence[int]) -> dict[int, list[SystemServiceRow]]:
    if not system_ids:
        return {}
    rows = session.execute(
        select(CustomerSystemService, CmdbCiService)
        .join(CmdbCiService, CmdbCiService.sys_id == CustomerSystemService.service_id)
        .where(CustomerSystemService.system_id.in_(list(system_ids)))
        .order_by(CmdbCiService.name)
    ).all()
    grouped: dict[int, list[SystemServiceRow]] = {}
    for link, service in rows:
        grouped.setdefault(link.system_id, []).append(SystemServiceRow(link=link, service=service))
    return grouped


def _require_system(session: Session, system_id: int) -> CustomerSystem:
    system = session.get(CustomerSystem, system_id)
    if system is None:
        raise NotFoundError(f"system {system_id} does not exist")
    return system


def _require_service(session: Session, service_id: str) -> CmdbCiService:
    service = session.get(CmdbCiService, service_id)
    if service is None:
        raise NotFoundError("that service is not in the ServiceNow catalogue")
    return service


def _require_link(session: Session, system_id: int, service_id: str) -> CustomerSystemService:
    link = session.execute(
        select(CustomerSystemService).where(
            CustomerSystemService.system_id == system_id,
            CustomerSystemService.service_id == service_id,
        )
    ).scalar_one_or_none()
    if link is None:
        raise NotFoundError("this system does not use that service")
    return link


def _refuse_duplicate_name(
    session: Session, customer_id: int, name: str, *, exclude: int | None = None
) -> None:
    statement = select(CustomerSystem.id).where(
        CustomerSystem.customer_id == customer_id, CustomerSystem.name == name
    )
    if exclude is not None:
        statement = statement.where(CustomerSystem.id != exclude)
    if session.execute(statement).first() is not None:
        raise ConflictError(f"'{name}' already exists for this customer")


def _flush(session: Session, message: str) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(message) from exc


__all__ = [
    "SystemRow",
    "SystemServiceRow",
    "add_service",
    "create_system",
    "delete_system",
    "get_system",
    "list_systems",
    "remove_service",
    "system_service_ids",
    "update_service_note",
    "update_system",
]
