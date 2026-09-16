"""Building, proving and activating a generation.

A generation is one compatible vector space with a lifecycle, and the lifecycle
exists to answer one question honestly: *may this be used to answer queries?*

    building  -> filling up; never retrievable
    complete  -> proven whole against the frozen boundary
    active    -> the one generation retrieval reads
    superseded-> kept, so a bad activation can be undone
    failed    -> abandoned, and never once active

The load-bearing step is the completeness proof. It would be far easier to
count indexed documents, count source rows, and activate when the two match -
and that would be wrong, because the two counts are taken at different moments
and the database commits in between. So completeness is proven by an anti-join
evaluated in a single snapshot: "is there an eligible source record with no
current representation", which no pair of counts can answer.

**Eligibility is identity, never a timestamp window.** An earlier version of
this phase froze a boundary as each table's maximum ``sys_updated_on`` and
filtered both the enumeration and the proof by it. That reads like a frozen
slice and is not one - the sync moves that column continuously. A row present
at capture and updated mid-build rose above the boundary, vanished from the
enumeration, and vanished from the proof in the same stroke, so the generation
was declared complete while holding nothing for it. A boundary a record can
fall out of proves nothing at all.

What actually survives an update is a row's identity, so coverage is defined
over identities: every mirrored row must have a current representation. Rows
*inserted* during the build are then genuinely missing, and the build repairs
and re-proves in a bounded loop rather than failing on a race it can win. The
WhatsApp half keeps a real frozen boundary, because the selected import id is
immutable - a different import is a different projection, not a newer version
of this one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.search import SearchDocument, SearchIndexGeneration
from app.models.servicenow import SERVICENOW_INDEXED_TABLES
from app.models.whatsapp import ConversationGroup
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.search import authority as authority_module
from app.services.search import company_revision, repository
from app.services.search.builders import (
    INDEX_DOCUMENT_VERSION,
    SOURCE_WHATSAPP,
    WHATSAPP_PROJECTION_TABLE,
)
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import compatibility_key
from app.services.search.exceptions import (
    ActivationBusyError,
    CutoverUnavailableError,
    GenerationStateError,
    IncompatibleGenerationError,
)
from app.services.search.freshness import (
    count_candidates,
    servicenow_candidates,
    whatsapp_candidates,
)
from app.services.search.indexing import DocumentIndexer, IndexCounters
from app.services.search.knowledge_sources import (
    count_company_knowledge,
    count_general_knowledge,
    knowledge_missing,
    load_company_knowledge_documents,
    load_general_knowledge_documents,
)
from app.services.search.locks import (
    DEFAULT_BARRIER_WAIT_SECONDS,
    SEARCH_ACTIVATION_LOCK_KEY,
    held_barrier,
)
from app.services.search.reconciliation import (
    ReconciliationCounters,
    eligible_conversation_keys,
    reconcile,
)
from app.services.search.sources import (
    SERVICENOW_MODELS,
    SourceBoundary,
    WhatsAppBoundary,
    capture_boundary,
    load_servicenow_page,
    load_whatsapp_page,
)
from app.services.source_publication import (
    SourcePublicationBusyError,
    source_publication_barrier,
)
from app.services.whatsapp_correlation.types import GROUP_TYPE

logger = get_logger(__name__)

COMPONENT = "search_index"

FAILURE_INCOMPLETE = "boundary_not_covered"
FAILURE_BUILD_ERROR = "build_error"
FAILURE_ACTIVATION_RACE = "activation_lost_race"
FAILURE_CUTOVER_MOVED = "source_changed_during_cutover"
FAILURE_BOUNDARY_UNSETTLED = "boundary_never_settled"
FAILURE_NO_COORDINATOR = "no_cutover_coordinator"

#: How many prove-and-repair rounds a build gets before it gives up. Each
#: round only has to cover what arrived during the previous one, so a
#: healthy deployment settles on the first or second; needing more means
#: something is wrong that repeating will not fix.
MAX_COMPLETENESS_PASSES = 3

#: How many times a cutover will release, converge on a projection that
#: moved, and try again. Each round only has to absorb what arrived during
#: the previous one, so a healthy deployment settles on the first; a
#: deployment republishing its projection continuously should fail visibly
#: rather than hold every authoritative publisher behind it forever.
MAX_BOUNDARY_RECAPTURES = 3


@dataclass(frozen=True)
class CompletenessReport:
    """Whether a generation covers everything its boundary made it responsible for."""

    #: Eligible records at the boundary with no current representation, by
    #: source. Counts only - an identity list would be unbounded and a status
    #: report is not the place to enumerate a whole mirror.
    missing: dict[str, int]
    #: Documents inside the generation that are pending or failed. A pending
    #: document is owed work; a failed one is owed a retry. Neither may be
    #: quietly rounded down to "complete".
    unfinished: int
    #: Selected source rows that cannot be given an identity at all - today,
    #: only a Phase 09 conversation group written without a conversation key.
    #: They do not block completeness, because no amount of indexing would
    #: ever clear them, but they are a real gap in what is searchable and an
    #: operator should hear about them rather than discover them by absence.
    unrepresentable: int = 0
    #: Current WhatsApp representations whose conversation is outside the
    #: eligible projection. Completeness used to be a one-sided question -
    #: does anything owe work - which a generation proven against a replaced
    #: projection passes trivially: nothing is missing, everything extra is
    #: simply not asked about. A generation must not go live citing
    #: conversation groups Phase 09 has already deleted, so the proof asks
    #: both halves now.
    orphaned: int = 0

    @property
    def missing_total(self) -> int:
        return sum(self.missing.values())

    @property
    def is_complete(self) -> bool:
        """Both halves, because either one alone certifies the wrong thing.

        *Nothing owed* - ``missing_total`` and ``unfinished`` - says every
        eligible record has a current representation. *Nothing obsolete* -
        ``orphaned`` - says no current representation belongs to a projection
        Phase 09 has already replaced. A generation that satisfies only the
        first can hold both projections at once and cite conversation groups
        that no longer exist, and the forward half will never notice, because
        nothing is missing; there is simply too much.

        ``unrepresentable`` is deliberately **not** here. A Phase 09 group
        written without a conversation key has no identity to index under, so
        no amount of indexing would ever clear it - blocking on it would mean
        one malformed row made every future build fail with nothing able to
        repair it. It is reported so an operator can fix it in Phase 09, where
        the group is written.
        """
        return self.missing_total == 0 and self.unfinished == 0 and self.orphaned == 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "missing": dict(self.missing),
            "unfinished": self.unfinished,
            "unrepresentable": self.unrepresentable,
            "orphaned": self.orphaned,
        }


def verify_completeness(
    session: Session, generation: SearchIndexGeneration, boundary: SourceBoundary
) -> CompletenessReport:
    """Prove that no eligible source record owes this generation work.

    Deliberately the *same* question the incremental path asks, answered by the
    same queries. An earlier version had its own anti-join that only checked
    whether some current document existed for each identity, and "exists" is
    strictly weaker than "owes no work": a record enumerated at one version and
    updated by the sync a moment later still had a current document, so the
    proof passed and the generation activated holding text the mirror had
    already moved past. Two definitions of current in one phase is one too
    many, and the weaker one silently wins whenever it is the one being
    checked.

    So completeness reuses :func:`servicenow_candidates` and
    :func:`whatsapp_candidates`. A generation is complete exactly when those
    return nothing - no record missing, none stale, none pending or failed,
    none built under document semantics this deployment no longer uses.

    Eligibility is identity, never a timestamp window. An even earlier version
    filtered both the enumeration and the proof by ``sys_updated_on <=`` the
    captured maximum, which is not a frozen slice at all - it selects over the
    one column the sync keeps moving, so an update pushed a record out of both
    at once. What survives an update is a row's identity, and that is what
    coverage is defined over.

    Keyless conversation groups are excluded rather than counted. Enumeration
    cannot index a Phase 09 group with no ``conversation_key`` - there is no
    identity to index it under - so counting it would mean one malformed legacy
    row made every future build fail with nothing able to repair it. They are
    reported separately instead, because a conversation that silently cannot be
    searched is exactly the kind of gap this phase exists to make visible.
    """
    missing: dict[str, int] = {}
    document = SearchDocument.__table__

    for table in SERVICENOW_INDEXED_TABLES:
        count = count_candidates(session, servicenow_candidates(generation.id, table))
        if count:
            missing[table] = count

    # The knowledge corpora, asked the same question: which documents does
    # this generation still owe work for. Merged into the same `missing` map so
    # an incomplete company profile fails a build exactly as loudly as a
    # missing Change.
    missing.update(knowledge_missing(session, generation.id))

    unrepresentable = 0
    whatsapp = boundary.whatsapp
    if whatsapp is not None:
        count = count_candidates(session, whatsapp_candidates(generation.id, whatsapp))
        if count:
            missing[WHATSAPP_PROJECTION_TABLE] = count

        group = ConversationGroup.__table__
        unrepresentable = session.execute(
            select(func.count())
            .select_from(group)
            .where(
                group.c.start_source_key.isnot(None),
                group.c.start_source_key <= whatsapp.published_source_key,
                group.c.group_type == GROUP_TYPE,
                group.c.algorithm_version == whatsapp.grouping_version,
                group.c.metadata["conversation_key"].astext.is_(None),
            )
        ).scalar_one()

    unfinished = session.execute(
        select(func.count())
        .select_from(document)
        .where(
            document.c.generation_id == generation.id,
            or_(
                document.c.status == repository.DOC_PENDING,
                document.c.status == repository.DOC_FAILED,
            ),
        )
    ).scalar_one()

    orphaned = count_orphaned_conversations(session, generation.id, whatsapp)

    return CompletenessReport(
        missing=missing,
        unfinished=unfinished,
        unrepresentable=unrepresentable,
        orphaned=orphaned,
    )


def count_orphaned_conversations(
    session: Session, generation_id: int, boundary: WhatsAppBoundary | None
) -> int:
    """Current WhatsApp representations that the eligible projection does not contain.

    The other half of completeness. Phase 09 replaces a projection wholesale -
    the conversation group rows are deleted and rewritten with new ids - so a
    generation proven against the previous projection is retrievable content
    citing rows that no longer exist. Counting only what is *missing* would
    never notice: nothing is missing, there is simply too much.
    """
    eligible = eligible_conversation_keys(boundary)
    conditions = [
        SearchDocument.generation_id == generation_id,
        SearchDocument.source_kind == SOURCE_WHATSAPP,
        SearchDocument.status == repository.DOC_CURRENT,
    ]
    if eligible is not None:
        conditions.append(SearchDocument.source_identity.notin_(eligible))
    return session.execute(
        select(func.count()).select_from(SearchDocument.__table__).where(*conditions)
    ).scalar_one()


def _require(session: Session, generation_id: int) -> SearchIndexGeneration:
    """Re-read a generation this run created, or say what went wrong.

    An `assert` would be wrong here twice: `python -O` strips it, and the
    condition is not a programmer error but a real possibility - a concurrent
    operator could delete the row mid-build. Failing loudly beats an
    AttributeError three frames later.
    """
    generation = repository.get_generation(session, generation_id)
    if generation is None:
        raise GenerationStateError(
            f"generation {generation_id} disappeared while it was being built"
        )
    return generation


class CutoverCoordinator:
    """Owns one cutover, and issues capabilities that cannot outlive it.

    Two scopes, because a cutover has two phases with genuinely different safety
    requirements.

    :meth:`preparing` grants a capability for catching a candidate up *outside*
    the barriers. It may write a generation that is building, complete or
    superseded - never the active one. That restriction is what makes it safe to
    hold no lock: the failure a barrier would prevent is a stale writer
    corrupting what queries are reading, and this capability cannot reach the
    generation queries read. Doing the catch-up outside the barriers is not an
    optimisation - a rollback candidate can be weeks stale, and catching it up
    under the exclusive barrier would block every ServiceNow page and WhatsApp
    projection in the deployment for the duration of that embedding run.

    :meth:`guard` takes both barriers in the documented global order - source
    publication, then the search writer barrier - and issues a capability that
    additionally covers the active generation.

    The ordering inside :meth:`guard` is the invariant, not an implementation
    detail:

        acquire both barriers -> issue -> privileged work -> revoke -> release

    Issuing happens only after both are held, so a capability never exists while
    a lock is still being waited for; revocation happens before either is
    released, so there is no instant in which a live capability is not backed by
    the barriers it claims. And the capability is issued *against proof*: the
    connection that acquired the exclusive lock is handed to the issuer, which
    asks PostgreSQL whether that backend really holds it. Nothing substitutes
    for having taken the barrier.

    A real engine is required. An earlier version let ``engine=None`` mean "no
    lock available, carry on", which turned a unit-test convenience into a
    production hole: an activation with no barriers looks identical to one with
    them until the day a commit lands in the window.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        barrier_wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
    ) -> None:
        if engine is None:
            raise CutoverUnavailableError(
                "a cutover needs a database engine to take the source-publication and "
                "writer barriers; refusing to activate without them"
            )
        self._engine = engine
        self._barrier_wait_seconds = barrier_wait_seconds

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def preparing(self) -> Iterator[authority_module.WriteAuthority]:
        """Catch a candidate up, holding no barrier and never touching the active one."""
        token = authority_module._issue_preparing()
        try:
            yield authority_module._capability(token, authority_module.Mode.PREPARING)
        finally:
            authority_module._registry.revoke(token)

    @contextmanager
    def guard(self) -> Iterator[authority_module.WriteAuthority]:
        """Both barriers, in the one order this codebase allows, and a live capability."""
        with (
            source_publication_barrier(self._engine),
            held_barrier(
                self._engine,
                exclusive=True,
                component=COMPONENT,
                wait_seconds=self._barrier_wait_seconds,
            ) as connection,
        ):
            if connection is None:
                # Nothing is issued on this path. A capability must never exist
                # for a barrier that was not acquired.
                raise ActivationBusyError(
                    "another cutover is in progress, or a publication has not finished; "
                    "nothing was changed"
                )
            token = authority_module._issue_cutover(connection, key=SEARCH_ACTIVATION_LOCK_KEY)
            try:
                yield authority_module._capability(token, authority_module.Mode.CUTOVER)
            finally:
                # Before the barriers release, and on every path out including
                # an exception, so no capability is ever live without them.
                authority_module._registry.revoke(token)


