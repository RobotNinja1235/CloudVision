"""CV-CF-IMPL-005 and 008: what the classifier holds, and what it asks about.

Two properties that are invisible to an ordinary functional test, because both
failure modes produce *correct answers* - just at a cost the contract refuses:

* a database transaction and row lock held open across a model call, so source
  synchronisation queues behind inference latency;
* model calls spent on Changes that were never eligible, rediscovering a fact
  the database already holds.

Both are observed here from outside: a model that blocks until released, and a
second connection asking PostgreSQL what is actually locked while it blocks.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.services.change_classification.model import RawClassificationResponse
from app.services.change_classification.service import ChangeClassificationService

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
SETTLE = 0.4


class BlockingModel:
    """A model that stops mid-inference until the test lets it finish.

    The point is to make "while the model is thinking" an interval a test can
    stand inside and ask questions, rather than an instant it has to infer.
    """

    model_id = "blocking-fake"

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls: list[str] = []

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.calls.append(prompt)
        self.entered.set()
        assert self.release.wait(timeout=30), "the test never released the model"
        return RawClassificationResponse(
            content='{"label": "שדרוג", "confidence": 0.95, "reason": "ok"}',
            model_id=self.model_id,
        )


class CountingModel:
    """Answers immediately, and remembers how often it was asked."""

    model_id = "counting-fake"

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


@pytest.fixture
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with Session(schema_engine) as session:
            session.execute(delete(ChangeClassification))
            session.execute(delete(ChangeRequest))
            session.commit()

    wipe()
    yield
    wipe()


def add_change(session: Session, sys_id: str, *, eligible: bool, text_suffix: str = "") -> None:
    session.add(
        ChangeRequest(
            sys_id=sys_id,
            number=f"CHG{sys_id[:6]}",
            sys_created_on=NOW - timedelta(days=1),
            sys_updated_on=NOW,
            u_state=3,
            short_description=f"Patch the database {text_suffix}".strip(),
            description="Apply 16.2",
            db_change_type="תחזוקה" if eligible else None,
        )
    )
    session.flush()
    if eligible:
        session.add(
            ChangeClassification(
                change_sys_id=sys_id,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value="תחזוקה",
                status=CLASSIFICATION_STATUS_PENDING_DEFAULT,
                is_current=True,
                extra={},
            )
        )
    session.flush()


def locks_on(engine: Engine, sys_id: str) -> int:
    """How many row locks PostgreSQL is currently holding on this Change.

    Asked over its own connection, so the question cannot be answered by the
    transaction it is asking about.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT count(*) FROM pg_locks l "
                "JOIN pg_class c ON c.oid = l.relation "
                "WHERE c.relname = 'change_request' AND l.mode = 'RowShareLock'"
            )
        ).scalar_one()


def open_transactions(engine: Engine) -> int:
    """Transactions open on this database and doing nothing.

    ``idle in transaction`` is the shape of the defect: a session that has
    begun, is holding whatever it read, and is waiting on something that is not
    the database.
    """
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND state = 'idle in transaction'"
            )
        ).scalar_one()


class TestNothingIsHeldAcrossInference:
    """CV-CF-IMPL-005. The property the three-phase split exists to provide."""

    def test_no_transaction_is_open_while_the_model_is_thinking(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        sys_id = "e1" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=True)
            session.commit()

        model = BlockingModel()
        service = ChangeClassificationService(model, sleep=lambda _s: None)
        outcome: list[Any] = []

        worker = threading.Thread(
            target=lambda: outcome.append(service.classify_batch(session_factory, [sys_id])),
            daemon=True,
        )
        worker.start()
        assert model.entered.wait(timeout=30), "the model was never called"

        # Standing inside the inference call: nothing may be held.
        idle_in_transaction = open_transactions(schema_engine)
        row_locks = locks_on(schema_engine, sys_id)

        model.release.set()
        worker.join(timeout=30)

        assert idle_in_transaction == 0, "a transaction was left open across the model call"
        assert row_locks == 0, "a Change row lock was held across the model call"
        assert outcome and outcome[0].accepted == 1

    def test_a_sync_can_write_the_same_change_while_the_model_thinks(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """The consequence, stated as the thing an operator would notice.

        A held lock would make this write wait for the model. The assertion is
        that it does not - source freshness is not hostage to inference.
        """
        sys_id = "e2" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=True)
            session.commit()

        model = BlockingModel()
        service = ChangeClassificationService(model, sleep=lambda _s: None)
        worker = threading.Thread(
            target=lambda: service.classify_batch(session_factory, [sys_id]), daemon=True
        )
        worker.start()
        assert model.entered.wait(timeout=30)

        wrote = threading.Event()

        def sync_write() -> None:
            with session_factory() as session:
                session.execute(
                    text("UPDATE change_request SET sys_updated_on = :t WHERE sys_id = :s"),
                    {"t": NOW + timedelta(hours=1), "s": sys_id},
                )
                session.commit()
            wrote.set()

        writer = threading.Thread(target=sync_write, daemon=True)
        writer.start()

        landed = wrote.wait(timeout=10)
        model.release.set()
        worker.join(timeout=30)
        writer.join(timeout=30)

        assert landed, "a source write waited behind model inference"


