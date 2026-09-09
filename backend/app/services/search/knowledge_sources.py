"""Reading the knowledge graph out of PostgreSQL, in a fixed number of queries.

A service profile gathers five things - the mirrored service, its knowledge
profile, the customer systems that consume it, what it depends on and what
depends on it - and the naive way to build twenty-five of those is a hundred and
twenty-five queries. Every loader here reads each relation once for the whole
set and joins in memory, so the cost is a handful of statements regardless of
how many services the company runs.

Ordering is explicit everywhere. A build that produced documents in whatever
order PostgreSQL felt like returning would hash the same but enumerate
differently between runs, and a completeness proof that cannot be repeated is
not a proof.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.offline_knowledge import KnowledgeDocument
from app.models.search import SearchDocument
from app.models.servicenow import CmdbCiService
from app.services.search import repository
from app.services.search.documents import SearchableDocument
from app.services.search.knowledge_builders import (
    SOURCE_COMPANY_KNOWLEDGE,
    SOURCE_GENERAL_KNOWLEDGE,
    build_customer_document,
    build_customer_system_document,
    build_general_knowledge_document,
    build_service_profile_document,
)


def load_service_profile_documents(
    session: Session, *, service_ids: Sequence[str] | None = None
) -> list[SearchableDocument]:
    """One document per mirrored service, with everything hanging off it.

    A bounded number of queries, whatever the catalogue's size.

    ``service_ids`` narrows **which documents come back** - the refresh that
    follows an edit rebuilds a handful of profiles rather than the corpus. It
    must never narrow the reference data used to *render* them, and getting
    that wrong is not a cosmetic bug.

    A service profile renders the names of the services it depends on and of
    those that depend on it. An earlier version built that name lookup from the
    selected subset alone, so a dependency outside the subset rendered as a raw
    ``sys_id`` in targeted mode and as a name in full mode. The same document at
    the same authoritative revision then had two possible texts - and the
    publication rule, correctly refusing equal-revision content changes, would
    pin whichever landed first. A targeted refresh could therefore write
    ``Depends on: 9f2c...`` and make it permanent.

    So the endpoints of every dependency edge touching a target are resolved
    explicitly, in one extra batched query, whether or not they are themselves
    being rebuilt. Targeted and full materialisation of one identity are then
    the same text by construction rather than by coincidence.
    """
    targets = None if service_ids is None else list(service_ids)
    statement = select(CmdbCiService).order_by(CmdbCiService.sys_id)
    if targets is not None:
        if not targets:
            return []
        statement = statement.where(CmdbCiService.sys_id.in_(targets))
    services = session.execute(statement).scalars().all()
    if not services:
        return []

    target_ids = [service.sys_id for service in services]

    knowledge_statement = select(CloudServiceKnowledge)
    if targets is not None:
        knowledge_statement = knowledge_statement.where(
            CloudServiceKnowledge.service_id.in_(target_ids)
        )
    knowledge = {row.service_id: row for row in session.execute(knowledge_statement).scalars()}

    consumer_statement = (
        select(
            CustomerSystemService.service_id,
            Customer.name,
            CustomerSystem.name,
            CustomerSystemService.usage_note,
        )
        .join(CustomerSystem, CustomerSystem.id == CustomerSystemService.system_id)
        .join(Customer, Customer.id == CustomerSystem.customer_id)
        .order_by(Customer.name, CustomerSystem.name)
    )
    if targets is not None:
        consumer_statement = consumer_statement.where(
            CustomerSystemService.service_id.in_(target_ids)
        )
    consumers: defaultdict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for service_id, customer_name, system_name, note in session.execute(consumer_statement).all():
        consumers[service_id].append((customer_name, system_name, note))

    dependency_statement = select(
        CloudServiceDependency.dependent_service_id,
        CloudServiceDependency.required_service_id,
        CloudServiceDependency.description,
    ).order_by(CloudServiceDependency.id)
    if targets is not None:
        # Both directions: an edge is relevant to a target whether the target
        # needs the other service or is needed by it.
        dependency_statement = dependency_statement.where(
            or_(
                CloudServiceDependency.dependent_service_id.in_(target_ids),
                CloudServiceDependency.required_service_id.in_(target_ids),
            )
        )
    dependency = session.execute(dependency_statement).all()

    names = service_display_names(
        session,
        services,
        referenced={endpoint for row in dependency for endpoint in (row[0], row[1])},
    )
    requires: defaultdict[str, list[tuple[str, str | None]]] = defaultdict(list)
    required_by: defaultdict[str, list[str]] = defaultdict(list)
    for dependent_id, required_id, description in dependency:
        requires[dependent_id].append((names.get(required_id, required_id), description))
        required_by[required_id].append(names.get(dependent_id, dependent_id))

    return [
        build_service_profile_document(
            service,
            knowledge=knowledge.get(service.sys_id),
            consumers=tuple(consumers.get(service.sys_id, ())),
            requires=tuple(requires.get(service.sys_id, ())),
            required_by=tuple(required_by.get(service.sys_id, ())),
        )
        for service in services
    ]


def service_display_names(
    session: Session,
    loaded: Sequence[CmdbCiService],
    *,
    referenced: Iterable[str],
) -> dict[str, str]:
    """How each service is named in another service's document.

    ``loaded`` are the services already in hand; ``referenced`` are the
    endpoints of the dependency edges being rendered, which may point at
    services outside the target subset. Those are fetched in one batched
    statement - never one query per edge, and never the whole catalogue.

    A service that is genuinely absent from ``cmdb_ci_service`` is left out, so
    the caller's ``names.get(id, id)`` falls back to the identity. That is the
    deliberate broken-reference behaviour: the foreign key makes it
    unreachable in practice, and if a migration edge case ever produced one, a
    stable identity is better than an invented name. What matters is that the
    fallback now depends on the *data* rather than on which subset was asked
    for, so it reads the same in both modes.
    """
    names = {service.sys_id: (service.name or service.sys_id) for service in loaded}
    missing = sorted(set(referenced) - set(names))
    if missing:
        for sys_id, name in session.execute(
            select(CmdbCiService.sys_id, CmdbCiService.name).where(
                CmdbCiService.sys_id.in_(missing)
            )
        ).all():
            names[sys_id] = name or sys_id
    return names


def load_customer_documents(
    session: Session, *, customer_ids: Sequence[int] | None = None
) -> list[SearchableDocument]:
    """One document per customer that actually has systems."""
    statement = select(Customer).order_by(Customer.id)
    if customer_ids is not None:
        if not customer_ids:
            return []
        statement = statement.where(Customer.id.in_(list(customer_ids)))
    customers = session.execute(statement).scalars().all()
    if not customers:
        return []

    systems: defaultdict[int, list[tuple[str, str | None]]] = defaultdict(list)
    for customer_id, name, description in session.execute(
        select(
            CustomerSystem.customer_id, CustomerSystem.name, CustomerSystem.description
        ).order_by(CustomerSystem.customer_id, CustomerSystem.name)
    ).all():
        systems[customer_id].append((name, description))

    documents = [
        build_customer_document(customer, systems=tuple(systems.get(customer.id, ())))
        for customer in customers
    ]
    # `None` for a customer with no systems - see the builder for why.
    return [document for document in documents if document is not None]


def load_customer_system_documents(
    session: Session, *, system_ids: Sequence[int] | None = None
) -> list[SearchableDocument]:
    """One document per customer system, with the services it consumes."""
    statement = (
        select(CustomerSystem, Customer.name)
        .join(Customer, Customer.id == CustomerSystem.customer_id)
        .order_by(CustomerSystem.id)
    )
    if system_ids is not None:
        if not system_ids:
            return []
        statement = statement.where(CustomerSystem.id.in_(list(system_ids)))
    rows = session.execute(statement).all()
    if not rows:
        return []

    services: defaultdict[int, list[tuple[str, str | None]]] = defaultdict(list)
    for system_id, service_name, note in session.execute(
        select(
            CustomerSystemService.system_id,
            CmdbCiService.name,
            CustomerSystemService.usage_note,
        )
        .join(CmdbCiService, CmdbCiService.sys_id == CustomerSystemService.service_id)
        .order_by(CustomerSystemService.system_id, CmdbCiService.name)
    ).all():
        services[system_id].append((service_name, note))

    return [
        build_customer_system_document(
            system,
            customer_name=customer_name,
            services=tuple(services.get(system.id, ())),
        )
        for system, customer_name in rows
    ]


def load_company_knowledge_documents(session: Session) -> list[SearchableDocument]:
    """Everything the company knows about its own cloud."""
    return [
        *load_service_profile_documents(session),
        *load_customer_documents(session),
        *load_customer_system_documents(session),
    ]


def load_general_knowledge_documents(
    session: Session, *, canonical_keys: Sequence[str] | None = None
) -> list[SearchableDocument]:
    """The current version of every imported reference document.

    Superseded and retired versions are deliberately absent: the index reflects
    what the library says now, and an answer citing a page that was replaced
    last month would be quoting something the operator has already corrected.
    """
    statement = (
        select(KnowledgeDocument)
        .where(KnowledgeDocument.is_current.is_(True))
        .order_by(KnowledgeDocument.canonical_key)
    )
    if canonical_keys is not None:
        if not canonical_keys:
            return []
        statement = statement.where(KnowledgeDocument.canonical_key.in_(list(canonical_keys)))
    documents = session.execute(statement).scalars().all()
    return [build_general_knowledge_document(document) for document in documents]


def count_company_knowledge(session: Session) -> int:
    """How many company documents a complete generation must hold.

    Counted the same way the loaders build, because a completeness proof that
    counts differently from the fill is a proof of nothing. The customer count
    excludes those with no systems for exactly that reason.
    """
    services = session.execute(select(func.count()).select_from(CmdbCiService)).scalar_one()
    systems = session.execute(select(func.count()).select_from(CustomerSystem)).scalar_one()
    customers_with_systems = session.execute(
        select(func.count(func.distinct(CustomerSystem.customer_id)))
    ).scalar_one()
    return int(services) + int(systems) + int(customers_with_systems)


def count_general_knowledge(session: Session) -> int:
    return int(
        session.execute(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(KnowledgeDocument.is_current.is_(True))
        ).scalar_one()
    )


def knowledge_identities(session: Session) -> Sequence[tuple[str, str]]:
    """``(source_table, source_identity)`` for every knowledge document.

    Used by reconciliation to notice a document that should no longer exist -
    a retired reference, a customer whose last system was removed.
    """
    return [
        (document.source_table, document.source_identity)
        for document in (
            *load_company_knowledge_documents(session),
            *load_general_knowledge_documents(session),
        )
    ]


def knowledge_missing(session: Session, generation_id: int) -> dict[str, int]:
    """Knowledge documents this generation still owes work for, per table.

    Asked the same way the ServiceNow proof asks it - "who owes work" rather
    than "does something exist" - but answered by comparing against the
    documents the loaders would produce right now, because that *is* the
    eligible set. These corpora are a service catalogue and a curated library:
    small, read whole by the fill, and cheap to compare exactly.

    A document owes work when it is absent from the generation, when it is not
    ``current`` there, or when its stored hash differs from the one the builder
    produces today. The last case is what a builder change looks like, and
    letting it pass would activate a generation holding text the builders no
    longer agree with.
    """
    expected = {
        (document.source_table, document.source_identity): document.document_hash
        for document in (
            *load_company_knowledge_documents(session),
            *load_general_knowledge_documents(session),
        )
    }
    if not expected:
        return {}

    table = SearchDocument.__table__
    stored = {
        (source_table, identity): (document_hash, status)
        for source_table, identity, document_hash, status in session.execute(
            select(
                table.c.source_table,
                table.c.source_identity,
                table.c.document_hash,
                table.c.status,
            ).where(
                table.c.generation_id == generation_id,
                table.c.source_kind.in_([SOURCE_COMPANY_KNOWLEDGE, SOURCE_GENERAL_KNOWLEDGE]),
            )
        ).all()
    }

    missing: dict[str, int] = {}
    for (source_table, identity), document_hash in expected.items():
        held = stored.get((source_table, identity))
        if held is None or held[0] != document_hash or held[1] != repository.DOC_CURRENT:
            missing[source_table] = missing.get(source_table, 0) + 1
    return missing


__all__ = [
    "count_company_knowledge",
    "knowledge_missing",
    "count_general_knowledge",
    "knowledge_identities",
    "load_company_knowledge_documents",
    "load_customer_documents",
    "load_customer_system_documents",
    "load_general_knowledge_documents",
    "load_service_profile_documents",
]
