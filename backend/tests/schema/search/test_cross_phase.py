"""The barrier between authoritative publication and search cutover.

Everything here is about one window. A search generation goes live in several
steps - catch up, prove, activate, prove again - and an authoritative commit
landing in the middle of that sequence used to be able to end up represented in
neither the generation being retired nor the one taking over.

The old defence was the post-activation proof: anything visible to it was
repaired, and anything not yet visible had committed after activation, so its
post-commit index hook would resolve the new generation. The second half of
that argument rests on a hook that is best-effort by design - Phase 05 swallows
every failure so the mirror never depends on embedding, a process can die
between the commit and the hook, and Phase 09 has no hook at all. Resting an
invariant on it was the defect.

So these tests do not check that the hook usually runs. They check that the
window is closed: an authoritative commit either lands before the cutover takes
the barrier, in which case the final proof sees it, or it waits and lands
afterwards, in which case the generation it will be indexed into is already the
new one.

Threads, real connections and real commits throughout. A barrier that only
holds when everything runs on one connection is not a barrier.
"""

from __future__ import annotations

import ast
import inspect
import itertools
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.servicenow import ChangeRequest
from app.models.whatsapp import ConversationGroup
from app.services.search import repository, retrieval
from app.services.search.builders import SOURCE_WHATSAPP
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.generations import (
    FAILURE_BOUNDARY_UNSETTLED,
    FAILURE_INCOMPLETE,
    CutoverCoordinator,
    GenerationBuilder,
    verify_completeness,
)
from app.services.search.service import SearchIndexService
from app.services.search.sources import capture_boundary
from app.services.source_publication import (
    SOURCE_PUBLICATION_LOCK_KEY,
    SourcePublicationBusyError,
    join_source_publication,
    source_publication_barrier,
)
from tests.schema.search.conftest import NOW, add_change, add_whatsapp_projection, documents_of

pytestmark = pytest.mark.integration

#: Long enough that a scheduling hiccup does not read as "the barrier let it
#: through", short enough that a genuinely blocked test does not stall the suite.
SETTLE_SECONDS = 0.75