@dataclass
class BuildOutcome:
    """What a rebuild did. Identifiers and counters, never source content."""

    generation_id: int | None = None
    status: str = repository.STATUS_BUILDING
    dry_run: bool = False
    boundary: dict[str, Any] = field(default_factory=dict)
    compatibility_key: str = ""
    dimension: int = 0
    counters: IndexCounters = field(default_factory=IndexCounters)
    reconciliation: ReconciliationCounters = field(default_factory=ReconciliationCounters)
    completeness: CompletenessReport | None = None
    activated: bool = False
    superseded_generation_id: int | None = None
    failure_reason: str | None = None


class GenerationBuilder:
    """Builds a complete generation and, if it is provably whole, activates it.

    The previous active generation is never touched until the new one has been
    proven. A rebuild that fails - for any reason at all - leaves retrieval
    answering exactly as it did before it started.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        backend: EmbeddingBackend,
        *,
        batch_size: int | None = None,
        engine: Engine | None = None,
        coordinator: CutoverCoordinator | None = None,
        barrier_wait_seconds: float = DEFAULT_BARRIER_WAIT_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._backend = backend
        self._engine = engine
        self._barrier_wait_seconds = barrier_wait_seconds
        #: Every path that can change which generation is active goes through
        #: this. Absent means those paths refuse rather than proceed without
        #: barriers - see :meth:`_require_coordinator`. A caller may hand one
        #: in directly, which is how a test models enter/exit lifetimes
        #: without a database.
        self._coordinator = coordinator or (
            CutoverCoordinator(engine, barrier_wait_seconds=barrier_wait_seconds)
            if engine is not None
            else None
        )
        self._indexer = DocumentIndexer(
            session_factory,
            backend,
            engine=engine,
            barrier_wait_seconds=barrier_wait_seconds,
            # Filling writes into this build's own generation, which is
            # building and therefore private. The wider capability a promotion
            # needs - to catch up a complete or superseded candidate - is not
            # granted here: it is handed out by the cutover barrier, for
            # exactly as long as that barrier is held.
            authority=authority_module.BUILD,
            **({"batch_size": batch_size} if batch_size else {}),
        )

    def _require_coordinator(self) -> CutoverCoordinator:
        """The coordinator, or a refusal that names the missing configuration.

        Activation without barriers is indistinguishable from activation with
        them until the day an authoritative commit lands in the window, so a
        missing coordinator is a configuration error rather than a reason to
        carry on. It used to be neither: ``engine=None`` quietly meant "no
        lock", and every convenience default became a production hole.
        """
        if self._coordinator is None:
            raise CutoverUnavailableError(
                "this operation can change which generation answers queries and needs a "
                "database engine to take the source-publication and writer barriers; "
                "construct the builder with engine= or coordinator="
            )
        return self._coordinator

    @property
    def compatibility_key(self) -> str:
        return compatibility_key(self._backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)

    def build(self, *, dry_run: bool = False, activate: bool = True) -> BuildOutcome:
        """Freeze a boundary, fill a generation, prove it, then publish it."""
        outcome = BuildOutcome(dry_run=dry_run, compatibility_key=self.compatibility_key)

        if activate and not dry_run:
            # Checked before the fill rather than after it. A build that
            # embedded for two hours and only then discovered it could not
            # activate would have spent the money for nothing.
            self._require_coordinator()

        with self._session_factory() as session:
            boundary = capture_boundary(session)
        outcome.boundary = boundary.as_dict()

        dimension = self._backend.dimension
        if dimension <= 0:
            raise GenerationStateError(
                "the embedding backend reports a non-positive dimension; a generation "
                "cannot record a vector width it does not have"
            )
        outcome.dimension = dimension

        if dry_run:
            # A dry run must not create a generation row. Creating one would
            # leave a permanent building generation behind every time an
            # operator asked what a rebuild would do.
            outcome.counters = self._enumerate_counts(boundary)
            return outcome

        with self._session_factory() as session:
            generation = repository.create_generation(
                session,
                compatibility_key=self.compatibility_key,
                embedding_backend=self._backend.backend_type,
                embedding_model=self._backend.model_id,
                embedding_model_version=self._backend.model_version,
                dimension=dimension,
                document_version=INDEX_DOCUMENT_VERSION,
                source_boundary=boundary.as_dict(),
            )
            session.commit()
            generation_id = generation.id
        outcome.generation_id = generation_id

        logger.info(
            "search_generation_build_started",
            extra={
                "component": COMPONENT,
                "generation_id": generation_id,
                "compatibility_key": self.compatibility_key,
                "dimension": dimension,
            },
        )

        try:
            self._fill(generation_id, boundary, outcome)
        except Exception as exc:  # noqa: BLE001 - a failed build must not spread
            self._fail(generation_id, outcome, FAILURE_BUILD_ERROR)
            logger.exception(
                "search_generation_build_failed",
                extra={
                    "component": COMPONENT,
                    "generation_id": generation_id,
                    "reason": type(exc).__name__,
                },
            )
            return outcome

        report = self._settle(generation_id, boundary, outcome)
        with self._session_factory() as session:
            generation = _require(session, generation_id)
            outcome.completeness = report
            if not report.is_complete:
                repository.mark_generation(
                    session,
                    generation,
                    repository.STATUS_FAILED,
                    failure_reason=FAILURE_INCOMPLETE,
                )
                session.commit()
                outcome.status = repository.STATUS_FAILED
                outcome.failure_reason = FAILURE_INCOMPLETE
                logger.error(
                    "search_generation_incomplete",
                    extra={
                        "component": COMPONENT,
                        "generation_id": generation_id,
                        "missing": report.missing_total,
                        "unfinished": report.unfinished,
                    },
                )
                return outcome

            repository.mark_generation(
                session,
                generation,
                repository.STATUS_COMPLETE,
                completed_at=datetime.now(UTC),
            )
            session.commit()
            outcome.status = repository.STATUS_COMPLETE

        if activate:
            self._cutover(generation_id, boundary, outcome)
        return outcome

    # -- promotion of an existing generation ---------------------------------

    def promote(self, generation_id: int) -> BuildOutcome:
        """Bring an existing generation current, then activate it.

        The path an operator reaches through ``--activate``. It is deliberately
        *not* a lifecycle flip: a generation whose status says ``complete`` was
        complete when it was built, and every ServiceNow commit since then has
        made it a little less true. Status is a record of the past, never proof
        of the present.

        So promotion runs the same cutover a build runs - catch up, prove,
        activate, prove again - against a boundary captured now.
        """
        self._require_coordinator()
        outcome = BuildOutcome(
            generation_id=generation_id, compatibility_key=self.compatibility_key
        )
        with self._session_factory() as session:
            generation = _require(session, generation_id)
            outcome.status = generation.status
            outcome.dimension = generation.dimension
            stored_key = generation.compatibility_key
            if generation.status == repository.STATUS_ACTIVE:
                outcome.activated = True
                return outcome
            if generation.status == repository.STATUS_FAILED:
                raise GenerationStateError(
                    f"generation {generation_id} failed and cannot be promoted; build a new one"
                )

        if stored_key != self.compatibility_key:
            # Catching it up would mean embedding new work with this backend
            # and filing it beside vectors from another one. A similarity score
            # across two embedding spaces is a plausible number that means
            # nothing, so this is refused rather than approximated.
            raise IncompatibleGenerationError(
                f"generation {generation_id} was built by a different embedding model "
                "or document framework; it cannot be brought current with the "
                "configured backend. Build a new generation instead."
            )

        with self._session_factory() as session:
            boundary = capture_boundary(session)
        outcome.boundary = boundary.as_dict()

        self._cutover(generation_id, boundary, outcome, promoting=True)
        return outcome

    def roll_back(self) -> BuildOutcome | None:
        """Return retrieval to the previous compatible generation, safely.

        A superseded generation receives no ordinary incremental work - that is
        what superseded means - so by the time anyone wants it back it is stale
        by exactly as much as has happened since. Promoting it blindly would
        answer today's questions with last week's index and report success.

        It is therefore caught up and proven like any other cutover. Returns
        None when there is no compatible candidate at all.
        """
        self._require_coordinator()
        with self._session_factory() as session:
            current = repository.active_generation(session)
            if current is None:
                raise GenerationStateError("there is no active generation to roll back from")
            if current.compatibility_key != self.compatibility_key:
                raise IncompatibleGenerationError(
                    "the configured embedding backend does not match the active "
                    "generation; rolling back would need vectors this backend "
                    "cannot produce"
                )
            candidate = repository.rollback_candidate(session, current.compatibility_key)
            if candidate is None:
                return None
            candidate_id = candidate.id

        return self.promote(candidate_id)

    # -- filling ------------------------------------------------------------

    def _fill(self, generation_id: int, boundary: SourceBoundary, outcome: BuildOutcome) -> None:
        """Index every record this generation is responsible for.

        Every mirrored row, not a timestamp-bounded slice of them. Bounding the
        enumeration by ``sys_updated_on`` was the mistake that let an ordinary
        update during a build push a row out of both the enumeration and the
        completeness proof at once.

        Read a page, close the read, then embed. Never a lazy walk held open
        across the model call: a rebuild is the longest-running thing in the
        system, and leaving a source transaction idle for its duration holds a
        connection and blocks vacuum for no reason at all.
        """
        for table in SERVICENOW_INDEXED_TABLES:
            after: str | None = None
            while True:
                with self._session_factory() as session:
                    generation = _require(session, generation_id)
                    page = load_servicenow_page(session, table, after=after)
                if not page:
                    break
                outcome.counters.merge(self._indexer.index(generation, page))
                after = page[-1].source_identity

        if boundary.whatsapp is not None:
            cursor: int | None = None
            while True:
                with self._session_factory() as session:
                    generation = _require(session, generation_id)
                    page, cursor = load_whatsapp_page(session, boundary.whatsapp, after=cursor)
                if cursor is None:
                    break
                # A page can be empty while the cursor still advances: keyless
                # groups are read and skipped. The cursor comes from the rows
                # read rather than from the documents produced, so that case
                # moves on instead of reading the same page for ever.
                if page:
                    outcome.counters.merge(self._indexer.index(generation, page))

        # Company knowledge, then general reference. Both are read whole
        # rather than paged: a service catalogue and a curated library are
        # bounded by how much somebody wrote, while the mirrors grow with
        # every operational event, which is what paging is for.
        for loader in (load_company_knowledge_documents, load_general_knowledge_documents):
            with self._session_factory() as session:
                generation = _require(session, generation_id)
                # Revisions read before the documents are built, and stamped on
                # afterwards. A build that published company documents without
                # them would leave every one of them reading as revision zero -
                # owed on every pass, and unable to refuse a stale publisher,
                # because there would be nothing to compare against.
                revisions = company_revision.current(session)
                documents = company_revision.stamp(loader(session), revisions)
            if documents:
                outcome.counters.merge(self._indexer.index(generation, documents))

        # Reverse reconciliation inside the generation's own scope. A build
        # can produce orphans of its own: the WhatsApp selection can move
        # between the boundary capture and the end of a long build, and a
        # retried build reuses nothing but must not leave anything behind.
        with self._session_factory() as session:
            generation = _require(session, generation_id)
        outcome.reconciliation = reconcile(
            self._session_factory,
            generation,
            self._indexer,
            forward=False,
            whatsapp_boundary=boundary.whatsapp,
        )

    def _settle(
        self,
        generation_id: int,
        boundary: SourceBoundary,
        outcome: BuildOutcome,
        *,
        passes: int = MAX_COMPLETENESS_PASSES,
    ) -> CompletenessReport:
        """Prove coverage, repairing what the fill pass missed, until it holds.

        A build takes as long as it takes and the sync keeps committing, so a
        record can be inserted after the enumeration walked past its table.
        Proving once and failing would make every build a race against the
        30-minute cycle; proving in a loop with no limit would make a busy
        deployment never finish.

        So: prove, and if something is missing, run the forward pass again and
        prove again. Each round only has to cover what appeared during the
        previous one, so it converges quickly - and if it has not converged
        after a few rounds, something is wrong that repetition will not fix
        (an embedding backend that is down, most likely), and the generation
        fails with the previous one still answering.
        """
        report: CompletenessReport | None = None
        for attempt in range(1, max(1, passes) + 1):
            with self._session_factory() as session:
                generation = _require(session, generation_id)
                report = verify_completeness(session, generation, boundary)
            if report.is_complete:
                return report

            logger.info(
                "search_generation_catch_up",
                extra={
                    "component": COMPONENT,
                    "generation_id": generation_id,
                    "attempt": attempt,
                    "missing": report.missing_total,
                    "unfinished": report.unfinished,
                },
            )
            with self._session_factory() as session:
                generation = _require(session, generation_id)
            repaired = reconcile(
                self._session_factory,
                generation,
                self._indexer,
                reverse=False,
                whatsapp_boundary=boundary.whatsapp,
            )
            outcome.counters.merge(repaired.repaired)

        with self._session_factory() as session:
            generation = _require(session, generation_id)
            report = verify_completeness(session, generation, boundary)
        return report

    def _enumerate_counts(self, boundary: SourceBoundary) -> IndexCounters:
        """How much work a real build would do, without doing any of it."""
        counters = IndexCounters()
        with self._session_factory() as session:
            for table in SERVICENOW_INDEXED_TABLES:
                count = session.execute(
                    select(func.count()).select_from(SERVICENOW_MODELS[table].__table__)
                ).scalar_one()
                counters.scanned += count
                counters.indexed += count

            # The knowledge corpora are read whole, so their expected size is a
            # count rather than a page walk.
            knowledge = count_company_knowledge(session) + count_general_knowledge(session)
            counters.scanned += knowledge
            counters.indexed += knowledge

            if boundary.whatsapp is not None:
                count = session.execute(
                    select(func.count())
                    .select_from(ConversationGroup.__table__)
                    .where(
                        ConversationGroup.start_source_key.is_not(None),
                        ConversationGroup.start_source_key
                        <= boundary.whatsapp.published_source_key,
                        ConversationGroup.group_type == GROUP_TYPE,
                        ConversationGroup.algorithm_version == boundary.whatsapp.grouping_version,
                    )
                ).scalar_one()
                counters.scanned += count
                counters.indexed += count
        return counters

    def _fail(self, generation_id: int, outcome: BuildOutcome, reason: str) -> None:
        with self._session_factory() as session:
            generation = repository.get_generation(session, generation_id)
            if generation is not None:
                repository.mark_generation(
                    session, generation, repository.STATUS_FAILED, failure_reason=reason
                )
                session.commit()
        outcome.status = repository.STATUS_FAILED
        outcome.failure_reason = reason

    # -- activation ---------------------------------------------------------

    def _cutover(
        self,
        generation_id: int,
        boundary: SourceBoundary,
        outcome: BuildOutcome,
        *,
        promoting: bool = False,
    ) -> None:
        """Converge on the *current* authoritative boundary, then prove and activate.

        The boundary a build captured when it started is the right thing to
        fill against and the wrong thing to finalise against. A build takes as
        long as it takes, and Phase 09 replaces its projection wholesale - the
        conversation groups are deleted and rewritten with new ids - so a
        generation proven against the projection that existed two hours ago can
        activate holding content that cites rows Phase 09 has since deleted,
        with the real projection owed to a later reconciliation. An earlier
        version of this method did exactly that.

        So the authority for the final proof is the boundary visible **while
        the exclusive source-publication barrier is held**, and nothing else.
        Under that barrier no authoritative commit can land, so what it sees is
        what activation will be judged against.

        The loop exists because converging on a projection that moved can cost
        real embedding, and holding every ServiceNow page and WhatsApp
        publication in the deployment behind that would be its own outage:

        1. take the barriers, recapture the current boundary
        2. if it matches what this generation has already converged on, do the
           final catch-up, prove, activate and prove again - all under the
           barriers, all against that boundary
        3. otherwise release the barriers, converge on the new boundary
           outside them, and try again

        Each round only has to absorb what arrived during the previous one, so
        it settles immediately in a healthy deployment. Bounded, because a
        deployment republishing its projection continuously should fail
        visibly rather than block authoritative writers forever.

        At the activation point itself the boundary is stable: it was read
        under the barrier and nothing may have committed since.
        """
        coordinator = self._require_coordinator()
        converged = boundary
        try:
            for _attempt in range(MAX_BOUNDARY_RECAPTURES):
                moved: SourceBoundary | None = None
                with coordinator.guard() as authority, self._indexer.using(authority):
                    with self._session_factory() as session:
                        current = capture_boundary(session)
                        # Obsolete content counts as work owed just as much as
                        # missing content does. A promotion or a rollback can
                        # find its candidate already holding every eligible
                        # record while still holding a replaced projection
                        # beside them - the boundary never moved during *this*
                        # cutover, so nothing else here would notice.
                        obsolete = count_orphaned_conversations(
                            session, generation_id, current.whatsapp
                        )

                    if current.whatsapp != converged.whatsapp or obsolete:
                        # Either the projection moved or this candidate still
                        # holds one that did. Do not converge here: retirement
                        # takes the exclusive writer barrier, which is held.
                        moved = current
                    else:
                        if self._activate_under_barrier(
                            generation_id, current, outcome, promoting=promoting
                        ):
                            logger.info(
                                "search_generation_activated",
                                extra={
                                    "component": COMPONENT,
                                    "generation_id": generation_id,
                                    "superseded_generation_id": (outcome.superseded_generation_id),
                                },
                            )
                        return

                # Barriers released. Absorb the new projection, then try again.
                converged = moved
                outcome.boundary = converged.as_dict()
                logger.info(
                    "search_generation_convergence_needed",
                    extra={
                        "component": COMPONENT,
                        "generation_id": generation_id,
                        "whatsapp_import_id": (
                            converged.whatsapp.source_import_id if converged.whatsapp else None
                        ),
                        "orphaned": obsolete,
                    },
                )
                with coordinator.preparing() as preparing, self._indexer.using(preparing):
                    self._converge(generation_id, converged, outcome)

            outcome.activated = False
            outcome.failure_reason = FAILURE_BOUNDARY_UNSETTLED
            logger.warning(
                "search_generation_boundary_never_settled",
                extra={"component": COMPONENT, "generation_id": generation_id},
            )
        except (ActivationBusyError, IntegrityError, SourcePublicationBusyError):
            outcome.activated = False
            outcome.failure_reason = FAILURE_ACTIVATION_RACE
            logger.warning(
                "search_generation_activation_lost",
                extra={"component": COMPONENT, "generation_id": generation_id},
            )

    def _converge(
        self, generation_id: int, boundary: SourceBoundary, outcome: BuildOutcome
    ) -> None:
        """Bring a candidate onto a boundary it was not built against.

        Both directions, and the reverse half is the point. Forward indexing
        alone would add the new projection's conversations and leave the old
        one's representations current beside them - the generation would hold
        two projections at once and cite deleted conversation groups. Reverse
        retirement is what makes the replacement a replacement.

        Runs outside the barriers, under a preparing capability that cannot
        touch the active generation. Reverse retirement takes the exclusive
        *writer* barrier on its own, which is also why this cannot run inside
        the cutover guard: that barrier is not re-entrant across connections
        and the cutover already holds it.
        """
        with self._session_factory() as session:
            generation = _require(session, generation_id)
        repaired = reconcile(
            self._session_factory,
            generation,
            self._indexer,
            forward=True,
            reverse=True,
            whatsapp_boundary=boundary.whatsapp,
        )
        outcome.counters.merge(repaired.repaired)
        outcome.reconciliation = repaired

    def _activate_under_barrier(
        self,
        generation_id: int,
        boundary: SourceBoundary,
        outcome: BuildOutcome,
        *,
        promoting: bool,
    ) -> bool:
        """Final catch-up, proof, activation and post-activation proof.

        Everything here happens with both barriers held and against a boundary
        read under them, so no authoritative commit can land between the proof
        and the activation it authorises.

        Step order is load-bearing. The proof after activation is what covers a
        ServiceNow row committed just before the barriers were taken and
        indexed into the previous generation by its post-sync hook; it repairs
        that here rather than leaving it for a later reconciliation. If it
        cannot converge, the activation is undone - an active generation that
        is knowingly incomplete is worse than the older one it replaced.
        """
        passes = MAX_COMPLETENESS_PASSES if promoting else 1
        with self._indexer.barrier_already_held():
            report = self._settle(generation_id, boundary, outcome, passes=passes)
        outcome.completeness = report
        if not report.is_complete:
            outcome.failure_reason = FAILURE_CUTOVER_MOVED
            logger.warning(
                "search_generation_cutover_abandoned",
                extra={
                    "component": COMPONENT,
                    "generation_id": generation_id,
                    "missing": report.missing_total,
                    "orphaned": report.orphaned,
                },
            )
            return False

        with self._session_factory() as session:
            generation = _require(session, generation_id)
            if generation.status != repository.STATUS_COMPLETE:
                repository.mark_generation(
                    session,
                    generation,
                    repository.STATUS_COMPLETE,
                    completed_at=datetime.now(UTC),
                )
                session.flush()
            # Provenance follows the proof. A generation that recorded the
            # boundary it was created with would claim it had been finalised
            # against a projection it was in fact caught up off.
            generation.source_boundary = boundary.as_dict()
            previous = repository.activate_generation(session, generation, now=datetime.now(UTC))
            previous_id = previous.id if previous else None
            session.commit()

        outcome.boundary = boundary.as_dict()
        outcome.activated = True
        outcome.status = repository.STATUS_ACTIVE
        outcome.superseded_generation_id = previous_id

        with self._indexer.barrier_already_held():
            handoff = self._settle(generation_id, boundary, outcome, passes=1)
        outcome.completeness = handoff
        if not handoff.is_complete:
            self._undo_activation(generation_id, outcome)
            return False
        return True

    def _undo_activation(self, generation_id: int, outcome: BuildOutcome) -> None:
        """Put the previous generation back, or leave nothing active.

        Reached only when a source commit landed during the handoff and the
        repair pass could not absorb it. Still inside the barrier, so nothing
        else is cutting over while this runs.
        """
        outcome.activated = False
        outcome.failure_reason = FAILURE_CUTOVER_MOVED
        with self._session_factory() as session:
            restored = rollback(session)
            if restored is None:
                # A first build: there is no earlier generation to fall back
                # to. An index that knowingly misses records is worse than no
                # index, and every other part of CloudVision works without one.
                generation = _require(session, generation_id)
                repository.mark_generation(
                    session,
                    generation,
                    repository.STATUS_FAILED,
                    failure_reason=FAILURE_CUTOVER_MOVED,
                )
                outcome.status = repository.STATUS_FAILED
            else:
                outcome.status = repository.STATUS_SUPERSEDED
                outcome.superseded_generation_id = None
            session.commit()
        logger.error(
            "search_generation_cutover_reverted",
            extra={"component": COMPONENT, "generation_id": generation_id},
        )


def activate(session: Session, generation_id: int) -> int | None:
    """Promote one complete generation. Refuses anything else.

    The inner primitive: it does not take the cutover lock, because the caller
    may already hold it. Operators reach this through
    :func:`activate_generation`, which does.
    """
    generation = repository.get_generation(session, generation_id)
    if generation is None:
        raise GenerationStateError(f"generation {generation_id} does not exist")
    previous = repository.activate_generation(session, generation, now=datetime.now(UTC))
    return previous.id if previous else None


def rollback(session: Session) -> tuple[int, int] | None:
    """Return retrieval to the previous compatible generation.

    Only within the same compatibility key. A generation built by a different
    model holds vectors that cannot be compared to a query vector from the
    current one, so "rolling back" into it would produce ranked results that
    are numerically fine and semantically meaningless - the worst possible
    failure mode, because nothing looks broken.

    Returns ``(demoted_id, promoted_id)``, or None when there is nothing to
    roll back to.
    """
    current = repository.active_generation(session)
    if current is None:
        raise GenerationStateError("there is no active generation to roll back from")
    candidate = repository.rollback_candidate(session, current.compatibility_key)
    if candidate is None:
        return None

    current.status = repository.STATUS_SUPERSEDED
    session.flush()
    candidate.status = repository.STATUS_ACTIVE
    candidate.activated_at = datetime.now(UTC)
    session.flush()
    return current.id, candidate.id


__all__ = [
    "FAILURE_ACTIVATION_RACE",
    "FAILURE_BUILD_ERROR",
    "FAILURE_CUTOVER_MOVED",
    "FAILURE_INCOMPLETE",
    "MAX_COMPLETENESS_PASSES",
    "BuildOutcome",
    "CompletenessReport",
    "GenerationBuilder",
    "activate",
    "CutoverCoordinator",
    "rollback",
    "verify_completeness",
]
