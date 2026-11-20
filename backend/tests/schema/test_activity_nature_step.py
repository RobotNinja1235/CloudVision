"""The nature of each activity (``מהות הפעילות``), asked of the model the way a problem's is.

2026-11-19: a database built from empty by the first sync showed every activity as the default type
("maintenance") - the sync loads each change with a pending default row and the model was asked only
about records the *hourly* sync read afterwards. The record-facts job has a step for it now
(``activity_nature``), so a new database has the nature of every activity a few minutes after its
first sync, as it has the nature of every problem. Real PostgreSQL, a fake model.

Pinned: a loaded activity is asked and answered; a second pass asks nothing; a model that cannot be
reached changes nothing and is asked again; a pass is capped and a drain finishes the fill; a change
that has no classification row at all (the retained baseline) is still the operator's decision.
"""

from __future__ import annotations

# ruff: noqa: F811 - the fixtures are imported, and a test that asks for one redefines the name
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.models.change_analysis import ChangeClassification
from app.models.servicenow import ChangeRequest
from app.services.change_classification.exceptions import ClassificationModelError
from app.services.change_classification.model import RawClassificationResponse
from app.services.change_classification.service import ChangeClassificationService
from app.services.record_facts import activity_nature
from tests.schema.test_classify_changes_baseline import (
    AnsweringModel,
    add_change,
    label_of,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with Session(schema_engine) as session:
            session.execute(delete(ChangeClassification))
            session.execute(delete(ChangeRequest))
            session.commit()

    wipe()
    yield
    wipe()


class UnreachableModel:
    """A gateway that does not answer."""

    model_id = "unreachable-fake"

    def __init__(self) -> None:
        self.calls = 0

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.calls += 1
        raise ClassificationModelError("the gateway did not answer")


def step_for(
    model: object, session_factory: sessionmaker[Session], **limits: int
) -> activity_nature.ActivityNatureService:
    service = ChangeClassificationService(model, sleep=lambda _s: None)  # type: ignore[arg-type]
    return activity_nature.ActivityNatureService(service, session_factory, concurrency=2, **limits)


def loaded(session_factory: sessionmaker[Session], count: int) -> list[str]:
    """Changes as the first sync leaves them: the default type and a pending row."""
    with session_factory() as session, session.begin():
        return [add_change(session, number, live=True) for number in range(1, count + 1)]


class TestEveryActivityOwedAnAnswerIsAsked:
    def test_activities_the_first_sync_loaded_get_their_nature_from_the_model(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        identifiers = loaded(session_factory, 3)
        model = AnsweringModel()

        result = step_for(model, session_factory).run()

        assert model.calls == 3
        assert result.step == "activity_nature" and result.written == 3
        assert result.detail["outcomes"] == {"accepted": 3}
        db.expire_all()
        assert [label_of(db, identifier) for identifier in identifiers] == ["שדרוג"] * 3

    def test_a_second_pass_asks_nothing(self, session_factory: sessionmaker[Session]) -> None:
        loaded(session_factory, 2)
        model = AnsweringModel()
        step = step_for(model, session_factory)
        step.run()

        again = step.run()

        assert model.calls == 2
        assert again.written == 0 and again.detail["outcomes"] == {}

    def test_an_activity_whose_text_changed_is_asked_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        (identifier,) = loaded(session_factory, 1)
        model = AnsweringModel()
        step = step_for(model, session_factory)
        step.run()
        with session_factory() as session, session.begin():
            change = session.get(ChangeRequest, identifier)
            assert change is not None
            change.description = "Upgrade the storage firmware instead"

        step.run()

        assert model.calls == 2


class TestAModelThatCannotBeReached:
    def test_the_label_stays_the_default_and_the_next_pass_asks_again(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        (identifier,) = loaded(session_factory, 1)
        down = UnreachableModel()

        first = step_for(down, session_factory).run()

        assert first.detail["outcomes"] == {"model_unavailable": 1}
        db.expire_all()
        assert label_of(db, identifier) == "תחזוקה"
        recovered = AnsweringModel()
        second = step_for(recovered, session_factory).run()
        assert recovered.calls == 1 and second.detail["outcomes"] == {"accepted": 1}
        db.expire_all()
        assert label_of(db, identifier) == "שדרוג"


class TestAPassIsCappedAndADrainFinishesTheFill:
    def test_no_more_than_a_wave_over_the_cap_is_asked_in_one_pass(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        loaded(session_factory, 12)
        model = AnsweringModel()
        step = step_for(model, session_factory, max_per_run=4, batch_size=2)

        first = step.run()

        # Waves of two batches of two: the cap is checked between waves.
        assert 4 <= first.written <= 8
        passes = 1
        while step.run().written:
            passes += 1
            assert passes < 10
        assert model.calls == 12


class TestTheRetainedBaselineIsStillTheOperatorsDecision:
    def test_a_change_without_a_classification_row_is_not_offered_to_the_model(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session, session.begin():
            add_change(session, 1)  # no eligibility row: loaded before ChangeForge
        model = AnsweringModel()

        result = step_for(model, session_factory).run()

        assert model.calls == 0
        assert result.written == 0 and result.detail["skipped_ineligible"] == 1


class TestTheStepIsPartOfTheJob:
    def test_the_manual_job_and_its_drain_know_the_step(self) -> None:
        from app.jobs import refresh_record_facts

        assert "activity_nature" in refresh_record_facts.STEPS
        assert "activity_nature" in refresh_record_facts.NATURE_STEPS
        with pytest.raises(SystemExit):
            refresh_record_facts.main(["--only", "feeds", "--drain"])
