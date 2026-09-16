"""What is eligible to be searchable, and where the boundary of a build is.

Two questions live here, and keeping them apart is the point of the module.

**What is eligible right now.** The mirror's current contents and the Phase 09
projection that is currently selected. Incremental refresh and both directions
of reconciliation ask this, because "should this be retrievable today" is a
question about today.

**What was eligible when a rebuild started.** A full build takes as long as it
takes, and the database keeps committing underneath it. Declaring a generation
complete against a moving target proves nothing, so a build freezes a boundary
first - the committed upper sys_updated_on per ServiceNow table, and the
selected WhatsApp import - and every completeness claim is made relative to
that frozen fact. Anything that arrives afterwards is incremental refresh's
work, not a reason the generation is incomplete.

ServiceNow rows are never hard-deleted here: Phase 05 only inserts and
updates, and it explicitly refuses to write a version older than the one
stored. So "disappearance" has no canonical meaning in this repository, and
Phase 10 does not invent one. Reverse reconciliation still removes an indexed
identity whose mirror row is absent - it costs one anti-join, and it means a
row removed by any future maintenance path stops being retrievable - but
nothing in Phase 10 deletes a mirror row to trigger it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import (
    CHANGE_TABLE,
    SERVICENOW_INDEXED_TABLES,
    ChangeRequest,
    Incident,
    Problem,
    RequestItem,
)
from app.models.whatsapp import ConversationGroup, ConversationGroupMessage, WhatsAppMessage
from app.services.search.builders import (
    SERVICENOW_BUILDERS,
    SOURCE_SERVICENOW,
    SOURCE_WHATSAPP,
    WHATSAPP_PROJECTION_TABLE,
    build_change_document,
    build_conversation_document,
)
from app.services.search.documents import SearchableDocument
from app.services.whatsapp import sync_state
from app.services.whatsapp.types import (
    MESSAGE_VERSION,
    PARSER_VERSION,
    WhatsAppMessageKind,
)
from app.services.whatsapp_correlation.exceptions import (
    ImportNotEligibleError,
    NoEligibleImportError,
)
from app.services.whatsapp_correlation.snapshot import select_snapshot
from app.services.whatsapp_correlation.types import GROUP_TYPE, GROUPING_VERSION

#: The ORM class behind each mirror table name, so a boundary or an
#: enumeration can be expressed per table without a polymorphic raw query.
SERVICENOW_MODELS: dict[str, Any] = {
    model.__tablename__: model for model in (ChangeRequest, Incident, Problem, RequestItem)
}

#: How many source rows one enumeration page reads. A mirror has no ceiling on
#: its size, and a rebuild that needs every row resident at once stops being
#: runnable exactly when it matters most.
DEFAULT_BATCH_SIZE = 500


@dataclass(frozen=True)
class WhatsAppBoundary:
    """The **published** projection a build froze onto.

    All these facts, not just one: the same messages grouped under a different
    algorithm version are a different projection, and a different parser or
    message version means the messages themselves are not the ones this build
    saw.

    **`published_source_key` is the authority, and `source_import_id` is not.**
    This class used to be identified by the import, resolved as "the most
    recently finished successful WhatsApp import". An independent review
    reproduced what that costs: a successful ingestion whose grouping then
    failed became the selected projection, and a page showing one message showed
    none - not because anything was deleted, but because the selector had moved
    to an import that had no groups yet.

    A published boundary cannot do that. It advances only when a grouping run
    commits, in the same transaction as the groups it describes, so it always
    names a projection that exists. The import id is retained as provenance -
    which run last wrote this - and is never used to decide what is current.
    """

    #: The highest ``source_key`` the published projection covers.
    published_source_key: int
    grouping_version: str
    parser_version: str
    message_version: str
    #: Provenance only. Nothing selects by it.
    source_import_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "published_source_key": self.published_source_key,
            "grouping_version": self.grouping_version,
            "parser_version": self.parser_version,
            "message_version": self.message_version,
            "source_import_id": self.source_import_id,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> WhatsAppBoundary:
        # `published_source_key` is read with a fallback because a generation
        # frozen before this change recorded only the import. Such a boundary
        # names a projection selected under the old rule; treating its
        # published key as 0 makes the generation compare as covering nothing
        # and be reconciled, which is the safe direction - it rebuilds rather
        # than silently claiming coverage it cannot prove.
        # `message_version` was recorded as `fingerprint_version` before the
        # fingerprint architecture was retired. The value is the same value; a
        # generation frozen under the old key must still deserialise, or every
        # pre-rename generation becomes unreadable and is rebuilt for a name.
        message_version = payload.get("message_version", payload.get("fingerprint_version"))
        return cls(
            published_source_key=int(payload.get("published_source_key") or 0),
            grouping_version=str(payload["grouping_version"]),
            parser_version=str(payload["parser_version"]),
            message_version=str(message_version),
            source_import_id=(
                int(payload["source_import_id"])
                if payload.get("source_import_id") is not None
                else None
            ),
        )


@dataclass(frozen=True)
class SourceBoundary:
    """What a build froze onto, and what it merely observed.

    The two halves are not the same kind of thing, and pretending they were is
    what produced a real defect.

    ``whatsapp`` is a genuine boundary. An import id is immutable, and a
    different import is a different projection rather than a newer version of
    this one, so a build can freeze onto it and prove coverage against it.

    ``servicenow`` is **provenance only** - the highest ``sys_updated_on`` each
    mirror held when the build began, recorded so an operator can see what the
    generation reflects. It is deliberately *not* an eligibility filter:
    ``sys_updated_on`` is exactly the column the sync moves, so filtering by it
    would let an ordinary update during the build push a record out of both the
    enumeration and the completeness proof. ServiceNow coverage is defined over
    identities instead, which updates cannot change.

    A ServiceNow entry may be None when that mirror is empty.
    """

    servicenow: dict[str, datetime | None]
    whatsapp: WhatsAppBoundary | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "servicenow": {
                table: value.isoformat() if value else None
                for table, value in sorted(self.servicenow.items())
            },
            "whatsapp": self.whatsapp.as_dict() if self.whatsapp else None,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SourceBoundary:
        raw = payload.get("servicenow") or {}
        whatsapp = payload.get("whatsapp")
        return cls(
            servicenow={
                table: datetime.fromisoformat(value) if value else None
                for table, value in raw.items()
            },
            whatsapp=WhatsAppBoundary.from_dict(whatsapp) if whatsapp else None,
        )


def _resolve_whatsapp_boundary(session: Session) -> WhatsAppBoundary | None:
    """The **published** projection, with the versions that describe it.

    Read from `whatsapp_sync_state.published_source_key`, which advances only
    when a grouping run commits. Nothing here asks which import finished most
    recently: that question has the wrong answer whenever an import has been
    ingested and not yet grouped, which is precisely the window an upload opens.

    ``None`` is not a failure: a deployment that has never published a
    projection - nothing imported, or imported and never grouped - still has a
    perfectly valid ServiceNow index, and the WhatsApp half is simply absent.
    """
    watermark = sync_state.current(session)
    if not watermark.has_projection:
        return None

    # Provenance only, and best-effort: a projection is published whether or not
    # an import row can still be resolved for it, and failing to name the run
    # must not make the projection disappear.
    provenance: int | None = None
    try:
        provenance = select_snapshot(session).id
    except (NoEligibleImportError, ImportNotEligibleError):
        provenance = None

    return WhatsAppBoundary(
        published_source_key=watermark.published_source_key,
        grouping_version=GROUPING_VERSION,
        parser_version=PARSER_VERSION,
        message_version=MESSAGE_VERSION,
        source_import_id=provenance,
    )


def capture_boundary(session: Session, *, include_whatsapp: bool = True) -> SourceBoundary:
    """Freeze what this build is responsible for.

    The ServiceNow half is max(sys_updated_on) per table - a committed fact
    about rows that already exist, not a wall clock. Using now() would include
    records the mirror has not synchronised yet, and every generation would
    then be incomplete until a later sync cycle happened to catch up.

    The WhatsApp half is whichever import Phase 09 would select. Both halves
    together are what a generation is responsible for, which is why this
    function still computes both.
    """
    servicenow = {
        table: session.execute(select(func.max(SERVICENOW_MODELS[table].sys_updated_on))).scalar()
        for table in SERVICENOW_INDEXED_TABLES
    }
    whatsapp = _resolve_whatsapp_boundary(session) if include_whatsapp else None
    return SourceBoundary(servicenow=servicenow, whatsapp=whatsapp)


def current_whatsapp_boundary(session: Session) -> WhatsAppBoundary | None:
    """The projection that is selected *now*, whatever a build once froze.

    Reverse reconciliation asks this rather than reading the generation's
    stored boundary: when a newer export is imported the selection moves, and
    the conversations of the previous one have to stop being retrievable.
    Reading the frozen boundary here would make the index defend the very
    projection that was superseded.

    Resolves the WhatsApp half **directly** rather than through
    `capture_boundary`. It used to call it and discard the rest, which meant
    every caller wanting "which export is current" also ran four
    `max(sys_updated_on)` aggregates over the Problem, Change, Incident and
    Request mirrors and threw all four away. That was invisible while the only
    caller was a periodic reconciliation pass; the Big Project page asks this
    question on every request, and the four aggregates were most of its
    statement count. The resolver is shared, so the answer is byte-for-byte the
    one `capture_boundary` would have produced.
    """
    return _resolve_whatsapp_boundary(session)


# -- ServiceNow -------------------------------------------------------------


def current_classification_revision() -> Any:
    """The accepted Phase 07 classification a change currently carries.

    A correlated scalar subquery returning the id of the row flagged
    ``is_current`` for this change, or NULL when it has never been classified.
    That id is the freshness signal: ``change_classifications.id`` is an
    autoincrement key, so accepting a new classification always produces a
    higher one, and the partial unique index on ``is_current`` guarantees there
    is at most one to find.

    Deliberately the *accepted* row. A rejected attempt - low confidence, bad
    JSON, a gateway timeout - is stored with ``is_current`` false, so a failed
    classification run does not move this and cannot invalidate a perfectly
    good embedding.

    Used in two places that must agree: stamped onto the document when one is
    built, and compared against the stored value when candidates are found. One
    definition, so the two cannot drift.
    """
    classification = ChangeClassification.__table__
    return (
        select(classification.c.id)
        .where(
            classification.c.change_sys_id == ChangeRequest.__table__.c.sys_id,
            classification.c.classification_type == CLASSIFICATION_TYPE_CHANGE_TYPE,
            classification.c.is_current,
            classification.c.status == CLASSIFICATION_STATUS_ACCEPTED,
        )
        .scalar_subquery()
    )


def _build_servicenow(table: str, row: Any, revision: int | None) -> SearchableDocument:
    """Build one document, handing the change builder what only it needs.

    Explicit rather than uniform: ``change_request`` is the only mirror whose
    searchable text contains a CloudVision-derived field, and the other three
    should not acquire a Phase 07 dependency they do not have.
    """
    if table == CHANGE_TABLE:
        return build_change_document(row, classification_revision=revision)
    return SERVICENOW_BUILDERS[table](row)


def _servicenow_rows(session: Session, table: str, statement: Any) -> list[tuple[Any, int | None]]:
    """Mirror rows with their current classification revision where one applies.

    The revision is a *freshness* signal - the id of the accepted
    classification this document was built from - and nothing else. Which
    category to show is answered by the column itself, coalesced the same way
    every other surface coalesces it.
    """
    if table != CHANGE_TABLE:
        return [(row, None) for row in session.execute(statement).scalars().all()]
    statement = statement.add_columns(current_classification_revision().label("revision"))
    return [(row[0], row[1]) for row in session.execute(statement).all()]


def load_servicenow_page(
    session: Session,
    table: str,
    *,
    after: str | None = None,
    limit: int = DEFAULT_BATCH_SIZE,
) -> list[SearchableDocument]:
    """One page of a mirror, fully materialised.

    A list, not a generator, and that is the entire point. A generator is read
    lazily, so the session that produced it stays inside an open transaction
    for as long as the caller takes to consume it - and the caller here embeds,
    which on a real backend is the slowest operation in the system. That left a
    PostgreSQL connection idle in transaction for the length of a rebuild,
    holding back vacuum, and quietly contradicted the rule that model calls
    happen outside every transaction.

    Documents are pure values, so a page outlives the session that built it and
    the caller can close the read before it embeds anything.

    Keyset on sys_id rather than OFFSET: the primary key is unique and already
    ordered, and an offset scan re-reads everything before it on every page.

    Every row, with no timestamp filter. Letting a build enumerate only
    ``sys_updated_on <= boundary`` reads like a frozen slice and is not one -
    the sync moves that column, so an ordinary update during a build silently
    pushed a record out of the enumeration and out of the completeness proof
    that used the same predicate.
    """
    model = SERVICENOW_MODELS[table]
    statement = select(model).order_by(model.sys_id.asc()).limit(limit)
    if after is not None:
        statement = statement.where(model.sys_id > after)
    return [
        _build_servicenow(table, row, revision)
        for row, revision in _servicenow_rows(session, table, statement)
    ]


def load_servicenow_documents(
    session: Session, table: str, sys_ids: list[str]
) -> list[SearchableDocument]:
    """Build documents for named rows. The targeted post-sync path."""
    if not sys_ids:
        return []
    model = SERVICENOW_MODELS[table]
    statement = select(model).where(model.sys_id.in_(sys_ids))
    return [
        _build_servicenow(table, row, revision)
        for row, revision in _servicenow_rows(session, table, statement)
    ]


# -- WhatsApp ---------------------------------------------------------------


def _conversation_messages(session: Session, group_id: int) -> list[tuple[str, str]]:
    """One group's messages as (kind, text) in membership order.

    Both halves changed when the canonical table shrank, and neither changes
    what is indexed:

    * every canonical row is authored, because noise is filtered before
      persistence - so the `kind` column stored one constant per row and was
      dropped. `AUTHORED` is supplied here to keep the caller's shape;
    * `normalized_text` was NFC with LF line endings and nothing else touched,
      which for this corpus is the raw text. It duplicated `message_text` in
      every row, so the raw text is now read directly and normalisation, where
      a comparison needs it, happens at comparison time.
    """
    rows = session.execute(
        select(WhatsAppMessage.message_text)
        .join(
            ConversationGroupMessage,
            ConversationGroupMessage.whatsapp_message_id == WhatsAppMessage.id,
        )
        .where(ConversationGroupMessage.conversation_group_id == group_id)
        .order_by(
            ConversationGroupMessage.position.asc().nullslast(),
            ConversationGroupMessage.id.asc(),
        )
    ).all()
    return [(WhatsAppMessageKind.AUTHORED.value, row.message_text or "") for row in rows]


def _conversation_key(group: ConversationGroup) -> str | None:
    return (group.extra or {}).get("conversation_key")


def _published_projection(boundary: WhatsAppBoundary) -> Any:
    """The select that names the published projection, without ordering or paging.

    One definition, shared by the whole-projection walk and the targeted
    loader below, so "which groups are current" cannot drift between the two.
    """
    return select(ConversationGroup).where(
        ConversationGroup.group_type == GROUP_TYPE,
        ConversationGroup.algorithm_version == boundary.grouping_version,
        # Within the published projection, by the group's own stable identity.
        # Not `source_import_id == …`: that selected the groups one *run*
        # happened to write, so an unchanged conversation left the projection
        # the moment a later upload rewrote its neighbours.
        ConversationGroup.start_source_key.is_not(None),
        ConversationGroup.start_source_key <= boundary.published_source_key,
    )


def _build_conversation(
    session: Session, boundary: WhatsAppBoundary, group: ConversationGroup
) -> SearchableDocument | None:
    """One group's document, or ``None`` when it has no identity to index under.

    A group written without a conversation key is skipped rather than guessed
    at: that key is the identity which stops a Phase 09 rerun from re-embedding
    the whole projection, and inventing one would defeat it. Such a group is
    counted as ``unrepresentable`` by the completeness check, where an operator
    will see it.
    """
    key = _conversation_key(group)
    if not key:
        return None
    return build_conversation_document(
        conversation_key=key,
        group_id=group.id,
        source_import_id=boundary.source_import_id,
        grouping_version=group.algorithm_version,
        parser_version=boundary.parser_version,
        message_version=boundary.message_version,
        messages=_conversation_messages(session, group.id),
        started_at=group.started_at,
        ended_at=group.ended_at,
        # The projection row's own write time. Conversation groups are deleted
        # and rewritten wholesale by a Phase 09 rebuild, so this advances
        # exactly when the projection was recomputed.
        source_version=group.updated_at,
    )


def load_whatsapp_documents(
    session: Session,
    boundary: WhatsAppBoundary | None,
    group_ids: Sequence[int],
) -> list[SearchableDocument]:
    """Build documents for named groups. The targeted reconciliation path.

    The WhatsApp counterpart of :func:`load_servicenow_documents`, and the
    reason it had to exist. Reconciliation used to answer "is anything owed?"
    and then re-walk the *entire* published projection to find out what, which
    made the cost of one changed conversation the cost of all of them: eighty
    historical groups and one edited group meant eighty-one documents built,
    eighty of them only to be recognised as unchanged and thrown away. Grouping
    had already been made incremental; this is the half of the pipeline that
    had not caught up.

    Each message body is read here, so building a document is not free: it is a
    join over the group's membership and the canonical rows behind it. That is
    precisely why the set is named rather than enumerated.

    The published-projection predicate is still applied. A candidate id is read
    in one session and the documents are built in another, and a group can lose
    its place in the projection in between - a rebuild, a newer publication -
    so an id alone is not authority to index.
    """
    if boundary is None or not group_ids:
        return []
    statement = (
        _published_projection(boundary)
        .where(ConversationGroup.id.in_(list(group_ids)))
        .order_by(ConversationGroup.id.asc())
    )
    documents = []
    for group in session.execute(statement).scalars().all():
        document = _build_conversation(session, boundary, group)
        if document is not None:
            documents.append(document)
    return documents


def load_whatsapp_page(
    session: Session,
    boundary: WhatsAppBoundary | None,
    *,
    after: int | None = None,
    limit: int = DEFAULT_BATCH_SIZE,
) -> tuple[list[SearchableDocument], int | None]:
    """One page of conversations from the selected projection.

    Only the selected import. Phase 08 keeps every appearance of a message as
    provenance and exports overlap by design, so indexing all of them would
    make one afternoon retrievable three times over and inflate every result
    list with the same conversation.

    A group written without a conversation key is skipped rather than guessed
    at: that key is the identity which stops a Phase 09 rerun from re-embedding
    the whole projection, and inventing one would defeat it. Such a group is
    counted as ``unrepresentable`` by the completeness check, where an operator
    will see it.

    Materialised, and paged by group id, for the same reason as the mirror
    loader above: the caller embeds, and it must be able to close this read
    first.

    Returns the page and the keyset cursor for the next one. The cursor comes
    from the rows *read*, not from the documents produced - a keyless group is
    read and skipped, so a cursor derived from the documents would stall on a
    page that happened to contain only those.
    """
    if boundary is None:
        return [], None
    statement = _published_projection(boundary).order_by(ConversationGroup.id.asc()).limit(limit)
    if after is not None:
        statement = statement.where(ConversationGroup.id > after)

    groups = list(session.execute(statement).scalars().all())
    if not groups:
        return [], None

    documents = []
    for group in groups:
        document = _build_conversation(session, boundary, group)
        if document is not None:
            documents.append(document)
    return documents, groups[-1].id


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "SERVICENOW_MODELS",
    "SOURCE_SERVICENOW",
    "SOURCE_WHATSAPP",
    "WHATSAPP_PROJECTION_TABLE",
    "SourceBoundary",
    "WhatsAppBoundary",
    "capture_boundary",
    "current_whatsapp_boundary",
    "load_servicenow_page",
    "load_whatsapp_page",
    "load_servicenow_documents",
    "load_whatsapp_documents",
]
