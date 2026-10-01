"""DCI publication against real PostgreSQL.

The properties worth pinning are about what survives a bad run and what a
repeated run does *not* create - constraints and transactions, not Python.
"""

from __future__ import annotations

import io
import logging
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import HumanFormatter, JsonFormatter
from app.models.dci import DciLink, DciObservation, DciSite
from app.models.sync import SyncRun, SyncState
from app.services.dci import contract
from app.services.dci.grafana import GrafanaSourceError
from app.services.dci.ingest import (
    OUTCOME_BUSY,
    OUTCOME_FAILED,
    OUTCOME_PUBLISHED,
    OUTCOME_REJECTED,
)
from tests.schema.dci_support import clear, publish_rows, service
from tests.services.dci.builders import (
    EAST,
    NORTH,
    SITES,
    SOUTH,
    T0,
    TOKEN,
    WEST,
    both_ways,
    inventory,
    row,
    sparse_rows,
)
from tests.services.dci.fakes import FakeGrafana, answering, frame, read

pytestmark = pytest.mark.integration


def count(db: Session, model: type) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


def active_links(db: Session) -> set[str]:
    return set(db.scalars(select(DciLink.display_name).where(DciLink.active.is_(True))))


def state(db: Session) -> SyncState | None:
    return db.scalars(select(SyncState).where(SyncState.source_name == "grafana")).one_or_none()


@pytest.fixture(autouse=True)
def _empty(db: Session) -> None:
    clear(db)


