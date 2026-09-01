"""ChangeForge against a real PostgreSQL: population, eligibility, cutover.

These are the parts the pure-unit tests cannot prove, because they are about
what the database actually does: the batched population cleanup and the
foreign-key graph it follows, the locked acceptance guard, and the persisted
maintenance state that survives a crash.
"""

from __future__ import annotations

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
    ChangeStateHistory,
)
from app.models.changeforge import (
    CUTOVER_COMPLETED,
    CUTOVER_IN_PROGRESS,
    CUTOVER_NOT_STARTED,
    CUTOVER_SINGLETON_ID,
    STAGE_BASELINE_RESET,
    ChangeForgeCutover,
)
from app.models.common import SOURCE_SERVICENOW
from app.models.correlation import MessageRecordLink
from app.models.servicenow import CHANGE_TABLE, ChangeRequest
from app.models.sync import SourceRecord
from app.models.whatsapp import WhatsAppMessage
from app.services.changeforge import cutover, population
from app.services.changeforge.classification import (
    REASON_MAINTENANCE,
    REASON_NOT_ELIGIBLE,
    REASON_STALE_FINGERPRINT,
    REASON_STALE_TEXT,
    REASON_SUPERSEDED,
    ClassificationJob,
    accept_result,
    activate,
    is_eligible,
    text_hash,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=365)
FINGERPRINT = "changeforge-test-v1"


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture
def clean(schema_engine: Engine) -> Iterator[None]:
    """Empty the Change graph before and after, so counts mean something."""

    def wipe() -> None:
        with Session(schema_engine) as session:
            session.execute(delete(MessageRecordLink))
            session.execute(delete(ChangeClassification))
            session.execute(delete(ChangeStateHistory))
            session.execute(delete(SourceRecord).where(SourceRecord.source_table == CHANGE_TABLE))
            session.execute(delete(ChangeRequest))
            session.execute(delete(WhatsAppMessage))
            session.execute(delete(ChangeForgeCutover))
            session.commit()

    wipe()
    yield
    wipe()


def make_change(session: Session, sys_id: str, *, created: datetime, **kw: Any) -> ChangeRequest:
    fields: dict[str, Any] = {
        "sys_id": sys_id,
        "number": f"CHG{sys_id[:7]}",
        "sys_created_on": created,
        "sys_updated_on": created + timedelta(hours=1),
        "state": 3,
        "short_description": "Patch the database",
        "description": "Apply 16.2",
    }
    fields.update(kw)
    row = ChangeRequest(**fields)
    session.add(row)
    return row


