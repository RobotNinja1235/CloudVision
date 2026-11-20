"""A classification decision outlives the model that made it (C01-C14).

The same text must get the same label whichever model runs, however the model is sampled and
whichever prompt version asks - and a replaced model must not flip labels that were already decided.
Real PostgreSQL; every model is a scripted stand-in and every call is counted.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.record_facts import RecordClassification
from app.models.record_taxonomy import TASK_PROBLEM_NATURE as PROBLEM_TASK
from app.services.change_classification.taxonomy import ChangeType
from app.services.classification_memory import (
    KEPT,
    REPLACED,
    STORED,
    TASK_CHANGE_TYPE,
    TASK_PROBLEM_NATURE,
    ClassificationMemory,
    content_key,
)
from app.services.record_facts import problem_nature
from app.services.record_facts.problem_nature import ProblemNatureService
from tests.schema import test_change_classification_postgres as _base
from tests.schema.test_change_classification_postgres import (
    SyncHarness,
    change_record,
    label_of,
    make_service,
    sys_id,
)
from tests.schema.test_record_facts import NOW, ScriptedModel, problem
from tests.services.change_classification.fakes import FixedLabelModel

pytestmark = pytest.mark.integration

#: The fixture of the classification suite, under its own name (a fixture is found by name).
classification_schema = _base.classification_schema


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            for statement in (
                "DELETE FROM classification_decisions",
                "DELETE FROM change_classifications",
                "DELETE FROM change_state_history",
                "DELETE FROM source_records",
                "DELETE FROM sync_state",
                "DELETE FROM change_request",
                "DELETE FROM sync_runs",
                "DELETE FROM record_classifications",
                "DELETE FROM problem",
            ):
                connection.execute(text(statement))

    empty()
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)
    empty()


@pytest.fixture
def memory(session_factory: sessionmaker[Session]) -> ClassificationMemory:
    return ClassificationMemory(session_factory)


class TestTheKeyAndThePrecedence:
    def test_c01_the_key_is_the_content_and_nothing_about_the_classifier(self) -> None:
        parts = [("short_description", "Upgrade PostgreSQL"), ("description", "to 16")]

        same = content_key(TASK_CHANGE_TYPE, parts)

        assert same == content_key(TASK_CHANGE_TYPE, list(parts))
        assert same != content_key(TASK_PROBLEM_NATURE, parts)
        assert same != content_key(
            TASK_CHANGE_TYPE,
            [("description", "Upgrade PostgreSQL"), ("short_description", "to 16")],
        )
        assert len(same) == 64

    def test_c02_a_model_never_replaces_an_earlier_decision_a_human_does(
        self, memory: ClassificationMemory
    ) -> None:
        key = content_key(TASK_CHANGE_TYPE, [("short_description", "x")])

        assert memory.remember(TASK_CHANGE_TYPE, key, "שדרוג") == STORED
        assert memory.remember(TASK_CHANGE_TYPE, key, "גריטה") == KEPT  # a model
        assert (
            memory.import_rows(
                [{"task": TASK_CHANGE_TYPE, "content_key": key, "label": "מיגרציה"}],
                source_note="old",
            )[REPLACED]
            == 1
        )
        assert memory.remember(TASK_CHANGE_TYPE, key, "גריטה") == KEPT
        assert memory.remember(TASK_CHANGE_TYPE, key, "תחזוקה", origin="human") == REPLACED
        found = memory.lookup_many(TASK_CHANGE_TYPE, [key], [t.key for t in ChangeType])
        assert found[key].label == "תחזוקה" and found[key].origin == "human"

    def test_c03_a_label_the_vocabulary_no_longer_has_is_not_used(
        self, memory: ClassificationMemory
    ) -> None:
        key = content_key(TASK_CHANGE_TYPE, [("short_description", "x")])
        memory.remember(TASK_CHANGE_TYPE, key, "retired label")

        assert memory.lookup_many(TASK_CHANGE_TYPE, [key], [t.key for t in ChangeType]) == {}

    def test_c04_an_import_counts_what_it_stored_kept_and_refused(
        self, memory: ClassificationMemory
    ) -> None:
        rows = [
            {"task": TASK_CHANGE_TYPE, "content_key": "k1", "label": "שדרוג", "confidence": "0.95"},
            {"task": TASK_CHANGE_TYPE, "content_key": "k1", "label": "גריטה"},
            {"task": TASK_CHANGE_TYPE, "label": "שדרוג"},
        ]

        counts = memory.import_rows(rows, source_note="previous installation")

        assert counts == {STORED: 1, KEPT: 1, REPLACED: 0, "rejected": 1}


class TestChanges:
    def test_c05_a_model_answer_is_remembered_and_a_replacement_model_repeats_it(
        self,
        session_factory: sessionmaker[Session],
        classification_schema: Any,
        db: Session,
        memory: ClassificationMemory,
    ) -> None:
        first = FixedLabelModel("שדרוג")
        SyncHarness(
            session_factory, classification_schema, make_service(first, memory=memory)
        ).push(change_record(seed="1", updated="2026-06-05 09:00:00"))
        assert label_of(db, "1") == "שדרוג" and first.calls == 1

        replacement = FixedLabelModel("גריטה")  # a different model, with other ideas
        SyncHarness(
            session_factory, classification_schema, make_service(replacement, memory=memory)
        ).push(change_record(seed="2", updated="2026-06-05 09:00:00"))

        assert label_of(db, "2") == "שדרוג"  # the same text got the same type
        assert replacement.calls == 0
        origin = db.execute(
            text(
                "SELECT model_name FROM change_classifications "
                "WHERE change_sys_id = :s AND is_current"
            ),
            {"s": sys_id("2")},
        ).scalar_one()
        assert origin.startswith("memory:model")

    def test_c06_changed_text_is_a_new_question_for_the_model(
        self,
        session_factory: sessionmaker[Session],
        classification_schema: Any,
        db: Session,
        memory: ClassificationMemory,
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(
            session_factory, classification_schema, make_service(model, memory=memory)
        )
        sync.push(change_record(seed="1", updated="2026-06-05 09:00:00"))
        other = FixedLabelModel("גריטה")
        SyncHarness(
            session_factory, classification_schema, make_service(other, memory=memory)
        ).push(
            change_record(
                seed="3",
                updated="2026-06-05 09:00:00",
                short_description="Decommission the old Mongo node",
            )
        )

        assert other.calls == 1 and label_of(db, "3") == "גריטה"

    def test_c07_an_imported_decision_decides_before_any_model_is_asked(
        self,
        session_factory: sessionmaker[Session],
        classification_schema: Any,
        db: Session,
        memory: ClassificationMemory,
    ) -> None:
        from app.services.change_classification.normalization import normalize_input
        from app.services.change_classification.types import ClassificationInput

        text_in = "Upgrade PostgreSQL from 15 to 16"
        key = content_key(
            TASK_CHANGE_TYPE,
            normalize_input(
                ClassificationInput(change_sys_id="x", short_description=text_in, description="")
            ).fields,
        )
        memory.import_rows(
            [
                {
                    "task": TASK_CHANGE_TYPE,
                    "content_key": key,
                    "label": "מיגרציה",
                    "confidence": "0.9",
                }
            ],
            source_note="previous installation",
        )
        model = FixedLabelModel("שדרוג")

        SyncHarness(
            session_factory, classification_schema, make_service(model, memory=memory)
        ).push(change_record(seed="1", updated="2026-06-05 09:00:00", short_description=text_in))

        assert label_of(db, "1") == "מיגרציה"
        assert model.calls == 0

    def test_c08_without_a_memory_the_behaviour_is_what_it_always_was(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("שדרוג")

        SyncHarness(session_factory, classification_schema, make_service(model)).push(
            change_record(seed="1", updated="2026-06-05 09:00:00")
        )

        assert label_of(db, "1") == "שדרוג" and model.calls == 1


def nature_service(
    factory: sessionmaker[Session], model: ScriptedModel, *, memory: ClassificationMemory
) -> ProblemNatureService:
    return ProblemNatureService(
        model,  # type: ignore[arg-type]
        factory,
        lookback_days=400,
        concurrency=2,
        min_confidence=Decimal("0.70"),
        clock=lambda: NOW,
        memory=memory,
    )


@pytest.fixture
def committed_db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """A session that commits, like the services under test (the shared ``db`` rolls back)."""
    with session_factory() as session:
        yield session


class TestProblems:
    NETWORK = {"category": "infrastructure", "confidence": 0.9, "reason": "Load Balancer resets"}
    STORAGE = {"category": "resources", "confidence": 0.95, "reason": "disk full"}

    def test_c09_the_key_does_not_move_with_the_classifier_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        evidence = problem_nature.evidence_of("Load balancer drops", "connections reset", ())
        before = evidence.memory_key, evidence.fingerprint

        monkeypatch.setattr(problem_nature, "CLASSIFIER_VERSION", "pn-1.99")

        assert evidence.memory_key == before[0]
        assert evidence.fingerprint != before[1]  # the version is in the fingerprint, not the key

    def test_c10_an_answer_is_remembered_and_the_next_model_repeats_it(
        self,
        committed_db: Session,
        session_factory: sessionmaker[Session],
        memory: ClassificationMemory,
    ) -> None:
        problem(committed_db, "a" * 32)
        first = ScriptedModel(self.NETWORK)
        nature_service(session_factory, first, memory=memory).run()
        problem(committed_db, "b" * 32)  # the same text, another problem
        second = ScriptedModel(self.STORAGE)

        nature_service(session_factory, second, memory=memory).run()
        stored = committed_db.get(RecordClassification, ("problem", "b" * 32, PROBLEM_TASK))
        assert (
            stored is not None and stored.label == "infrastructure" and stored.status == "accepted"
        )
        assert second.prompts == []
        assert str(stored.model_name).startswith("memory:model")

    def test_c11_a_new_prompt_version_asks_again_but_the_decision_stands(
        self,
        committed_db: Session,
        session_factory: sessionmaker[Session],
        memory: ClassificationMemory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        problem(committed_db, "a" * 32)
        nature_service(session_factory, ScriptedModel(self.NETWORK), memory=memory).run()
        monkeypatch.setattr(problem_nature, "CLASSIFIER_VERSION", "pn-1.99")
        other = ScriptedModel(self.STORAGE)

        nature_service(session_factory, other, memory=memory).run()

        committed_db.expire_all()
        stored = committed_db.get(RecordClassification, ("problem", "a" * 32, PROBLEM_TASK))
        assert stored is not None and stored.label == "infrastructure"
        assert stored.classifier_version == "pn-1.99" and other.prompts == []

    def test_c12_what_the_model_could_not_place_is_not_remembered(
        self,
        committed_db: Session,
        session_factory: sessionmaker[Session],
        memory: ClassificationMemory,
    ) -> None:
        problem(committed_db, "a" * 32)

        nature_service(
            session_factory,
            ScriptedModel({"category": "infrastructure", "confidence": 0.3, "reason": "unsure"}),
            memory=memory,
        ).run()

        assert memory.counts() == {}
