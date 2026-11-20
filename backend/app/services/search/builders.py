"""Turning source rows into searchable documents.

One builder per source, each naming exactly which fields contribute. That list
is a semantic decision, not a convenience: it decides what a search can find,
and changing it changes every hash, so each builder carries its own version.

Two rules shape every list below.

**Only text a human would search.** A `sys_id` is a 32-character hex string
that means nothing to a reader or a model, and Phase 07 already established
that putting one in a semantic input is wrong twice over - no meaning, and it
puts reassignment into a fingerprint. The same reasoning applies here, with an
extra cost: an opaque token also dilutes the vector.

**Nothing that could be a secret.** Documents are embedded, and in the
development profile that may mean leaving the machine. No URL with credential
material, no token, no configuration value - only mirrored operational content.

Timestamps, states and team identity are *metadata*: they belong in filters,
where an exact match is what is wanted, rather than in text where they would
be matched fuzzily and would move the hash every time a state code changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.changeforge.change_type import effective_change_type_of
from app.services.search.documents import FIELD_SEPARATOR, SearchableDocument, build_text
from app.services.servicenow import vocabulary
from app.services.servicenow.request_names import request_name

SOURCE_SERVICENOW = "servicenow"
SOURCE_WHATSAPP = "whatsapp"

#: Phase 08 message kind whose text a person actually wrote.
AUTHORED_KIND = "authored"

#: Per-source document semantics. Bumped when the field list or the labels
#: change meaning, which forces a rebuild rather than mixing two conventions
#: inside one generation.
#: ``v2`` under ChangeForge. The Change document lost `implementation_plan`
#: and `close_notes` and gained the renamed classification field, so every
#: Change document's text - and therefore its deterministic hash - moved. The
#: bump is what makes incremental refresh re-embed the Change corpus and
#: nothing else, inside the active generation, rather than leaving half the
#: index describing documents that no longer exist in that form.
#:
#: ``v3`` under the source realignment. The metadata key ``state`` held
#: ServiceNow's built-in ladder; it is now ``u_state``, holding the company's,
#: and ``u_type`` joins it. The values are not interchangeable, so a document
#: filtered on the old key would answer a lifecycle question from the wrong
#: enumeration - which is a wrong answer, not a stale one. A version this
#: builder no longer produces must not be silently mixed into a generation
#: alongside one it does.
#: ``v6``: the service the activity belongs to is part of the text. A question about
#: Redis, in Hebrew transliteration or in English, should find an activity whose own
#: words never say the product's name, and the service rarely changes, so the line
#: costs no re-embedding churn.
CHANGE_DOCUMENT_VERSION = "search-change-v6"
INCIDENT_DOCUMENT_VERSION = "search-incident-v1"
#: ``v2``: the description is the *bound* column (the company's ``u_internal_info``, the
#: development instance's ``description``), and no longer always the standard one. A document built
#: under ``v1`` holds the wrong text in the company profile, so it is re-embedded.
PROBLEM_DOCUMENT_VERSION = "search-problem-v2"
# The title now comes from cat_item.name, including existing mirrored catalogue snapshots.
REQUEST_ITEM_DOCUMENT_VERSION = "search-ritm-v2"
WHATSAPP_DOCUMENT_VERSION = "search-whatsapp-conversation-v1"

#: The document *framework* version, recorded on the generation and folded
#: into its compatibility key. It covers what is common to every builder -
#: normalisation, field labelling, how the hash is formed - not which fields a
#: particular table contributes.
#:
#: The split is deliberate. A per-table version bump changes that table's
#: hashes, so incremental refresh re-embeds those records inside the active
#: generation and nothing else is disturbed. A framework bump changes what a
#: document *is*, which nothing incremental can reconcile, so it changes the
#: compatibility key and a full rebuild becomes the only way forward.
#:
#: ``v2``: Phase 15.4 added two source kinds to the corpus - company knowledge
#: assembled from the service catalogue and its Phase 15.3 relations, and
#: general technical reference imported from an offline pack. That is a change
#: to what the corpus *is* rather than to how one table renders, so nothing
#: incremental can reconcile it: a generation built under v1 holds neither kind
#: and cannot be repaired into holding them. The compatibility key moves and a
#: full rebuild is the only way forward, which is the behaviour this constant
#: exists to force.
#:
#: ``v3``: chunks are sized by estimated tokens against the embedding model's input
#: limit, split at section boundaries and prefixed with the record's identity line.
#: Vectors cut at the old character budget describe different text than vectors cut
#: at this one, so the two cannot share a generation.
INDEX_DOCUMENT_VERSION = "search-documents-v3"

#: Which accepted Phase 07 classification a change document was built from.
#: Carried in metadata rather than in the text: it is provenance, not something
#: a reader searches for. The *label* is in the text and therefore in the hash;
#: the revision is how Phase 10 knows to go and look.
CLASSIFICATION_REVISION_KEY = "classification_revision"


def build_change_document(
    row: Any, *, classification_revision: int | None = None
) -> SearchableDocument:
    """`change_request` - the priority source for operational search.

    `db_change_type` is included even though CloudVision derived it: a reader
    searching "migrations last month" is searching for that conclusion, and it
    is genuine language rather than an opaque code. It also means a
    reclassification changes the hash and earns a re-embed, which is correct -
    the searchable meaning really did change.

    The *effective* category, matching the dashboard and the assistant's
    filters: an activity nothing has classified reads as `תחזוקה`, which is
    what the product shows for it everywhere else. A document that omitted the
    line would make the corpus disagree with the chart, and a question about
    maintenance activities would retrieve a different set than a count of them
    returned.

    Phase 15.1 settled that. An earlier version suppressed the line for a
    `pending_default`, on the reasoning that a placeholder is not a
    conclusion - true, and answered instead by provenance in
    ``change_classifications``, which the document does not carry and does not
    need to.

    `implementation_plan` and `close_notes` are gone: the ChangeForge amendment
    stopped mirroring them, so they cannot be in a document. That changes every
    Change document's text and therefore its hash, which is the accepted cost
    of the removal - the corpus is rebuilt into a non-active generation and
    activated atomically, rather than the fields being retained to avoid the
    embedding work.

    The *state* is deliberately not in the text, even as a readable label. A
    change walks through the ladder, and every step moves `sys_updated_on`;
    putting the label in the text would make each step cost an embedding call
    for a record whose description never changed. It is the textbook
    non-semantic update, and "how many changes are closed" is a SQL question
    anyway - so it lives in metadata, where an exact filter can use it.

    That metadata now carries `u_state` and `u_type`, the instance's own custom
    fields, rather than ServiceNow's built-in `state` and `type`. Both are kept
    as raw numbers: the label is presentation, and a filter that compared
    against Hebrew text would match nothing while looking like it worked.

    `assignment_group` and `business_service` are the reference *display*
    values now, so the metadata names a team and a service a person recognises
    rather than two sys_ids. They stay in metadata rather than moving into the
    text: an exact filter is what a "which changes did Network do" question
    actually needs, and a name in the embedded text would match fuzzily against
    every other team's documents. Readable and filterable, not searched.
    """
    # The one canonical rule, shared with the dashboard and the assistant's
    # structured half. A second copy of the fallback used to live here and
    # agreed with them by coincidence rather than by construction - and
    # neither copy checked that the stored value was a category at all.
    change_type = effective_change_type_of(row.db_change_type)
    identity = [("Change", row.number), ("Title", row.short_description)]
    text = build_text(
        [
            *identity,
            ("Description", row.description),
            ("Change type", change_type),
            ("Service", row.business_service),
        ]
    )
    return SearchableDocument(
        source_kind=SOURCE_SERVICENOW,
        source_table=CHANGE_TABLE,
        source_identity=row.sys_id,
        source_reference=row.number,
        source_version=row.sys_updated_on,
        document_version=CHANGE_DOCUMENT_VERSION,
        text=text,
        chunk_context=build_text(identity),
        metadata={
            "u_state": row.u_state,
            #: The source activity type. Never merged with `change_type`
            #: below, which is CloudVision's derived classification - they are
            #: different dimensions and a question about one is not a question
            #: about the other.
            "u_type": row.u_type,
            #: The effective category, never null. A metadata filter here
            #: and a `WHERE` on the mirror answer the same question.
            "change_type": change_type,
            #: Display values, so a filter reads as a person would write it.
            "assignment_group": row.assignment_group,
            "business_service": row.business_service,
            # The revision this representation was built from. Phase 07 can
            # accept a new classification without ServiceNow's
            # ``sys_updated_on`` moving at all, so this is the only durable
            # signal that the searchable text may have changed underneath us.
            CLASSIFICATION_REVISION_KEY: classification_revision,
            "planned_start": row.start_date.isoformat() if row.start_date else None,
            "planned_end": row.end_date.isoformat() if row.end_date else None,
        },
    )


def build_incident_document(row: Any) -> SearchableDocument:
    """`incident` - customer tickets.

    `comments` and `work_notes` are journal columns and the Table API returns
    only the latest entry through them. That entry is still the most useful
    operational text an incident carries, so it is indexed - and when the
    journal history arrives one day, this version bumps.
    """
    identity = [("Incident", row.number), ("Title", row.short_description)]
    text = build_text(
        [
            *identity,
            ("Description", row.description),
            ("Latest comment", row.comments),
            ("Latest work note", row.work_notes),
        ]
    )
    return SearchableDocument(
        source_kind=SOURCE_SERVICENOW,
        source_table=INCIDENT_TABLE,
        source_identity=row.sys_id,
        source_reference=row.number,
        source_version=row.sys_updated_on,
        document_version=INCIDENT_DOCUMENT_VERSION,
        text=text,
        chunk_context=build_text(identity),
        metadata={
            "state": row.state,
            "priority": row.priority,
            "urgency": row.urgency,
            "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        },
    )


def build_problem_document(row: Any) -> SearchableDocument:
    """`problem` - the cloud company's own internal faults.

    A cloud service that is misbehaving, a DCI link, a server or a component -
    CloudVision's own operational problems, not a customer's. A customer's
    report is an `incident`, and the two are separate datasets answering
    separate questions.
    """
    identity = [("Problem", row.number), ("Title", row.short_description)]
    text = build_text(
        [
            *identity,
            # The bound column: the company's "Internal info", the development instance's
            # standard description. Never the other one, and never a fallback to it.
            ("Description", vocabulary.problem_description_of(row)),
            ("Cause", row.cause_notes),
        ]
    )
    return SearchableDocument(
        source_kind=SOURCE_SERVICENOW,
        source_table=PROBLEM_TABLE,
        source_identity=row.sys_id,
        source_reference=row.number,
        source_version=row.sys_updated_on,
        document_version=PROBLEM_DOCUMENT_VERSION,
        text=text,
        chunk_context=build_text(identity),
        metadata={
            "state": row.state,
            "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        },
    )


def build_request_item_document(row: Any) -> SearchableDocument:
    """`sc_req_item` - customer requested items.

    The title is the dot-walked ``cat_item.name`` snapshot carried by the request's own read;
    ``cat_item`` and ``request`` themselves remain reference identities, never title text.
    """
    identity = [("Request item", row.number), ("Title", request_name(row))]
    text = build_text([*identity, ("Description", row.description)])
    return SearchableDocument(
        source_kind=SOURCE_SERVICENOW,
        source_table=REQUEST_ITEM_TABLE,
        source_identity=row.sys_id,
        source_reference=row.number,
        source_version=row.sys_updated_on,
        document_version=REQUEST_ITEM_DOCUMENT_VERSION,
        text=text,
        chunk_context=build_text(identity),
        metadata={
            "state": row.state,
            "priority": row.priority,
            "urgency": row.urgency,
            "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        },
    )


#: Which builder handles which mirror.
SERVICENOW_BUILDERS = {
    CHANGE_TABLE: build_change_document,
    INCIDENT_TABLE: build_incident_document,
    PROBLEM_TABLE: build_problem_document,
    REQUEST_ITEM_TABLE: build_request_item_document,
}

#: The document version each mirror is built under, so freshness can ask
#: "was this row indexed under the semantics this build uses" without
#: re-deriving it from the builder.
SERVICENOW_DOCUMENT_VERSIONS = {
    CHANGE_TABLE: CHANGE_DOCUMENT_VERSION,
    INCIDENT_TABLE: INCIDENT_DOCUMENT_VERSION,
    PROBLEM_TABLE: PROBLEM_DOCUMENT_VERSION,
    REQUEST_ITEM_TABLE: REQUEST_ITEM_DOCUMENT_VERSION,
}

#: The searchable unit for WhatsApp. Deliberately the conversation, not the
#: message: an operational thread's meaning lives across its messages, and a
#: three-word reply embedded alone retrieves nothing useful.
WHATSAPP_PROJECTION_TABLE = "conversation_groups"


def build_conversation_document(
    *,
    conversation_key: str,
    group_id: int,
    source_import_id: int,
    grouping_version: str | None,
    parser_version: str,
    message_version: str,
    messages: Sequence[tuple[str, str]],
    started_at: Any,
    ended_at: Any,
    source_version: Any,
) -> SearchableDocument:
    """One Phase 09 conversation, as a searchable unit.

    ``messages`` is ``(kind, text)`` in membership order - the order the export
    gave, which is the only authority for what came first.

    Identity is the Phase 09 ``conversation_key``, not the group row id. The
    key is deterministic, so re-running correlation with the same import and
    the same gap produces the same identity and the unchanged hash then
    prevents a pointless re-embed of every conversation. A group id changes on
    every rebuild and would throw the whole projection away each time.

    System events are excluded from the text. "Alice added Bob" is group
    housekeeping, not operational content, and indexing it would let a search
    for a service name match a membership notice. They remain part of the
    conversation for Phase 09's purposes; they are simply not searchable.

    Senders are not indexed either. Phase 09 deliberately resolves no person,
    and putting a raw sender string into an embedding would quietly build the
    identity model that was declined.

    ServiceNow correlations are *not* copied in here. They are Phase 09's
    projection and they change when correlation re-runs; a copy taken at index
    time would silently rot, and a citation built on it would be wrong. Phase
    11 reads ``message_record_links`` live instead.
    """
    bodies = [text for kind, text in messages if kind == AUTHORED_KIND and text.strip()]
    joined = FIELD_SEPARATOR.join(bodies)
    text = build_text([("Conversation", joined if bodies else None)])
    return SearchableDocument(
        source_kind=SOURCE_WHATSAPP,
        source_table=WHATSAPP_PROJECTION_TABLE,
        source_identity=conversation_key,
        source_reference=str(group_id),
        source_version=source_version,
        document_version=WHATSAPP_DOCUMENT_VERSION,
        text=text,
        metadata={
            "conversation_group_id": group_id,
            "source_import_id": source_import_id,
            "grouping_version": grouping_version,
            "parser_version": parser_version,
            "message_version": message_version,
            "message_count": len(messages),
            "authored_count": len(bodies),
            "started_at": started_at.isoformat() if started_at else None,
            "ended_at": ended_at.isoformat() if ended_at else None,
        },
    )


__all__ = [
    "AUTHORED_KIND",
    "CHANGE_DOCUMENT_VERSION",
    "INCIDENT_DOCUMENT_VERSION",
    "INDEX_DOCUMENT_VERSION",
    "PROBLEM_DOCUMENT_VERSION",
    "REQUEST_ITEM_DOCUMENT_VERSION",
    "SERVICENOW_BUILDERS",
    "SERVICENOW_DOCUMENT_VERSIONS",
    "SOURCE_SERVICENOW",
    "SOURCE_WHATSAPP",
    "WHATSAPP_DOCUMENT_VERSION",
    "WHATSAPP_PROJECTION_TABLE",
    "build_change_document",
    "build_conversation_document",
    "build_incident_document",
    "build_problem_document",
    "build_request_item_document",
]