class TestPopulationCleanup:
    """The fixed one-year boundary, and what it may and may not remove."""

    def test_a_change_created_before_the_cutoff_is_removed(self, db: Session, clean: None) -> None:
        make_change(db, "a" * 32, created=CUTOFF - timedelta(days=1))
        db.flush()

        removed = population.remove_out_of_baseline(db, CUTOFF)

        assert removed.changes == 1
        assert db.get(ChangeRequest, "a" * 32) is None

    def test_a_change_created_after_the_cutoff_is_kept(self, db: Session, clean: None) -> None:
        make_change(db, "b" * 32, created=CUTOFF + timedelta(days=1))
        db.flush()

        removed = population.remove_out_of_baseline(db, CUTOFF)

        assert removed.changes == 0
        assert db.get(ChangeRequest, "b" * 32) is not None

    def test_a_change_created_exactly_on_the_cutoff_is_kept(self, db: Session, clean: None) -> None:
        """The boundary is `>= cutoff`, so the instant itself is inside."""
        make_change(db, "c" * 32, created=CUTOFF)
        db.flush()

        assert population.remove_out_of_baseline(db, CUTOFF).changes == 0
        assert db.get(ChangeRequest, "c" * 32) is not None

    def test_a_change_with_no_creation_timestamp_is_kept(self, db: Session, clean: None) -> None:
        """Absence of a fact is not evidence the change is old."""
        make_change(db, "d" * 32, created=CUTOFF - timedelta(days=5))
        db.flush()
        db.execute(
            text("UPDATE change_request SET sys_created_on = NULL WHERE sys_id = :i"),
            {"i": "d" * 32},
        )

        assert population.remove_out_of_baseline(db, CUTOFF).changes == 0

    def test_selection_uses_creation_time_not_update_time(self, db: Session, clean: None) -> None:
        """A recently touched old change is still out of the baseline."""
        old = make_change(db, "e" * 32, created=CUTOFF - timedelta(days=30))
        old.sys_updated_on = NOW
        db.flush()

        assert population.remove_out_of_baseline(db, CUTOFF).changes == 1

    def test_dependent_change_artifacts_are_removed(self, db: Session, clean: None) -> None:
        sys_id = "f" * 32
        make_change(db, sys_id, created=CUTOFF - timedelta(days=1))
        db.flush()
        db.add(
            ChangeClassification(
                change_sys_id=sys_id,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                status=CLASSIFICATION_STATUS_ACCEPTED,
                is_current=True,
                extra={},
            )
        )
        db.add(
            ChangeStateHistory(
                change_sys_id=sys_id,
                previous_state=-1,
                new_state=3,
                source_sys_updated_on=NOW,
                extra={},
            )
        )
        db.flush()

        removed = population.remove_out_of_baseline(db, CUTOFF)

        assert removed.classifications == 1
        assert removed.state_history == 1

    def test_a_correlated_whatsapp_message_survives_its_change(
        self, db: Session, clean: None
    ) -> None:
        """The single invariant most likely to be lost to a convenient cascade.

        A message is a primary record of something a person wrote. The
        correlation is an inference about it. Deleting the evidence because the
        inference expired would be the worst trade in the system.
        """
        sys_id = "1" * 32
        make_change(db, sys_id, created=CUTOFF - timedelta(days=1))
        db.flush()
        message = WhatsAppMessage(
            fingerprint="f" * 64,
            kind="authored",
            message_timestamp=NOW,
            sender_raw="someone",
            message_text="CHG0000001 is done",
            extra={},
        )
        db.add(message)
        db.flush()
        identity = SourceRecord(
            source_name=SOURCE_SERVICENOW,
            source_table=CHANGE_TABLE,
            source_record_id=sys_id,
            source_record_number="CHG0000001",
        )
        db.add(identity)
        db.flush()
        db.add(
            MessageRecordLink(
                whatsapp_message_id=message.id,
                source_record_id=identity.id,
                correlation_status="confirmed",
                evidence={},
            )
        )
        db.flush()

        removed = population.remove_out_of_baseline(db, CUTOFF)

        assert removed.changes == 1
        assert removed.message_links == 1
        assert removed.source_records == 1
        # The message itself is untouched.
        assert db.get(WhatsAppMessage, message.id) is not None

    def test_the_cleanup_is_batched(self, db: Session, clean: None) -> None:
        """One unbounded DELETE would hold locks for the whole table."""
        for index in range(5):
            make_change(db, f"{index}" * 32, created=CUTOFF - timedelta(days=index + 1))
        db.flush()

        first = population.remove_out_of_baseline(db, CUTOFF, limit=2)

        assert first.changes == 2
        remaining = db.execute(select(func.count()).select_from(ChangeRequest)).scalar_one()
        assert remaining == 3


class TestBaselineReset:
    def test_every_derived_column_is_nulled(self, db: Session, clean: None) -> None:
        make_change(
            db,
            "9" * 32,
            created=CUTOFF + timedelta(days=1),
            db_duration=timedelta(hours=4),
            db_actual_start_date=NOW,
            db_actual_end_date=NOW,
            db_actual_duration=timedelta(0),
            db_delay_duration=timedelta(0),
        )
        db.flush()

        population.reset_baseline_derived(db)
        db.expire_all()

        row = db.get(ChangeRequest, "9" * 32)
        assert row is not None
        assert row.db_duration is None
        assert row.db_actual_start_date is None
        assert row.db_actual_end_date is None
        assert row.db_actual_duration is None
        assert row.db_delay_duration is None
        assert row.db_change_type is None


