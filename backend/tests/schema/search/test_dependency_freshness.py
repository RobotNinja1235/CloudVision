"""One document, one text - whichever way it was asked for.

The second Codex re-review found two defects, and they compound each other.

``CV-15.5-RR-001``
    A service profile renders the names of the services it depends on and of
    those that depend on it. The loader built that name lookup from the subset
    of services it happened to be rebuilding, so a dependency endpoint outside
    the subset rendered as a raw ``sys_id`` in targeted mode and as a name in
    full mode. Two texts for one document.

``CV-15.5-003``
    The closure did not walk ``cloud_service_dependencies`` at all, so renaming
    a service left its neighbours' profiles rendering the old name at a revision
    that never moved.

They compound because the authoritative revision is identical in both
materialisations - nothing in the database changed, only the way the document
was built - and the publication rule refuses an equal revision carrying
different content. Whichever text landed first became permanent. That is why
the fix needed a one-time revision advance as well as a code change.

The invariant these tests defend:

    targeted_materialization(key) == full_materialization(key)

for the same committed database state, in text and in document hash. Target
selection decides which documents come back. It never decides how they read.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import CloudServiceDependency, CloudServiceKnowledge
from app.models.search import SearchDocument
from app.models.servicenow import CmdbCiService
from app.services.company_knowledge import publication
from app.services.search import company_revision
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.knowledge_builders import (
    SERVICE_PROFILE_TABLE,
    SOURCE_COMPANY_KNOWLEDGE,
)
from app.services.search.knowledge_refresh import (
    dependency_neighbours,
    knowledge_documents,
    outstanding_knowledge,
    resolve_company_closure,
)
from app.services.search.knowledge_sources import (
    load_service_profile_documents,
    service_display_names,
)
from app.services.search.repository import DOC_CURRENT

from .conftest import builder, service

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)

PG = "p" * 32
REDIS = "r" * 32
SSO = "s" * 32
LONELY = "l" * 32

KNOWLEDGE_TABLES = (
    "company_search_revisions",
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    "cmdb_ci_service",
)


@pytest.fixture(autouse=True)
def _clear_knowledge(schema_engine: Engine) -> Iterator[None]:
    def clear() -> None:
        with schema_engine.begin() as connection:
            for table in KNOWLEDGE_TABLES:
                connection.execute(text(f"DELETE FROM {table}"))

    clear()
    yield
    clear()


@pytest.fixture
def graph(session_factory: sessionmaker[Session]) -> None:
    """A chain, so one profile has a dependency in each direction.

    ``SSO -> PostgreSQL -> Redis``, plus a service on no edge at all.

    PostgreSQL is the interesting one: its profile renders Redis under "depends
    on" and SSO under "required by". Rebuilding PostgreSQL *alone* is exactly
    the case the defect broke, because neither neighbour is in the subset.
    """
    with session_factory() as session:
        session.add_all(
            [
                CmdbCiService(sys_id=PG, sys_updated_on=NOW, name="PostgreSQL"),
                CmdbCiService(sys_id=REDIS, sys_updated_on=NOW, name="Redis"),
                CmdbCiService(sys_id=SSO, sys_updated_on=NOW, name="SSO"),
                CmdbCiService(sys_id=LONELY, sys_updated_on=NOW, name="Object Storage"),
            ]
        )
        session.flush()
        session.add_all(
            [
                CloudServiceDependency(dependent_service_id=SSO, required_service_id=PG),
                CloudServiceDependency(dependent_service_id=PG, required_service_id=REDIS),
            ]
        )
        publication.record(
            session, publication.closure(session, service_ids=[PG, REDIS, SSO, LONELY])
        )
        session.commit()


def profile(documents, identity: str = PG):
    for document in documents:
        if document.source_table == SERVICE_PROFILE_TABLE and document.source_identity == identity:
            return document
    raise AssertionError(f"no service profile for {identity}")


def targeted(session: Session, identity: str = PG):
    """The document as a post-edit refresh builds it: this identity alone."""
    revisions = company_revision.current(session)
    built = load_service_profile_documents(session, service_ids=[identity])
    return company_revision.stamp(built, revisions)[0]


def full(session: Session, identity: str = PG):
    """The document as a whole-corpus pass builds it."""
    return profile(knowledge_documents(session), identity)


def build(session_factory: sessionmaker[Session], backend: DeterministicFakeEmbeddingBackend):
    outcome = builder(session_factory, backend).build()
    assert outcome.activated
    assert outcome.generation_id is not None
    return outcome.generation_id


def chunk_text(db: Session, document_id: int) -> str:
    return " ".join(
        db.execute(
            text("SELECT content FROM search_chunks WHERE document_id = :id ORDER BY chunk_index"),
            {"id": document_id},
        )
        .scalars()
        .all()
    )


def stored(db: Session, generation_id: int, identity: str = PG) -> SearchDocument:
    return db.execute(
        select(SearchDocument).where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.source_kind == SOURCE_COMPANY_KNOWLEDGE,
            SearchDocument.source_table == SERVICE_PROFILE_TABLE,
            SearchDocument.source_identity == identity,
            SearchDocument.status == DOC_CURRENT,
        )
    ).scalar_one()


# ---------------------------------------------------------------------------
# CV-15.5-RR-001 - targeted and full materialisation are one text
# ---------------------------------------------------------------------------


class TestMaterialisationIsIndependentOfTheSubset:
    def test_targeted_profile_matches_full_profile_with_outgoing_dependency(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """PostgreSQL depends on Redis, and Redis is not in the target subset."""
        with session_factory() as session:
            one = targeted(session, PG)
            everything = full(session, PG)

        assert one.text == everything.text
        assert one.document_hash == everything.document_hash
        assert "Redis" in one.text

    def test_targeted_profile_matches_full_profile_with_reverse_dependency(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """SSO depends on PostgreSQL, so PostgreSQL's profile names SSO."""
        with session_factory() as session:
            one = targeted(session, PG)
            everything = full(session, PG)

        assert one.text == everything.text
        assert "SSO" in one.text

    def test_targeted_refresh_never_renders_existing_dependency_as_raw_sys_id(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """The defect, stated as the thing that must never appear again."""
        with session_factory() as session:
            one = targeted(session, PG)

        for identity in (REDIS, SSO):
            assert identity not in one.text

    @pytest.mark.parametrize("identity", [PG, REDIS, SSO, LONELY])
    def test_every_profile_reads_the_same_either_way(
        self, session_factory: sessionmaker[Session], graph: None, identity: str
    ) -> None:
        """Including the service on no edge, which must not have regressed."""
        with session_factory() as session:
            assert targeted(session, identity).text == full(session, identity).text

    def test_a_broken_reference_falls_back_to_the_identity_in_both_modes(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """The fallback is decided by the data, never by how the load was scoped.

        A foreign key makes a dangling endpoint unreachable in practice, so this
        exercises the resolver directly rather than vandalising a shared schema
        to manufacture one. What matters is the shape of the answer: a service
        that exists is named, one that does not is simply absent from the
        mapping, and the caller's fallback to the identity therefore reads the
        same whichever subset was loaded.
        """
        ghost = "g" * 32
        with session_factory() as session:
            loaded = (
                session.execute(select(CmdbCiService).where(CmdbCiService.sys_id == PG))
                .scalars()
                .all()
            )

            from_subset = service_display_names(session, loaded, referenced={REDIS, SSO, ghost})
            everything = session.execute(select(CmdbCiService)).scalars().all()
            from_full = service_display_names(session, everything, referenced={REDIS, SSO, ghost})

        assert from_subset[REDIS] == from_full[REDIS] == "Redis"
        assert from_subset[SSO] == from_full[SSO] == "SSO"
        assert ghost not in from_subset
        assert ghost not in from_full

    def test_the_name_lookup_stays_batched(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """Bounded queries, not one per dependency edge.

        The correctness fix would have been trivial to write as a lookup per
        endpoint. This is what stops that from being the next finding.
        """
        statements: list[str] = []

        def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        event.listen(schema_engine, "before_cursor_execute", record)
        try:
            with session_factory() as session:
                targeted(session, PG)
        finally:
            event.remove(schema_engine, "before_cursor_execute", record)

        selects = [item for item in statements if item.lstrip().upper().startswith("SELECT")]
        assert len(selects) <= 6, selects


class TestReconciliationConverges:
    def test_targeted_then_full_reconciliation_converges(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: None,
    ) -> None:
        """The sequence that produced a permanently conflicting document.

        Publish through a targeted refresh, then run the whole-corpus pass. If
        the two disagreed the full pass would be refused - equal revision,
        different content - and the disagreement would show as owed work that
        never clears.
        """
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            catalogue = session.get(CloudServiceKnowledge, 1)
            assert catalogue is None
            session.add(CloudServiceKnowledge(service_id=PG, purpose="Datastore"))
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        outcome = service(session_factory, backend).reconcile()

        assert outcome.counters.superseded == 0
        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id) == {}
        db.expire_all()
        assert "Redis" in chunk_text(db, stored(db, generation_id).id)

    def test_repeated_reconciliation_reaches_zero_outstanding(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: None,
    ) -> None:
        """Idempotent: the second pass buys nothing and pays nothing."""
        generation_id = build(session_factory, backend)
        service(session_factory, backend).reconcile()
        calls = backend.calls

        outcome = service(session_factory, backend).reconcile()

        assert outcome.counters.embedded == 0
        assert outcome.counters.superseded == 0
        assert backend.calls == calls
        with session_factory() as session:
            assert outstanding_knowledge(session, generation_id) == {}


# ---------------------------------------------------------------------------
# CV-15.5-003 - the closure walks the dependency graph
# ---------------------------------------------------------------------------


class TestTheClosureFollowsDependencies:
    def test_a_changed_service_reaches_the_profile_that_depends_on_it(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """SSO's profile renders PostgreSQL's name under "depends on"."""
        with session_factory() as session:
            keys = resolve_company_closure(session, service_ids=[PG])

        assert (SERVICE_PROFILE_TABLE, SSO) in keys

    def test_a_changed_service_reaches_the_profile_it_depends_on(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """Redis's profile renders PostgreSQL's name under "required by"."""
        with session_factory() as session:
            keys = resolve_company_closure(session, service_ids=[PG])

        assert (SERVICE_PROFILE_TABLE, REDIS) in keys

    def test_it_stops_at_one_hop(self, session_factory: sessionmaker[Session], graph: None) -> None:
        """The rule matches the builder rather than an abstract traversal.

        A profile names its immediate neighbours and says nothing about theirs,
        so renaming Redis cannot change SSO's text - and marking SSO would be
        work with no reason.
        """
        with session_factory() as session:
            keys = resolve_company_closure(session, service_ids=[REDIS])

        assert (SERVICE_PROFILE_TABLE, PG) in keys
        assert (SERVICE_PROFILE_TABLE, SSO) not in keys

    def test_an_unconnected_service_pulls_in_nothing(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        with session_factory() as session:
            keys = resolve_company_closure(session, service_ids=[LONELY])

        assert keys == {(SERVICE_PROFILE_TABLE, LONELY)}

    def test_neighbours_are_both_directions_and_exclude_the_seed(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        with session_factory() as session:
            assert dependency_neighbours(session, [PG]) == {REDIS, SSO}
            assert dependency_neighbours(session, []) == set()

    def test_the_revision_closure_matches_the_refresh_closure(
        self, session_factory: sessionmaker[Session], graph: None
    ) -> None:
        """The acceptance property: what is marked is what is rebuilt.

        Both come from `resolve_company_closure`, so they cannot drift - and
        this asserts the identity rather than trusting that they call the same
        function today.
        """
        from app.services.search.knowledge_refresh import affected_company_documents

        with session_factory() as session:
            marked = resolve_company_closure(session, service_ids=[PG])
            rebuilt = {
                (document.source_table, document.source_identity)
                for document in affected_company_documents(session, service_ids=[PG])
            }

        assert marked == rebuilt


class TestARenameReachesEveryProfileThatNamesIt:
    def test_the_dependent_profile_is_owed_and_repaired(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: None,
    ) -> None:
        """Rename PostgreSQL; SSO's profile must stop saying the old name."""
        generation_id = build(session_factory, backend)
        assert "PostgreSQL" in chunk_text(db, stored(db, generation_id, SSO).id)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()

        with session_factory() as session:
            owed = outstanding_knowledge(session, generation_id)
        assert owed.get(SERVICE_PROFILE_TABLE) == 3  # PostgreSQL, SSO, Redis

        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        assert "PostgreSQL (managed)" in chunk_text(db, stored(db, generation_id, SSO).id)

    def test_the_required_profile_is_repaired_too(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: None,
    ) -> None:
        """Redis's profile lists PostgreSQL as a dependent."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
        service(session_factory, backend).refresh_company_knowledge(service_ids=[PG])

        db.expire_all()
        assert "PostgreSQL (managed)" in chunk_text(db, stored(db, generation_id, REDIS).id)

    def test_the_unconnected_profile_is_left_alone(
        self,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        graph: None,
    ) -> None:
        """A rename is not a reason to rebuild the catalogue."""
        build(session_factory, backend)

        with session_factory() as session:
            before = company_revision.current(session)[(SERVICE_PROFILE_TABLE, LONELY)]
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()
            after = company_revision.current(session)[(SERVICE_PROFILE_TABLE, LONELY)]

        assert after == before

    def test_a_missing_post_commit_hook_leaves_it_repairable(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        db: Session,
        graph: None,
    ) -> None:
        """Commit the rename, run no refresh at all, restart, reconcile."""
        generation_id = build(session_factory, backend)

        with session_factory() as session:
            session.get(CmdbCiService, PG).name = "PostgreSQL (managed)"
            publication.record(session, publication.closure(session, service_ids=[PG]))
            session.commit()

        restarted = sessionmaker(bind=schema_engine, expire_on_commit=False)
        service(restarted, DeterministicFakeEmbeddingBackend()).reconcile()

        db.expire_all()
        for identity in (PG, SSO, REDIS):
            assert "PostgreSQL (managed)" in chunk_text(db, stored(db, generation_id, identity).id)
        with restarted() as session:
            assert outstanding_knowledge(session, generation_id) == {}