class _Publisher(threading.Thread):
    """An authoritative publisher, on its own connection.

    Records what happened rather than asserting, because an assertion raised in
    a worker thread is invisible to pytest - the test would pass while the
    thread died.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        sys_id: str,
        *,
        wait_seconds: float = 30.0,
    ) -> None:
        super().__init__(daemon=True)
        self._sessions = session_factory
        self._sys_id = sys_id
        self._wait_seconds = wait_seconds
        self.joined = threading.Event()
        self.committed = threading.Event()
        self.refused: Exception | None = None

    def run(self) -> None:
        try:
            with self._sessions() as session:
                join_source_publication(session, wait_seconds=self._wait_seconds)
                self.joined.set()
                session.add(
                    ChangeRequest(
                        sys_id=self._sys_id,
                        number="CHG0009001",
                        short_description="Committed around a cutover",
                        description="Written by the racing publisher.",
                        sys_updated_on=NOW + timedelta(hours=1),
                        sys_created_on=NOW,
                        u_state=3,
                    )
                )
                session.commit()
                self.committed.set()
        except Exception as exc:  # noqa: BLE001 - reported, not raised, see above
            self.refused = exc


class TestTheBarrierActuallyBlocks:
    def test_an_authoritative_commit_waits_behind_a_cutover(
        self, schema_engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        """The property the whole correction rests on.

        While a cutover holds the barrier exclusively, no authoritative commit
        may land. Without this the cutover's final proof answers a question
        about a snapshot that a commit is free to invalidate a millisecond
        later.
        """
        publisher = _Publisher(session_factory, "b" * 32)

        with source_publication_barrier(schema_engine, wait_seconds=30.0):
            publisher.start()
            time.sleep(SETTLE_SECONDS)
            assert not publisher.committed.is_set(), (
                "an authoritative commit landed while a cutover held the barrier"
            )

        publisher.join(timeout=30.0)
        assert publisher.committed.is_set()
        assert publisher.refused is None

    def test_a_cutover_waits_for_an_in_flight_authoritative_commit(
        self, schema_engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        """The other direction, and it has to hold too.

        A cutover that could start while a source transaction was open would
        take its final proof against a snapshot that does not include a commit
        already on its way - which is exactly the invisible middle state.
        """
        release = threading.Event()
        holding = threading.Event()

        def hold_open() -> None:
            with session_factory() as session:
                join_source_publication(session)
                holding.set()
                release.wait(timeout=30.0)
                session.commit()

        publisher = threading.Thread(target=hold_open, daemon=True)
        publisher.start()
        assert holding.wait(timeout=30.0)

        acquired = threading.Event()

        def cut_over() -> None:
            with source_publication_barrier(schema_engine, wait_seconds=30.0):
                acquired.set()

        cutover = threading.Thread(target=cut_over, daemon=True)
        cutover.start()
        time.sleep(SETTLE_SECONDS)
        assert not acquired.is_set(), "a cutover began while a source commit was in flight"

        release.set()
        publisher.join(timeout=30.0)
        cutover.join(timeout=30.0)
        assert acquired.is_set()

    def test_a_publisher_that_cannot_take_it_commits_nothing(
        self, db: Session, schema_engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        """Refusal aborts the transaction rather than committing without the lock.

        The safe direction: the source of truth still holds the record, and the
        next cycle re-reads it. A publisher that gave up on the barrier and
        committed anyway would be the bug this module exists to prevent.
        """
        db.rollback()
        publisher = _Publisher(session_factory, "c" * 32, wait_seconds=1.0)

        with source_publication_barrier(schema_engine, wait_seconds=30.0):
            publisher.start()
            publisher.join(timeout=30.0)

        assert isinstance(publisher.refused, SourcePublicationBusyError)
        assert not publisher.committed.is_set()
        assert db.get(ChangeRequest, "c" * 32) is None

    def test_the_commit_itself_releases_it(
        self, schema_engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        """Transaction-scoped, so there is no release call to forget.

        A session-scoped lock would need an explicit unlock on every path,
        including the ones that raise. Tying it to the transaction makes
        "held" mean exactly "this commit has not landed yet".
        """
        publisher = _Publisher(session_factory, "d" * 32)
        publisher.start()
        publisher.join(timeout=30.0)
        assert publisher.committed.is_set()

        # Asked of the barrier itself rather than by counting rows in
        # pg_locks: the suite holds an unrelated advisory lock of its own, and
        # a count would be measuring that instead.
        with schema_engine.connect() as connection:
            free = connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": SOURCE_PUBLICATION_LOCK_KEY},
            ).scalar_one()
            connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": SOURCE_PUBLICATION_LOCK_KEY}
            )
            connection.commit()
        assert free, "the barrier outlived the transaction that took it"


class TestNothingIsLostAroundACutover:
    def test_a_commit_landing_during_a_cutover_reaches_the_new_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The end-to-end statement of the invariant.

        A publisher races a rebuild. Whichever order they land in, the record
        must be represented in whatever generation ends up active - never lost
        between the two.
        """
        publisher = _Publisher(session_factory, "e" * 32)
        publisher.start()

        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        publisher.join(timeout=60.0)

        assert publisher.committed.is_set()
        assert outcome.activated

        # Whatever the interleaving was, the record is now owed to the active
        # generation and one ordinary refresh settles it. The invariant is that
        # it is *discoverable*, not that it was indexed instantly: the barrier
        # guarantees no state where nothing knows the work exists.
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        db.rollback()
        with session_factory() as session:
            active = repository.active_generation(session)
            assert active is not None
            identities = {document.source_identity for document in documents_of(session, active.id)}
        assert "e" * 32 in identities

    def test_a_commit_whose_index_hook_never_ran_is_repaired(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The crash case, which is why the barrier cannot be the only defence.

        Phase 05 commits the mirror and then indexes, deliberately in that
        order and deliberately best-effort. A process that dies in between
        leaves an authoritative row nothing has indexed. The barrier does not
        help here - the commit landed cleanly - so reconciliation must find it,
        and this proves it does rather than assuming it.
        """
        add_change(db, "f" * 32, number="CHG0009100", title="Committed, never indexed")
        db.commit()

        generation_id = indexed[0]
        with session_factory() as session:
            before = {document.source_identity for document in documents_of(session, generation_id)}
        assert "f" * 32 not in before

        SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        with session_factory() as session:
            after = {document.source_identity for document in documents_of(session, generation_id)}
        assert "f" * 32 in after

    def test_a_generation_is_not_activated_against_a_replaced_projection(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Phase 09 replaces a projection wholesale, so completeness must move with it.

        The conversation group rows a generation indexed are deleted and
        rewritten with new ids. A generation proven against the old projection
        is citing rows that no longer exist, and completeness must not pass for
        it.
        """
        add_whatsapp_projection(db, identifier_suffix="race-1", bodies=["first projection"])
        db.commit()

        first = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert first.activated

        db.rollback()
        stale_group_ids = {row.id for row in db.execute(select(ConversationGroup)).scalars().all()}
        assert stale_group_ids

        # A second import supersedes the first projection entirely.
        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="race-2", bodies=["second projection"]
        )
        db.commit()

        with session_factory() as session:
            boundary = capture_boundary(session)
            stale = _generation(session, first.generation_id)
            report = verify_completeness(session, stale, boundary)

        assert not report.is_complete, (
            "completeness passed for a generation proven against a replaced projection"
        )