class TestLegacyClassificationRetirement:
    def test_every_current_classification_is_demoted(self, db: Session, clean: None) -> None:
        """A NULL column does not retire a row that still says `is_current`."""
        sys_id = "8" * 32
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        db.add(
            ChangeClassification(
                change_sys_id=sys_id,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                status=CLASSIFICATION_STATUS_ACCEPTED,
                is_current=True,
                extra={},
            )
        )
        db.flush()

        demoted = population.retire_legacy_classifications(db)
        db.expire_all()

        assert demoted == 1
        assert not is_eligible(db, sys_id)

    def test_the_history_row_survives_demotion(self, db: Session, clean: None) -> None:
        """Retired, never deleted: the audit trail is the point."""
        sys_id = "7" * 32
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        db.add(
            ChangeClassification(
                change_sys_id=sys_id,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value="תחזוקה",
                status=CLASSIFICATION_STATUS_ACCEPTED,
                is_current=True,
                extra={},
            )
        )
        db.flush()

        population.retire_legacy_classifications(db)

        remaining = db.execute(select(func.count()).select_from(ChangeClassification)).scalar_one()
        assert remaining == 1


class TestEligibility:
    """Three states, and they must survive a restart."""

    def test_a_bootstrap_only_change_is_not_eligible(self, db: Session, clean: None) -> None:
        make_change(db, "6" * 32, created=CUTOFF + timedelta(days=1))
        db.flush()

        assert not is_eligible(db, "6" * 32)

    def test_activation_makes_a_change_eligible_and_defaults_it(
        self, db: Session, clean: None
    ) -> None:
        sys_id = "5" * 32
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()

        activated = activate(
            db,
            sys_id,
            short_description="Patch the database",
            description="Apply 16.2",
            fingerprint=FINGERPRINT,
        )
        db.flush()
        db.expire_all()

        assert activated
        assert is_eligible(db, sys_id)
        assert db.get(ChangeRequest, sys_id).db_change_type == "תחזוקה"

    def test_the_eligibility_row_is_a_pending_default(self, db: Session, clean: None) -> None:
        """A default has to be writable before any model has been called."""
        sys_id = "4" * 32
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        activate(db, sys_id, short_description="x", description="y", fingerprint=FINGERPRINT)
        db.flush()

        status = db.execute(
            select(ChangeClassification.status).where(ChangeClassification.change_sys_id == sys_id)
        ).scalar_one()
        assert status == CLASSIFICATION_STATUS_PENDING_DEFAULT

    def test_activation_is_idempotent(self, db: Session, clean: None) -> None:
        """Re-activation must not overwrite a real classification."""
        sys_id = "3" * 32
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        activate(db, sys_id, short_description="x", description="y", fingerprint=FINGERPRINT)
        db.flush()

        second = activate(
            db, sys_id, short_description="x", description="y", fingerprint=FINGERPRINT
        )

        assert second is False


