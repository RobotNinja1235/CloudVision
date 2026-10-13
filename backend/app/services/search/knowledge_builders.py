"""Turning what the company knows, and what is generally true, into documents.

Two source kinds live here and they are kept apart deliberately.

``company_knowledge``
    Facts about *this* cloud: which team runs a service, which customers depend
    on it, what the platform team wrote about operating it. Assembled from the
    ``cmdb_ci_service`` mirror and the Phase 15.3 tables hanging off it.

``general_knowledge``
    What is true of a technology anywhere, imported from an offline pack.

They are separate ``source_kind`` values rather than one "knowledge" bucket
because the whole point is that a reader can tell them apart. "Who owns
PostgreSQL" has an answer in this company's records and no answer in a reference
page, and an assistant that could not distinguish the two would happily quote a
general description of PostgreSQL replication as though it described this
deployment.

**A service document is assembled, not copied.** One document per service
gathers the source facts, the internal knowledge profile, the customer systems
that depend on it and the services it requires - because that is how the
question arrives. "What is PostgreSQL here" is one question, and answering it
from four documents that each hold a quarter of the answer is how retrieval
returns a fragment that is true and useless.

**Nothing empty is emitted.** A service with no knowledge profile, no dependants
and no customers is a name and an owning team; that is a real document worth
retrieving. A customer with no systems is a row somebody created and has not
filled in, and indexing it adds a result that answers nothing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.services.search.documents import (
    FIELD_SEPARATOR,
    SearchableDocument,
    build_text,
    normalize_text,
)

SOURCE_COMPANY_KNOWLEDGE = "company_knowledge"
SOURCE_GENERAL_KNOWLEDGE = "general_knowledge"

#: The two kinds together, for the places that treat the knowledge corpora
#: as one thing: reconciliation retires against both, and both are rebuilt
#: rather than queried for candidates.
KNOWLEDGE_SOURCE_KINDS: tuple[str, ...] = (SOURCE_COMPANY_KNOWLEDGE, SOURCE_GENERAL_KNOWLEDGE)

#: Logical tables inside the company-knowledge corpus. Not physical tables: a
#: service profile is assembled from five of them, and the document's identity
#: is the service it describes.
SERVICE_PROFILE_TABLE = "cloud_service_profile"
CUSTOMER_TABLE = "customer_profile"
CUSTOMER_SYSTEM_TABLE = "customer_system_profile"
GENERAL_KNOWLEDGE_TABLE = "knowledge_document"

SERVICE_PROFILE_DOCUMENT_VERSION = "search-service-profile-v1"
CUSTOMER_DOCUMENT_VERSION = "search-customer-v1"
CUSTOMER_SYSTEM_DOCUMENT_VERSION = "search-customer-system-v1"
#: ``v2``: the document is the article itself under a two-line identity header that is
#: repeated on every chunk, instead of a labelled field list with the body behind it.
#: Aliases are part of the header, so a question in transliterated Hebrew lands near
#: the article that is about the thing it names.
#: ``v3``: the article's list of sources is provenance, not content. Embedded, it was the
#: nearest passage to any question that named a product, and was quoted back as the answer.
GENERAL_KNOWLEDGE_DOCUMENT_VERSION = "search-general-knowledge-v3"

#: What ServiceNow's `operational_status` codes mean, from the instance's own
#: choice metadata. Rendered so a reader sees "Operational" rather than `1`;
#: the raw code stays in metadata, because labels change and codes do not.
OPERATIONAL_STATUS_LABELS: dict[int, str] = {
    1: "Operational",
    2: "Non-Operational",
    3: "Repair in Progress",
    4: "DR Standby",
    5: "Ready",
    6: "Retired",
    7: "Pipeline",
    8: "Catalog",
}


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def build_service_profile_document(
    service: Any,
    *,
    knowledge: Any | None = None,
    consumers: Sequence[tuple[str, str, str | None]] = (),
    requires: Sequence[tuple[str, str | None]] = (),
    required_by: Sequence[str] = (),
) -> SearchableDocument:
    """Everything the company knows about one of its services, as one document.

    ``consumers`` are ``(customer name, system name, usage note)``; ``requires``
    are ``(service name, description)`` this service depends on; ``required_by``
    are the names of services that depend on it. All three are what make the
    blast-radius question answerable from retrieval rather than only from SQL.

    The service's own identity is a source fact and is labelled as such in the
    text, so a reader of the retrieved chunk can see which half came from
    ServiceNow and which half the company wrote.
    """
    status = None
    if service.operational_status is not None:
        status = OPERATIONAL_STATUS_LABELS.get(
            service.operational_status, str(service.operational_status)
        )

    fields: list[tuple[str, Any]] = [
        ("Service", _clean(service.name)),
        ("Service number", _clean(service.number)),
        ("Owning team", _clean(service.assignment_group)),
        ("Operational status", status),
        ("Description", _clean(service.short_description)),
    ]

    if knowledge is not None:
        fields.extend(
            [
                ("Purpose", _clean(knowledge.purpose)),
                ("How it works here", _clean(knowledge.internal_description)),
                ("Customer usage", _clean(knowledge.customer_usage)),
                ("Common use cases", _clean(knowledge.common_use_cases)),
                ("Operational notes", _clean(knowledge.operational_notes)),
                ("Architecture notes", _clean(knowledge.architecture_notes)),
                ("Support", _clean(knowledge.support_context)),
            ]
        )

    if consumers:
        rendered = "; ".join(
            f"{system} ({customer})" + (f" - {note}" if note else "")
            for customer, system, note in consumers
        )
        fields.append(("Used by customer systems", rendered))

    if requires:
        fields.append(
            (
                "Depends on services",
                "; ".join(name + (f" - {note}" if note else "") for name, note in requires),
            )
        )

    if required_by:
        fields.append(("Required by services", "; ".join(required_by)))

    return SearchableDocument(
        source_kind=SOURCE_COMPANY_KNOWLEDGE,
        source_table=SERVICE_PROFILE_TABLE,
        source_identity=service.sys_id,
        source_reference=_clean(service.name),
        source_version=service.sys_updated_on,
        document_version=SERVICE_PROFILE_DOCUMENT_VERSION,
        text=build_text(fields),
        metadata={
            "service_name": _clean(service.name),
            "assignment_group": _clean(service.assignment_group),
            "operational_status": service.operational_status,
            "has_internal_knowledge": knowledge is not None,
            "consumer_count": len(consumers),
            "depends_on_count": len(requires),
            "required_by_count": len(required_by),
        },
    )


def build_customer_document(
    customer: Any, *, systems: Sequence[tuple[str, str | None]] = ()
) -> SearchableDocument | None:
    """A customer and the systems it runs.

    ``None`` when the customer has no systems: the row exists, but a document
    saying only that a name exists answers no question anybody asks, and it
    would compete for retrieval slots with documents that do.
    """
    if not systems:
        return None

    fields: list[tuple[str, Any]] = [
        ("Customer", _clean(customer.name)),
        ("Customer key", _clean(customer.customer_key)),
        ("Description", _clean(customer.description)),
        (
            "Systems",
            "; ".join(
                name + (f" - {description}" if description else "") for name, description in systems
            ),
        ),
    ]

    return SearchableDocument(
        source_kind=SOURCE_COMPANY_KNOWLEDGE,
        source_table=CUSTOMER_TABLE,
        source_identity=str(customer.id),
        source_reference=_clean(customer.customer_key),
        source_version=customer.updated_at,
        document_version=CUSTOMER_DOCUMENT_VERSION,
        text=build_text(fields),
        metadata={
            "customer_key": _clean(customer.customer_key),
            "customer_name": _clean(customer.name),
            "system_count": len(systems),
        },
    )


def build_customer_system_document(
    system: Any,
    *,
    customer_name: str | None,
    services: Sequence[tuple[str, str | None]] = (),
) -> SearchableDocument:
    """One customer system, its owner, and the services it rests on.

    Always emitted, even with no services: a system belonging to a customer is
    a fact worth finding, and "which systems has this customer told us about"
    is a question with an answer either way.
    """
    fields: list[tuple[str, Any]] = [
        ("System", _clean(system.name)),
        ("Customer", _clean(customer_name)),
        ("Description", _clean(system.description)),
        ("Contact", _clean(system.owner_contact)),
    ]
    if services:
        fields.append(
            (
                "Uses cloud services",
                "; ".join(name + (f" - {note}" if note else "") for name, note in services),
            )
        )

    return SearchableDocument(
        source_kind=SOURCE_COMPANY_KNOWLEDGE,
        source_table=CUSTOMER_SYSTEM_TABLE,
        source_identity=str(system.id),
        source_reference=_clean(system.name),
        source_version=system.updated_at,
        document_version=CUSTOMER_SYSTEM_DOCUMENT_VERSION,
        text=build_text(fields),
        metadata={
            "system_name": _clean(system.name),
            "customer_name": _clean(customer_name),
            "service_count": len(services),
        },
    )


_SOURCES_SECTION = re.compile(r"(?ms)^##[ \t]+מקורות לבדיקה[ \t]*\n.*?(?=^## |\Z)")


def _without_sources_section(body: str) -> str:
    """The article without its closing list of sources.

    The sources stay on the document row (``source_title``, ``source_reference``) and on
    every source card; they are not text anyone asks a question about.
    """
    return _SOURCES_SECTION.sub("", body).strip()


def build_general_knowledge_document(document: Any) -> SearchableDocument:
    """One imported reference document.

    The article is carried through as written, under a short identity header that
    names the technology, its aliases and the kind of knowledge. The header matters
    for the same reason the source kind does: a chunk retrieved from the middle of a
    page should still be identifiable as general reference rather than something the
    company said, and should still say which technology it is about. It is repeated
    at the top of every chunk (see ``SearchableDocument.chunks``).

    Source, licence and editorial metadata stay in the row and in the metadata: they
    are provenance, not meaning, and repeating them in every chunk would spend the
    embedding model's budget on text that no question is about.
    """
    extra = getattr(document, "extra", None) or {}
    # The technology's own other names first, then the terms this article is the home of.
    aliases = [
        str(alias)
        for alias in (
            *extra.get("technology_aliases", []),
            *extra.get("definition_aliases", []),
            *extra.get("aliases", []),
        )
        if str(alias).strip()
    ]
    role = _clean(extra.get("role")) or "detail"

    title = _clean(document.title)
    technology = _clean(document.technology)
    identity = " | ".join(
        part
        for part in (
            f"Reference: {title}" if title else None,
            f"Technology: {technology}" if technology else None,
            "General technical reference, not company-specific",
        )
        if part
    )
    context = identity
    if aliases:
        context = f"{identity}\nAliases: {', '.join(aliases)}"
    body = _without_sources_section(normalize_text(document.body))

    return SearchableDocument(
        source_kind=SOURCE_GENERAL_KNOWLEDGE,
        source_table=GENERAL_KNOWLEDGE_TABLE,
        source_identity=document.canonical_key,
        source_reference=_clean(document.title),
        source_version=document.updated_at,
        document_version=GENERAL_KNOWLEDGE_DOCUMENT_VERSION,
        text=f"{context}\n{body}",
        chunk_context=context,
        metadata={
            "canonical_key": document.canonical_key,
            "title": title,
            "technology": technology,
            "topic": _clean(document.topic),
            "aliases": aliases,
            "role": role,
            "license": _clean(document.license),
            "content_version": document.version,
            "knowledge_scope": "general",
            **(
                {
                    "reference_title": _clean(document.source_title),
                    "reference_url": _clean(document.source_reference),
                }
                if _clean(document.source_reference)
                else {}
            ),
        },
    )


#: Document versions by logical table, so the reconciler can notice a builder
#: change the same way it does for the ServiceNow mirrors.
KNOWLEDGE_DOCUMENT_VERSIONS: dict[str, str] = {
    SERVICE_PROFILE_TABLE: SERVICE_PROFILE_DOCUMENT_VERSION,
    CUSTOMER_TABLE: CUSTOMER_DOCUMENT_VERSION,
    CUSTOMER_SYSTEM_TABLE: CUSTOMER_SYSTEM_DOCUMENT_VERSION,
    GENERAL_KNOWLEDGE_TABLE: GENERAL_KNOWLEDGE_DOCUMENT_VERSION,
}

COMPANY_KNOWLEDGE_TABLES: tuple[str, ...] = (
    SERVICE_PROFILE_TABLE,
    CUSTOMER_TABLE,
    CUSTOMER_SYSTEM_TABLE,
)


__all__ = [
    "COMPANY_KNOWLEDGE_TABLES",
    "CUSTOMER_DOCUMENT_VERSION",
    "CUSTOMER_SYSTEM_DOCUMENT_VERSION",
    "CUSTOMER_SYSTEM_TABLE",
    "CUSTOMER_TABLE",
    "FIELD_SEPARATOR",
    "GENERAL_KNOWLEDGE_DOCUMENT_VERSION",
    "GENERAL_KNOWLEDGE_TABLE",
    "KNOWLEDGE_DOCUMENT_VERSIONS",
    "OPERATIONAL_STATUS_LABELS",
    "SERVICE_PROFILE_DOCUMENT_VERSION",
    "SERVICE_PROFILE_TABLE",
    "SOURCE_COMPANY_KNOWLEDGE",
    "SOURCE_GENERAL_KNOWLEDGE",
    "build_customer_document",
    "build_customer_system_document",
    "build_general_knowledge_document",
    "build_service_profile_document",
]