def _generation(session: Session, generation_id: int | None) -> Any:
    assert generation_id is not None
    generation = repository.get_generation(session, generation_id)
    assert generation is not None
    return generation


class TestARealCutoverHoldsTheBarrier:
    def test_no_authoritative_commit_can_land_while_a_generation_activates(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The barrier tests above prove the primitive works; this proves the cutover uses it.

        Driving a real build and checking, at the precise moment it swaps the
        active generation, that an authoritative publisher is still blocked.
        Activation is the right place to look: it happens inside both barriers,
        so a cutover that had quietly stopped taking the source barrier would
        let the commit through here and nowhere else that is easy to see.
        """
        db.rollback()
        publisher = _Publisher(session_factory, "t" * 32)
        observed: dict[str, bool] = {}
        original = repository.activate_generation

        def watched_activation(session, generation, *, now):  # type: ignore[no-untyped-def]
            publisher.start()
            time.sleep(SETTLE_SECONDS)
            observed["committed_during_activation"] = publisher.committed.is_set()
            return original(session, generation, now=now)

        monkeypatch.setattr(repository, "activate_generation", watched_activation)

        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        publisher.join(timeout=60.0)

        assert outcome.activated
        assert observed.get("committed_during_activation") is False, (
            "an authoritative commit landed while a generation was being activated"
        )
        assert publisher.committed.is_set(), "the publisher never got through afterwards"


class TestLockOrderHolds:
    def test_publishers_and_a_cutover_do_not_deadlock(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """The whole point of having one documented order.

        Source publication, then the search writer barrier, then rows. Every
        caller takes them in that order or takes only a prefix of it, so no
        cycle can form. This drives all three concurrently and requires them
        all to finish - a deadlock shows up as a thread that never returns.
        """
        db.rollback()
        publishers = [_Publisher(session_factory, chr(0x67 + i) * 32) for i in range(3)]
        outcomes: list[Any] = []
        errors: list[Exception] = []

        def rebuild() -> None:
            try:
                outcomes.append(
                    GenerationBuilder(session_factory, backend, engine=schema_engine).build()
                )
            except Exception as exc:  # noqa: BLE001 - reported so the test can see it
                errors.append(exc)

        def refresh() -> None:
            try:
                SearchIndexService(session_factory, backend, engine=schema_engine).refresh()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        workers = [threading.Thread(target=rebuild, daemon=True) for _ in range(2)]
        workers += [threading.Thread(target=refresh, daemon=True) for _ in range(2)]
        for thread in publishers + workers:
            thread.start()
        for thread in publishers + workers:
            thread.join(timeout=90.0)
            assert not thread.is_alive(), "a participant never finished: suspected deadlock"

        assert all(publisher.committed.is_set() for publisher in publishers)
        assert not errors, errors


class TestEveryAuthoritativePublisherParticipates:
    """Structural guards.

    The behavioural tests above prove the barrier works. These prove it is
    actually reached from the three places that publish authoritative state -
    a barrier nothing calls is the easiest thing in the world to write.
    """

    @staticmethod
    def _calls(function: Any) -> set[str]:
        tree = ast.parse(inspect.getsource(function).lstrip())
        return {
            node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }

    def test_the_incremental_servicenow_page_joins_it(self) -> None:
        from app.services.sync.servicenow_sync import ServiceNowSyncService

        assert "join_source_publication" in self._calls(ServiceNowSyncService._process_page)

    def test_the_initial_servicenow_import_joins_it(self) -> None:
        from app.services.servicenow.importer import InitialServiceNowImporter

        assert "join_source_publication" in self._calls(InitialServiceNowImporter._write_page)

    def test_every_whatsapp_projection_write_path_joins_it(self) -> None:
        """**Both** of them, which is stricter than it was.

        `run` used to do the writing itself, so one assertion covered it. A run
        is now either an append - the ordinary path, which extends the tail
        conversation and inserts the new ones - or a rebuild, which recomputes
        the whole corpus. Both write authoritative projection state, so both
        have to be inside the barrier, and a guard that still only looked at
        `run` would pass while the path that actually runs every day escaped it.
        """
        from app.services.whatsapp_correlation.service import WhatsAppCorrelationService

        for path in (WhatsAppCorrelationService._append, WhatsAppCorrelationService._rebuild):
            assert "join_source_publication" in self._calls(path), path.__name__

    def test_it_is_taken_before_the_first_write_not_after(self) -> None:
        """Order inside the transaction, not merely presence.

        Joining after the writes would leave them outside the barrier for the
        part that matters - a cutover could still take its proof between the
        first write and the join.

        Each path is checked against its own first authoritative write: the
        rebuild's is `delete_grouping`, and the append's is
        `extend_conversation` (or `insert_conversation` when the delta starts a
        new conversation rather than continuing one).
        """
        from app.services.whatsapp_correlation.service import WhatsAppCorrelationService

        rebuild = inspect.getsource(WhatsAppCorrelationService._rebuild)
        assert rebuild.index("join_source_publication") < rebuild.index("delete_grouping")

        append = inspect.getsource(WhatsAppCorrelationService._append)
        assert append.index("join_source_publication") < append.index("extend_conversation")
        assert append.index("join_source_publication") < append.index("insert_conversation")

    def test_the_boundary_moves_inside_the_barrier_too(self) -> None:
        """Publishing is an authoritative write, and the loudest one.

        The published boundary is what every reader resolves, so a cutover that
        took its proof between the groups committing and the boundary moving
        would see a projection nobody could reach yet.
        """
        from app.services.whatsapp_correlation.service import WhatsAppCorrelationService

        assert "publish" in self._calls(WhatsAppCorrelationService.run)


class TestPhase05CommitStaysAuthoritative:
    def test_the_barrier_is_not_held_across_derived_work(self) -> None:
        """It must be released by the source commit, before indexing begins.

        Holding it across the Phase 07 or Phase 10 hooks would make an
        authoritative ServiceNow commit wait on a model call, which is the
        dependency this codebase exists to refuse. The hooks are called after
        the ``with`` block that commits, and this pins that ordering.
        """
        from app.services.sync.servicenow_sync import ServiceNowSyncService

        source = inspect.getsource(ServiceNowSyncService._process_page)
        assert source.index("join_source_publication") < source.index("session.commit()")
        assert source.index("session.commit()") < source.index("self._classify_changes(")
        assert source.index("session.commit()") < source.index("self._refresh_search_index(")


class TestDocumentsSurviveTheRace:
    def test_no_document_is_written_into_a_generation_that_is_not_active(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        indexed: tuple[int, ChangeRequest],
    ) -> None:
        """After a rebuild, the retired generation must have gained nothing.

        A refresh running across a cutover resolves the old generation, embeds,
        and arrives to publish. If it wrote, the work would sit where nothing
        reads it while the record stayed missing from the generation actually
        answering queries.
        """
        old_generation_id = indexed[0]
        with session_factory() as session:
            before = len(documents_of(session, old_generation_id))

        add_change(db, "k" * 32, number="CHG0009200", title="Arrives during the cutover")
        db.commit()

        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert outcome.activated
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

        with session_factory() as session:
            after = documents_of(session, old_generation_id)
            statuses = {document.status for document in after}
        assert len(after) == before, "a superseded generation gained a document"
        assert repository.DOC_PENDING not in statuses, (
            "a pending row was left in a superseded generation"
        )


def _current_projection(session: Session) -> tuple[set[str], set[str]]:
    """The conversation keys and group ids Phase 09 would select right now."""
    boundary = capture_boundary(session).whatsapp
    assert boundary is not None
    rows = session.execute(
        select(ConversationGroup).where(
            ConversationGroup.source_import_id == boundary.source_import_id
        )
    ).scalars()
    keys, ids = set(), set()
    for row in rows:
        keys.add(row.extra["conversation_key"])
        ids.add(str(row.id))
    return keys, ids


class TestTheCutoverFinalisesAgainstTheCurrentProjection:
    """The boundary a build starts with is not the boundary it may activate on.

    A build takes as long as it takes, and Phase 09 replaces its projection
    wholesale - the conversation groups are deleted and rewritten with new ids.
    A generation proven against the projection that existed when the build
    began can therefore activate holding content that cites rows Phase 09 has
    already deleted, with the real projection owed to some later
    reconciliation. Nothing in the old flow noticed: completeness only asked
    what was *missing*, and against a replaced projection nothing is missing -
    there is simply too much.

    So the authority for the final proof is the boundary read while the
    exclusive source-publication barrier is held, and these tests drive the
    real ``build()`` to prove it.
    """

    @staticmethod
    def _cutting_over(coordinator: CutoverCoordinator, publish) -> CutoverCoordinator:
        """Publish a new projection immediately before the barriers are taken.

        The window the finding is about: the build has finished, the boundary
        it captured is about to be used, and the exclusive barrier has not been
        acquired yet. A projection committed here is committed *before* Phase
        10 owns the barrier, so it must end up in the generation being
        activated.
        """
        original = coordinator.guard
        fired: list[int] = []

        @contextmanager
        def guard():  # type: ignore[no-untyped-def]
            if not fired:
                fired.append(1)
                publish()
            with original() as authority:
                yield authority

        coordinator.guard = guard  # type: ignore[method-assign]
        coordinator.fired = fired  # type: ignore[attr-defined]
        return coordinator

    def test_a_projection_committed_before_the_barrier_is_in_the_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario A, through the real cutover.

        Not ``capture_boundary()`` called by hand after B - that would prove
        nothing about the production path. The build runs, B lands in the
        window, and the cutover has to notice on its own.
        """
        add_whatsapp_projection(db, identifier_suffix="proj-a", bodies=["first projection body"])
        db.commit()

        def publish_b() -> None:
            with session_factory() as session:
                add_whatsapp_projection(
                    session,
                    identifier_suffix="proj-b",
                    bodies=["second projection body"],
                    supersede=True,
                )
                session.commit()

        coordinator = self._cutting_over(CutoverCoordinator(schema_engine), publish_b)
        outcome = GenerationBuilder(session_factory, backend, coordinator=coordinator).build()

        assert coordinator.fired, "the test must have published B before the barrier"
        assert outcome.activated
        assert outcome.generation_id is not None

        with session_factory() as session:
            keys, group_ids = _current_projection(session)
            documents = [
                row
                for row in documents_of(session, outcome.generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            ]
            identities = {row.source_identity for row in documents}
            references = {row.source_reference for row in documents}

            generation = repository.get_generation(session, outcome.generation_id)
            boundary = capture_boundary(session)
            report = verify_completeness(session, generation, boundary)

        assert identities == keys, "the activated generation does not hold the current projection"
        assert references <= group_ids, (
            "a current document still cites a conversation group Phase 09 deleted"
        )
        assert report.is_complete, "completeness does not hold against the current projection"
        assert report.orphaned == 0
        assert generation.source_boundary["whatsapp"]["source_import_id"] == (
            boundary.whatsapp.source_import_id
        ), "the generation records a boundary it was not finalised against"

        # And the searchable content is B's, not A's.
        results = retrieval.search(session_factory, backend, "second projection body", limit=10)
        assert any("second projection" in result.content for result in results)
        assert not any("first projection" in result.content for result in results)

    def test_a_projection_that_moves_twice_still_ends_on_the_last_one(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario D. The bounded loop has to converge, not merely try once."""
        add_whatsapp_projection(db, identifier_suffix="multi-a", bodies=["projection one"])
        db.commit()

        published: list[str] = []

        def publish_next() -> None:
            suffix = f"multi-{len(published) + 1}"
            published.append(suffix)
            with session_factory() as session:
                add_whatsapp_projection(
                    session,
                    identifier_suffix=suffix,
                    bodies=[f"projection {suffix}"],
                    supersede=True,
                )
                session.commit()

        coordinator = CutoverCoordinator(schema_engine)
        original = coordinator.guard

        @contextmanager
        def guard():  # type: ignore[no-untyped-def]
            # Moves on the first two approaches, settles on the third.
            if len(published) < 2:
                publish_next()
            with original() as authority:
                yield authority

        coordinator.guard = guard  # type: ignore[method-assign]
        outcome = GenerationBuilder(session_factory, backend, coordinator=coordinator).build()

        assert len(published) == 2
        assert outcome.activated

        with session_factory() as session:
            keys, _ = _current_projection(session)
            identities = {
                row.source_identity
                for row in documents_of(session, outcome.generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            }
        assert identities == keys

    def test_a_projection_that_never_settles_fails_rather_than_activating(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Bounded, and the bound is a refusal rather than a stale activation.

        A deployment republishing its projection continuously must not be able
        to hold every authoritative publisher behind a cutover forever, and must
        not be quietly activated against whichever projection it happened to
        stop on.
        """
        add_whatsapp_projection(db, identifier_suffix="churn-0", bodies=["churn"])
        db.commit()

        counter = itertools.count(1)
        coordinator = CutoverCoordinator(schema_engine)
        original = coordinator.guard

        @contextmanager
        def guard():  # type: ignore[no-untyped-def]
            with session_factory() as session:
                add_whatsapp_projection(
                    session,
                    identifier_suffix=f"churn-{next(counter)}",
                    bodies=["churn"],
                    supersede=True,
                )
                session.commit()
            with original() as authority:
                yield authority

        coordinator.guard = guard  # type: ignore[method-assign]
        outcome = GenerationBuilder(session_factory, backend, coordinator=coordinator).build()

        assert not outcome.activated
        assert outcome.failure_reason == FAILURE_BOUNDARY_UNSETTLED
        with session_factory() as session:
            assert repository.active_generation(session) is None

    def test_a_projection_published_after_activation_is_owed_to_the_new_generation(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Scenario C. The other side of the barrier, and it must be discoverable.

        A projection published after the cutover released cannot be in the
        generation - it did not exist. What matters is that the system knows it
        is owed, deterministically, rather than the gap being invisible.
        """
        add_whatsapp_projection(db, identifier_suffix="after-a", bodies=["before the cutover"])
        db.commit()

        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert outcome.activated

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="after-b", bodies=["after the cutover"]
        )
        db.commit()

        with session_factory() as session:
            generation = repository.get_generation(session, outcome.generation_id)
            report = verify_completeness(session, generation, capture_boundary(session))
        assert not report.is_complete, "the new projection is not reported as owed"

        SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        with session_factory() as session:
            generation = repository.get_generation(session, outcome.generation_id)
            report = verify_completeness(session, generation, capture_boundary(session))
            identities = {
                row.source_identity
                for row in documents_of(session, outcome.generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            }
            keys, _ = _current_projection(session)
        assert report.is_complete
        assert identities == keys


class TestCompletenessIsTwoSided:
    """Nothing owed *and* nothing obsolete. Either half alone certifies a lie.

    The forward half asks whether every eligible record has a current
    representation. Against a replaced Phase 09 projection it passes trivially -
    nothing is missing, there is simply too much - so a generation can hold both
    projections at once and cite conversation groups Phase 09 has already
    deleted while reporting itself complete.

    The intermediate state these tests use is not contrived. Forward
    reconciliation is deliberately incapable of removing anything, so
    "B is represented, A has not been retired yet" is exactly what the system
    looks like between the two halves of a convergence.
    """

    @staticmethod
    def _forward_only(
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Index whatever is eligible now, retiring nothing."""
        SearchIndexService(session_factory, backend, engine=schema_engine).refresh()

    @staticmethod
    def _report(session_factory: sessionmaker[Session], generation_id: int):  # type: ignore[no-untyped-def]
        with session_factory() as session:
            generation = repository.get_generation(session, generation_id)
            return verify_completeness(session, generation, capture_boundary(session))

    def test_a_replaced_projection_blocks_completeness_until_it_is_retired(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Both sides of the transition, in one test.

        Asserting ``orphaned > 0`` as well as ``is_complete is False`` on
        purpose: without the first assertion the test would also pass if
        reverse reconciliation had already run and there were simply nothing
        left to be incomplete about.
        """
        add_whatsapp_projection(db, identifier_suffix="ts-a", bodies=["only in projection A"])
        db.commit()
        first = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert first.activated
        generation_id = first.generation_id

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="ts-b", bodies=["only in projection B"]
        )
        db.commit()
        self._forward_only(session_factory, backend, schema_engine)

        report = self._report(session_factory, generation_id)
        assert report.missing_total == 0, "the forward half must already be satisfied"
        assert report.orphaned > 0, "the replaced projection was not counted as obsolete"
        assert report.is_complete is False

        SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        with session_factory() as session:
            current = {
                row.source_identity
                for row in documents_of(session, generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            }
            keys, _ = _current_projection(session)
        assert current == keys, "A was not retired, or B was not indexed"

        settled = self._report(session_factory, generation_id)
        assert settled.orphaned == 0
        assert settled.is_complete is True

    def test_an_emptied_projection_makes_everything_it_held_obsolete(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The edge case where the eligible set becomes empty.

        Phase 09 deletes a grouping wholesale before rewriting it, so a
        projection with no conversations is a state the product really reaches.
        Every WhatsApp representation is then obsolete, and none of them is
        *missing* anything - the forward half has nothing left to ask about.
        """
        add_whatsapp_projection(db, identifier_suffix="empty-a", bodies=["will be emptied"])
        db.commit()
        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        db.rollback()
        db.execute(delete(ConversationGroup))
        db.commit()

        report = self._report(session_factory, generation_id)
        assert report.missing_total == 0
        assert report.orphaned > 0
        assert report.is_complete is False

        SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        settled = self._report(session_factory, generation_id)
        assert settled.orphaned == 0
        assert settled.is_complete is True
        with session_factory() as session:
            assert not [
                row
                for row in documents_of(session, generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            ]

    def test_identical_text_under_a_new_projection_is_still_obsolete(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Same semantic hash is not the same current identity.

        The replacement conversation says exactly what the old one said, so the
        vectors would be byte-identical. It is still a different conversation
        key belonging to a different import, and the old identity is still
        obsolete - completeness must not be talked out of that by the text
        happening to match.
        """
        add_whatsapp_projection(db, identifier_suffix="same-a", bodies=["identical body text"])
        db.commit()
        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="same-b", bodies=["identical body text"]
        )
        db.commit()
        self._forward_only(session_factory, backend, schema_engine)

        report = self._report(session_factory, generation_id)
        assert report.missing_total == 0
        assert report.orphaned > 0, "an obsolete identity was excused by matching text"
        assert report.is_complete is False


class TestActivationRefusesObsoleteContent:
    """Every path that can put a generation live has to prove both halves.

    Convergence is disabled in these tests so the gate itself is what is under
    test. With it enabled the cutover retires the old projection and proceeds -
    which is the behaviour the last two tests check.
    """

    @staticmethod
    def _without_reverse(monkeypatch: pytest.MonkeyPatch) -> None:
        from app.services.search import generations as module

        original = module.reconcile

        def forward_only(*args, **kwargs):  # type: ignore[no-untyped-def]
            kwargs["reverse"] = False
            return original(*args, **kwargs)

        monkeypatch.setattr(module, "reconcile", forward_only)

    def test_a_build_does_not_activate_while_obsolete_content_remains(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        add_whatsapp_projection(db, identifier_suffix="act-a", bodies=["projection A"])
        db.commit()
        first = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert first.activated

        # The candidate is built against A; B replaces it mid-flight, and
        # convergence cannot retire A.
        replaced: list[int] = []

        class ReplacingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                answer = super().embed(texts)
                if not replaced:
                    replaced.append(1)
                    with session_factory() as session:
                        add_whatsapp_projection(
                            session,
                            identifier_suffix="act-b",
                            bodies=["projection B"],
                            supersede=True,
                        )
                        session.commit()
                return answer

        self._without_reverse(monkeypatch)
        outcome = GenerationBuilder(
            session_factory, ReplacingBackend(model_id=backend.model_id), engine=schema_engine
        ).build()

        assert replaced, "the test must have replaced the projection mid-build"
        assert not outcome.activated, "a generation holding a replaced projection went live"
        # Refused by the **completeness gate**, and that is a change worth
        # naming. It used to be the convergence loop: the cutover kept finding
        # obsolete content, released to converge, and could not clear it because
        # retirement is disabled here - so the build eventually gave up with
        # `boundary_never_settled`, which says "I tried repeatedly" rather than
        # what was wrong.
        #
        # The published projection is a stored boundary now, so the gate can ask
        # the question directly: this generation was built against A, the current
        # projection is B, and the generation does not cover it. That is
        # `boundary_not_covered`, and it fires earlier and says more.
        #
        # Both gates are still real, and convergence still succeeds where it can
        # - `test_a_projection_that_moves_twice_still_ends_on_the_last_one` is
        # exactly that case. What this test pins is the refusal, asserted above.
        assert outcome.failure_reason == FAILURE_INCOMPLETE

        with session_factory() as session:
            active = repository.active_generation(session)
        assert active is not None
        assert active.id == first.generation_id, "the previous generation stopped answering"

    def test_a_promotion_retires_the_old_projection_before_activating(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """A candidate can be forward-complete and still not fit to promote."""
        add_whatsapp_projection(db, identifier_suffix="prom-a", bodies=["projection A"])
        db.commit()
        candidate = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert candidate.activated
        later = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert later.activated

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="prom-b", bodies=["projection B"]
        )
        db.commit()

        outcome = GenerationBuilder(session_factory, backend, engine=schema_engine).promote(
            candidate.generation_id
        )

        assert outcome.activated, "promotion refused instead of converging"
        assert outcome.completeness is not None
        assert outcome.completeness.orphaned == 0

        with session_factory() as session:
            current = {
                row.source_identity
                for row in documents_of(session, candidate.generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            }
            keys, _ = _current_projection(session)
        assert current == keys, "a promoted generation still holds the replaced projection"

    def test_a_rollback_retires_the_old_projection_before_activating(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """An old vector space may come back. Old content may not."""
        add_whatsapp_projection(db, identifier_suffix="roll-a", bodies=["projection A"])
        db.commit()
        first = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert first.activated
        second = GenerationBuilder(session_factory, backend, engine=schema_engine).build()
        assert second.activated

        add_whatsapp_projection(
            db, supersede=True, identifier_suffix="roll-b", bodies=["projection B"]
        )
        db.commit()

        rolled = GenerationBuilder(session_factory, backend, engine=schema_engine).roll_back()
        assert rolled is not None
        assert rolled.activated
        assert rolled.generation_id == first.generation_id
        assert rolled.completeness is not None
        assert rolled.completeness.orphaned == 0

        with session_factory() as session:
            current = {
                row.source_identity
                for row in documents_of(session, first.generation_id)
                if row.source_kind == SOURCE_WHATSAPP and row.status == repository.DOC_CURRENT
            }
            keys, _ = _current_projection(session)
        assert current == keys, "the rollback brought back a replaced projection"