class TestAtomicAcceptance:
    """The guard is the fence. Every rejection is deterministic, not timing."""

    def _eligible(self, db: Session, sys_id: str, title: str, body: str) -> ClassificationJob:
        make_change(
            db,
            sys_id,
            created=CUTOFF + timedelta(days=1),
            short_description=title,
            description=body,
        )
        db.flush()
        activate(db, sys_id, short_description=title, description=body, fingerprint=FINGERPRINT)
        db.flush()
        return ClassificationJob(
            change_sys_id=sys_id,
            expected_text_hash=text_hash(title, body),
            expected_fingerprint=FINGERPRINT,
        )

    def test_a_current_result_is_accepted(self, db: Session, clean: None) -> None:
        job = self._eligible(db, "2" * 32, "Migrate the cluster", "Move to region B")

        outcome = accept_result(db, job, "מיגרציה", current_fingerprint=FINGERPRINT)
        db.flush()
        db.expire_all()

        assert outcome.accepted
        assert db.get(ChangeRequest, "2" * 32).db_change_type == "מיגרציה"

    def test_a_result_whose_text_has_moved_is_rejected(self, db: Session, clean: None) -> None:
        """The race the whole guard exists for."""
        sys_id = "a1" + "0" * 30
        job = self._eligible(db, sys_id, "Migrate the cluster", "Move to region B")

        # The description is rewritten while the model is thinking.
        db.get(ChangeRequest, sys_id).description = "Actually just a patch"
        db.flush()

        outcome = accept_result(db, job, "מיגרציה", current_fingerprint=FINGERPRINT)

        assert outcome.rejected
        assert outcome.reason == REASON_STALE_TEXT
        db.expire_all()
        assert db.get(ChangeRequest, sys_id).db_change_type == "תחזוקה"

    def test_a_result_under_a_superseded_fingerprint_is_rejected(
        self, db: Session, clean: None
    ) -> None:
        job = self._eligible(db, "a2" + "0" * 30, "Patch", "Apply")

        outcome = accept_result(db, job, "שדרוג", current_fingerprint="changeforge-test-v2")

        assert outcome.rejected
        assert outcome.reason == REASON_STALE_FINGERPRINT

    def test_a_result_for_an_ineligible_change_is_rejected(self, db: Session, clean: None) -> None:
        """A pre-cutover job after demotion fails here, deterministically."""
        sys_id = "a3" + "0" * 30
        job = self._eligible(db, sys_id, "Patch", "Apply")
        population.retire_legacy_classifications(db)
        db.flush()

        outcome = accept_result(db, job, "שדרוג", current_fingerprint=FINGERPRINT)

        assert outcome.rejected
        assert outcome.reason == REASON_NOT_ELIGIBLE

    def test_a_job_describing_a_superseded_generation_is_rejected(
        self, db: Session, clean: None
    ) -> None:
        sys_id = "a4" + "0" * 30
        job = self._eligible(db, sys_id, "Patch", "Apply")
        stale = ClassificationJob(
            change_sys_id=sys_id,
            expected_text_hash=job.expected_text_hash,
            expected_fingerprint=FINGERPRINT,
            eligibility_id=-1,
        )

        outcome = accept_result(db, stale, "שדרוג", current_fingerprint=FINGERPRINT)

        assert outcome.rejected
        assert outcome.reason == REASON_SUPERSEDED

    def test_an_out_of_vocabulary_label_is_rejected(self, db: Session, clean: None) -> None:
        job = self._eligible(db, "a5" + "0" * 30, "Patch", "Apply")

        outcome = accept_result(db, job, "Upgrade", current_fingerprint=FINGERPRINT)

        assert outcome.rejected

    def test_no_write_may_land_while_the_cutover_is_in_progress(
        self, db: Session, clean: None
    ) -> None:
        job = self._eligible(db, "a6" + "0" * 30, "Patch", "Apply")
        cutover.begin(db, now=NOW)
        db.flush()

        outcome = accept_result(db, job, "שדרוג", current_fingerprint=FINGERPRINT)

        assert outcome.rejected
        assert outcome.reason == REASON_MAINTENANCE

    def test_acceptance_demotes_the_previous_current_row(self, db: Session, clean: None) -> None:
        sys_id = "a7" + "0" * 30
        job = self._eligible(db, sys_id, "Patch", "Apply")
        accept_result(db, job, "שדרוג", current_fingerprint=FINGERPRINT)
        db.flush()

        current = db.execute(
            select(func.count())
            .select_from(ChangeClassification)
            .where(
                ChangeClassification.change_sys_id == sys_id,
                ChangeClassification.is_current.is_(True),
            )
        ).scalar_one()
        assert current == 1


