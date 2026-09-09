"""Keeping the knowledge corpora current between full rebuilds.

Phase 15.4 could assume the knowledge corpus only changed when somebody ran a
job. Phase 15.5 gives operators a form, so it changes whenever one of them
presses save - and the index has to follow without a rebuild and without the
save waiting on an embedding call.

Two mechanisms, and the second is what makes the first safe to fail.

**Targeted refresh**, after the authoritative write has committed. An edit
touches a small, knowable set of documents - :func:`affected_company_documents`
resolves it - and only those are rebuilt. Nothing here runs inside the caller's
transaction, so a model outage cannot roll back a save.

**Whole-corpus reconciliation**, on the ordinary refresh pass. Every knowledge
document is rebuilt and compared by hash. That sounds wasteful next to the
ServiceNow candidate queries, and it is the right shape here for two reasons.

The corpus is a service catalogue and a curated library - tens to hundreds of
documents, not the mirror's hundreds of thousands - so building them all is a
handful of queries and some string joining, and the existing hash comparison
still gates every embedding call.

More importantly, a timestamp query cannot see the changes that matter most.
Removing a service from a system, deleting a customer, retiring a reference
page: each of those *deletes a row*, and no surviving row's ``updated_at``
moves. A candidate query built on timestamps would report nothing owed while a
service profile went on listing a consumer that no longer exists. Rebuilding
and comparing hashes notices it because the document itself is different.

That is also what makes the whole thing restart-safe. Nothing is queued in
memory and nothing is owed to a process: the outstanding work is a function of
what is in the database right now, so a refresh that never ran, a hook that
failed and a machine that was rebooted are all the same situation, and the next
pass resolves all three identically.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    CloudServiceDependency,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.search import SearchDocument
from app.services.search import company_revision
from app.services.search.company_revision import CompanyKey
from app.services.search.documents import SearchableDocument
from app.services.search.freshness import IndexAction, decide
from app.services.search.knowledge_builders import (
    CUSTOMER_SYSTEM_TABLE,
    CUSTOMER_TABLE,
    KNOWLEDGE_SOURCE_KINDS,
    SERVICE_PROFILE_TABLE,
)
from app.services.search.knowledge_sources import (
    load_customer_documents,
    load_customer_system_documents,
    load_general_knowledge_documents,
    load_service_profile_documents,
)
from app.services.search.repository import DOC_CURRENT


def knowledge_documents(session: Session) -> list[SearchableDocument]:
    """Every knowledge document the corpus should currently hold.

    Revisions are read *before* the documents are built, so a write landing
    mid-build can only make the content newer than the number it carries - the
    safe direction. The opposite would label old text with a fresh revision and
    lock out the worker that actually holds the new content.
    """
    revisions = company_revision.current(session)
    documents = [
        *load_service_profile_documents(session),
        *load_customer_documents(session),
        *load_customer_system_documents(session),
        *load_general_knowledge_documents(session),
    ]
    return company_revision.stamp(documents, revisions)


def resolve_company_closure(
    session: Session,
    *,
    service_ids: Iterable[str] = (),
    customer_ids: Iterable[int] = (),
    system_ids: Iterable[int] = (),
) -> set[CompanyKey]:
    """Every company document identity one edit can change.

        The closure is the whole point, because the row an operator edited is
        rarely the only document that quotes it, and the direction of each edge has
        to be walked in both directions.

        A customer's name appears in its own document, in each of its systems'
        documents, and in the "used by customer systems" line of every service those
        systems consume. A system appears in its customer's document and in each
        service it uses. **And a service's own name appears in the "uses cloud
        services" line of every system that consumes it** - which is the edge a
        ServiceNow rename travels along, and the one whose absence let a renamed
        service go on being listed under its old name in every consuming system's
        document.

    **And a service's name appears in the profile of every service on the other
        end of a dependency edge**, in both directions: the profile of a service
        lists what it depends on *and* what depends on it, by name. Renaming a
        service therefore changes up to three kinds of document, and the dependency
        one was the last to be noticed - a renamed service went on being listed
        under its old name in its neighbours' profiles, at a revision that never
        advanced, which the equal-revision rule then correctly refused to correct.

        The traversal is one hop and stops there, because that is what the builder
        renders. A profile names its immediate neighbours and says nothing about
        theirs, so pulling in dependencies-of-dependencies would mark documents
        whose text cannot have moved.

        Read from the graph rather than from a fan-out map maintained by hand: the
        relationships are already in the database, and a second copy of them in
        application code would be the thing that goes stale.

        Both the revision bump and the refresh target use this, so the set that is
        marked changed and the set that is rebuilt cannot drift apart.
    """
    seeds = set(service_ids)
    services = set(seeds)
    customers = set(customer_ids)
    systems = set(system_ids)

    if customers:
        systems.update(
            session.execute(
                select(CustomerSystem.id).where(CustomerSystem.customer_id.in_(customers))
            )
            .scalars()
            .all()
        )

    if services:
        # Services -> the systems that consume them, and those systems'
        # customers. A service rename changes what those documents say.
        for system_id, customer_id in session.execute(
            select(CustomerSystem.id, CustomerSystem.customer_id)
            .join(CustomerSystemService, CustomerSystemService.system_id == CustomerSystem.id)
            .where(CustomerSystemService.service_id.in_(services))
        ).all():
            systems.add(system_id)
            customers.add(customer_id)

    if systems:
        for customer_id, service_id in session.execute(
            select(CustomerSystem.customer_id, CustomerSystemService.service_id)
            .outerjoin(CustomerSystemService, CustomerSystemService.system_id == CustomerSystem.id)
            .where(CustomerSystem.id.in_(systems))
        ).all():
            customers.add(customer_id)
            if service_id is not None:
                services.add(service_id)

    # Dependency neighbours of the *seeds* only, and deliberately not of the
    # services reached through systems above. A service reached that way had
    # its consumer list change, not its name, and a neighbour's profile renders
    # only the name - so there is nothing there for the neighbour to re-render.
    services |= dependency_neighbours(session, seeds)

    return {
        *((SERVICE_PROFILE_TABLE, identity) for identity in services),
        *((CUSTOMER_TABLE, str(identity)) for identity in customers),
        *((CUSTOMER_SYSTEM_TABLE, str(identity)) for identity in systems),
    }


def dependency_neighbours(session: Session, service_ids: Iterable[str]) -> set[str]:
    """Services whose profile renders one of these services by name.

    Both directions in one statement, because both are rendered: a profile
    lists the services it requires and the services that require it. If B is
    renamed, every A that depends on B shows the new name under "depends on",
    and every C that B depends on shows it under "required by".

    The services themselves are excluded from the result - the caller already
    has them - so this returns strictly the neighbours.
    """
    seeds = set(service_ids)
    if not seeds:
        return set()

    neighbours: set[str] = set()
    for dependent_id, required_id in session.execute(
        select(
            CloudServiceDependency.dependent_service_id,
            CloudServiceDependency.required_service_id,
        ).where(
            or_(
                CloudServiceDependency.dependent_service_id.in_(seeds),
                CloudServiceDependency.required_service_id.in_(seeds),
            )
        )
    ).all():
        neighbours.add(dependent_id)
        neighbours.add(required_id)
    return neighbours - seeds


def affected_company_documents(
    session: Session,
    *,
    service_ids: Iterable[str] = (),
    customer_ids: Iterable[int] = (),
    system_ids: Iterable[int] = (),
) -> list[SearchableDocument]:
    """The documents one edit changed, resolved through the graph.

    The closure is the whole point, because the entity an operator edited is
    rarely the only document that quotes it.

    A customer's name appears in its own document, in each of its systems'
    documents, and in the "used by customer systems" line of every service
    those systems consume. A system appears in its customer's document and in
    each service it uses. Linking a system to a service changes the system's
    document and that service's profile. Refreshing only the row that was
    written would leave a renamed customer visible under its old name in every
    service profile until the next full pass.

    Resolved by :func:`resolve_company_closure`, so the documents rebuilt here
    are exactly the identities whose revision the write advanced. Revisions are
    read before the documents are built - see :mod:`company_revision` for why
    that direction is the only safe one.
    """
    closure = resolve_company_closure(
        session, service_ids=service_ids, customer_ids=customer_ids, system_ids=system_ids
    )
    if not closure:
        return []

    revisions = company_revision.current(session, sorted(closure))
    services = sorted(identity for table, identity in closure if table == SERVICE_PROFILE_TABLE)
    customers = sorted(int(identity) for table, identity in closure if table == CUSTOMER_TABLE)
    systems = sorted(int(identity) for table, identity in closure if table == CUSTOMER_SYSTEM_TABLE)

    documents: list[SearchableDocument] = []
    if services:
        documents += load_service_profile_documents(session, service_ids=services)
    if customers:
        documents += load_customer_documents(session, customer_ids=customers)
    if systems:
        documents += load_customer_system_documents(session, system_ids=systems)
    return company_revision.stamp(documents, revisions)


def stored_knowledge(session: Session, generation_id: int) -> dict[tuple[str, str], SearchDocument]:
    """Every knowledge representation this generation holds, by identity."""
    rows = (
        session.execute(
            select(SearchDocument).where(
                SearchDocument.generation_id == generation_id,
                SearchDocument.source_kind.in_(KNOWLEDGE_SOURCE_KINDS),
            )
        )
        .scalars()
        .all()
    )
    return {(row.source_table, row.source_identity): row for row in rows}


def outstanding_knowledge(session: Session, generation_id: int) -> dict[str, int]:
    """How much knowledge work is owed, per logical table.

    Answered by building the documents and asking the ordinary freshness rule,
    which is the only way to get a truthful number: the cases this corpus
    actually hits are deletions and text changes under an unchanged timestamp,
    and a count derived from timestamps would report zero for both. Nothing is
    embedded to answer it - :func:`decide` compares hashes.
    """
    stored = stored_knowledge(session, generation_id)
    documents = knowledge_documents(session)
    owed: dict[str, int] = {}

    for document in documents:
        key = (document.source_table, document.source_identity)
        if decide(document, stored.get(key)).action is not IndexAction.SKIP:
            owed[document.source_table] = owed.get(document.source_table, 0) + 1

    # Representations whose source is gone owe work too - retirement. Counting
    # only the forward direction would report "nothing to do" for a generation
    # still answering with a customer somebody deleted.
    live = {(document.source_table, document.source_identity) for document in documents}
    for (table, identity), row in stored.items():
        if (table, identity) not in live and row.status == DOC_CURRENT:
            owed[table] = owed.get(table, 0) + 1

    return owed


def live_knowledge_keys(session: Session) -> set[tuple[str, str]]:
    """``(source_table, source_identity)`` of everything that should be indexed.

    What reverse reconciliation retires against. A customer whose last system
    was removed, a reference document a pack retired, a service deleted from
    the catalogue: none of them raise an event, and all of them are simply
    absent from this set.
    """
    return {
        (document.source_table, document.source_identity)
        for document in knowledge_documents(session)
    }


def knowledge_tables(documents: Sequence[SearchableDocument]) -> set[str]:
    """The logical tables a document set spans. Used for log lines."""
    return {document.source_table for document in documents}


__all__ = [
    "KNOWLEDGE_SOURCE_KINDS",
    "affected_company_documents",
    "dependency_neighbours",
    "resolve_company_closure",
    "knowledge_documents",
    "knowledge_tables",
    "live_knowledge_keys",
    "outstanding_knowledge",
    "stored_knowledge",
]
