"""Phase 07 changes the searchable text without ServiceNow noticing.

A change document contains its accepted change type, so the searchable text
depends on a CloudVision-derived field as well as on ServiceNow's own columns.
Phase 07 can accept a new classification at any time - an operator running the
CLI with ``--force``, a backfill, a reclassification after a model swap - and
when it does, ``change_request.sys_updated_on`` does not move. It must not:
that column is ServiceNow's statement about ServiceNow, and Phase 07 writes
derived state.

Which left a real product defect. Phase 10 discovered candidates by comparing
``sys_updated_on``, so a legitimate reclassification produced a database saying
Migration and an index still answering Maintenance, with nothing scheduled to
notice - not the next reconciliation, not the next rebuild, not ever.

The correction gives that input its own freshness signal: the id of the current
accepted classification row. These tests drive the real product flow - commit a
classification the way Phase 07 commits one, then run Phase 10 the way a
schedule runs it - rather than editing Phase 10's own metadata to simulate the
result.

The separation being tested throughout:

    candidate freshness  decides what must be re-examined
    document hash        decides what must be re-embedded
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models.change_analysis import ChangeClassification
from app.models.search import SearchDocument
from app.models.servicenow import ChangeRequest
from app.services.change_classification.repository import accept_classification
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import STATUS_ACCEPTED, ClassificationAttempt
from app.services.search import repository, retrieval
from app.services.search.builders import CLASSIFICATION_REVISION_KEY
from app.services.search.documents import SearchableDocument
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from app.services.search.generations import GenerationBuilder, verify_completeness
from app.services.search.service import SearchIndexService
from app.services.search.sources import capture_boundary
from tests.schema.search.conftest import (
    NOW,
    add_change,
    builder,
    chunk_texts,
    documents_of,
)

pytestmark = pytest.mark.integration


def classify(
    session_factory: sessionmaker[Session],
    sys_id: str,
    change_type: ChangeType,
    *,
    classifier_version: str = "classifier-v1",
) -> int:
    """Commit an accepted classification exactly as Phase 07 does.

    Through ``accept_classification``, so the mirror column, the history row
    and the ``is_current`` flag move together in one transaction - the same
    write a real run performs. Returns the revision id it created.
    """
    attempt = ClassificationAttempt(
        change_sys_id=sys_id,
        status=STATUS_ACCEPTED,
        input_fingerprint="fingerprint-for-this-text",
        change_type=change_type,
        confidence=Decimal("0.95"),
        reason="deterministic test attempt",
        model_id="fake-classifier",
        classifier_version=classifier_version,
        prompt_version="prompt-v1",
    )
    with session_factory() as session:
        row = accept_classification(session, attempt)
        session.commit()
        return row.id


def indexed_revision(session: Session, generation_id: int, sys_id: str) -> int | None:
    document = session.execute(
        select(SearchDocument).where(
            SearchDocument.generation_id == generation_id,
            SearchDocument.source_identity == sys_id,
        )
    ).scalar_one()
    return (document.extra or {}).get(CLASSIFICATION_REVISION_KEY)


def source_version(session: Session, sys_id: str):  # type: ignore[no-untyped-def]
    return session.get(ChangeRequest, sys_id).sys_updated_on


class TestAReclassificationBecomesOwedWork:
    def test_the_full_cross_phase_flow(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The defect, end to end, with no Phase 10 hook anywhere in it.

        Phase 07 commits. Nothing tells Phase 10. The scheduled reconciliation
        has to find it on its own, re-embed once because the text really did
        change, and then settle.
        """
        sys_id = "c" * 32
        add_change(db, sys_id, number="CHG0010001", title="Move the payments database")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        db.rollback()
        stored = chunk_texts(db, documents_of(db, generation_id)[0].id)[0]
        assert ChangeType.MAINTENANCE.key in stored
        before_version = source_version(db, sys_id)

        # -- Phase 07 accepts a different label, and only that ---------------
        revision = classify(session_factory, sys_id, ChangeType.MIGRATION)

        db.rollback()
        assert source_version(db, sys_id) == before_version, (
            "the correction must not move ServiceNow's own freshness column"
        )
        assert db.get(ChangeRequest, sys_id).change_type_db == "migration"

        # -- no hook runs; only the schedule -------------------------------
        service = SearchIndexService(session_factory, backend, engine=schema_engine)
        first = service.reconcile()

        assert first.counters.replaced == 1, "the reclassification was not discovered as owed work"
        assert first.counters.embedded == 1, "exactly one semantic replacement was expected"

        db.rollback()
        document = documents_of(db, generation_id)[0]
        assert ChangeType.MIGRATION.key in chunk_texts(db, document.id)[0]
        assert ChangeType.MAINTENANCE.key not in chunk_texts(db, document.id)[0]

        with session_factory() as session:
            assert indexed_revision(session, generation_id, sys_id) == revision

        results = retrieval.search(session_factory, backend, "migration", limit=5)
        assert results
        assert any(ChangeType.MIGRATION.key in result.content for result in results)

        # -- and it settles ------------------------------------------------
        second = service.reconcile()
        assert second.counters.embedded == 0, "a settled index re-embedded on the next pass"
        assert second.counters.replaced == 0

    def test_a_same_label_reclassification_touches_rather_than_re_embeds(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Candidate discovery and the embedding decision are separate questions.

        Re-running the classifier under a new classifier version produces a new
        accepted revision and the same label, so the searchable text is
        byte-identical. The record must still be re-examined - the freshness
        signal moved - and must still cost nothing, because the hash did not.
        """
        sys_id = "d" * 32
        add_change(db, sys_id, number="CHG0010002", title="Rotate the gateway certificate")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE, classifier_version="v1")

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        generation_id = outcome.generation_id
        db.rollback()
        before = chunk_texts(db, documents_of(db, generation_id)[0].id)

        revision = classify(
            session_factory, sys_id, ChangeType.MAINTENANCE, classifier_version="v2"
        )

        service = SearchIndexService(session_factory, backend, engine=schema_engine)
        counters = service.reconcile().counters

        assert counters.touched == 1, "the new revision was not noticed at all"
        assert counters.embedded == 0, "an identical document was re-embedded"
        assert counters.replaced == 0

        db.rollback()
        assert chunk_texts(db, documents_of(db, generation_id)[0].id) == before
        with session_factory() as session:
            assert indexed_revision(session, generation_id, sys_id) == revision

        # Settled: the touch is what stops it being re-examined forever.
        assert service.reconcile().counters.touched == 0

    def test_a_rejected_classification_does_not_disturb_the_index(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """A failed attempt is not a semantic change.

        Phase 07 records every attempt, accepted or not, so that "the gateway
        was unreachable three times" is visible. Only an *accepted* one becomes
        current, so a transport failure must leave a perfectly good embedding
        exactly where it is.
        """
        sys_id = "e" * 32
        add_change(db, sys_id, number="CHG0010003", title="Decommission the old cluster")
        db.commit()
        revision = classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        # A rejected attempt, recorded the way Phase 07 records one.
        from app.services.change_classification.repository import record_attempt

        with session_factory() as session:
            record_attempt(
                session,
                ClassificationAttempt(
                    change_sys_id=sys_id,
                    status="model_unavailable",
                    input_fingerprint="fingerprint-for-this-text",
                    failure_reason="timeout",
                    model_id="fake-classifier",
                ),
            )
            session.commit()

        service = SearchIndexService(session_factory, backend, engine=schema_engine)
        counters = service.reconcile().counters

        assert counters.embedded == 0
        assert counters.touched == 0
        db.rollback()
        stored = chunk_texts(db, documents_of(db, generation_id)[0].id)[0]
        assert ChangeType.MAINTENANCE.key in stored
        with session_factory() as session:
            assert indexed_revision(session, generation_id, sys_id) == revision


class TestTheOtherThreeMirrorsAreUnaffected:
    def test_only_change_request_gains_a_classification_dependency(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
    ) -> None:
        """Incident, problem and request item have no derived semantic input.

        Joining Phase 07 onto them would be work with no question behind it, so
        their documents carry no revision at all - which compares equal to
        itself and produces no candidates.
        """
        from tests.schema.search.conftest import add_incident

        add_incident(db, "f" * 32, number="INC0010001")
        db.commit()
        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        with session_factory() as session:
            documents = documents_of(session, outcome.generation_id)
            incident = next(row for row in documents if row.source_table == "incident")
            assert CLASSIFICATION_REVISION_KEY not in (incident.extra or {})


class TestAStaleWorkerCannotRegressTheClassification:
    def test_an_older_classification_cannot_overwrite_a_newer_one(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
        request: pytest.FixtureRequest,
    ) -> None:
        """The publication guard, in the component the timestamp cannot see.

        Worker A builds from revision 1 and starts embedding. Revision 2 is
        accepted and published while A is still working. A then arrives.

        On ``sys_updated_on`` alone the two compare *equal* - Phase 07 never
        touched it - so the ordering rule would let the slower worker through
        and the index would silently go back to the older label. The guard has
        to compare the classification component too.
        """
        sys_id = "g" * 32
        add_change(db, sys_id, number="CHG0010004", title="Upgrade the load balancers")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        overtaken: list[int] = []

        class OvertakenBackend(DeterministicFakeEmbeddingBackend):
            """Worker A: a newer classification lands while it is embedding."""

            def embed(self, texts):  # type: ignore[no-untyped-def]
                answer = super().embed(texts)
                if not overtaken:
                    overtaken.append(1)
                    classify(session_factory, sys_id, ChangeType.DECOMMISSIONING)
                    SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()
                return answer

        # Worker A is building from UPGRADE; while it embeds, DECOMMISSIONING
        # is accepted and indexed by a second worker.
        classify(session_factory, sys_id, ChangeType.UPGRADE)
        slow = OvertakenBackend(model_id=backend.model_id)
        SearchIndexService(session_factory, slow, engine=schema_engine).reconcile()

        assert overtaken, "the test must have been overtaken mid-embed"

        db.rollback()
        text = chunk_texts(db, documents_of(db, generation_id)[0].id)[0]
        assert ChangeType.DECOMMISSIONING.key in text, "the newer classification did not survive"
        assert ChangeType.UPGRADE.key not in text, "a stale worker regressed the classification"

        with session_factory() as session:
            current = session.execute(
                select(ChangeClassification.id).where(
                    ChangeClassification.change_sys_id == sys_id,
                    ChangeClassification.is_current,
                )
            ).scalar_one()
            assert indexed_revision(session, generation_id, sys_id) == current


class TestTheTwoFreshnessComponentsAreIndependent:
    """Each component must hold on its own, not only when they agree.

    A touch has to advance something and regress nothing, and with two
    components those are different questions. The mixed case is the one that
    only one of the two guards can catch: an older ServiceNow snapshot carrying
    a newer classification *has* advanced something, so the "did anything move"
    half lets it through and only the "is anything older" half stops it.
    """

    def test_a_newer_classification_cannot_carry_an_older_source_version_in(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        from datetime import timedelta

        from app.services.search import authority
        from app.services.search.sources import load_servicenow_documents

        sys_id = "k" * 32
        row = add_change(db, sys_id, number="CHG0010008", title="Patch the ingress nodes")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated
        generation_id = outcome.generation_id

        # The mirror moves forward and is indexed, so the stored representation
        # carries the later timestamp.
        row.sys_updated_on = NOW + timedelta(hours=5)
        db.commit()
        SearchIndexService(session_factory, backend, engine=schema_engine).reconcile()

        # A worker that read the mirror *before* that update, and the
        # classification *after* it: newer revision, older source version.
        revision = classify(
            session_factory, sys_id, ChangeType.MAINTENANCE, classifier_version="v9"
        )
        with session_factory() as session:
            document = load_servicenow_documents(session, "change_request", [sys_id])[0]
        stale = SearchableDocument(
            source_kind=document.source_kind,
            source_table=document.source_table,
            source_identity=document.source_identity,
            source_reference=document.source_reference,
            source_version=NOW,
            document_version=document.document_version,
            text=document.text,
            metadata=document.metadata,
        )
        assert stale.metadata[CLASSIFICATION_REVISION_KEY] == revision

        with session_factory() as session:
            stored = documents_of(session, generation_id)[0]
            applied = repository.touch_document(
                session,
                stored.id,
                stale,
                expected_hash=stored.document_hash,
                authority=authority.ORDINARY,
            )
            session.commit()

        assert not applied, "a touch dragged the source version backwards"
        with session_factory() as session:
            after = documents_of(session, generation_id)[0]
        assert after.source_version == NOW + timedelta(hours=5)

    def test_only_an_accepted_classification_counts_as_the_current_revision(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The status filter, exercised where the repository cannot produce it.

        Phase 07 never flags a rejected attempt current - that is why a failed
        run cannot disturb the index. The revision subquery does not rely on
        that being true elsewhere: it asks for an accepted row. Written
        directly, because production has no path that produces this, which is
        exactly what makes it the backstop rather than a duplicate.
        """
        sys_id = "m" * 32
        add_change(db, sys_id, number="CHG0010009", title="Retire the staging cluster")
        db.commit()
        accepted = classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        with session_factory() as session:
            session.execute(
                update(ChangeClassification)
                .where(ChangeClassification.id == accepted)
                .values(is_current=False)
            )
            session.add(
                ChangeClassification(
                    change_sys_id=sys_id,
                    classification_type="change_type",
                    classification_value=None,
                    status="model_unavailable",
                    failure_reason="timeout",
                    is_current=True,
                )
            )
            session.commit()

        counters = (
            SearchIndexService(session_factory, backend, engine=schema_engine).reconcile().counters
        )
        assert counters.embedded == 0, "a rejected attempt was treated as a new revision"
        assert counters.touched == 0

        with session_factory() as session:
            assert indexed_revision(session, outcome.generation_id, sys_id) == accepted


class TestGenerationsUseTheSameFreshnessDefinition:
    def test_completeness_fails_while_a_reclassification_is_outstanding(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """A generation is not complete merely because ServiceNow stood still.

        Completeness reuses the candidate query rather than reimplementing a
        weaker one, so a generation holding Maintenance while the database says
        Migration owes work - and says so.
        """
        sys_id = "h" * 32
        add_change(db, sys_id, number="CHG0010005", title="Migrate the reporting database")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        outcome = builder(session_factory, backend).build()
        assert outcome.activated

        with session_factory() as session:
            generation = repository.get_generation(session, outcome.generation_id)
            assert verify_completeness(session, generation, capture_boundary(session)).is_complete

        classify(session_factory, sys_id, ChangeType.MIGRATION)

        with session_factory() as session:
            generation = repository.get_generation(session, outcome.generation_id)
            report = verify_completeness(session, generation, capture_boundary(session))
        assert not report.is_complete, (
            "completeness passed for a generation holding a superseded classification"
        )

    def test_a_build_activates_only_after_absorbing_a_mid_build_reclassification(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """A long build must not activate against the classification it started with.

        The candidate generation indexes Maintenance, Phase 07 accepts Migration
        while the build is still running, and ServiceNow never moves. The
        generation that goes live has to hold Migration.
        """
        sys_id = "i" * 32
        add_change(db, sys_id, number="CHG0010006", title="Migrate the object store")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        reclassified: list[int] = []

        class ReclassifyingBackend(DeterministicFakeEmbeddingBackend):
            def embed(self, texts):  # type: ignore[no-untyped-def]
                answer = super().embed(texts)
                if not reclassified:
                    reclassified.append(1)
                    classify(session_factory, sys_id, ChangeType.MIGRATION)
                return answer

        cutting = ReclassifyingBackend(model_id=backend.model_id)
        outcome = GenerationBuilder(session_factory, cutting, engine=schema_engine).build()

        assert reclassified, "the test must have reclassified during the build"
        assert outcome.activated, "the build refused to activate at all"

        db.rollback()
        text = chunk_texts(db, documents_of(db, outcome.generation_id)[0].id)[0]
        assert ChangeType.MIGRATION.key in text, (
            "the activated generation holds a superseded classification"
        )

    def test_a_rollback_catches_the_candidate_up_to_the_current_classification(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Rolling back returns an old vector space, never old content.

        The superseded generation was built when the label was Maintenance. By
        the time anyone wants it back the database says Migration, and
        ServiceNow's timestamp is unchanged - so only the classification signal
        can tell the catch-up there is anything to do.
        """
        sys_id = "j" * 32
        add_change(db, sys_id, number="CHG0010007", title="Migrate the search cluster")
        db.commit()
        classify(session_factory, sys_id, ChangeType.MAINTENANCE)

        first = builder(session_factory, backend).build()
        assert first.activated
        second = builder(session_factory, backend).build()
        assert second.activated

        classify(session_factory, sys_id, ChangeType.MIGRATION)

        rolled = GenerationBuilder(session_factory, backend, engine=schema_engine).roll_back()
        assert rolled is not None
        assert rolled.activated
        assert rolled.generation_id == first.generation_id

        db.rollback()
        text = chunk_texts(db, documents_of(db, first.generation_id)[0].id)[0]
        assert ChangeType.MIGRATION.key in text, "the rollback brought back stale content"
        assert ChangeType.MAINTENANCE.key not in text
