"""Deciding whether a record owes work, and which work.

There is no global "last indexed at" anywhere in Phase 10, and that is the
central design choice rather than an omission. One watermark answers "when did
indexing last run", which is not the question. The question is *per record*:
does a successfully indexed representation of this record's current searchable
form exist in this generation? Asking it that way catches, with one rule, the
record a failed run dropped, the record an old import replayed in yesterday,
the record created long before search existed, and the record whose document
semantics changed under it. A watermark catches none of those.

The rule has two stages, and keeping them separate is what makes the index
affordable:

    source version advanced   ->  rebuild the document and compare hashes
    hash actually changed     ->  call the embedding backend

ServiceNow advances ``sys_updated_on`` for a reassignment, a state code, an
approval - changes nobody would ever search for. Collapsing the two stages
would re-embed every touched record every thirty minutes, forever, for no
change in what anyone can find.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, Select, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models.search import SearchDocument
from app.models.whatsapp import ConversationGroup
from app.services.search import company_revision
from app.services.search.builders import (
    CHANGE_TABLE,
    CLASSIFICATION_REVISION_KEY,
    SERVICENOW_DOCUMENT_VERSIONS,
    SOURCE_SERVICENOW,
    SOURCE_WHATSAPP,
    WHATSAPP_DOCUMENT_VERSION,
    WHATSAPP_PROJECTION_TABLE,
)
from app.services.search.documents import SearchableDocument
from app.services.search.repository import DOC_CURRENT
from app.services.search.sources import (
    SERVICENOW_MODELS,
    WhatsAppBoundary,
    current_classification_revision,
)
from app.services.whatsapp_correlation.types import GROUP_TYPE


class IndexAction(StrEnum):
    """What one source record needs.

    ``INDEX`` and ``REPLACE`` both end in an embedding call and a
    transactional publish. They are distinguished because only ``REPLACE`` has
    a previous good representation to protect while the new one is being
    built, and because an operator reading a counter wants to know whether the
    index is growing or churning.
    """

    #: Nothing retrievable exists for this identity yet.
    INDEX = "index"
    #: A current representation exists and its searchable meaning has changed.
    REPLACE = "replace"
    #: The source moved but the document did not. Record the version, embed
    #: nothing.
    TOUCH = "touch"
    #: Already current, at this version, under these semantics.
    SKIP = "skip"


@dataclass(frozen=True)
class Decision:
    action: IndexAction
    #: Why, as a stable code. Reported in counters and logs; never source text.
    reason: str


_NEW = Decision(IndexAction.INDEX, "no_representation")
_RETRY = Decision(IndexAction.INDEX, "previous_attempt_incomplete")
_REVIVE = Decision(IndexAction.INDEX, "representation_stale")
_CONTENT = Decision(IndexAction.REPLACE, "document_changed")
_TOUCH = Decision(IndexAction.TOUCH, "source_version_advanced")
_SKIP = Decision(IndexAction.SKIP, "unchanged")


def decide(document: SearchableDocument, existing: SearchDocument | None) -> Decision:
    """The whole freshness rule, as a pure function.

    Pure on purpose: this is the invariant the phase stands on, and it should
    be provable without a database, an embedding backend or a generation.

    The hash is consulted before the source version, not after. A document
    semantic version change moves the hash without moving ``sys_updated_on``,
    and checking the timestamp first would let that record keep its old
    representation indefinitely.
    """
    if existing is None:
        return _NEW
    if existing.status != DOC_CURRENT:
        # pending, failed or stale: whatever is in the table is not something
        # retrieval may return, so there is nothing to protect and nothing to
        # compare against.
        return _REVIVE if existing.status == "stale" else _RETRY
    if existing.document_hash != document.document_hash:
        return _CONTENT
    if _version_advanced(existing.source_version, document.source_version):
        return _TOUCH
    if _revision_advanced(existing, document):
        # The searchable text is byte-identical - the hash already said so -
        # but this representation was built from an older accepted
        # classification. Re-embedding would buy nothing; recording which
        # revision it now reflects is what stops it being re-examined forever.
        return _TOUCH
    if _company_revision_advanced(existing, document):
        # Same shape, different input: a company document whose authoritative
        # revision has moved while its text has not. That happens on any edit
        # the builders do not render - and after a rollback, where the older
        # generation's documents carry revisions the authoritative table has
        # long since passed. Recording the number is what lets reconciliation
        # stop reporting it as owed.
        return _TOUCH
    return _SKIP


def classification_revision(payload: Any) -> int | None:
    """The accepted classification a metadata payload was built from.

    Absent for the three mirrors that have no derived semantic input, and for
    a change that has never been classified. Both read as "no revision", which
    compares equal to itself and therefore produces no work.
    """
    if not payload:
        return None
    value = payload.get(CLASSIFICATION_REVISION_KEY)
    return value if isinstance(value, int) else None


def _revision_advanced(existing: SearchDocument, document: SearchableDocument) -> bool:
    """Whether an accepted classification has landed since this was indexed.

    Strictly forward. A representation built from a *newer* revision than the
    one now current is not work: the hash already matched, so the two describe
    the same searchable text, and rewriting backwards would only churn. A
    classification that was cleared entirely changes the text, so the hash
    catches that before this is ever consulted.
    """
    observed = classification_revision(document.metadata)
    if observed is None:
        return False
    return observed > (classification_revision(existing.extra) or 0)


def _company_revision_advanced(existing: SearchDocument, document: SearchableDocument) -> bool:
    """Whether a company document's authoritative inputs moved since it was indexed.

    Strictly forward, like the classification rule above and for the same
    reason: a representation built from a *newer* revision than the one now
    current is not work, because the hash already matched.

    This is the source side of "is indexing owed" for company knowledge, and it
    is what makes the answer survive a process dying between an authoritative
    commit and its index hook - the revision was written in that commit, so the
    database already knows.
    """
    observed = company_revision.indexed_revision(document.metadata)
    if not observed:
        return False
    return observed > company_revision.indexed_revision(existing.extra)


def _version_advanced(recorded: Any, observed: Any) -> bool:
    """Whether the source moved forward since the representation was written.

    A recorded version that is *newer* than the observed one is not treated as
    work: the hash already matched, so the two describe the same searchable
    content, and rewriting the row backwards would only churn.
    """
    if observed is None:
        return False
    if recorded is None:
        return True
    return observed > recorded


# -- finding the records that might owe work --------------------------------
#
# The decision above is exact but needs a built document. Building one for
# every mirror row on every cycle would read the whole database each time, so
# these queries narrow the field first - in SQL, against the index state, so
# that "missing", "failed" and "built under old semantics" are found by the
# same statement rather than by three separate passes.


def servicenow_candidates(
    generation_id: int,
    table: str,
    *,
    after: str | None = None,
    limit: int | None = None,
) -> Select[tuple[str]]:
    """Mirror rows with no proven current representation in this generation.

    A left join with the negation in the WHERE clause, deliberately: an inner
    join would find only records that already have index state, which is
    exactly the set that does *not* include the ones a failed run never
    reached.

    ``after`` and ``limit`` make this keyset-pageable. The ordering key is
    ``sys_id``: unique within the table, never updated, and already the primary
    key, so a cursor built from it cannot skip or repeat a row the way an
    OFFSET into a moving result set can. Callers page with it so that no single
    query has to return - or hold a transaction open for - the whole backlog.
    """
    model = SERVICENOW_MODELS[table]
    mirror = model.__table__
    document_version = SERVICENOW_DOCUMENT_VERSIONS[table]
    document = SearchDocument.__table__

    statement = select(mirror.c.sys_id).outerjoin(
        document,
        and_(
            document.c.generation_id == generation_id,
            document.c.source_kind == SOURCE_SERVICENOW,
            document.c.source_table == table,
            document.c.source_identity == mirror.c.sys_id,
        ),
    )
    owed = [
        # never indexed, or a previous run never got this far
        document.c.id.is_(None),
        # failed, pending or retired - none of these are retrievable
        document.c.status != DOC_CURRENT,
        # the source has moved; whether that matters is the hash's call
        document.c.source_version.is_(None),
        document.c.source_version < mirror.c.sys_updated_on,
        # built under document semantics this deployment no longer uses
        document.c.document_version != document_version,
    ]
    if table == CHANGE_TABLE:
        # ``sys_updated_on`` is ServiceNow's freshness, and it is not the only
        # input this document has. A change document contains its accepted
        # Phase 07 classification, and Phase 07 can accept a new one without
        # ServiceNow moving at all - a standalone reclassification, a backfill,
        # an operator running the CLI with --force. Without this the row would
        # never become a candidate again, and the index would keep answering
        # with a label the database had already replaced.
        #
        # Only ``change_request``: it is the one mirror whose searchable text
        # contains a CloudVision-derived field.
        owed.append(
            func.coalesce(_indexed_revision(document), 0)
            != func.coalesce(current_classification_revision(), 0)
        )
    statement = statement.where(or_(*owed))
    if after is not None:
        statement = statement.where(mirror.c.sys_id > after)
    statement = statement.order_by(mirror.c.sys_id.asc())
    if limit is not None:
        statement = statement.limit(limit)
    return statement


def _indexed_revision(document: Any) -> Any:
    """The classification revision recorded on a stored document, as a number.

    Extracted from the metadata rather than a column of its own. Adding a
    column would mean a migration for a value the existing provenance payload
    already carries correctly, and the comparison stays a plain integer one in
    SQL because the cast happens here.
    """
    return cast(document.c["metadata"][CLASSIFICATION_REVISION_KEY].astext, BigInteger)


def whatsapp_candidates(
    generation_id: int,
    boundary: WhatsAppBoundary | None,
    *,
    after: int | None = None,
    limit: int | None = None,
) -> Select[tuple[int]] | None:
    """Conversation groups of the selected projection that owe work.

    Matched on the Phase 09 conversation key rather than the group row id, so
    a correlation rerun that rewrites the group rows without changing the
    grouping does not present every conversation as new.

    A group written without a conversation key is excluded. Enumeration cannot
    index it - there is no identity to index it under - so leaving it in would
    make it an eternal candidate: every cycle would re-walk the whole
    projection to build documents for it and discard them again. It is
    reported by the completeness check instead, where an operator will see it.

    ``after`` and ``limit`` make this keyset-pageable, exactly as the mirror
    query above is, and for a sharper reason. This statement already names the
    groups that owe work and nothing else; reconciliation used to consult it
    only for "is anything owed at all?" and then rebuild the whole published
    projection to find out what. Paging the answer is what lets the work be
    proportional to what changed. The ordering key is the group row id -
    unique, the primary key, and the same key the projection walk pages by.
    """
    if boundary is None:
        return None
    group = ConversationGroup.__table__
    document = SearchDocument.__table__
    conversation_key = group.c.metadata["conversation_key"].astext

    statement = (
        select(group.c.id)
        .outerjoin(
            document,
            and_(
                document.c.generation_id == generation_id,
                document.c.source_kind == SOURCE_WHATSAPP,
                document.c.source_table == WHATSAPP_PROJECTION_TABLE,
                document.c.source_identity == conversation_key,
            ),
        )
        .where(
            # The published projection, by the group's own stable identity.
            # `source_import_id` named the run that wrote the group, so an
            # unchanged conversation dropped out of the boundary whenever a
            # later upload rewrote its neighbours.
            group.c.start_source_key.isnot(None),
            group.c.start_source_key <= boundary.published_source_key,
            group.c.group_type == GROUP_TYPE,
            group.c.algorithm_version == boundary.grouping_version,
            conversation_key.isnot(None),
            or_(
                document.c.id.is_(None),
                document.c.status != DOC_CURRENT,
                document.c.source_version.is_(None),
                document.c.source_version < group.c.updated_at,
                document.c.document_version != WHATSAPP_DOCUMENT_VERSION,
            ),
        )
        .order_by(group.c.id.asc())
    )
    if after is not None:
        statement = statement.where(group.c.id > after)
    if limit is not None:
        statement = statement.limit(limit)
    return statement


def count_candidates(session: Session, statement: Select[Any] | None) -> int:
    """How many records a statement would return, without building documents.

    Counted in SQL. A dry run exists to answer "how much is outstanding"
    cheaply, and fetching every candidate identity back into Python just to
    call ``len`` on it would make the diagnostic cost as much as the work.
    """
    if statement is None:
        return 0
    return session.execute(
        select(func.count()).select_from(statement.order_by(None).subquery())
    ).scalar_one()


__all__ = [
    "Decision",
    "IndexAction",
    "count_candidates",
    "decide",
    "servicenow_candidates",
    "whatsapp_candidates",
]
