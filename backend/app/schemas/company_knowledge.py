"""What the knowledge-management API accepts and returns.

Two shapes of model, and the split matters more than usual here because it is
where the source boundary becomes something a client can see.

**Request models** exist only for CloudVision-owned data. There is no request
model anywhere in this file that carries a service name, number, short
description, operational status, assignment group or ``sys_id``. Those are
ServiceNow's, and the reason there is no route that writes them starts here:
there is nothing to write them *with*.

**Response models** are explicit fields, never passthrough. No ``extra``
dictionary, no ``metadata`` object, no serialised ORM row. A free-form field is
how a connection string eventually reaches a response nobody re-reviewed,
because it was added for one harmless value and later filled from something
else. These models have nowhere to put a secret.

Text fields are bounded and stripped. An unbounded body on a write endpoint is
not a validation nicety - it is the difference between a form and a way to fill
a disk.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

#: Short human text: a name, a key, a contact.
ShortText = Annotated[str, Field(min_length=1, max_length=256)]
#: Prose an operator writes into a knowledge profile.
LongText = Annotated[str, Field(max_length=20_000)]
#: A `sys_id`, exactly as ServiceNow shapes them.
SysId = Annotated[str, Field(min_length=1, max_length=32)]


def _strip(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


# -- customers --------------------------------------------------------------


class CustomerWrite(BaseModel):
    """Creating a customer. Key and name are required; the rest is optional."""

    customer_key: Annotated[str, Field(min_length=1, max_length=128)]
    name: ShortText
    description: LongText | None = None
    active: bool = True

    @field_validator("customer_key", "name")
    @classmethod
    def _require_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class CustomerPatch(BaseModel):
    """Editing a customer. Every field is optional; absent means unchanged.

    ``description`` accepts an empty string, which clears it. A partial-update
    convention with no way to express "remove this" leaves people with stale
    text they no longer stand behind.
    """

    customer_key: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    name: ShortText | None = None
    description: LongText | None = None
    active: bool | None = None

    @field_validator("customer_key", "name")
    @classmethod
    def _require_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class CustomerResponse(BaseModel):
    id: int
    customer_key: str
    name: str
    description: str | None = None
    active: bool
    system_count: int = 0
    updated_at: datetime | None = None


class CustomerListResponse(BaseModel):
    customers: list[CustomerResponse]
    total: int


# -- customer systems -------------------------------------------------------


class SystemWrite(BaseModel):
    customer_id: int
    name: ShortText
    description: LongText | None = None
    owner_contact: ShortText | None = None
    active: bool = True

    @field_validator("name")
    @classmethod
    def _require_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class SystemPatch(BaseModel):
    customer_id: int | None = None
    name: ShortText | None = None
    description: LongText | None = None
    owner_contact: str | None = Field(default=None, max_length=256)
    active: bool | None = None

    @field_validator("name")
    @classmethod
    def _require_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class SystemServiceResponse(BaseModel):
    """A service a system uses. The service half is source fact, read-only."""

    service_id: str
    service_name: str | None = None
    service_number: str | None = None
    assignment_group: str | None = None
    usage_note: str | None = None


class SystemResponse(BaseModel):
    id: int
    customer_id: int
    customer_name: str
    name: str
    description: str | None = None
    owner_contact: str | None = None
    active: bool
    services: list[SystemServiceResponse] = Field(default_factory=list)
    updated_at: datetime | None = None


class SystemListResponse(BaseModel):
    systems: list[SystemResponse]


class ServiceLinkWrite(BaseModel):
    """Linking a system to a service that already exists in the catalogue.

    ``service_id`` is a ``sys_id`` and nothing else. There is deliberately no
    ``service_name`` here: accepting one would be the first step towards a
    service the company does not have.
    """

    service_id: SysId
    usage_note: LongText | None = None


class ServiceLinkPatch(BaseModel):
    usage_note: LongText | None = None


# -- the catalogue, read-only ----------------------------------------------


class ServiceSummary(BaseModel):
    """Source facts. Every field here comes from ServiceNow and none is writable."""

    sys_id: str
    name: str | None = None
    number: str | None = None
    short_description: str | None = None
    operational_status: int | None = None
    operational_status_label: str | None = None
    assignment_group: str | None = None
    sys_updated_on: datetime | None = None
    #: Constant. Present so a client renders the boundary without hard-coding
    #: which fields happen to be source facts today.
    source: Literal["servicenow"] = "servicenow"
    editable: Literal[False] = False


class ServiceListResponse(BaseModel):
    services: list[ServiceSummary]
    total: int


class ConsumingSystemResponse(BaseModel):
    system_id: int
    system_name: str
    customer_id: int
    customer_name: str
    usage_note: str | None = None


class DependencyResponse(BaseModel):
    service_id: str
    service_name: str | None = None
    service_number: str | None = None
    description: str | None = None


class ServiceKnowledgeResponse(BaseModel):
    """The seven fields plus provenance, each answering a different question."""

    service_id: str
    purpose: str | None = None
    internal_description: str | None = None
    customer_usage: str | None = None
    common_use_cases: str | None = None
    operational_notes: str | None = None
    architecture_notes: str | None = None
    support_context: str | None = None
    source_note: str | None = None
    knowledge_scope: str
    updated_at: datetime | None = None


class ServiceKnowledgeWrite(BaseModel):
    """Editing the internal profile.

    Separate fields, never one blob. Each answers a different question and they
    are asked separately - somebody retrieving "how do customers use this"
    should not have to find that paragraph inside a page about failover.
    """

    purpose: LongText | None = None
    internal_description: LongText | None = None
    customer_usage: LongText | None = None
    common_use_cases: LongText | None = None
    operational_notes: LongText | None = None
    architecture_notes: LongText | None = None
    support_context: LongText | None = None
    source_note: LongText | None = None

    def fields(self) -> dict[str, str | None]:
        return {name: _strip(value) for name, value in self.model_dump().items()}


class ServiceDetailResponse(BaseModel):
    service: ServiceSummary
    knowledge: ServiceKnowledgeResponse | None = None
    consumers: list[ConsumingSystemResponse] = Field(default_factory=list)
    requires: list[DependencyResponse] = Field(default_factory=list)
    required_by: list[DependencyResponse] = Field(default_factory=list)


class DependencyWrite(BaseModel):
    """Declaring that the service being viewed requires another one."""

    required_service_id: SysId
    description: LongText | None = None


# -- the reference library, read-only --------------------------------------


class KnowledgeDocumentSummary(BaseModel):
    """One reference document, without its body.

    ``state`` collapses three columns into the word an operator needs. The
    licence and source fields are present because reference material carried in
    from elsewhere is only usable if its provenance travels with it.
    """

    id: int
    canonical_key: str
    version: int
    title: str
    topic: str | None = None
    technology: str | None = None
    source_title: str | None = None
    source_reference: str | None = None
    author: str | None = None
    organization: str | None = None
    license: str | None = None
    license_note: str | None = None
    state: Literal["current", "superseded", "retired"]
    prepared_at: datetime | None = None
    imported_at: datetime | None = None
    superseded_at: datetime | None = None
    retired_at: datetime | None = None
    #: Constant, and the point of the whole section: this describes a
    #: technology, not this deployment, and it is never editable here.
    knowledge_type: Literal["general_knowledge"] = "general_knowledge"
    editable: Literal[False] = False


class KnowledgeDocumentDetail(KnowledgeDocumentSummary):
    """The summary plus the prose. The only read that carries a body."""

    body: str


class KnowledgeDocumentListResponse(BaseModel):
    documents: list[KnowledgeDocumentSummary]
    total: int


__all__ = [
    "ConsumingSystemResponse",
    "CustomerListResponse",
    "CustomerPatch",
    "CustomerResponse",
    "CustomerWrite",
    "DependencyResponse",
    "DependencyWrite",
    "KnowledgeDocumentDetail",
    "KnowledgeDocumentListResponse",
    "KnowledgeDocumentSummary",
    "ServiceDetailResponse",
    "ServiceKnowledgeResponse",
    "ServiceKnowledgeWrite",
    "ServiceLinkPatch",
    "ServiceLinkWrite",
    "ServiceListResponse",
    "ServiceSummary",
    "SystemListResponse",
    "SystemPatch",
    "SystemResponse",
    "SystemServiceResponse",
    "SystemWrite",
]