class TestPublication:
    def test_an_accepted_run_publishes_sites_circuits_observations_and_a_marker(
        self, db: Session
    ) -> None:
        outcome = publish_rows(db, sparse_rows(down={"D-3"}), T0)

        assert outcome.outcome == OUTCOME_PUBLISHED
        assert outcome.detail["observations_inserted"] == 5
        assert set(db.scalars(select(DciSite.site_key))) == set(SITES)
        assert count(db, DciLink) == 5
        assert count(db, DciObservation) == 5
        assert state(db).last_successful_watermark == T0
        assert state(db).last_successful_run_id == outcome.run_id
        run = db.get(SyncRun, outcome.run_id)
        assert run.status == "succeeded"
        assert run.run_type == "grafana_sync"
        assert run.extra["pairs"] == 3
        assert run.extra["status_down"] == 1

    def test_families_and_statuses_are_stored_in_the_accepted_spellings(self, db: Session) -> None:
        publish_rows(db, sparse_rows(down={"O-1"}), T0)

        assert set(db.scalars(select(DciLink.link_type))) == {"data", "OOB"}
        assert set(db.scalars(select(DciObservation.status))) == {"up", "down"}

    def test_the_same_answer_twice_creates_nothing_new(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        again = publish_rows(db, sparse_rows(), T0)

        assert again.outcome == OUTCOME_PUBLISHED
        assert again.detail["observations_inserted"] == 0
        assert again.detail["links_inserted"] == 0
        assert count(db, DciLink) == 5
        assert count(db, DciObservation) == 5

    def test_a_later_poll_adds_one_observation_per_circuit(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        publish_rows(db, sparse_rows(), T0 + timedelta(minutes=5))

        assert count(db, DciLink) == 5
        assert count(db, DciObservation) == 10

    def test_a_line_reported_from_both_ends_is_one_row(self, db: Session) -> None:
        rows = both_ways(NORTH, SOUTH, "X") + [row(EAST, WEST, "Y")]
        publish_rows(db, rows, T0)

        assert count(db, DciLink) == 2


class TestNothingChangesOnFailure:
    def test_a_rejected_run_keeps_the_previous_projection(self, db: Session) -> None:
        good = publish_rows(db, sparse_rows(), T0)
        three_sites = [row("p", "q", "1"), row("q", "r", "2")]
        bad = publish_rows(db, three_sites, T0 + timedelta(minutes=5))

        assert bad.outcome == OUTCOME_REJECTED
        assert bad.reason == contract.ERROR_SITE_COUNT_INVALID
        assert state(db).last_successful_run_id == good.run_id
        assert state(db).last_successful_watermark == T0
        assert set(db.scalars(select(DciSite.site_key).where(DciSite.active.is_(True)))) == set(
            SITES
        )
        assert count(db, DciObservation) == 5
        run = db.get(SyncRun, bad.run_id)
        assert run.status == "failed"
        assert run.extra["error_kind"] == contract.ERROR_SITE_COUNT_INVALID
        assert run.extra["rejected"] is True

    def test_a_source_failure_keeps_the_previous_projection_and_records_why(
        self, db: Session
    ) -> None:
        good = publish_rows(db, sparse_rows(), T0)

        def unreachable():  # noqa: ANN202
            raise GrafanaSourceError(
                contract.ERROR_AUTHENTICATION, f"GET /api/x -> 401: bad key {TOKEN}"
            )

        outcome = service(db, unreachable).run(trigger="test")

        assert outcome.outcome == OUTCOME_FAILED
        assert outcome.reason == contract.ERROR_AUTHENTICATION
        assert state(db).last_successful_run_id == good.run_id
        run = db.get(SyncRun, outcome.run_id)
        assert run.status == "failed"
        assert TOKEN not in (run.error_summary or "")

    def test_a_rejected_run_does_not_count_towards_absence(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        for minute in (5, 10, 15, 20):
            publish_rows(db, [row("p", "q", "1")], T0 + timedelta(minutes=minute))

        assert len(active_links(db)) == 5
        assert all(
            (link.extra or {}).get("missing_runs", 0) == 0 for link in db.scalars(select(DciLink))
        )

    def test_a_held_lock_runs_nothing(self, db: Session) -> None:
        outcome = service(db, lambda: inventory(sparse_rows()), lock_free=False).run(trigger="t")

        assert outcome.outcome == OUTCOME_BUSY
        assert db.scalar(select(func.count()).where(SyncRun.source_name == "grafana")) == 0

    def test_tables_that_only_together_name_every_field_change_nothing(self, db: Session) -> None:
        """CV-19-003, end to end: three such polls used to empty the inventory."""
        publish_rows(db, sparse_rows(), T0)
        broken = FakeGrafana(
            query=answering(
                frame({"dc": [], "peer": [], "line": []}), frame({"type": [], "status": []})
            )
        )
        for _ in range(3):
            outcome = service(db, lambda: read(broken)).run(trigger="test")
            assert (outcome.outcome, outcome.reason) == (
                OUTCOME_FAILED,
                contract.ERROR_RESPONSE_MALFORMED,
            )

        assert len(active_links(db)) == 5
        assert all(
            (link.extra or {}).get("missing_runs", 0) == 0 for link in db.scalars(select(DciLink))
        )

    def test_an_unexpected_error_still_ends_the_run(self, db: Session) -> None:
        """CV-19-007: no exception may leave a run `running`."""

        def exploding():  # noqa: ANN202
            raise KeyError("something nobody anticipated")

        outcome = service(db, exploding).run(trigger="test")

        assert (outcome.outcome, outcome.reason) == (OUTCOME_FAILED, contract.ERROR_INTERNAL)
        run = db.get(SyncRun, outcome.run_id)
        assert run.status == "failed"
        assert run.finished_at is not None
        assert run.extra["error_kind"] == contract.ERROR_INTERNAL

    def test_an_unexpected_error_does_not_print_the_token(self, db: Session) -> None:
        """CV-19-009, as the review reproduced it: an unanticipated exception
        quoting the configured token, through the production service path and
        both formatters. The stored summary was already safe; the traceback in
        the log was not."""
        fake = "cv-fake-configured-grafana-token-cv19009"

        def exploding():  # noqa: ANN202
            raise RuntimeError(f"upstream rejected Authorization: Bearer {fake} (token={fake})")

        stream = io.StringIO()
        logger = logging.getLogger("app.services.dci.ingest")
        handlers = []
        for formatter in (JsonFormatter(), HumanFormatter()):
            handler = logging.StreamHandler(stream)
            handler.setFormatter(formatter)
            logger.addHandler(handler)
            handlers.append(handler)
        try:
            outcome = service(db, exploding, token=fake).run(trigger="test")
        finally:
            for handler in handlers:
                logger.removeHandler(handler)

        output = stream.getvalue()
        assert outcome.reason == contract.ERROR_INTERNAL
        assert "dci_run_crashed" in output
        assert "Traceback" in output  # still diagnosable
        assert fake not in output
        assert fake not in (db.get(SyncRun, outcome.run_id).error_summary or "")

    def test_a_run_left_running_by_a_dead_process_is_closed_by_the_next(self, db: Session) -> None:
        orphan = SyncRun(
            source_name="grafana",
            source_table="dci",
            run_type="grafana_sync",
            status="running",
            extra={},
        )
        db.add(orphan)
        db.flush()

        outcome = publish_rows(db, sparse_rows(), T0)

        db.refresh(orphan)
        assert (orphan.status, orphan.extra["error_kind"]) == ("failed", contract.ERROR_ABANDONED)
        assert orphan.finished_at is not None
        assert db.get(SyncRun, outcome.run_id).status == "succeeded"


class TestSampleCorrections:
    """A source re-reporting a stored instant differently is counted, not hidden."""

    def test_a_disagreeing_resend_is_counted_and_the_first_report_kept(self, db: Session) -> None:
        stamp = int((T0 - timedelta(minutes=1)).timestamp() * 1000)
        fields = {
            "site": "dc",
            "peer": "peer",
            "line": "line",
            "type": "type",
            "status": "status",
            "time": "ts",
        }

        def poll(status: str):  # noqa: ANN202
            rows = [
                row(NORTH, SOUTH, "D-1", status=status, ts=stamp),
                row(EAST, WEST, "D-2", ts=stamp),
            ]
            snapshot = inventory(rows, queried_at=T0)
            return service(db, lambda: snapshot, clock=lambda: T0, fields=fields).run(
                trigger="test"
            )

        first = poll("up")
        second = poll("down")

        assert first.detail["observation_conflicts"] == 0
        assert second.detail["observations_inserted"] == 0
        assert second.detail["observation_conflicts"] == 1
        assert set(db.scalars(select(DciObservation.status))) == {"up"}
        assert db.get(SyncRun, second.run_id).extra["observation_conflicts"] == 1

    def test_an_identical_resend_is_not_a_conflict(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        again = publish_rows(db, sparse_rows(), T0)
        assert again.detail["observation_conflicts"] == 0


class TestAbsenceIsNotDeletion:
    def test_a_missing_circuit_is_deactivated_only_after_the_grace_runs(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        without_d2 = [r for r in sparse_rows() if r["line"] != "D-2"]

        publish_rows(db, without_d2, T0 + timedelta(minutes=5))
        publish_rows(db, without_d2, T0 + timedelta(minutes=10))
        assert "D-2" in active_links(db)

        publish_rows(db, without_d2, T0 + timedelta(minutes=15))
        assert "D-2" not in active_links(db)
        link = db.scalars(select(DciLink).where(DciLink.display_name == "D-2")).one()
        assert link.extra["deactivated_because"] == "absent"
        # History is kept: its observations are still there.
        assert db.scalar(select(func.count()).where(DciObservation.dci_link_id == link.id)) == 1

    def test_a_circuit_that_returns_is_the_same_circuit(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        original = db.scalars(select(DciLink.id).where(DciLink.display_name == "D-2")).one()
        without_d2 = [r for r in sparse_rows() if r["line"] != "D-2"]
        for minute in (5, 10, 15):
            publish_rows(db, without_d2, T0 + timedelta(minutes=minute))

        publish_rows(db, sparse_rows(), T0 + timedelta(minutes=20))

        link = db.scalars(select(DciLink).where(DciLink.display_name == "D-2")).one()
        assert link.id == original
        assert link.active is True
        assert link.extra["missing_runs"] == 0

    def test_a_site_that_leaves_takes_its_circuits_with_it(self, db: Session) -> None:
        publish_rows(db, sparse_rows(), T0)
        renamed = [
            {
                **r,
                "dc": "west renamed" if r["dc"] == WEST else r["dc"],
                "peer": "west renamed" if r["peer"] == WEST else r["peer"],
            }
            for r in sparse_rows()
        ]
        publish_rows(db, renamed, T0 + timedelta(minutes=5))

        old = db.scalars(select(DciSite).where(DciSite.site_key == WEST)).one()
        assert old.active is False
        gone = db.scalars(
            select(DciLink).where((DciLink.site_a_id == old.id) | (DciLink.site_b_id == old.id))
        ).all()
        assert gone and all(not link.active for link in gone)
        assert all(link.extra["deactivated_because"] == "site_removed" for link in gone)
