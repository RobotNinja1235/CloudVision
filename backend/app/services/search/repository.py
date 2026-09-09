"""Database access for generations, documents and chunks.

Three rules shape every function here.

**Publication is one transaction, and the caller owns it.** A document and its
chunks are replaced together or not at all, so nothing in this module commits;
the indexer decides where the boundary is. That is what keeps a half-written
multi-chunk replacement from ever being visible.

**Convergence beats coordination.** Documents are written with ON CONFLICT DO
UPDATE against the source-identity constraint, so two refreshes racing on the
same record produce one row rather than an integrity error. The constraint is
the real guarantee; the upsert is what makes losing the race harmless.

**Nothing here decides whether work is owed.** That question belongs to
:mod:`app.services.search.freshness`, which can be tested without a database.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Select,
    and_,
    cast,
    delete,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.services.search import company_revision
from app.services.search.authority import WriteAuthority
from app.services.search.builders import (
    CLASSIFICATION_REVISION_KEY,
    SOURCE_SERVICENOW,
    SOURCE_WHATSAPP,
)
from app.services.search.company_revision import COMPANY_REVISION_KEY
from app.services.search.documents import SearchableDocument
from app.services.search.exceptions import GenerationStateError
from app.services.search.knowledge_builders import KNOWLEDGE_SOURCE_KINDS

#: The identity a generation holds at most one representation of.
DocumentKey = tuple[str, str, str]

STATUS_BUILDING = "building"
STATUS_COMPLETE = "complete"
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_FAILED = "failed"

DOC_PENDING = "pending"
DOC_CURRENT = "current"
DOC_FAILED = "failed"
DOC_STALE = "stale"


# -- generations ------------------------------------------------------------


def create_generation(
    session: Session,
    *,
    compatibility_key: str,
    embedding_backend: str,
    embedding_model: str,
    embedding_model_version: str | None,
    dimension: int,
    document_version: str,
    source_boundary: dict[str, Any],
) -> SearchIndexGeneration:
    """Open a new generation in the building state.

    Building, always. There is no constructor for an already-active
    generation, because activation has to be earned by a completeness proof
    and a shortcut here would be the easiest way to lose that.
    """
    generation = SearchIndexGeneration(
        compatibility_key=compatibility_key,
        status=STATUS_BUILDING,
        embedding_backend=embedding_backend,
        embedding_model=embedding_model,
        embedding_model_version=embedding_model_version,
        dimension=dimension,
        document_version=document_version,
        source_boundary=source_boundary,
    )
    session.add(generation)
    session.flush()
    return generation


def active_generation(session: Session) -> SearchIndexGeneration | None:
    """The one generation retrieval may read, or None before the first build."""
    return session.execute(
        select(SearchIndexGeneration).where(SearchIndexGeneration.status == STATUS_ACTIVE)
    ).scalar_one_or_none()


def get_generation(session: Session, generation_id: int) -> SearchIndexGeneration | None:
    return session.get(SearchIndexGeneration, generation_id)


def rollback_candidate(session: Session, compatibility_key: str) -> SearchIndexGeneration | None:
    """The newest superseded generation still holding comparable vectors.

    Scoped to the compatibility key: rolling back into a different embedding
    space would answer queries with vectors that cannot be compared to the
    query vector, which is worse than having no index at all.
    """
    return session.execute(
        select(SearchIndexGeneration)
        .where(
            SearchIndexGeneration.status == STATUS_SUPERSEDED,
            SearchIndexGeneration.compatibility_key == compatibility_key,
        )
        .order_by(
            SearchIndexGeneration.activated_at.desc().nullslast(), SearchIndexGeneration.id.desc()
        )
        .limit(1)
    ).scalar_one_or_none()


def mark_generation(
    session: Session,
    generation: SearchIndexGeneration,
    status: str,
    *,
    failure_reason: str | None = None,
    completed_at: datetime | None = None,
) -> None:
    generation.status = status
    if failure_reason is not None:
        generation.failure_reason = failure_reason
    if completed_at is not None:
        generation.completed_at = completed_at


def activate_generation(
    session: Session, generation: SearchIndexGeneration, *, now: datetime
) -> SearchIndexGeneration | None:
    """Swap the active generation. One transaction, from the caller's side.

    The previous active generation is demoted first and the new one promoted
    second, inside the same transaction, so the partial unique index on
    ``status = 'active'`` never sees two rows at once. Two activations racing
    means one of them raises an integrity error rather than both succeeding -
    which is the point of putting the rule in the database.

    Returns the generation that was superseded, if there was one.
    """
    if generation.status != STATUS_COMPLETE:
        raise GenerationStateError(
            f"a generation must be complete before activation, not '{generation.status}'"
        )

    previous = active_generation(session)
    if previous is not None and previous.id == generation.id:
        return None
    if previous is not None:
        previous.status = STATUS_SUPERSEDED
        session.flush()

    generation.status = STATUS_ACTIVE
    generation.activated_at = now
    generation.failure_reason = None
    session.flush()
    return previous


# -- documents --------------------------------------------------------------


def load_documents(
    session: Session, generation_id: int, keys: Sequence[DocumentKey]
) -> dict[DocumentKey, SearchDocument]:
    """Existing representations for a batch, in one query.

    One statement per batch rather than one per record: a 500-record page
    would otherwise cost 500 round trips before any embedding work started.
    """
    if not keys:
        return {}
    identities = sorted({identity for _kind, _table, identity in keys})
    rows = (
        session.execute(
            select(SearchDocument).where(
                SearchDocument.generation_id == generation_id,
                SearchDocument.source_identity.in_(identities),
            )
        )
        .scalars()
        .all()
    )
    wanted = set(keys)
    found = {(row.source_kind, row.source_table, row.source_identity): row for row in rows}
    return {key: row for key, row in found.items() if key in wanted}


def _document_values(
    generation_id: int,
    document: SearchableDocument,
    *,
    status: str,
    indexed_at: datetime | None,
    failure_reason: str | None,
) -> dict[str, Any]:
    return {
        "generation_id": generation_id,
        "source_kind": document.source_kind,
        "source_table": document.source_table,
        "source_identity": document.source_identity,
        "source_reference": document.source_reference,
        "source_version": document.source_version,
        "document_hash": document.document_hash,
        "document_version": document.document_version,
        "status": status,
        "failure_reason": failure_reason,
        "indexed_at": indexed_at,
        "metadata": document.metadata,
    }


def _incoming_is_not_older(table: Any, excluded: Any) -> Any:
    """The ordering rule that stops a slow worker regressing a fast one.

    Planning and embedding both happen before publication, so two workers can
    be in flight over one record at different source versions. Without this
    predicate the one that finishes *last* wins - which means the slowest
    worker decides what the index says, and a record can silently regress to
    text that no longer exists.

    Deliberately expressed in SQL rather than as a read-then-write check in
    Python, which would leave a window between the read and the write.
    ``ON CONFLICT DO UPDATE ... WHERE`` evaluates this against the live row
    while holding that row lock, so a concurrent publisher either waits and is
    then re-judged against what landed, or is refused.

    ==================  =========================================
    stored is NULL      publish - there is no version to regress
    incoming is NULL    refuse - the two cannot be ordered
    incoming >= stored  publish; equality is idempotent
    incoming < stored   refuse as stale
    ==================  =========================================

    Equality publishes rather than being refused because two workers at one
    source version build byte-identical documents, so a retry converges on the
    same row instead of being permanently stuck.
    """
    return and_(
        or_(
            table.c.source_version.is_(None),
            and_(
                excluded.source_version.isnot(None),
                excluded.source_version >= table.c.source_version,
            ),
        ),
        # The second component, and it is not optional. A change document also
        # depends on its accepted Phase 07 classification, which can advance
        # while ``sys_updated_on`` stands still - so on the timestamp alone two
        # workers at different classifications compare *equal*, and the slower
        # one is allowed to publish, silently regressing the label. Both
        # components must be non-decreasing for a publication to stand.
        _revision_is_not_older(table, excluded),
        # The third, for company knowledge, where the timestamp is not merely
        # insufficient but actively misleading. See below.
        _company_revision_orders(table, excluded),
    )


def _company_revision_expression(payload: Any) -> Any:
    return func.coalesce(cast(payload[COMPANY_REVISION_KEY].astext, BigInteger), 0)


def _company_revision_orders(table: Any, excluded: Any) -> Any:
    """The ordering rule for documents assembled from CloudVision-owned tables.

    A service-profile document is built from five tables, and the version it
    carried until Phase 15.5's remediation was ``cmdb_ci_service.sys_updated_on``
    - a timestamp that does not move when somebody writes a knowledge profile,
    renames a customer, links a system or declares a dependency. Two workers
    holding *different* content therefore compared equal on every component
    above, and equality publishes, so the one that finished last won. Some of
    those edits are deletions, where no surviving row has a timestamp that could
    have moved at all.

    The persisted per-document revision fixes the ordering, and this predicate
    is stricter than the two above it in exactly one way:

    ==========================  ==========================================
    key absent on the incoming  not a company document - the rules above govern
    incoming > stored           publish
    incoming == stored, same hash   publish; idempotent, so a retry converges
    incoming == stored, different hash   **refuse**
    incoming < stored           refuse as stale
    ==========================  ==========================================

    The equal-revision-different-content case is refused rather than published,
    which is where this departs from the classification rule. Revisions are read
    *before* content is built, so a stored document is always at least as new as
    the revision it claims. Two publishers at one revision holding different
    text therefore means the stored one is newer, and letting the newcomer in
    "because the numbers match" is the precise regression this exists to stop.

    It cannot wedge. The disagreement resolves the moment the revision advances,
    which the next authoritative write does - and if no write is coming, the
    stored content is the current content and there is nothing to publish.
    """
    incoming = _company_revision_expression(excluded["metadata"])
    stored = _company_revision_expression(table.c["metadata"])
    return or_(
        excluded["metadata"][COMPANY_REVISION_KEY].astext.is_(None),
        incoming > stored,
        and_(incoming == stored, excluded.document_hash == table.c.document_hash),
    )


def _revision_expression(payload: Any) -> Any:
    return func.coalesce(cast(payload[CLASSIFICATION_REVISION_KEY].astext, BigInteger), 0)


def _revision_is_not_older(table: Any, excluded: Any) -> Any:
    return _revision_expression(excluded["metadata"]) >= _revision_expression(table.c["metadata"])


def generation_is_writable(authority: WriteAuthority, generation_id: Any) -> Any:
    """The predicate every write carries: may this authority write this generation?

    An EXISTS against ``search_index_generations``, evaluated by the writing
    statement itself. That placement is the entire point. A caller resolves a
    generation, builds a document, spends real time embedding it, and only then
    arrives to write - and a cutover can have happened in any of those gaps. A
    check performed in Python before the statement answers a question about the
    past; this one is answered in the same snapshot that does the write.

    ``generation_id`` may be a literal id or a column expression, so the same
    predicate works for statements keyed by generation and for statements keyed
    by document id that must reach the generation through the document row.
    """
    return (
        select(literal(1))
        .where(
            SearchIndexGeneration.id == generation_id,
            SearchIndexGeneration.status.in_(authority.statuses),
        )
        .exists()
    )


def _guarded_insert(table: Any, values: dict[str, Any], guard: Any) -> Any:
    """An INSERT whose proposed row exists only if the guard holds.

    ``INSERT ... SELECT ... WHERE EXISTS`` rather than ``INSERT ... VALUES``,
    because a VALUES clause has nowhere to put a condition. When the guard
    fails the SELECT yields no row, so nothing is inserted *and* ``ON CONFLICT``
    never fires - one predicate covers both the insert and the update path.

    Every literal is cast to its column type: in a bare ``SELECT $1`` PostgreSQL
    has no context to infer a parameter's type from, and a NULL source version
    would fail outright.
    """
    names = list(values)
    columns = [
        cast(literal(values[name], type_=table.c[name].type), table.c[name].type).label(name)
        for name in names
    ]
    return insert(table).from_select(names, select(*columns).where(guard))


def find_document_id(
    session: Session, generation_id: int, document: SearchableDocument
) -> int | None:
    kind, source_table, identity = document.key
    return session.execute(
        select(SearchDocument.id).where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.source_kind == kind,
            SearchDocument.source_table == source_table,
            SearchDocument.source_identity == identity,
        )
    ).scalar_one_or_none()


def reserve_document(
    session: Session,
    generation_id: int,
    document: SearchableDocument,
    *,
    authority: WriteAuthority,
) -> int | None:
    """Claim a pending row for an identity with nothing retrievable yet.

    Refuses to overwrite a current row. Between this worker planning and
    reaching here another may have published a good representation, and
    turning that back into pending would take a working answer out of
    retrieval in order to describe work this worker has not done yet.

    Also refuses once the generation stops being writable under ``authority``.
    A reservation is a promise to publish, and leaving a fresh pending row in a
    generation that has just been superseded manufactures work nobody will do:
    the row reads as owed, no runtime writer may complete it, and completeness
    for that generation never settles again.

    Returns the row id, or None when the claim was refused - the caller then
    looks the existing row up rather than assuming it wrote one.
    """
    table = SearchDocument.__table__
    values = _document_values(
        generation_id, document, status=DOC_PENDING, indexed_at=None, failure_reason=None
    )
    values["attempts"] = 1
    statement = _guarded_insert(table, values, generation_is_writable(authority, generation_id))
    excluded = statement.excluded
    assignments = {
        name: excluded[name]
        for name in (
            "source_reference",
            "source_version",
            "document_hash",
            "document_version",
            "status",
            "failure_reason",
            "metadata",
        )
    }
    assignments["updated_at"] = func.now()
    assignments["attempts"] = table.c.attempts + 1
    statement = statement.on_conflict_do_update(
        constraint="uq_search_documents_source",
        set_=assignments,
        where=and_(table.c.status != DOC_CURRENT, _incoming_is_not_older(table, excluded)),
    ).returning(table.c.id)
    return session.execute(statement).scalar_one_or_none()


def publish_document(
    session: Session,
    generation_id: int,
    document: SearchableDocument,
    *,
    chunks: Sequence[str],
    vectors: Sequence[Sequence[float]],
    indexed_at: datetime,
    authority: WriteAuthority,
) -> int | None:
    """Make one representation current - the row and its chunks, or neither.

    The version decision and the chunk replacement are one statement sequence
    inside the caller's transaction, and in that order on purpose. The
    conditional upsert both decides and takes the row lock, so a concurrent
    publisher for the same identity blocks on that lock until this transaction
    commits and is then judged against the row this one wrote. An older worker
    therefore cannot delete newer chunks, insert stale ones, or move the
    stored hash: it never reaches the chunk table at all.

    The generation's writability is a predicate *inside* this statement rather
    than a status read before it. A publisher plans, embeds and only then
    arrives, and a cutover can have happened in between; writing into a
    generation that has since been superseded would put the work somewhere
    nobody reads while the record stays missing from the generation that is
    actually answering. Reading the status first and inserting second left a
    window between the two statements - small, but exactly the window a cutover
    lands in, because a cutover is what makes the status change.

    Returns the document id, or None when the publication was refused - either
    as stale, or because the generation is no longer one this caller may write
    to. Nothing is written in either case.
    """
    table = SearchDocument.__table__
    values = _document_values(
        generation_id,
        document,
        status=DOC_CURRENT,
        indexed_at=indexed_at,
        failure_reason=None,
    )
    values["attempts"] = 0
    statement = _guarded_insert(table, values, generation_is_writable(authority, generation_id))
    excluded = statement.excluded
    assignments = {
        name: excluded[name]
        for name in (
            "source_reference",
            "source_version",
            "document_hash",
            "document_version",
            "status",
            "failure_reason",
            "indexed_at",
            "metadata",
        )
    }
    assignments["updated_at"] = func.now()
    statement = statement.on_conflict_do_update(
        constraint="uq_search_documents_source",
        set_=assignments,
        where=_incoming_is_not_older(table, excluded),
    ).returning(table.c.id)

    document_id = session.execute(statement).scalar_one_or_none()
    if document_id is None:
        return None
    replace_chunks(session, document_id, chunks, vectors)
    return document_id


def touch_document(
    session: Session,
    document_id: int,
    document: SearchableDocument,
    *,
    expected_hash: str,
    authority: WriteAuthority,
) -> bool:
    """Record a newer source version, and the provenance that came with it.

    The searchable text is unchanged, so the vectors stay exactly as they are
    and no embedding backend is called. Everything *around* the vectors is
    still live information and does move: the source version, the filterable
    metadata, and the display reference.

    That last part is not cosmetic. A change whose state went from Implement to
    Closed has identical searchable text and different metadata, and a WhatsApp
    conversation regrouped by Phase 09 keeps its conversation key while its
    group row id changes. Advancing only the version would leave the document
    looking current while a filter matched the wrong state and a result cited a
    group row that no longer exists.

    Three guards, all load-bearing:

    * ``document_hash = expected_hash`` - only the representation this worker
      actually compared against is touched. If another worker replaced the
      document meanwhile, stamping a newer source version onto *their* text
      would claim it reflects a version it was never built from.
    * the version ordering - an older worker cannot drag newer metadata back,
      in **both** components: the ServiceNow source version and the accepted
      classification revision. A touch that advanced only the timestamp while
      carrying an older classification would put stale provenance on a current
      representation.
    * the generation is still writable under ``authority`` - a touch claims the
      stored representation reflects a newer source version, and making that
      claim about a superseded generation advances its recorded version past
      what the active generation holds, which is how a record stops being
      reported as owed while nothing retrievable describes it.

    Returns whether it applied. False means the world moved underneath, and the
    next pass decides again from what is actually stored.
    """
    result = session.execute(
        update(SearchDocument)
        .where(
            SearchDocument.id == document_id,
            SearchDocument.status == DOC_CURRENT,
            SearchDocument.document_hash == expected_hash,
            generation_is_writable(authority, SearchDocument.generation_id),
            _touch_moves_forward(document),
        )
        .values(
            source_version=document.source_version,
            source_reference=document.source_reference,
            extra=document.metadata,
            updated_at=func.now(),
        )
    )
    return bool(result.rowcount)


def _touch_moves_forward(document: SearchableDocument) -> Any:
    """A touch must advance something, and regress nothing.

    Three components, because a search document can have three freshness inputs
    and each of them can move on its own.

    A reclassification that keeps the same label leaves ``sys_updated_on``
    untouched and the hash identical, so a rule that only looked at the
    timestamp would refuse the touch and the record would be re-examined on
    every pass forever. Equally, a worker carrying an older classification must
    not be allowed through on the strength of a newer timestamp.

    A company document adds the third. Its authoritative revision advances on
    edits the builders do not render - a usage note nobody indexes, a linked
    system whose name did not change - and after a rollback, where the older
    generation's documents carry revisions the authoritative table has long
    since passed. Without this component such a document is found owed on every
    pass and refused on every pass, which is the same as never converging.
    """
    incoming = literal(_document_revision(document))
    stored = _revision_expression(SearchDocument.__table__.c["metadata"])
    incoming_company = literal(company_revision.indexed_revision(document.metadata))
    stored_company = _company_revision_expression(SearchDocument.__table__.c["metadata"])
    source_not_older = or_(
        SearchDocument.source_version.is_(None),
        SearchDocument.source_version <= document.source_version,
    )
    something_advanced = or_(
        SearchDocument.source_version.is_(None),
        SearchDocument.source_version < document.source_version,
        incoming > stored,
        incoming_company > stored_company,
    )
    return and_(
        source_not_older,
        incoming >= stored,
        incoming_company >= stored_company,
        something_advanced,
    )


def _document_revision(document: SearchableDocument) -> int:
    value = (document.metadata or {}).get(CLASSIFICATION_REVISION_KEY)
    return value if isinstance(value, int) else 0


def record_attempt_failure(
    session: Session,
    document_id: int,
    reason: str,
    *,
    retire: bool,
    authority: WriteAuthority,
    expected_hash: str | None = None,
) -> bool:
    """Mark an attempt as failed without rewriting what is stored.

    Only the failure marker and the attempt counter move. The hash, the
    document version and the recorded source version stay exactly as they
    were, because they describe the vectors that are actually in the database.
    Overwriting them with the attempted document would claim the new content
    had been indexed, and the freshness rule would then stop retrying the
    record - which is how a record goes permanently missing.

    ``retire`` decides whether the row itself becomes unretrievable. A row that
    was never published has nothing worth keeping and becomes failed; a row
    that already holds a good older representation stays current, because a
    slightly stale answer beats no answer and the record keeps being retried
    either way.

    Three guards, not two. Retiring is refused once the row is current -
    another worker succeeded where this one failed, and marking its
    representation failed would delete a working answer. The failure *marker*
    is pinned to the hash this worker saw, so a note about one attempt is never
    attached to somebody else's newer representation. And the generation must
    still be writable under ``authority``: a worker whose generation was
    superseded while it was embedding has learned nothing about the generation
    that is now active, so recording its failure there would attach a stale
    verdict - and an inflated attempt count - to a representation it never
    examined.

    Returns whether anything was written.
    """
    values: dict[str, Any] = {
        "failure_reason": reason,
        "attempts": SearchDocument.__table__.c.attempts + 1,
        "updated_at": func.now(),
    }
    conditions = [
        SearchDocument.id == document_id,
        generation_is_writable(authority, SearchDocument.generation_id),
    ]
    if retire:
        values["status"] = DOC_FAILED
        conditions.append(SearchDocument.status != DOC_CURRENT)
    elif expected_hash is not None:
        conditions.append(SearchDocument.document_hash == expected_hash)
    result = session.execute(update(SearchDocument).where(*conditions).values(**values))
    return bool(result.rowcount)


def replace_chunks(
    session: Session,
    document_id: int,
    chunks: Sequence[str],
    vectors: Sequence[Sequence[float]],
) -> None:
    """Swap a document's retrievable units for a new set.

    Delete-then-insert inside the caller's transaction, so retrieval sees
    either the whole previous representation or the whole new one - never a
    mixture, and never the gap in between. The deterministic ``chunk_index``
    plus its unique constraint is what makes a retried publication converge
    instead of appending a second copy.
    """
    session.execute(delete(SearchChunk).where(SearchChunk.document_id == document_id))
    session.add_all(
        [
            SearchChunk(
                document_id=document_id,
                chunk_index=index,
                content=content,
                embedding=list(vector),
            )
            for index, (content, vector) in enumerate(zip(chunks, vectors, strict=True))
        ]
    )
    session.flush()


def _retire(session: Session, authority: WriteAuthority, *conditions: Any) -> int:
    """Retire whatever the conditions still select, and drop its chunks.

    The conditions are evaluated *by the UPDATE itself*, which is the whole
    point. An earlier version found orphan ids in one statement and retired
    them in another, and the world moves between two statements: a concurrent
    sync could re-insert the mirror row and a publisher could put a current
    representation back, and the retirement - authorised by a snapshot taken
    before any of that - would delete it again. The record then answered
    nothing until some later reconciliation happened to notice.

    The authority predicate is here for a narrower reason than elsewhere.
    Retirement already runs under the exclusive writer barrier, so no cutover
    can interleave with it - but a reconciliation that resolved a generation,
    waited for the barrier, and acquired it *after* a cutover had superseded
    that generation would retire inside it. Nothing retrieval can see is
    harmed, because it is no longer active; what is harmed is the rollback
    candidate, whose chunks would be deleted for a source row it is not
    responsible for. Rolling back would still be correct - the catch-up
    re-indexes whatever is missing - but it would silently pay to re-embed
    everything a stale pass had thrown away.

    Chunks are deleted only for rows the UPDATE actually retired, taken from
    its RETURNING clause rather than from the earlier snapshot. Keeping the
    vectors of a retired representation would leave them matchable by any
    similarity query that reached them, and a stale row that is still findable
    is indistinguishable from a current one in a result list.
    """
    retired = list(
        session.execute(
            update(SearchDocument)
            .where(
                SearchDocument.status != DOC_STALE,
                generation_is_writable(authority, SearchDocument.generation_id),
                *conditions,
            )
            .values(status=DOC_STALE, updated_at=func.now())
            .returning(SearchDocument.id)
        )
        .scalars()
        .all()
    )
    if retired:
        session.execute(delete(SearchChunk).where(SearchChunk.document_id.in_(retired)))
    return len(retired)


def retire_missing_source_rows(
    session: Session,
    generation_id: int,
    table: str,
    mirror: Any,
    *,
    authority: WriteAuthority,
) -> int:
    """Retire ServiceNow representations whose mirror row is gone.

    The ``NOT EXISTS`` is correlated to the document row and evaluated inside
    the UPDATE, so a record whose mirror row came back between one pass and
    this one is simply not selected.
    """
    return _retire(
        session,
        authority,
        SearchDocument.generation_id == generation_id,
        SearchDocument.source_kind == SOURCE_SERVICENOW,
        SearchDocument.source_table == table,
        ~select(literal(1)).where(mirror.c.sys_id == SearchDocument.source_identity).exists(),
    )


def retire_unindexed_tables(
    session: Session,
    generation_id: int,
    known_tables: Sequence[str],
    *,
    authority: WriteAuthority,
) -> int:
    """Retire representations of a table this deployment no longer indexes.

    Nothing in the per-table pass would ever look at them, so without this they
    would stay retrievable for the life of the generation.
    """
    return _retire(
        session,
        authority,
        SearchDocument.generation_id == generation_id,
        SearchDocument.source_kind == SOURCE_SERVICENOW,
        SearchDocument.source_table.notin_(list(known_tables)),
    )


def retire_orphaned_conversations(
    session: Session,
    generation_id: int,
    eligible_keys: Select[tuple[str]] | None,
    *,
    authority: WriteAuthority,
) -> int:
    """Retire WhatsApp representations outside the accepted projection.

    ``None`` means no projection is eligible at all - no successful import
    under the active parser and fingerprint versions - and every indexed
    conversation is therefore orphaned. That is the correct reading: there is
    no current WhatsApp projection, so nothing WhatsApp-shaped should be
    answering queries.
    """
    conditions: list[Any] = [
        SearchDocument.generation_id == generation_id,
        SearchDocument.source_kind == SOURCE_WHATSAPP,
    ]
    if eligible_keys is not None:
        conditions.append(SearchDocument.source_identity.notin_(eligible_keys))
    return _retire(session, authority, *conditions)


def retire_vanished_knowledge(
    session: Session,
    generation_id: int,
    live_keys: Sequence[tuple[str, str]],
    *,
    authority: WriteAuthority,
) -> int:
    """Retire knowledge representations whose source no longer exists.

    The knowledge corpora have no mirror table to correlate against - a service
    profile is assembled from five tables and a customer document exists only
    while the customer has systems - so eligibility arrives as the set of
    identities the loaders would produce right now, and anything outside it is
    retired.

    This is the direction a timestamp can never cover. Deleting a customer,
    removing the last system under it, retiring a reference page: each of those
    removes a row, so nothing's ``updated_at`` moves and no forward candidate
    query has anything to find. Without this the generation would keep
    answering from a document about something the operator deleted.

    An empty ``live_keys`` retires every knowledge representation, and that is
    the correct reading rather than a guard worth adding: no company knowledge
    and no imported library means nothing knowledge-shaped should be answering.
    """
    conditions: list[Any] = [
        SearchDocument.generation_id == generation_id,
        SearchDocument.source_kind.in_(KNOWLEDGE_SOURCE_KINDS),
    ]
    if live_keys:
        conditions.append(
            tuple_(SearchDocument.source_table, SearchDocument.source_identity).notin_(
                list(live_keys)
            )
        )
    return _retire(session, authority, *conditions)


# -- inventory --------------------------------------------------------------


def document_status_counts(session: Session, generation_id: int) -> dict[str, int]:
    """How many documents sit in each state. Counters only, never content."""
    rows = session.execute(
        select(SearchDocument.status, func.count())
        .where(SearchDocument.generation_id == generation_id)
        .group_by(SearchDocument.status)
    ).all()
    counts = {status: 0 for status in (DOC_PENDING, DOC_CURRENT, DOC_FAILED, DOC_STALE)}
    counts.update({status: count for status, count in rows})
    return counts


def chunk_count(session: Session, generation_id: int) -> int:
    return session.execute(
        select(func.count())
        .select_from(SearchChunk)
        .join(SearchDocument, SearchDocument.id == SearchChunk.document_id)
        .where(SearchDocument.generation_id == generation_id)
    ).scalar_one()


__all__ = [
    "DOC_CURRENT",
    "DOC_FAILED",
    "DOC_PENDING",
    "DOC_STALE",
    "STATUS_ACTIVE",
    "STATUS_BUILDING",
    "STATUS_COMPLETE",
    "STATUS_FAILED",
    "STATUS_SUPERSEDED",
    "DocumentKey",
    "activate_generation",
    "active_generation",
    "chunk_count",
    "create_generation",
    "document_status_counts",
    "generation_is_writable",
    "get_generation",
    "load_documents",
    "mark_generation",
    "find_document_id",
    "publish_document",
    "record_attempt_failure",
    "reserve_document",
    "replace_chunks",
    "rollback_candidate",
    "retire_missing_source_rows",
    "retire_orphaned_conversations",
    "retire_unindexed_tables",
    "touch_document",
]