class TestOnlyEligibleChangesReachTheModel:
    """CV-CF-IMPL-008A. Eligibility is decided before inference, not after."""

    def test_a_bootstrap_only_change_is_never_sent_to_the_model(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """After cutover this is the entire retained population.

        Rejecting such a row at acceptance is not equivalent: the model call
        has already happened, and the answer it produced is thrown away.
        """
        sys_id = "e3" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=False)
            session.commit()

        model = CountingModel()
        service = ChangeClassificationService(model, sleep=lambda _s: None)

        outcome = service.classify_batch(session_factory, [sys_id])

        assert model.calls == 0
        assert outcome.model_called == 0
        assert outcome.skipped_ineligible == 1
        assert outcome.eligible == 0

    def test_an_eligible_change_does_reach_the_model(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """The fix must not simply stop classifying."""
        sys_id = "e4" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=True)
            session.commit()

        model = CountingModel()
        outcome = ChangeClassificationService(model, sleep=lambda _s: None).classify_batch(
            session_factory, [sys_id]
        )

        assert model.calls == 1
        assert outcome.accepted == 1

    def test_a_mixed_batch_asks_only_about_the_eligible_ones(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        eligible = "e5" + "0" * 30
        bootstrap = "e6" + "0" * 30
        with session_factory() as session:
            add_change(session, eligible, eligible=True, text_suffix="one")
            add_change(session, bootstrap, eligible=False, text_suffix="two")
            session.commit()

        model = CountingModel()
        outcome = ChangeClassificationService(model, sleep=lambda _s: None).classify_batch(
            session_factory, [eligible, bootstrap]
        )

        assert model.calls == 1
        assert outcome.skipped_ineligible == 1
        assert outcome.scanned == 2

    def test_a_bootstrap_row_gains_no_attempt_record(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """It was never asked about, so there is nothing to record."""
        sys_id = "e7" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=False)
            session.commit()

        ChangeClassificationService(CountingModel(), sleep=lambda _s: None).classify_batch(
            session_factory, [sys_id]
        )

        with Session(schema_engine) as session:
            assert (
                session.execute(
                    select(func.count())
                    .select_from(ChangeClassification)
                    .where(ChangeClassification.change_sys_id == sys_id)
                ).scalar_one()
                == 0
            )


class TestTheJobCarriesItsGeneration:
    """CV-CF-IMPL-008B. The identity check must be real, not nominal."""

    def test_a_result_is_rejected_when_its_generation_was_superseded(
        self, schema_engine: Engine, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """Text and fingerprint unchanged; the classification row replaced.

        This is the case a hash-and-fingerprint check alone cannot see. While
        the model thinks, another acceptance lands: same text, so the same
        hash, and the same classifier, so the same fingerprint - but a
        different current row. Without the carried identity the late result
        would overwrite the newer one and look perfectly valid doing it.
        """
        sys_id = "e8" + "0" * 30
        with session_factory() as session:
            add_change(session, sys_id, eligible=True)
            session.commit()

        model = BlockingModel()
        service = ChangeClassificationService(model, sleep=lambda _s: None)
        outcome: list[Any] = []
        worker = threading.Thread(
            target=lambda: outcome.append(service.classify_batch(session_factory, [sys_id])),
            daemon=True,
        )
        worker.start()
        assert model.entered.wait(timeout=30)

        # A competing acceptance lands while the first is still inferring.
        with session_factory() as session:
            current = session.execute(
                select(ChangeClassification).where(
                    ChangeClassification.change_sys_id == sys_id,
                    ChangeClassification.is_current.is_(True),
                )
            ).scalar_one()
            current.is_current = False
            session.add(current)
            session.flush()
            session.add(
                ChangeClassification(
                    change_sys_id=sys_id,
                    classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                    classification_value="מיגרציה",
                    status=CLASSIFICATION_STATUS_ACCEPTED,
                    is_current=True,
                    extra={},
                )
            )
            session.execute(
                text("UPDATE change_request SET db_change_type = :v WHERE sys_id = :s"),
                {"v": "מיגרציה", "s": sys_id},
            )
            session.commit()

        model.release.set()
        worker.join(timeout=30)

        assert outcome and outcome[0].superseded == 1, "the stale result was accepted"
        with Session(schema_engine) as session:
            stored = session.execute(
                select(ChangeRequest.db_change_type).where(ChangeRequest.sys_id == sys_id)
            ).scalar_one()
        assert stored == "מיגרציה", "a superseded job overwrote the newer classification"