class TestCutoverState:
    """The lock dies with the session; the state does not. That is the design."""

    def test_a_fresh_database_is_not_started(self, db: Session, clean: None) -> None:
        assert cutover.current_state(db) == CUTOVER_NOT_STARTED
        assert cutover.writes_permitted(db)

    def test_beginning_freezes_the_window(self, db: Session, clean: None) -> None:
        window = cutover.begin(db, now=NOW)

        assert window.cutover_at == NOW
        assert window.baseline_cutoff_at == NOW - timedelta(days=365)
        assert cutover.current_state(db) == CUTOVER_IN_PROGRESS

    def test_writes_are_fenced_while_in_progress(self, db: Session, clean: None) -> None:
        cutover.begin(db, now=NOW)
        db.flush()

        assert not cutover.writes_permitted(db)

    def test_a_resume_does_not_move_the_fixed_window(self, db: Session, clean: None) -> None:
        """A sliding cutoff would let a legitimately removed change re-enter."""
        first = cutover.begin(db, now=NOW)
        db.flush()

        second = cutover.begin(db, now=NOW + timedelta(days=7))

        assert second.cutover_at == first.cutover_at
        assert second.baseline_cutoff_at == first.baseline_cutoff_at

    def test_a_completed_stage_is_not_repeated_on_resume(self, db: Session, clean: None) -> None:
        """The one-time reset would wipe every post-cutover derived value."""
        cutover.begin(db, now=NOW)
        cutover.record_stage(db, STAGE_BASELINE_RESET, rows=17)
        db.flush()

        row = cutover.load_state(db)
        assert cutover.stage_done(row, STAGE_BASELINE_RESET)

    def test_an_interrupted_cutover_stays_in_progress(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """Nothing resumes automatically. The persisted state governs."""
        with session_factory() as session:
            cutover.begin(session, now=NOW)
            session.commit()

        # A new session is exactly what a restarted process gets.
        with session_factory() as session:
            assert cutover.current_state(session) == CUTOVER_IN_PROGRESS
            assert not cutover.writes_permitted(session)

    def test_completion_writes_the_bootstrap_marker(self, db: Session, clean: None) -> None:
        cutover.begin(db, now=NOW)
        cutover.complete(db, now=NOW + timedelta(hours=2))
        db.flush()

        row = db.get(ChangeForgeCutover, CUTOVER_SINGLETON_ID)
        assert row is not None
        assert row.state == CUTOVER_COMPLETED
        assert row.bootstrap_completed_at == NOW + timedelta(hours=2)
        assert cutover.writes_permitted(db)

    def test_a_completed_cutover_refuses_to_start_again(self, db: Session, clean: None) -> None:
        cutover.begin(db, now=NOW)
        cutover.complete(db, now=NOW)
        db.flush()

        with pytest.raises(cutover.CutoverStateError):
            cutover.begin(db, now=NOW)

    def test_the_control_row_is_a_singleton(self, db: Session, clean: None) -> None:
        cutover.begin(db, now=NOW)
        db.flush()

        count = db.execute(select(func.count()).select_from(ChangeForgeCutover)).scalar_one()
        assert count == 1


class TestInvariants:
    def test_a_clean_population_reports_zero_on_every_invariant(
        self, db: Session, clean: None
    ) -> None:
        make_change(db, "b1" + "0" * 30, created=CUTOFF + timedelta(days=1))
        db.flush()

        assert population.baseline_invariants(db, CUTOFF) == {
            "out_of_baseline_changes": 0,
            "classifications_without_a_current_row": 0,
            "current_legacy_classifications": 0,
        }

    def test_an_out_of_baseline_change_is_reported(self, db: Session, clean: None) -> None:
        make_change(db, "b2" + "0" * 30, created=CUTOFF - timedelta(days=1))
        db.flush()

        assert population.baseline_invariants(db, CUTOFF)["out_of_baseline_changes"] == 1

    def test_a_classification_with_no_current_row_is_reported(
        self, db: Session, clean: None
    ) -> None:
        """The column and its metadata must not disagree."""
        make_change(
            db,
            "b3" + "0" * 30,
            created=CUTOFF + timedelta(days=1),
            db_change_type="תחזוקה",
        )
        db.flush()

        invariants = population.baseline_invariants(db, CUTOFF)
        assert invariants["classifications_without_a_current_row"] == 1

    def test_a_retired_legacy_value_left_current_is_reported(
        self, db: Session, clean: None
    ) -> None:
        """Legacy rows are kept for history, never as the current answer."""
        sys_id = "b4" + "0" * 30
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        db.add(
            ChangeClassification(
                change_sys_id=sys_id,
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value="maintenance",
                status=CLASSIFICATION_STATUS_ACCEPTED,
                is_current=True,
                extra={},
            )
        )
        db.flush()

        invariants = population.baseline_invariants(db, CUTOFF)
        assert invariants["current_legacy_classifications"] == 1

    def test_a_healthy_post_cutover_system_still_passes(self, db: Session, clean: None) -> None:
        """The checks must stay true once live classification resumes.

        A resumed cutover re-runs them, possibly long after live traffic has
        produced perfectly good classifications. A check that fails on correct
        data is a check operators learn to ignore.
        """
        sys_id = "b5" + "0" * 30
        make_change(db, sys_id, created=CUTOFF + timedelta(days=1))
        db.flush()
        activate(
            db,
            sys_id,
            short_description="Patch",
            description="Apply",
            fingerprint=FINGERPRINT,
        )
        db.flush()

        assert population.baseline_invariants(db, CUTOFF) == {
            "out_of_baseline_changes": 0,
            "classifications_without_a_current_row": 0,
            "current_legacy_classifications": 0,
        }
