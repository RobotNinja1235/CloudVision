"""Classification against real PostgreSQL, through the real sync path.

No live ServiceNow and no real model: the HTTP layer is a mock transport and
every classifier is a deterministic fake. The database is real, because what
is under test is current-value semantics, history preservation and the
constraint that makes two concurrent acceptances impossible.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.jobs.classify_changes import classify_all
from app.models.change_analysis import DEFAULT_CHANGE_TYPE
from app.services.change_classification import repository
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.taxonomy import ChangeType
from app.services.change_classification.types import ClassificationInput
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.watermark import set_watermark
from tests.services.change_classification.fakes import (
    ExplodingModel,
    FixedLabelModel,
    InvalidLabelModel,
    LowConfidenceModel,
    SequenceModel,
    UnavailableModel,
)

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"
WATERMARK = datetime(2026, 6, 1, tzinfo=UTC)


def sys_id(seed: str) -> str:
    return seed * (32 // len(seed)) + seed[: 32 % len(seed)]


def change_record(
    *,
    updated: str,
    seed: str = "1",
    u_state: str = "-2",
    short_description: str = "Upgrade PostgreSQL from 15 to 16",
    description: str = "",
    native_u_type: int = 0,
    assignment_group: str = "",
    business_service: str = "",
    start_date: str = "2026-06-05 08:00:00",
    end_date: str = "2026-06-05 18:00:00",
    # A ten-hour planned duration, in the glide_duration encoding: an offset
    # from 1970-01-01, not a date. `db_duration` is decoded from this, and
    # every planned-duration statistic reads that rather than the window.
    u_duration: str = "1970-01-01 10:00:00",
) -> dict[str, Any]:
    return {
        "sys_id": sys_id(seed),
        "sys_updated_on": updated,
        "sys_created_on": "2026-06-01 08:00:00",
        "number": f"CHG-{seed}",
        "u_state": u_state,
        "active": "true",
        "short_description": short_description,
        "description": description,
        "assignment_group": assignment_group,
        "assigned_to": "",
        "start_date": start_date,
        "end_date": end_date,
        "u_duration": u_duration,
        "business_service": business_service,
        "company": "",
        "u_type": native_u_type,
    }


@pytest.fixture
def classification_schema(discovery: dict[str, Any]):
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(discovery))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean_tables(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM change_classifications"))
            connection.execute(text("DELETE FROM change_state_history"))
            connection.execute(text("DELETE FROM source_records"))
            connection.execute(text("DELETE FROM sync_state"))
            connection.execute(text("DELETE FROM change_request"))
            connection.execute(text("DELETE FROM sync_runs"))
            connection.execute(text("DELETE FROM team_memberships"))
            connection.execute(text("DELETE FROM teams"))

    wipe()
    yield
    wipe()


class Instance:
    """Serves one record per cycle and records every request."""

    def __init__(self) -> None:
        self.record: dict[str, Any] | None = None
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params.get("sysparm_offset", 0) or 0)
        result = [self.record] if (offset == 0 and self.record is not None) else []
        return httpx.Response(
            200,
            content=json.dumps({"result": result}).encode(),
            headers={"Content-Type": "application/json"},
        )

    @property
    def methods(self) -> set[str]:
        return {request.method for request in self.requests}


class SyncHarness:
    """Drives real sync cycles with a pluggable classifier."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        schema: Any,
        classifier: ChangeClassificationService | None = None,
    ) -> None:
        self.instance = Instance()
        self._session_factory = session_factory
        self._schema = schema
        self._classifier = classifier
        self._cycle = 0
        with session_factory() as session:
            set_watermark(session, source_table=CHANGE_TABLE, watermark=WATERMARK)
            session.commit()

    def push(self, record: dict[str, Any]) -> Any:
        self._cycle += 1
        self.instance.record = record
        client = ServiceNowClient(
            ServiceNowConfig(
                base_url="https://cloudvision-demo.invalid",
                username="fake-user",
                password="not-a-real-servicenow-password",
                max_retries=0,
                retry_backoff_seconds=0.0,
            ),
            transport=httpx.MockTransport(self.instance),
            sleep=lambda _s: None,
        )
        # A cycle runs a little after the record it reads was written, as a real one does: a read
        # that reaches the end of its window closes it (the next window starts a few minutes before
        # the close), so a cycle months after the record's stamp would never read it again.
        stamp = record["sys_updated_on"]
        stamp = stamp["value"] if isinstance(stamp, dict) else stamp
        now = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC) + timedelta(
            minutes=4
        )
        service = ServiceNowSyncService(
            client,
            self._session_factory,
            self._schema,
            page_size=50,
            overlap_seconds=300,
            clock=lambda: now,
            classification_service=self._classifier,
        )
        return service.sync_all(datasets=[LogicalDataset.CHANGES])


