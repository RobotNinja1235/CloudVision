"""``classify_changes --include-baseline``: the retained baseline, on the operator's word.

By the ChangeForge specification a Change loaded before it has no classification row, the model is
never asked about it, and the product shows it as the default type until a live edit of its text.
The first connection of a model is when an operator may want that history classified too, so there
is one explicit way to do it - and these tests keep the default exactly what the specification says.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs.classify_changes import activate_baseline, classify_all
from app.models.change_analysis import (
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.services.change_classification.model import RawClassificationResponse
from app.services.change_classification.service import ChangeClassificationService
from app.services.changeforge import classification as eligibility

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


class AnsweringModel:
    """Answers at once, and remembers how often it was asked."""

    model_id = "baseline-fake"

    def __init__(self) -> None:
        self.calls = 0

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.calls += 1
        return RawClassificationResponse(
            content='{"label": "שדרוג", "confidence": 0.95, "reason": "ok"}',
            model_id=self.model_id,
        )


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


def sys_id(number: int) -> str:
    return f"b{number:03d}" + "0" * 28


def add_change(session: Session, number: int, *, live: bool = False) -> str:
    """A Change: a live one carries the eligibility row, a baseline one carries nothing at all."""
    identifier = sys_id(number)
    session.add(
        ChangeRequest(
            sys_id=identifier,
            number=f"CHG{number:06d}",
            sys_created_on=NOW - timedelta(days=30),
            sys_updated_on=NOW,
            u_state=3,
            short_description=f"Patch the database {number}",
            description="Apply 16.2",
            db_change_type="תחזוקה" if live else None,
        )
    )
    session.flush()
    if live:
        session.add(
            ChangeClassification(
                change_sys_id=identifier,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value="תחזוקה",
                status=CLASSIFICATION_STATUS_PENDING_DEFAULT,
                is_current=True,
                extra={},
            )
        )
        session.flush()
    return identifier


def service_for(model: AnsweringModel) -> ChangeClassificationService:
    return ChangeClassificationService(model, sleep=lambda _s: None)


def rows_of(db: Session, identifier: str) -> list[ChangeClassification]:
    return list(
        db.execute(
            select(ChangeClassification)
            .where(ChangeClassification.change_sys_id == identifier)
            .order_by(ChangeClassification.id)
        ).scalars()
    )


def label_of(db: Session, identifier: str) -> str | None:
    return db.execute(
        text("SELECT db_change_type FROM change_request WHERE sys_id = :s"), {"s": identifier}
    ).scalar_one()


class TestTheDefaultIsTheSpecification:
    def test_a_baseline_change_is_not_offered_to_the_model_by_a_plain_run(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session, session.begin():
            add_change(session, 1)
        model = AnsweringModel()

        outcome = classify_all(session_factory, service_for(model), dry_run=False)

        assert model.calls == 0
        assert outcome.skipped_ineligible == 1

    def test_a_dry_count_of_the_baseline_writes_nothing(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            add_change(session, 1)
            add_change(session, 2)
            add_change(session, 3, live=True)

        with session_factory() as session:
            assert eligibility.count_baseline(session) == 2

        assert db.execute(select(func.count()).select_from(ChangeClassification)).scalar_one() == 1


class TestMakingTheBaselineEligible:
    def test_a_baseline_change_becomes_eligible_with_the_default_and_a_pending_row(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            identifier = add_change(session, 1)

        assert activate_baseline(session_factory, batch_size=100) == 1

        db.expire_all()
        (row,) = rows_of(db, identifier)
        assert row.status == CLASSIFICATION_STATUS_PENDING_DEFAULT
        assert row.is_current is True
        assert label_of(db, identifier) == "תחזוקה"

    def test_the_model_is_then_asked_and_its_answer_is_kept(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            identifier = add_change(session, 1)
        activate_baseline(session_factory, batch_size=100)
        model = AnsweringModel()

        outcome = classify_all(session_factory, service_for(model), dry_run=False)

        assert model.calls == 1
        assert outcome.accepted == 1
        db.expire_all()
        assert label_of(db, identifier) == "שדרוג"
        assert [row.is_current for row in rows_of(db, identifier)].count(True) == 1

    def test_a_change_that_already_has_a_row_is_left_exactly_as_it_is(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            identifier = add_change(session, 1, live=True)
        before = [(row.id, row.status) for row in rows_of(db, identifier)]

        assert activate_baseline(session_factory, batch_size=100) == 0

        db.expire_all()
        assert [(row.id, row.status) for row in rows_of(db, identifier)] == before

    def test_a_second_run_finds_nothing_left(self, session_factory: sessionmaker[Session]) -> None:
        with session_factory() as session, session.begin():
            for number in (1, 2, 3):
                add_change(session, number)

        assert activate_baseline(session_factory, batch_size=100) == 3
        assert activate_baseline(session_factory, batch_size=100) == 0

    def test_it_goes_through_every_batch(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            for number in range(1, 6):
                add_change(session, number)

        assert activate_baseline(session_factory, batch_size=2) == 5

        assert db.execute(select(func.count()).select_from(ChangeClassification)).scalar_one() == 5

    def test_nothing_in_the_source_columns_changes(
        self, session_factory: sessionmaker[Session], db: Session
    ) -> None:
        with session_factory() as session, session.begin():
            identifier = add_change(session, 1)
        before = db.execute(
            text("SELECT short_description, description, sys_updated_on FROM change_request")
        ).one()

        activate_baseline(session_factory, batch_size=100)

        db.expire_all()
        after = db.execute(
            text("SELECT short_description, description, sys_updated_on FROM change_request")
        ).one()
        assert after == before
        assert identifier


class TestARowTheSynchronisationHolds:
    def test_it_is_skipped_and_not_waited_on_then_picked_up_by_the_next_run(
        self, schema_engine: Engine, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session, session.begin():
            held = add_change(session, 1)
            add_change(session, 2)

        holding = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        def hold() -> None:
            try:
                with schema_engine.begin() as connection:
                    connection.execute(
                        text("SELECT 1 FROM change_request WHERE sys_id = :s FOR UPDATE"),
                        {"s": held},
                    )
                    holding.set()
                    release.wait(timeout=30)
            except BaseException as error:  # noqa: BLE001 - reported by the test thread
                errors.append(error)
                holding.set()

        worker = threading.Thread(target=hold, daemon=True)
        worker.start()
        assert holding.wait(timeout=10)
        try:
            first = activate_baseline(session_factory, batch_size=100)
        finally:
            release.set()
            worker.join(timeout=30)

        assert errors == []
        assert first == 1
        assert activate_baseline(session_factory, batch_size=100) == 1
