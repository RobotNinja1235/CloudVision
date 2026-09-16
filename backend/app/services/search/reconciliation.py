"""Making the index agree with the source, in both directions.

Forward reconciliation asks: is there an eligible source record with no proven
current representation? That catches everything a sync-triggered refresh can
miss - the record a failed run dropped, the record that existed long before
search did, the record a replayed import backdated into yesterday, the record
whose document semantics changed under it. This is the correctness mechanism;
the post-sync refresh is only an optimisation that makes it fast.

Reverse reconciliation asks the opposite: is there an indexed representation
that no longer belongs to the accepted source projection? Without it the index
only ever grows. A WhatsApp export superseded by a newer one keeps answering
queries with conversations that are no longer the current projection, and no
amount of forward work notices, because forward work only ever looks at things
that still exist.

Reverse runs after forward, never interleaved: forward publishes through the
indexer's own transactions, and holding uncommitted retirements open across
those writes would have two transactions contending for the same document rows.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.search import SearchIndexGeneration
from app.models.servicenow import SERVICENOW_INDEXED_TABLES
from app.models.whatsapp import DEFAULT_STREAM, ConversationGroup, WhatsAppSyncState
from app.services.search import repository
from app.services.search.authority import WriteAuthority
from app.services.search.exceptions import SearchIndexError
from app.services.search.freshness import servicenow_candidates, whatsapp_candidates
from app.services.search.indexing import DocumentIndexer, IndexCounters
from app.services.search.knowledge_refresh import knowledge_documents, live_knowledge_keys
from app.services.search.locks import writer_barrier
from app.services.search.sources import (
    SERVICENOW_MODELS,
    WhatsAppBoundary,
    current_whatsapp_boundary,
    load_servicenow_documents,
    load_whatsapp_documents,
)
from app.services.whatsapp_correlation.types import GROUP_TYPE

logger = get_logger(__name__)

COMPONENT = "search_index"

#: How many candidate identities are loaded and rebuilt at a time.
DEFAULT_PAGE_SIZE = 200


@dataclass
class ReconciliationCounters:
    """What reconciliation found and repaired.

    ``retired`` rising when nothing else changed is the signal that a source
    projection moved - a new WhatsApp export, most often - rather than a sign
    of trouble.
    """

    repaired: IndexCounters = None  # type: ignore[assignment]
    retired: int = 0
    orphaned_tables: int = 0

    def __post_init__(self) -> None:
        if self.repaired is None:
            self.repaired = IndexCounters()

    def as_dict(self) -> dict[str, int]:
        payload = {f"repair_{key}": value for key, value in self.repaired.as_dict().items()}
        payload["retired"] = self.retired
        payload["orphaned_tables"] = self.orphaned_tables
        return payload


def reconcile(
    session_factory: sessionmaker[Session],
    generation: SearchIndexGeneration,
    indexer: DocumentIndexer,
    *,
    forward: bool = True,
    reverse: bool = True,
    whatsapp_boundary: WhatsAppBoundary | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> ReconciliationCounters:
    """Run both directions against one generation.

    Takes a session factory rather than a session, and owns every transaction
    it opens. A caller-supplied session would have to stay alive across the
    whole pass - which is exactly how a source read ended up held open across
    embedding - and it would put the caller in charge of a commit boundary that
    belongs to the retirement.

    ``whatsapp_boundary`` is always explicit. For a rebuild it is the boundary
    the build froze; for scheduled reconciliation it is the projection selected
    right now. Getting that backwards is the whole bug reverse reconciliation
    exists to prevent, so there is no default that silently picks one.
    """
    counters = ReconciliationCounters()
    if forward:
        counters.repaired = _forward(
            session_factory, generation, indexer, whatsapp_boundary, page_size
        )
    if reverse:
        # Exclusive: retirement is one of the two operations that can remove a
        # representation, so it waits for publishers in flight and keeps new
        # ones out for the duration. The statements below still re-check
        # eligibility themselves - the barrier narrows the window, the
        # predicate closes it.
        with retirement_barrier(indexer), session_factory() as session:
            counters.retired, counters.orphaned_tables = _reverse(
                session, generation, whatsapp_boundary, authority=indexer.authority
            )
            session.commit()
    return counters


@contextmanager
def retirement_barrier(indexer: DocumentIndexer) -> Iterator[None]:
    engine = indexer.engine
    if engine is None:
        yield
        return
    with writer_barrier(engine, exclusive=True, component=COMPONENT) as acquired:
        if not acquired:
            raise SearchIndexError(
                "the search writer barrier is held; retirement will retry on the next pass"
            )
        with indexer.barrier_already_held():
            yield


# -- direction A: eligible source with no current representation ------------


def _forward(
    session_factory: sessionmaker[Session],
    generation: SearchIndexGeneration,
    indexer: DocumentIndexer,
    whatsapp_boundary: WhatsAppBoundary | None,
    page_size: int,
) -> IndexCounters:
    """Index everything that owes work, one bounded page at a time.

    Every database read here lives inside its own short session, and every one
    of those sessions is closed before the indexer is handed anything to embed.
    An earlier version selected the candidates on a session the caller kept
    open for the whole pass, so a rebuild left a connection idle in transaction
    for as long as the embedding took - holding back vacuum, pinning a
    connection, and contradicting the rule that model calls happen outside
    every transaction.

    The queries are bounded too, not just the sessions. ``.all()`` over the
    complete candidate set would load the entire backlog into memory before the
    first page was processed; these read ``page_size`` rows at a time and carry
    a keyset cursor forward.

    The cursor comes from the identities **read**, never from the documents
    produced. A row can be read and then vanish before its document is built -
    a delete landing mid-pass - and a cursor derived from the surviving
    documents would stall on that page for ever.

    A record still owing work after its page is processed is not retried within
    this pass; it stays a candidate and the next pass picks it up. That is
    deliberate: a pass that re-read its own failures would spin on a permanently
    broken record instead of making progress on the rest.
    """
    totals = IndexCounters()

    for table in SERVICENOW_INDEXED_TABLES:
        cursor: str | None = None
        while True:
            with session_factory() as read:
                identities = [
                    row[0]
                    for row in read.execute(
                        servicenow_candidates(generation.id, table, after=cursor, limit=page_size)
                    ).all()
                ]
                documents = load_servicenow_documents(read, table, identities) if identities else []
            if not identities:
                break
            cursor = identities[-1]
            if documents:
                totals.merge(indexer.index(generation, documents))

    if whatsapp_boundary is not None:
        # The conversations that owe work, and only those. This used to ask the
        # candidate query whether *anything* was owed and then re-walk the whole
        # published projection to find out what - so one edited conversation in
        # a corpus of eighty cost eighty-one documents, eighty of them built,
        # hashed, recognised as unchanged and discarded. The freshness rule did
        # keep them out of the embedding backend, but a document is not free to
        # build: each one joins the group's membership to the canonical rows and
        # reads every message body behind it.
        #
        # `whatsapp_candidates` already names exactly the owed groups, so the
        # only thing missing was paging it and loading by id, the same shape the
        # mirror loop above has always had.
        group_cursor: int | None = None
        while True:
            statement = whatsapp_candidates(
                generation.id, whatsapp_boundary, after=group_cursor, limit=page_size
            )
            if statement is None:  # pragma: no cover - the boundary is not None here
                break
            with session_factory() as read:
                group_ids = [row[0] for row in read.execute(statement).all()]
                documents = load_whatsapp_documents(read, whatsapp_boundary, group_ids)
            if not group_ids:
                break
            # The cursor comes from the identities read, never from the
            # documents produced - a group can be read as a candidate and lose
            # its conversation key, or its place in the projection, before its
            # document is built, and a cursor taken from the surviving documents
            # would stall on that page for ever.
            group_cursor = group_ids[-1]
            if documents:
                totals.merge(indexer.index(generation, documents))

    # The knowledge corpora are rebuilt whole rather than queried for
    # candidates. They are a service catalogue and a curated library - tens to
    # hundreds of documents against the mirror's hundreds of thousands - so
    # building them all is a handful of queries, and the freshness rule still
    # discards the unchanged ones without embedding anything.
    #
    # The size is the lesser reason. A candidate query over timestamps cannot
    # see the changes that matter most here: removing a service from a system,
    # deleting a customer, retiring a reference page. Each of those deletes a
    # row, so no surviving `updated_at` moves and the query reports nothing
    # owed while a service profile goes on listing a consumer that is gone.
    # Rebuilding notices it because the document itself is different.
    with session_factory() as read:
        knowledge = knowledge_documents(read)
    for start in range(0, len(knowledge), page_size):
        totals.merge(indexer.index(generation, knowledge[start : start + page_size]))

    return totals


# -- direction B: indexed representation that is no longer eligible ---------


def _reverse(
    session: Session,
    generation: SearchIndexGeneration,
    whatsapp_boundary: WhatsAppBoundary | None,
    *,
    authority: WriteAuthority,
) -> tuple[int, int]:
    """Retire what no longer belongs, deciding and writing in one statement.

    Every retirement below carries its own eligibility predicate, evaluated by
    the UPDATE against the live row. An earlier version collected orphan ids in
    one statement and retired them in another, and that gap is a real race: a
    concurrent sync can re-insert the mirror row and a publisher can put a
    current representation back between the two, and the retirement - still
    holding authorisation from a snapshot taken before any of it - would delete
    the freshly published representation. The record then answered nothing
    until some later reconciliation happened to look at it, which is not a
    correctness mechanism, it is a window.
    """
    retired = 0
    for table in SERVICENOW_INDEXED_TABLES:
        retired += repository.retire_missing_source_rows(
            session,
            generation.id,
            table,
            SERVICENOW_MODELS[table].__table__,
            authority=authority,
        )

    orphaned_tables = repository.retire_unindexed_tables(
        session, generation.id, SERVICENOW_INDEXED_TABLES, authority=authority
    )
    retired += orphaned_tables

    retired += repository.retire_orphaned_conversations(
        session,
        generation.id,
        eligible_conversation_keys(
            _retirement_authority(session, whatsapp_boundary, generation_id=generation.id),
            live_publication=True,
        ),
        authority=authority,
    )

    # The only direction that can remove a knowledge document. Eligibility is
    # the set of identities the loaders produce right now, because there is no
    # mirror row to correlate against: a customer document exists only while
    # the customer has systems, and a reference document only while its version
    # is current.
    retired += repository.retire_vanished_knowledge(
        session,
        generation.id,
        sorted(live_knowledge_keys(session)),
        authority=authority,
    )

    if retired:
        logger.info(
            "search_reverse_reconciliation_retired",
            extra={
                "component": COMPONENT,
                "generation_id": generation.id,
                "retired": retired,
                "orphaned_tables": orphaned_tables,
            },
        )
    return retired, orphaned_tables


def _retirement_authority(
    session: Session, captured: WhatsAppBoundary | None, *, generation_id: int
) -> WhatsAppBoundary | None:
    """The publication authority **as it stands now**, not as this pass found it.

    Reverse reconciliation is the only direction that removes a representation,
    and it was deciding what to remove from a boundary captured at the top of
    the pass. Between those two moments a pass does its entire forward half,
    which on a real corpus is minutes of embedding, and publication is not held
    out by the search writer barrier - it is a grouping commit, not a search
    write.

    An independent review reproduced the cost. Worker A captures the published
    projection at 100. An upload lands, grouping commits, publication reaches
    120, and a worker indexes the new conversations. A resumes its reverse pass,
    still holding 100, and every document above 100 - freshly published,
    correctly indexed, genuinely current - falls outside the eligible set and is
    retired. The corpus then answers nothing for those conversations, while the
    acknowledgement says the index is caught up, because acknowledgement is
    computed from what a worker proved it indexed rather than from what survived
    afterwards. Retrieval was wrong and the debt reported it as healthy.

    So the authority is re-resolved here, immediately before the retiring
    statement runs and inside the barrier, and the statement below closes the
    last sliver by reading the published key in SQL rather than trusting even
    this value. A projection that has since been withdrawn resolves to ``None``
    and everything WhatsApp-shaped is retired, which stays the correct reading.
    """
    live = current_whatsapp_boundary(session)
    captured_key = captured.published_source_key if captured else None
    live_key = live.published_source_key if live else None
    if captured_key != live_key:
        logger.info(
            "search_retirement_authority_revalidated",
            extra={
                "component": COMPONENT,
                "generation_id": generation_id,
                "captured_published_source_key": captured_key,
                "current_published_source_key": live_key,
            },
        )
    return live


def eligible_conversation_keys(  # type: ignore[no-untyped-def]
    boundary: WhatsAppBoundary | None, *, live_publication: bool = False
):
    """The conversation keys that are allowed to stay retrievable.

    ``None`` when no projection is eligible at all, which retires every indexed
    conversation - the correct reading, because there is then no current
    WhatsApp projection for anything to belong to.

    ``live_publication`` decides where the published boundary in the predicate
    comes from, and the two callers genuinely want different things. The
    completeness report asks what a *named* boundary contains, so it wants the
    value it was handed. Retirement asks what is current at the instant it
    writes, so it wants the column: a Python constant is a snapshot, and a
    snapshot is what let a stale worker retire a newer publication.
    """
    if boundary is None:
        return None
    group = ConversationGroup.__table__
    conversation_key = group.c.metadata["conversation_key"].astext
    published: Any = boundary.published_source_key
    if live_publication:
        published = (
            select(WhatsAppSyncState.published_source_key)
            .where(WhatsAppSyncState.stream_name == DEFAULT_STREAM)
            .scalar_subquery()
        )
    return select(conversation_key).where(
        # The published projection, by stable group identity. Selecting by the
        # writing run would have made reverse reconciliation retire every
        # conversation a later upload did not personally rewrite.
        group.c.start_source_key.isnot(None),
        group.c.start_source_key <= published,
        group.c.group_type == GROUP_TYPE,
        group.c.algorithm_version == boundary.grouping_version,
        # A NULL inside a NOT IN subquery makes the whole predicate unknown and
        # silently retires nothing. Phase 09 always writes the key, but the cost
        # of being wrong here is that reverse reconciliation quietly stops
        # working, so the guard stays.
        conversation_key.isnot(None),
    )


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "ReconciliationCounters",
    "reconcile",
]