def make_service(model: Any, **kwargs: Any) -> ChangeClassificationService:
    return ChangeClassificationService(model, sleep=lambda _s: None, **kwargs)


def label_of(db: Session, seed: str = "1") -> str | None:
    return db.execute(
        text("SELECT db_change_type FROM change_request WHERE sys_id = :sys_id"),
        {"sys_id": sys_id(seed)},
    ).scalar_one()


def attempts(db: Session, seed: str = "1") -> list[Any]:
    return db.execute(
        text(
            "SELECT classification_value, confidence, status, failure_reason, "
            "is_current, input_fingerprint, model_name, classifier_version, "
            "prompt_version, reason FROM change_classifications "
            "WHERE change_sys_id = :sys_id ORDER BY id"
        ),
        {"sys_id": sys_id(seed)},
    ).all()


def model_attempts(db: Session, seed: str = "1") -> list[Any]:
    """Only the rows a model actually produced.

    ChangeForge writes a `pending_default` row the moment a change becomes
    eligible - before any inference, and regardless of whether inference later
    fails. It is the persisted statement "this change participates", which a
    NULL column cannot express, and it is what keeps a bootstrap-only change
    out of the fingerprint sweep after a restart.

    It is not an attempt, so tests about model behaviour exclude it. Its own
    behaviour is asserted in :class:`TestEligibilityMarker`.
    """
    return [row for row in attempts(db, seed) if row.status != "pending_default"]


def count(db: Session, table: str) -> int:
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


def seed_change(session_factory: sessionmaker[Session], **overrides: Any) -> SyncHarness:
    """A mirrored change, synced with no classifier attached."""
    return SyncHarness(session_factory, overrides.pop("schema"), None)


# --------------------------------------------------------------------------
# Current value and history
# --------------------------------------------------------------------------


