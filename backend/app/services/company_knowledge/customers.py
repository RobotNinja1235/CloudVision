"""Customers and the systems they run: the editable half of the graph.

Everything in this module is CloudVision's own. A customer is who the cloud is
*for* - a different list, maintained by different people, from ServiceNow's
``company`` field on a ticket - and a customer system is an application that
customer runs on it.

Two rules are worth stating because they shape every function here.

**Uniqueness is checked, then enforced.** ``customer_key`` is unique globally
and a system's name is unique within its customer, and both are declared in
PostgreSQL. The pre-checks below exist to give an operator a sentence they can
act on rather than an integrity error; the constraint is what actually holds
when two people press save at the same moment, so the integrity error is caught
too and mapped to the same conflict.

**Nothing here commits.** The route owns the transaction, because the index
refresh that follows a save must happen *after* the commit and must not be able
to roll it back.

**Everything here enrols and marks.** Each mutation joins the source-publication
barrier before its first write and advances the revision of every document the
edit can change, both inside the caller's transaction. See
:mod:`app.services.company_knowledge.publication` for why neither can be left to
a post-commit hook.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.knowledge import Customer, CustomerSystem, CustomerSystemService
from app.services.company_knowledge import publication
from app.services.company_knowledge.exceptions import ConflictError, NotFoundError

#: How many rows a list endpoint returns when the caller does not say.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


@dataclass(frozen=True)
class CustomerRow:
    """A customer and the one derived number the list actually needs.

    The system count is here rather than fetched per row: a list of forty
    customers each asking "how many systems" is forty extra queries for a
    number that one grouped join produces.
    """

    customer: Customer
    system_count: int


@dataclass(frozen=True)
class Page:
    """One page of results, with the total the caller needs to paginate."""

    rows: Sequence[CustomerRow]
    total: int


def list_customers(
    session: Session,
    *,
    query: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> Page:
    """Customers, optionally filtered, newest naming order first.

    Ordered by name because that is how somebody looks for one. The search is a
    case-insensitive containment over name, key and description - three fields
    because an operator remembers whichever of them they wrote.
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    counts = (
        select(CustomerSystem.customer_id, func.count().label("system_count"))
        .group_by(CustomerSystem.customer_id)
        .subquery()
    )
    statement = select(Customer, func.coalesce(counts.c.system_count, 0)).outerjoin(
        counts, counts.c.customer_id == Customer.id
    )
    total_statement = select(func.count()).select_from(Customer)

    if query:
        pattern = f"%{query.strip()}%"
        predicate = or_(
            Customer.name.ilike(pattern),
            Customer.customer_key.ilike(pattern),
            Customer.description.ilike(pattern),
        )
        statement = statement.where(predicate)
        total_statement = total_statement.where(predicate)

    rows = session.execute(
        statement.order_by(Customer.name, Customer.id).limit(limit).offset(max(0, offset))
    ).all()
    total = int(session.execute(total_statement).scalar_one())
    return Page(
        rows=[CustomerRow(customer=customer, system_count=int(count)) for customer, count in rows],
        total=total,
    )


def get_customer(session: Session, customer_id: int) -> Customer:
    customer = session.get(Customer, customer_id)
    if customer is None:
        raise NotFoundError(f"customer {customer_id} does not exist")
    return customer


def create_customer(
    session: Session,
    *,
    customer_key: str,
    name: str,
    description: str | None = None,
    active: bool = True,
) -> Customer:
    """Add a customer. The key is what uniqueness is enforced on."""
    _refuse_duplicate_key(session, customer_key)
    publication.enrol(session)
    customer = Customer(
        customer_key=customer_key,
        name=name,
        description=description,
        active=active,
    )
    session.add(customer)
    _flush(session, f"a customer with key '{customer_key}' already exists")
    publication.record(session, publication.closure(session, customer_ids=[customer.id]))
    return customer


def update_customer(
    session: Session,
    customer_id: int,
    *,
    customer_key: str | None = None,
    name: str | None = None,
    description: str | None = None,
    active: bool | None = None,
) -> Customer:
    """Change a customer in place. Absent fields are left alone.

    ``description`` is deliberately settable to an empty value: clearing a
    description an operator no longer stands behind is an ordinary edit, and a
    partial-update convention that cannot express "remove this" forces people
    to leave stale text in place.
    """
    customer = get_customer(session, customer_id)
    publication.enrol(session)
    affected = publication.closure(session, customer_ids=[customer_id])

    if customer_key is not None and customer_key != customer.customer_key:
        _refuse_duplicate_key(session, customer_key)
        customer.customer_key = customer_key
    if name is not None:
        customer.name = name
    if description is not None:
        customer.description = description or None
    if active is not None:
        customer.active = active
    _flush(session, "a customer with that key already exists")
    publication.record(session, affected)
    return customer


def delete_customer(session: Session, customer_id: int) -> Customer:
    """Remove a customer and, by the schema's cascade, its systems.

    The cascade is Phase 15.3's and is deliberate: a system has no meaning
    without the customer that owns it. The service links under those systems go
    with them for the same reason. Nothing in the ServiceNow catalogue is
    touched - the links point *at* it, and that direction restricts.

    Returns the row so the caller can name what it removed in the refresh that
    follows, since after the commit there is nothing left to ask.
    """
    customer = get_customer(session, customer_id)
    publication.enrol(session)

    # Resolved before the delete, because afterwards there is nothing left to
    # resolve it from. The customer and its systems are retired; the services
    # they used survive and their profiles change, so those are bumped.
    affected = publication.closure(session, customer_ids=[customer_id])
    doomed_systems = customer_system_ids(session, customer_id)
    retired = {
        publication.customer_key(customer_id),
        *(publication.system_key(system_id) for system_id in doomed_systems),
    }

    session.delete(customer)
    session.flush()
    publication.record(session, affected, retired=retired)
    return customer


def customer_system_ids(session: Session, customer_id: int) -> list[int]:
    """The systems under a customer, read before a delete cascades them away."""
    return [
        row
        for row in session.execute(
            select(CustomerSystem.id).where(CustomerSystem.customer_id == customer_id)
        )
        .scalars()
        .all()
    ]


def customer_service_ids(session: Session, customer_id: int) -> list[str]:
    """Every service consumed by any system of this customer.

    Read before a cascading delete, because those service profiles name the
    customer and have to be rebuilt once it is gone.
    """
    return [
        row
        for row in session.execute(
            select(CustomerSystemService.service_id)
            .join(CustomerSystem, CustomerSystem.id == CustomerSystemService.system_id)
            .where(CustomerSystem.customer_id == customer_id)
            .distinct()
        )
        .scalars()
        .all()
    ]


def _refuse_duplicate_key(session: Session, customer_key: str) -> None:
    existing = session.execute(
        select(Customer.id).where(Customer.customer_key == customer_key)
    ).first()
    if existing is not None:
        raise ConflictError(f"a customer with key '{customer_key}' already exists")


def _flush(session: Session, message: str) -> None:
    """Flush, turning a lost uniqueness race into the same conflict.

    The pre-check above answers the ordinary case with a useful sentence. This
    answers the case where two operators pressed save inside the same instant,
    which the pre-check cannot see and the database can.
    """
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(message) from exc


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "CustomerRow",
    "Page",
    "create_customer",
    "customer_service_ids",
    "customer_system_ids",
    "delete_customer",
    "get_customer",
    "list_customers",
    "update_customer",
]
