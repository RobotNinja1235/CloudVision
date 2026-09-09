"""Knowledge management: the editable graph, and the sources it rests on.

The route table is the source boundary, stated in a form that cannot drift from
the code. Every write here targets a CloudVision-owned row - a customer, a
system, a link, a dependency edge, an internal profile. There is no POST, PATCH,
PUT or DELETE anywhere in this module whose target is a ``cmdb_ci_service``
column or an imported reference document, and there is no route that creates a
service at all.

That absence is deliberate and load-bearing. A "create service" endpoint would
be the first step towards a second catalogue beside the authoritative one, at
which point "which services does this company run" would have two answers that
drift apart. Services arrive by ServiceNow synchronisation and no other way.

**Every write commits before anything is indexed.** The commit is explicit here
rather than left to the session dependency, because the ordering is the
contract: the authoritative row is durable first, and the search refresh that
follows runs outside the transaction where a slow or absent embedding backend
cannot roll it back. A failed refresh leaves index work owed, which the
ordinary refresh pass finds on its own.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.api.deps import SessionDep, SettingsDep
from app.models.knowledge import CloudServiceKnowledge, Customer, CustomerSystem
from app.models.offline_knowledge import KnowledgeDocument
from app.models.servicenow import CmdbCiService
from app.schemas.company_knowledge import (
    ConsumingSystemResponse,
    CustomerListResponse,
    CustomerPatch,
    CustomerResponse,
    CustomerWrite,
    DependencyResponse,
    DependencyWrite,
    KnowledgeDocumentDetail,
    KnowledgeDocumentListResponse,
    KnowledgeDocumentSummary,
    ServiceDetailResponse,
    ServiceKnowledgeResponse,
    ServiceKnowledgeWrite,
    ServiceLinkPatch,
    ServiceLinkWrite,
    ServiceListResponse,
    ServiceSummary,
    SystemListResponse,
    SystemPatch,
    SystemResponse,
    SystemServiceResponse,
    SystemWrite,
)
from app.services.company_knowledge import catalog, customers, library, systems
from app.services.company_knowledge.exceptions import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
)
from app.services.company_knowledge.indexing import refresh_after_write
from app.services.search.knowledge_builders import OPERATIONAL_STATUS_LABELS

router = APIRouter(prefix="/knowledge")

SearchQuery = Annotated[str | None, Query(max_length=128, description="Case-insensitive filter")]


def translate(exc: Exception) -> HTTPException:
    """One mapping from service failures to HTTP, used by every handler.

    The message reaches the operator, so it says what they can do about it and
    never carries a constraint name or a driver diagnostic.
    """
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, InvalidRequestError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    raise exc


# -- serialisation ----------------------------------------------------------


def service_summary(service: CmdbCiService) -> ServiceSummary:
    """Source facts, with the status code rendered as well as kept.

    The label is derived for a reader; the raw code travels beside it because
    labels change and codes do not.
    """
    label = None
    if service.operational_status is not None:
        label = OPERATIONAL_STATUS_LABELS.get(
            service.operational_status, str(service.operational_status)
        )
    return ServiceSummary(
        sys_id=service.sys_id,
        name=service.name,
        number=service.number,
        short_description=service.short_description,
        operational_status=service.operational_status,
        operational_status_label=label,
        assignment_group=service.assignment_group,
        sys_updated_on=service.sys_updated_on,
    )


def customer_response(customer: Customer, *, system_count: int = 0) -> CustomerResponse:
    return CustomerResponse(
        id=customer.id,
        customer_key=customer.customer_key,
        name=customer.name,
        description=customer.description,
        active=customer.active,
        system_count=system_count,
        updated_at=customer.updated_at,
    )


def system_response(row: systems.SystemRow) -> SystemResponse:
    system: CustomerSystem = row.system
    return SystemResponse(
        id=system.id,
        customer_id=system.customer_id,
        customer_name=row.customer_name,
        name=system.name,
        description=system.description,
        owner_contact=system.owner_contact,
        active=system.active,
        services=[
            SystemServiceResponse(
                service_id=link.link.service_id,
                service_name=link.service.name,
                service_number=link.service.number,
                assignment_group=link.service.assignment_group,
                usage_note=link.link.usage_note,
            )
            for link in row.services
        ],
        updated_at=system.updated_at,
    )


def knowledge_response(profile: CloudServiceKnowledge) -> ServiceKnowledgeResponse:
    return ServiceKnowledgeResponse(
        service_id=profile.service_id,
        purpose=profile.purpose,
        internal_description=profile.internal_description,
        customer_usage=profile.customer_usage,
        common_use_cases=profile.common_use_cases,
        operational_notes=profile.operational_notes,
        architecture_notes=profile.architecture_notes,
        support_context=profile.support_context,
        source_note=profile.source_note,
        knowledge_scope=profile.knowledge_scope,
        updated_at=profile.updated_at,
    )


def document_summary(document: KnowledgeDocument) -> KnowledgeDocumentSummary:
    return KnowledgeDocumentSummary(
        id=document.id,
        canonical_key=document.canonical_key,
        version=document.version,
        title=document.title,
        topic=document.topic,
        technology=document.technology,
        source_title=document.source_title,
        source_reference=document.source_reference,
        author=document.author,
        organization=document.organization,
        license=document.license,
        license_note=document.license_note,
        state=library.document_state(document),  # type: ignore[arg-type]
        prepared_at=document.prepared_at,
        imported_at=document.created_at,
        superseded_at=document.superseded_at,
        retired_at=document.retired_at,
    )


# -- customers --------------------------------------------------------------


@router.get("/customers", response_model=CustomerListResponse)
def list_customers(
    session: SessionDep,
    q: SearchQuery = None,
    limit: int = Query(default=customers.DEFAULT_PAGE_SIZE, ge=1, le=customers.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
) -> CustomerListResponse:
    page = customers.list_customers(session, query=q, limit=limit, offset=offset)
    return CustomerListResponse(
        customers=[
            customer_response(row.customer, system_count=row.system_count) for row in page.rows
        ],
        total=page.total,
    )


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
def read_customer(customer_id: int, session: SessionDep) -> CustomerResponse:
    try:
        customer = customers.get_customer(session, customer_id)
    except NotFoundError as exc:
        raise translate(exc) from exc
    return customer_response(
        customer, system_count=len(customers.customer_system_ids(session, customer_id))
    )


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerWrite, session: SessionDep, settings: SettingsDep
) -> CustomerResponse:
    try:
        customer = customers.create_customer(
            session,
            customer_key=payload.customer_key,
            name=payload.name,
            description=payload.description,
            active=payload.active,
        )
        session.commit()
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    # A customer with no systems produces no document yet, but the refresh is
    # asked for anyway: the loader decides, and a caller guessing which edits
    # are worth indexing is how one stops being indexed.
    refresh_after_write(settings, customer_ids=[customer.id])
    return customer_response(customer)


@router.patch("/customers/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: int, payload: CustomerPatch, session: SessionDep, settings: SettingsDep
) -> CustomerResponse:
    try:
        customer = customers.update_customer(
            session,
            customer_id,
            customer_key=payload.customer_key,
            name=payload.name,
            description=payload.description,
            active=payload.active,
        )
        session.commit()
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, customer_ids=[customer_id])
    return customer_response(
        customer, system_count=len(customers.customer_system_ids(session, customer_id))
    )


@router.delete("/customers/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_customer(customer_id: int, session: SessionDep, settings: SettingsDep) -> Response:
    """Remove a customer, its systems, and the links those systems declared.

    The services those systems used are read *before* the delete: their profile
    documents name the customer, and once the rows are gone there is nothing
    left to ask which ones were affected.
    """
    try:
        service_ids = customers.customer_service_ids(session, customer_id)
        customers.delete_customer(session, customer_id)
        session.commit()
    except NotFoundError as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, service_ids=service_ids, deleted=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- customer systems -------------------------------------------------------


@router.get("/systems", response_model=SystemListResponse)
def list_systems(
    session: SessionDep,
    customer_id: int | None = Query(default=None),
    q: SearchQuery = None,
) -> SystemListResponse:
    rows = systems.list_systems(session, customer_id=customer_id, query=q)
    return SystemListResponse(systems=[system_response(row) for row in rows])


@router.get("/systems/{system_id}", response_model=SystemResponse)
def read_system(system_id: int, session: SessionDep) -> SystemResponse:
    try:
        return system_response(systems.get_system(session, system_id))
    except NotFoundError as exc:
        raise translate(exc) from exc


@router.post("/systems", response_model=SystemResponse, status_code=status.HTTP_201_CREATED)
def create_system(
    payload: SystemWrite, session: SessionDep, settings: SettingsDep
) -> SystemResponse:
    try:
        system = systems.create_system(
            session,
            customer_id=payload.customer_id,
            name=payload.name,
            description=payload.description,
            owner_contact=payload.owner_contact,
            active=payload.active,
        )
        session.commit()
        row = systems.get_system(session, system.id)
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, system_ids=[system.id])
    return system_response(row)


@router.patch("/systems/{system_id}", response_model=SystemResponse)
def update_system(
    system_id: int, payload: SystemPatch, session: SessionDep, settings: SettingsDep
) -> SystemResponse:
    try:
        previous_customer = systems.get_system(session, system_id).system.customer_id
        systems.update_system(
            session,
            system_id,
            customer_id=payload.customer_id,
            name=payload.name,
            description=payload.description,
            owner_contact=payload.owner_contact,
            active=payload.active,
        )
        session.commit()
        row = systems.get_system(session, system_id)
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    # Both customers when the system moved: the one that lost it lists it no
    # longer, and neither document is correct until both are rebuilt.
    customer_ids = {previous_customer, row.system.customer_id}
    refresh_after_write(settings, system_ids=[system_id], customer_ids=sorted(customer_ids))
    return system_response(row)


@router.delete("/systems/{system_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_system(system_id: int, session: SessionDep, settings: SettingsDep) -> Response:
    try:
        customer_id, service_ids = systems.delete_system(session, system_id)
        session.commit()
    except NotFoundError as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, customer_ids=[customer_id], service_ids=service_ids, deleted=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- which services a system uses -------------------------------------------


@router.post(
    "/systems/{system_id}/services",
    response_model=SystemResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_system_service(
    system_id: int, payload: ServiceLinkWrite, session: SessionDep, settings: SettingsDep
) -> SystemResponse:
    """Declare that a system uses a service that already exists in the catalogue.

    The 404 for an unknown ``service_id`` is the rule the whole selector rests
    on: a service is chosen from the mirror, never typed.
    """
    try:
        systems.add_service(
            session,
            system_id=system_id,
            service_id=payload.service_id,
            usage_note=payload.usage_note,
        )
        session.commit()
        row = systems.get_system(session, system_id)
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, system_ids=[system_id], service_ids=[payload.service_id])
    return system_response(row)


@router.patch("/systems/{system_id}/services/{service_id}", response_model=SystemResponse)
def update_system_service(
    system_id: int,
    service_id: str,
    payload: ServiceLinkPatch,
    session: SessionDep,
    settings: SettingsDep,
) -> SystemResponse:
    try:
        systems.update_service_note(
            session, system_id=system_id, service_id=service_id, usage_note=payload.usage_note
        )
        session.commit()
        row = systems.get_system(session, system_id)
    except NotFoundError as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, system_ids=[system_id], service_ids=[service_id])
    return system_response(row)


@router.delete("/systems/{system_id}/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_system_service(
    system_id: int, service_id: str, session: SessionDep, settings: SettingsDep
) -> Response:
    """Withdraw a declared dependency.

    Nothing's timestamp moves when a row is deleted, so the refresh below is
    what keeps the service profile from going on listing a consumer that is no
    longer there.
    """
    try:
        systems.remove_service(session, system_id=system_id, service_id=service_id)
        session.commit()
    except NotFoundError as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, system_ids=[system_id], service_ids=[service_id])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- the catalogue: read only -----------------------------------------------


@router.get("/services", response_model=ServiceListResponse)
def list_services(
    session: SessionDep,
    q: SearchQuery = None,
    limit: int = Query(default=catalog.DEFAULT_PAGE_SIZE, ge=1, le=catalog.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
) -> ServiceListResponse:
    """Browse the mirrored catalogue. There is no counterpart that writes it."""
    page = catalog.list_services(session, query=q, limit=limit, offset=offset)
    return ServiceListResponse(
        services=[service_summary(service) for service in page.services], total=page.total
    )


@router.get("/services/{service_id}", response_model=ServiceDetailResponse)
def read_service(service_id: str, session: SessionDep) -> ServiceDetailResponse:
    try:
        detail = catalog.service_detail(session, service_id)
    except NotFoundError as exc:
        raise translate(exc) from exc

    return ServiceDetailResponse(
        service=service_summary(detail.service),
        knowledge=knowledge_response(detail.knowledge) if detail.knowledge else None,
        consumers=[
            ConsumingSystemResponse(
                system_id=consumer.system_id,
                system_name=consumer.system_name,
                customer_id=consumer.customer_id,
                customer_name=consumer.customer_name,
                usage_note=consumer.usage_note,
            )
            for consumer in detail.consumers
        ],
        requires=[
            DependencyResponse(
                service_id=edge.service.sys_id,
                service_name=edge.service.name,
                service_number=edge.service.number,
                description=edge.description,
            )
            for edge in detail.requires
        ],
        required_by=[
            DependencyResponse(
                service_id=edge.service.sys_id,
                service_name=edge.service.name,
                service_number=edge.service.number,
                description=edge.description,
            )
            for edge in detail.required_by
        ],
    )


@router.put("/services/{service_id}/knowledge", response_model=ServiceKnowledgeResponse)
def write_service_knowledge(
    service_id: str,
    payload: ServiceKnowledgeWrite,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> ServiceKnowledgeResponse:
    """Write the internal profile for one service.

    A ``PUT`` because there is exactly one profile per service: "what is
    PostgreSQL here" has one answer, and an interface that could produce two
    would make it unquotable. The service row itself is not touched.
    """
    try:
        profile, created = catalog.upsert_knowledge(session, service_id, payload.fields())
        session.commit()
    except (ConflictError, NotFoundError) as exc:
        raise translate(exc) from exc

    if created:
        response.status_code = status.HTTP_201_CREATED
    refresh_after_write(settings, service_ids=[service_id])
    return knowledge_response(profile)


@router.post(
    "/services/{service_id}/dependencies",
    response_model=ServiceDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_dependency(
    service_id: str,
    payload: DependencyWrite,
    session: SessionDep,
    settings: SettingsDep,
) -> ServiceDetailResponse:
    """Declare that this service requires another one.

    Directional. The reverse edge is not written: SSO requiring PostgreSQL says
    nothing about PostgreSQL requiring SSO, and inventing it would put a
    dependency in the graph nobody declared.
    """
    try:
        catalog.add_dependency(
            session,
            dependent_service_id=service_id,
            required_service_id=payload.required_service_id,
            description=payload.description,
        )
        session.commit()
    except (ConflictError, InvalidRequestError, NotFoundError) as exc:
        raise translate(exc) from exc

    # Both profiles: one gained a requirement, the other gained a dependant.
    refresh_after_write(settings, service_ids=[service_id, payload.required_service_id])
    return read_service(service_id, session)


@router.delete(
    "/services/{service_id}/dependencies/{required_service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_dependency(
    service_id: str, required_service_id: str, session: SessionDep, settings: SettingsDep
) -> Response:
    try:
        catalog.remove_dependency(
            session,
            dependent_service_id=service_id,
            required_service_id=required_service_id,
        )
        session.commit()
    except NotFoundError as exc:
        raise translate(exc) from exc

    refresh_after_write(settings, service_ids=[service_id, required_service_id])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- the reference library: read only ---------------------------------------


@router.get("/documents", response_model=KnowledgeDocumentListResponse)
def list_documents(
    session: SessionDep,
    q: SearchQuery = None,
    current_only: bool = Query(default=True),
    limit: int = Query(default=library.DEFAULT_PAGE_SIZE, ge=1, le=library.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
) -> KnowledgeDocumentListResponse:
    """The imported reference library, without the bodies.

    There is no writer for these. Correcting a reference page here would turn
    general knowledge into company truth while the row went on claiming to be
    general - which is the one distinction the assistant's precedence rule
    rests on. New material arrives by importing a pack.
    """
    page = library.list_documents(
        session, query=q, current_only=current_only, limit=limit, offset=offset
    )
    return KnowledgeDocumentListResponse(
        documents=[document_summary(document) for document in page.documents], total=page.total
    )


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
def read_document(document_id: int, session: SessionDep) -> KnowledgeDocumentDetail:
    try:
        document = library.get_document(session, document_id)
    except NotFoundError as exc:
        raise translate(exc) from exc
    return KnowledgeDocumentDetail(**document_summary(document).model_dump(), body=document.body)


__all__ = ["router"]