class TestAcceptedClassification:
    def test_an_accepted_result_sets_the_current_label(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("שדרוג"))
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert label_of(db) == ChangeType.UPGRADE.key
        rows = model_attempts(db)
        assert len(rows) == 1
        assert rows[0].status == "accepted"
        assert rows[0].is_current is True
        assert rows[0].confidence == Decimal("0.9500")

    def test_the_stored_value_is_the_hebrew_taxonomy_value(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """Under ChangeForge the key and the label are the same string.

        The column is still a foreign key into `change_type_values`, and still
        constrained to the seven values - but there is no longer an English key
        to translate into a Hebrew label.
        """
        sync = SyncHarness(
            session_factory,
            classification_schema,
            make_service(FixedLabelModel("גיבוי ושחזור")),
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        assert label_of(db) == "גיבוי ושחזור"

    def test_provenance_is_recorded_in_full(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory,
            classification_schema,
            make_service(FixedLabelModel("מיגרציה", model_id="fake-local-7b")),
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        row = model_attempts(db)[0]
        assert row.model_name == "fake-local-7b"
        assert row.classifier_version
        assert row.prompt_version
        assert len(row.input_fingerprint) == 64
        assert row.reason

    def test_the_same_label_again_keeps_the_value_and_adds_provenance(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """A confirming re-classification is still a real classification."""
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        # A description edit makes it eligible again.
        sync.push(change_record(updated="2026-06-05 10:00:00", description="Now with details"))

        assert label_of(db) == ChangeType.UPGRADE.key
        rows = model_attempts(db)
        assert len(rows) == 2
        assert [row.is_current for row in rows] == [False, True]
        assert rows[0].input_fingerprint != rows[1].input_fingerprint

    def test_a_changed_label_updates_the_value_and_preserves_history(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = SequenceModel(
            json.dumps({"label": "שדרוג", "confidence": 0.9, "reason": "a"}),
            json.dumps({"label": "מיגרציה", "confidence": 0.9, "reason": "b"}),
        )
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        sync.push(change_record(updated="2026-06-05 10:00:00", description="moved to a new DC"))

        assert label_of(db) == ChangeType.MIGRATION.key
        rows = model_attempts(db)
        assert [row.classification_value for row in rows] == ["שדרוג", "מיגרציה"]
        assert [row.is_current for row in rows] == [False, True]

    def test_only_one_row_is_ever_current(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = SequenceModel(
            json.dumps({"label": "שדרוג", "confidence": 0.9}),
            json.dumps({"label": "מיגרציה", "confidence": 0.9}),
            json.dumps({"label": "תחזוקה", "confidence": 0.9}),
        )
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        for index, note in enumerate(("one", "two", "three")):
            sync.push(change_record(updated=f"2026-06-05 1{index}:00:00", description=note))

        current = [row for row in attempts(db) if row.is_current]
        assert len(current) == 1
        assert len(model_attempts(db)) == 3


class TestRejectedClassification:
    def test_low_confidence_leaves_the_value_null_and_records_the_attempt(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(LowConfidenceModel())
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        # The live default, not NULL: ChangeForge writes it at activation, so
        # a rejected result leaves the change carrying תחזוקה rather than
        # nothing. NULL now means something stronger - never activated at all.
        assert label_of(db) == DEFAULT_CHANGE_TYPE
        row = model_attempts(db)[0]
        assert row.status == "low_confidence"
        assert row.is_current is False
        # The label the model proposed is still visible for diagnosis.
        assert row.classification_value == "מיגרציה"

    def test_low_confidence_never_overwrites_an_accepted_label(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        accepted = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(accepted))
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        assert label_of(db) == "שדרוג"

        sync._classifier = make_service(LowConfidenceModel())  # noqa: SLF001
        sync.push(change_record(updated="2026-06-05 10:00:00", description="rewritten"))

        assert label_of(db) == "שדרוג"

    def test_an_invalid_label_cannot_reach_the_column(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(InvalidLabelModel())
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert label_of(db) == DEFAULT_CHANGE_TYPE
        row = model_attempts(db)[0]
        assert row.status == "invalid_label"
        assert row.classification_value is None

    def test_a_transport_failure_preserves_the_previous_label(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """The invariant behind "AI outage must not destroy data"."""
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("שדרוג"))
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        sync._classifier = make_service(UnavailableModel())  # noqa: SLF001
        sync.push(change_record(updated="2026-06-05 10:00:00", description="rewritten"))

        assert label_of(db) == "שדרוג"
        assert model_attempts(db)[-1].status == "model_unavailable"

    def test_a_transport_failure_with_no_prior_result_keeps_the_default(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(session_factory, classification_schema, make_service(UnavailableModel()))
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        assert label_of(db) == DEFAULT_CHANGE_TYPE

        # The next *sync* does not retry: ChangeForge dispatches inference only
        # for a new live row or a genuine text edit, and an outage is neither.
        # Retrying on every subsequent update would make a dead model into a
        # per-cycle inference storm across the whole corpus.
        sync._classifier = make_service(FixedLabelModel("שדרוג"))  # noqa: SLF001
        sync.push(change_record(updated="2026-06-05 10:00:00"))
        assert label_of(db) == DEFAULT_CHANGE_TYPE

        # The backfill is what picks it up, because no accepted fingerprint was
        # ever stored - so the row is still genuinely unclassified.
        recovered = FixedLabelModel("שדרוג")
        outcome = classify_all(session_factory, make_service(recovered), dry_run=False)

        assert recovered.calls == 1
        assert outcome.accepted == 1
        assert label_of(db) == "שדרוג"


# --------------------------------------------------------------------------
# When the model is called at all
# --------------------------------------------------------------------------


class TestReclassificationTriggers:
    def _synced(
        self, session_factory: sessionmaker[Session], schema: Any, model: Any
    ) -> SyncHarness:
        sync = SyncHarness(session_factory, schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        return sync

    def test_a_timing_only_update_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """Moving a planned date must not recategorise anything."""
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)
        assert model.calls == 1

        sync.push(change_record(updated="2026-06-05 10:00:00", end_date="2026-06-05 20:00:00"))

        assert model.calls == 1
        assert label_of(db) == "שדרוג"

    def test_a_state_only_update_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)

        sync.push(change_record(updated="2026-06-05 10:00:00", u_state="-1"))
        sync.push(change_record(updated="2026-06-05 11:00:00", u_state="3"))

        assert model.calls == 1

    def test_a_repeated_identical_record_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)

        for _ in range(3):
            sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert model.calls == 1

    def test_a_description_edit_triggers_a_new_attempt(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)

        sync.push(change_record(updated="2026-06-05 10:00:00", description="entirely new text"))

        assert model.calls == 2
        assert len(model_attempts(db)) == 2

    def test_a_title_edit_triggers_a_new_attempt(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        """The other half of the two-field input."""
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)

        sync.push(change_record(updated="2026-06-05 10:00:00", short_description="Rewritten title"))

        assert model.calls == 2

    def test_a_state_change_alone_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        """ChangeForge fixes the classifier input at title plus description.

        A lifecycle transition is not a change to what the activity is *for*,
        and calling a model for one would turn a 20-minute sync into a
        20-minute inference bill for records whose purpose never moved.
        """
        model = FixedLabelModel("שדרוג")
        sync = self._synced(session_factory, classification_schema, model)

        sync.push(change_record(updated="2026-06-05 10:00:00", u_state="3"))

        assert model.calls == 1

    @pytest.mark.parametrize("fault_type", [1, 2])
    def test_an_activity_raised_for_a_fault_is_a_fault_remediation_without_the_model(
        self,
        session_factory: sessionmaker[Session],
        classification_schema: Any,
        db: Session,
        fault_type: int,
    ) -> None:
        # The owner's rule (2026-11-20): `u_type` 1 (פעילות מתפרצת) and 2 (נוהל תקלה) mean the
        # activity exists because there is a fault. The model is never asked.
        model = FixedLabelModel("תחזוקה")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", native_u_type=fault_type))

        assert label_of(db) == ChangeType.INCIDENT_REMEDIATION.key
        assert model.calls == 0

    def test_any_other_source_type_leaves_the_decision_to_the_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("תחזוקה")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", native_u_type=0))

        assert label_of(db) == "תחזוקה"
        assert model.calls == 1

    def test_a_type_changed_to_a_fault_relabels_an_activity_whose_text_did_not_move(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("תחזוקה")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", native_u_type=0))
        assert label_of(db) == "תחזוקה"

        # The sync classifies a Change only when its text moved, so the sweep (the nature step of
        # the record-facts job runs the same one) is what owes the activity the rule's answer.
        sync.push(change_record(updated="2026-06-05 10:00:00", native_u_type=2))
        outcome = classify_all(session_factory, make_service(model), dry_run=False)

        assert label_of(db) == ChangeType.INCIDENT_REMEDIATION.key
        assert outcome.from_rule == 1
        assert model.calls == 1  # only the first time

    def test_an_empty_record_is_never_sent_to_the_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(
            change_record(
                updated="2026-06-05 09:00:00",
                short_description="",
                description="",
            )
        )

        assert model.calls == 0
        assert label_of(db) == DEFAULT_CHANGE_TYPE
        assert model_attempts(db)[0].status == "empty_input"


# --------------------------------------------------------------------------
# Failure isolation from the source sync
# --------------------------------------------------------------------------


class TestSyncIsolation:
    def test_an_unreachable_model_does_not_stall_the_watermark(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """ServiceNow freshness must never depend on LLM availability."""
        sync = SyncHarness(session_factory, classification_schema, make_service(UnavailableModel()))
        result = sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert result.status == "succeeded"
        assert result.tables[0].watermark_advanced_to is not None
        watermark = db.execute(
            text("SELECT last_successful_watermark FROM sync_state")
        ).scalar_one()
        assert watermark > WATERMARK

    def test_the_mirror_is_written_even_when_classification_fails(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(session_factory, classification_schema, make_service(UnavailableModel()))
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert count(db, "change_request") == 1
        assert label_of(db) == DEFAULT_CHANGE_TYPE

    def test_a_crashing_classifier_does_not_fail_the_cycle(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """Not just a tidy transport error - an outright bug."""
        sync = SyncHarness(session_factory, classification_schema, make_service(ExplodingModel()))
        result = sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert result.status == "succeeded"
        assert count(db, "change_request") == 1

    def test_timing_metrics_are_unaffected_by_classification(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("שדרוג"))
        )
        sync.push(change_record(updated="2026-06-05 07:00:00", u_state="-2"))
        sync.push(change_record(updated="2026-06-05 08:00:00", u_state="-1"))
        sync.push(change_record(updated="2026-06-05 16:00:00", u_state="3"))

        row = db.execute(
            text(
                "SELECT db_actual_start_date, db_actual_end_date, db_actual_duration, "
                "db_actual_unused_percents, db_change_type FROM change_request "
                "WHERE sys_id = :sys_id"
            ),
            {"sys_id": sys_id("1")},
        ).one()
        assert row.db_actual_start_date == datetime(2026, 6, 5, 8, tzinfo=UTC)
        assert row.db_actual_end_date == datetime(2026, 6, 5, 16, tzinfo=UTC)
        assert row.db_actual_duration == timedelta(hours=8)
        assert row.db_actual_unused_percents == Decimal("20.000")
        assert row.db_change_type == "שדרוג"

    def test_the_source_type_column_is_never_written(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("מיגרציה"))
        )
        sync.push(change_record(updated="2026-06-05 09:00:00", native_u_type=0))

        # `u_type` is the instance's activity type. The classifier writes
        # `db_change_type` and must never touch it: one is a source fact and
        # the other an inference, and folding them together would let an AI
        # result overwrite what ServiceNow said.
        stored = db.execute(
            text("SELECT u_type FROM change_request WHERE sys_id = :sys_id"),
            {"sys_id": sys_id("1")},
        ).scalar_one()
        assert stored == 0
        assert label_of(db) == "מיגרציה"

    def test_the_source_is_only_ever_read(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("שדרוג"))
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        assert sync.instance.methods == {"GET"}

    def test_a_sync_with_no_classifier_configured_still_works(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        # The default deployment: local AI switched off entirely.
        sync = SyncHarness(session_factory, classification_schema, None)
        result = sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert result.status == "succeeded"
        # The live default is written by the sync itself, not by the model.
        # Eligibility is a property of the record - "this change participates"
        # - and a deployment with local AI switched off still has live changes.
        assert label_of(db) == DEFAULT_CHANGE_TYPE
        rows = attempts(db)
        assert [row.status for row in rows] == ["pending_default"]
        assert model_attempts(db) == []


# --------------------------------------------------------------------------
# Backfill command
# --------------------------------------------------------------------------


class TestBackfill:
    def _mirror_only(
        self, session_factory: sessionmaker[Session], schema: Any, *seeds: str
    ) -> None:
        sync = SyncHarness(session_factory, schema, None)
        for seed in seeds or ("1",):
            sync.push(change_record(updated="2026-06-05 09:00:00", seed=seed))

    def test_it_classifies_previously_unclassified_changes(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        self._mirror_only(session_factory, classification_schema)
        model = FixedLabelModel("שדרוג")

        outcome = classify_all(session_factory, make_service(model), dry_run=False)

        assert outcome.scanned == 1
        assert outcome.eligible == 1
        assert outcome.model_called == 1
        assert outcome.accepted == 1
        assert outcome.changed_label == 1
        assert label_of(db) == "שדרוג"

    def test_a_second_run_skips_current_rows_without_calling_the_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        self._mirror_only(session_factory, classification_schema)
        classify_all(session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=False)

        model = FixedLabelModel("שדרוג")
        second = classify_all(session_factory, make_service(model), dry_run=False)

        assert second.skipped_current == 1
        assert second.eligible == 0
        assert model.calls == 0

    def test_force_reclassifies_a_current_row(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        # The escape hatch after swapping the underlying model.
        self._mirror_only(session_factory, classification_schema)
        classify_all(session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=False)

        model = FixedLabelModel("מיגרציה")
        forced = classify_all(session_factory, make_service(model), dry_run=False, force=True)

        assert model.calls == 1
        assert forced.skipped_current == 0
        assert label_of(db) == "מיגרציה"

    def test_a_dry_run_writes_nothing(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        self._mirror_only(session_factory, classification_schema)
        model = FixedLabelModel("שדרוג")

        before = count(db, "change_classifications")
        outcome = classify_all(session_factory, make_service(model), dry_run=True)

        assert outcome.accepted == 1
        assert label_of(db) == DEFAULT_CHANGE_TYPE
        # Nothing beyond the eligibility row the sync already wrote.
        assert count(db, "change_classifications") == before
        assert model_attempts(db) == []

    def test_a_dry_run_touches_no_synchronisation_state(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        self._mirror_only(session_factory, classification_schema)
        runs_before = count(db, "sync_runs")
        watermark_before = db.execute(
            text("SELECT last_successful_watermark FROM sync_state")
        ).scalar_one()

        classify_all(session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=True)

        assert count(db, "sync_runs") == runs_before
        assert (
            db.execute(text("SELECT last_successful_watermark FROM sync_state")).scalar_one()
            == watermark_before
        )

    def test_a_real_run_also_leaves_synchronisation_state_alone(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        # A classification run is not a synchronisation.
        self._mirror_only(session_factory, classification_schema)
        runs_before = count(db, "sync_runs")

        classify_all(session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=False)

        assert count(db, "sync_runs") == runs_before

    def test_it_batches_over_the_whole_table(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        self._mirror_only(session_factory, classification_schema, "1", "2", "3", "4", "5")
        model = FixedLabelModel("שדרוג")

        outcome = classify_all(session_factory, make_service(model), dry_run=False, batch_size=2)

        assert outcome.scanned == 5
        assert model.calls == 5

    def test_a_transport_failure_leaves_the_row_eligible_for_the_next_run(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        self._mirror_only(session_factory, classification_schema)
        failed = classify_all(session_factory, make_service(UnavailableModel()), dry_run=False)
        assert failed.failed_transport == 1

        recovered = classify_all(
            session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=False
        )

        assert recovered.eligible == 1
        assert label_of(db) == "שדרוג"

    def test_it_makes_no_servicenow_request(
        self, session_factory: sessionmaker[Session], classification_schema: Any, monkeypatch: Any
    ) -> None:
        self._mirror_only(session_factory, classification_schema)

        def explode(*_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("the backfill must not contact ServiceNow")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", explode)

        outcome = classify_all(
            session_factory, make_service(FixedLabelModel("שדרוג")), dry_run=False
        )
        assert outcome.accepted == 1


# --------------------------------------------------------------------------
# Concurrency
# --------------------------------------------------------------------------


class TestConcurrency:
    def test_the_database_refuses_two_current_classifications(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        """The guarantee is a constraint, not a Python check.

        A partial unique index on (change_sys_id, classification_type) WHERE
        is_current is what makes conflicting current state impossible if two
        processes ever raced past the application logic.
        """
        SyncHarness(session_factory, classification_schema, None).push(
            change_record(updated="2026-06-05 09:00:00")
        )
        service = make_service(FixedLabelModel("שדרוג"))

        with session_factory() as session:
            attempt = service.classify_one(
                ClassificationInput(change_sys_id=sys_id("1"), short_description="Upgrade it")
            )
            repository.accept_classification(session, attempt)
            session.commit()

        with session_factory() as session, pytest.raises(IntegrityError):
            # Bypasses accept_classification, which would demote the existing
            # current row first - exactly the race being guarded against.
            repository.record_attempt(session, attempt).is_current = True
            session.commit()

    def test_a_locked_row_is_skipped_rather_than_waited_on(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        # A backfill holding a row must not block a synchronisation cycle
        # behind local inference.
        SyncHarness(session_factory, classification_schema, None).push(
            change_record(updated="2026-06-05 09:00:00")
        )
        model = FixedLabelModel("שדרוג")

        holder = session_factory()
        try:
            holder.execute(
                text("SELECT sys_id FROM change_request WHERE sys_id = :s FOR UPDATE"),
                {"s": sys_id("1")},
            )
            outcome = make_service(model).classify_batch(session_factory, [sys_id("1")])
        finally:
            holder.rollback()
            holder.close()

        assert outcome.skipped_locked == 1
        assert outcome.eligible == 0
        assert model.calls == 0


class TestReferenceFieldsThroughTheSync:
    """Reassignment must not look like a change of purpose.

    The mirror stores `assignment_group` and `business_service` as the raw
    referenced sys_id. Feeding those to the model would mean a change handed
    to another team gets a brand-new fingerprint and a fresh inference call,
    despite nothing about what it is *for* having moved.
    """

    def test_changing_the_assignment_group_id_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", assignment_group="a" * 32))
        assert model.calls == 1

        # Reassigned to a different group; nothing else touched.
        sync.push(change_record(updated="2026-06-05 10:00:00", assignment_group="b" * 32))

        assert model.calls == 1
        assert label_of(db) == "שדרוג"

    def test_changing_the_business_service_id_calls_no_model(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", business_service="c" * 32))
        sync.push(change_record(updated="2026-06-05 10:00:00", business_service="d" * 32))

        assert model.calls == 1

    def test_no_opaque_identifier_ever_reaches_the_prompt(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        group = "287ebd7da9fe198100f92cc8d1d2154e"
        service_id = "b85d44954a3623120004689b2d5dd60a"
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))

        sync.push(
            change_record(
                updated="2026-06-05 09:00:00",
                assignment_group=group,
                business_service=service_id,
            )
        )

        assert model.calls == 1
        assert group not in model.last_prompt
        assert service_id not in model.last_prompt

    def test_a_locally_known_team_name_is_still_not_classifier_input(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """ChangeForge supersedes the resolved-name exception.

        The earlier contract admitted a locally resolved team name as real
        language and therefore as evidence. The amendment removes it: a team
        name would tie a team to an activity type, and a dashboard would
        present that as a finding about the work rather than about the roster.

        So renaming a team is no longer a change of classifier input, and no
        longer triggers a fresh inference for every change that team owns.
        """
        group = "e" * 32
        with session_factory() as session:
            session.execute(
                text(
                    "INSERT INTO teams (team_key, display_name, servicenow_group_sys_id, "
                    "active, metadata, created_at, updated_at) VALUES "
                    "('db-platform', 'Database Platform', :g, true, '{}'::jsonb, now(), now())"
                ),
                {"g": group},
            )
            session.commit()

        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", assignment_group=group))

        assert "Database Platform" not in model.last_prompt
        assert group not in model.last_prompt

        with session_factory() as session:
            session.execute(
                text("UPDATE teams SET display_name = 'Data Platform' WHERE team_key = :k"),
                {"k": "db-platform"},
            )
            session.commit()

        # Same record, same group - only the local team name moved, and that
        # is not part of what the model was asked about.
        sync.push(change_record(updated="2026-06-05 11:00:00", assignment_group=group))
        assert model.calls == 1

    def test_an_unknown_group_contributes_nothing(
        self, session_factory: sessionmaker[Session], classification_schema: Any
    ) -> None:
        model = FixedLabelModel("שדרוג")
        sync = SyncHarness(session_factory, classification_schema, make_service(model))
        sync.push(change_record(updated="2026-06-05 09:00:00", assignment_group="f" * 32))

        assert "Owning team" not in model.last_prompt

    def test_resolving_names_makes_no_servicenow_request(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """No reference is read at all, locally or remotely.

        ChangeForge loads exactly the two contracted fields, so there is no
        join to make and nothing that could become a ServiceNow lookup later.
        """
        SyncHarness(session_factory, classification_schema, None).push(
            change_record(updated="2026-06-05 09:00:00", assignment_group="g" * 32)
        )
        with session_factory() as session:
            inputs = repository.load_inputs(session, [sys_id("1")])

        assert inputs[0].short_description
        for absent in ("assignment_group_name", "business_service_name"):
            assert not hasattr(inputs[0], absent)


class TestUnexpectedClassifierError:
    """A bug in the classifier must be loud, isolated and recoverable.

    Expected AI failure modes - timeout, unreachable, malformed, low
    confidence - stay quietly recorded. A programming error is different: the
    sync must still succeed, but the defect must not disappear.
    """

    def _sync_with_bug(
        self, session_factory: sessionmaker[Session], schema: Any
    ) -> tuple[SyncHarness, Any]:
        model = ExplodingModel()
        return SyncHarness(session_factory, schema, make_service(model)), model

    def test_the_source_mirror_still_succeeds(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync, _model = self._sync_with_bug(session_factory, classification_schema)
        result = sync.push(change_record(updated="2026-06-05 09:00:00"))

        assert result.status == "succeeded"
        assert count(db, "change_request") == 1

    def test_the_watermark_still_advances(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync, _model = self._sync_with_bug(session_factory, classification_schema)
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        watermark = db.execute(
            text("SELECT last_successful_watermark FROM sync_state")
        ).scalar_one()
        assert watermark > WATERMARK

    def test_the_current_label_is_untouched(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync = SyncHarness(
            session_factory, classification_schema, make_service(FixedLabelModel("שדרוג"))
        )
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        assert label_of(db) == "שדרוג"

        sync._classifier = make_service(ExplodingModel())  # noqa: SLF001
        sync.push(change_record(updated="2026-06-05 10:00:00", description="rewritten"))

        assert label_of(db) == "שדרוג"

    def test_the_failure_is_persisted_with_a_non_sensitive_reason(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sensitive = "Customer ACME secret rollback procedure, contact 555-0100"
        sync, _model = self._sync_with_bug(session_factory, classification_schema)
        sync.push(change_record(updated="2026-06-05 09:00:00", description=sensitive))

        row = attempts(db)[-1]
        assert row.status == "internal_validation_error"
        assert row.failure_reason == "internal_validation_error"
        assert row.is_current is False
        # Identity and a code - never the record's own text.
        assert sensitive not in (row.failure_reason or "")
        assert sensitive not in (row.reason or "")

    def test_the_failure_is_logged_as_an_error_with_the_change_identity(
        self,
        session_factory: sessionmaker[Session],
        classification_schema: Any,
        caplog: Any,
    ) -> None:
        sensitive = "Customer ACME secret rollback procedure"
        sync, _model = self._sync_with_bug(session_factory, classification_schema)

        with caplog.at_level(logging.ERROR):
            sync.push(change_record(updated="2026-06-05 09:00:00", description=sensitive))

        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert any(r.message == "change_classification_internal_error" for r in errors)
        assert any(getattr(r, "change_sys_id", None) == sys_id("1") for r in errors)
        # The traceback is kept; the record's text is not.
        assert any(r.exc_info for r in errors)
        assert sensitive not in caplog.text

    def test_the_new_fingerprint_is_not_considered_current(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        sync, _model = self._sync_with_bug(session_factory, classification_schema)
        sync.push(change_record(updated="2026-06-05 09:00:00"))

        with session_factory() as session:
            current = repository.load_current(session, [sys_id("1")])[sys_id("1")]
        # No accepted classification exists. The change still carries the
        # live default and an eligibility row - that is what makes it
        # retryable - but no accepted fingerprint, so it is not "current" in
        # the sense that would skip the model on the next pass.
        assert current.db_change_type == DEFAULT_CHANGE_TYPE
        assert not current.is_current_for("any-hash", "any-version")

    def test_a_later_retry_classifies_the_same_input(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """The record must not be stranded by the bug."""
        sync, _model = self._sync_with_bug(session_factory, classification_schema)
        sync.push(change_record(updated="2026-06-05 09:00:00"))
        failed_fingerprint = attempts(db)[-1].input_fingerprint

        recovered = FixedLabelModel("שדרוג")
        outcome = classify_all(session_factory, make_service(recovered), dry_run=False)

        assert outcome.eligible == 1
        assert recovered.calls == 1
        assert label_of(db) == "שדרוג"
        # The retry covered exactly the input that failed.
        assert attempts(db)[-1].input_fingerprint == failed_fingerprint
        assert attempts(db)[-1].is_current is True

    def test_one_broken_record_does_not_lose_the_rest_of_the_batch(
        self, session_factory: sessionmaker[Session], classification_schema: Any, db: Session
    ) -> None:
        """A per-change failure is isolated to that change."""
        SyncHarness(session_factory, classification_schema, None).push(
            change_record(updated="2026-06-05 09:00:00", seed="1")
        )

        class BrokenForOne(FixedLabelModel):
            def classify(self, prompt: str) -> Any:
                if "CHG-broken" in prompt or "broken" in prompt:
                    raise AttributeError("classifier bug")
                return super().classify(prompt)

        harness = SyncHarness(session_factory, classification_schema, None)
        harness.push(
            change_record(
                updated="2026-06-05 09:00:00", seed="2", short_description="broken record"
            )
        )

        outcome = classify_all(session_factory, make_service(BrokenForOne("שדרוג")), dry_run=False)

        assert outcome.scanned == 2
        assert outcome.accepted == 1
        assert outcome.invalid_response == 1
        assert label_of(db, "1") == "שדרוג"
        # The broken one keeps the live default rather than an answer it never
        # got. It is not stranded: no accepted fingerprint was stored, so the
        # next backfill picks it up again.
        assert label_of(db, "2") == DEFAULT_CHANGE_TYPE
