"""CV-CF-IMPL-002 and 003: what the cutover must do before it may finish.

Both findings were the same mistake made twice. Each missing stage had a job of
its own that an operator could run afterwards, which made leaving it out look
like separation of concerns rather than what it was: a cutover that declares a
baseline authoritative without having fetched it, and declares itself finished
while search still answers from a generation full of Changes it just deleted.

So these tests do not check that the stages exist. They check that
``COMPLETED`` is unreachable without them, which is the only version of the
property that survives someone refactoring the sequence later.

**Both database URLs must name the test database.** ``run()`` takes its
advisory lock on the *application* engine - ``get_engine()``, driven by
``DATABASE_URL`` - while its data work goes through the injected session
factory bound to ``TEST_DATABASE_URL``. That split is correct for production,
where there is one database, and it is a trap here: with the two pointing
somewhere different, these tests write to the test database while locking
another one, and the lock behaviour they appear to exercise is not the lock
behaviour they get. The fixture below refuses to run rather than let that pass
quietly.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import changeforge_cutover as job
from app.models.change_analysis import ChangeClassification
from app.models.changeforge import (
    CUTOVER_COMPLETED,
    CUTOVER_IN_PROGRESS,
    CUTOVER_STAGES,
    STAGE_POPULATION_SYNCHRONIZED,
    STAGE_SCHEMA_PREPARED,
    STAGE_SEARCH_RECONCILED,
    ChangeForgeCutover,
)
from app.models.servicenow import ChangeRequest
from app.services.changeforge import cutover
from app.services.servicenow.models import LogicalDataset
from tests.database_safety import UnsafeTestDatabase, assert_single_test_database

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


@dataclass
class FakeImportResult:
    status: str = "succeeded"

    @property
    def succeeded(self) -> bool:
        return self.status == "succeeded"


@dataclass
class FakeImporter:
    """Records the window and datasets it was asked for."""

    result: FakeImportResult = field(default_factory=FakeImportResult)
    calls: list[tuple[Any, Any]] = field(default_factory=list)
    #: Changes to insert when the "import" runs, standing in for records that
    #: exist in ServiceNow and are missing locally.
    supplies: list[str] = field(default_factory=list)
    session_factory: Any = None

    def run(self, window: Any, *, datasets: Any = None, dry_run: bool = False) -> Any:
        self.calls.append((window, tuple(datasets or ())))
        if self.supplies and self.session_factory is not None:
            with self.session_factory() as session:
                for sys_id in self.supplies:
                    session.add(
                        ChangeRequest(
                            sys_id=sys_id,
                            number=f"CHG{sys_id[:6]}",
                            sys_created_on=NOW - timedelta(days=30),
                            sys_updated_on=NOW,
                            u_state=3,
                        )
                    )
                session.commit()
        return self.result


@dataclass
class FakeBuildOutcome:
    activated: bool = True
    generation_id: int | None = 42
    failure_reason: str | None = None


@dataclass
class FakeGenerationBuilder:
    outcome: FakeBuildOutcome = field(default_factory=FakeBuildOutcome)
    calls: int = 0

    def build(self, *, dry_run: bool = False, activate: bool = True) -> FakeBuildOutcome:
        self.calls += 1
        assert activate, "the cutover must activate the generation it builds"
        return self.outcome


@pytest.fixture(autouse=True)
def _one_dedicated_database(schema_engine: Engine) -> None:
    """Both engines must be the same database, and it must be disposable.

    An earlier version of this fixture compared the two URLs and stopped there.
    Agreement is necessary - this code locks through one engine and writes
    through the other - but it is not sufficient, because two URLs pointing at
    development agree perfectly. The shared gate asks both questions.

    Stated as a hard failure rather than a skip: a skip would read as "this
    environment cannot run these tests", when what has actually happened is
    that they would run, pass, and prove something else.
    """
    from app.db.session import get_engine

    try:
        assert_single_test_database(
            get_engine().url, schema_engine.url, what="the ChangeForge cutover-stage tests"
        )
    except UnsafeTestDatabase as exc:
        pytest.fail(str(exc))


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with Session(schema_engine) as session:
            session.execute(delete(ChangeClassification))
            session.execute(delete(ChangeRequest))
            session.execute(delete(ChangeForgeCutover))
            session.commit()

    wipe()
    yield
    wipe()


def state_of(session_factory: sessionmaker[Session]) -> str:
    with session_factory() as session:
        return cutover.current_state(session)


def stages_of(session_factory: sessionmaker[Session]) -> set[str]:
    with session_factory() as session:
        return set(cutover.completed_stages(cutover.load_state(session)))


class TestThePopulationIsFetchedBeforeItIsTrusted:
    """CV-CF-IMPL-002."""

    def test_the_cutover_synchronises_the_fixed_window_by_creation_time(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        importer = FakeImporter()
        builder = FakeGenerationBuilder()

        assert (
            job.run(
                session_factory,
                batch=100,
                importer=importer,
                generation_builder=builder,
            )
            == job.EXIT_OK
        )

        assert len(importer.calls) == 1, "the baseline was never synchronised"
        window, datasets = importer.calls[0]
        assert datasets == (LogicalDataset.CHANGES,), "the cutover touched another dataset"

        with session_factory() as session:
            row = cutover.load_state(session)
        assert window.from_timestamp == row.baseline_cutoff_at
        assert window.to_timestamp == row.cutover_at
        assert (window.to_timestamp - window.from_timestamp) == timedelta(days=365)

    def test_a_locally_missing_in_window_change_is_imported_before_completion(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """The scenario the finding names: the local database is incomplete.

        Without this stage the cutover would clean, reset and complete over
        whatever happened to be present, and call the result authoritative.
        """
        missing = "s1" + "0" * 30
        importer = FakeImporter(supplies=[missing], session_factory=session_factory)

        assert (
            job.run(
                session_factory,
                batch=100,
                importer=importer,
                generation_builder=FakeGenerationBuilder(),
            )
            == job.EXIT_OK
        )

        with session_factory() as session:
            assert session.get(ChangeRequest, missing) is not None

    def test_a_failed_synchronisation_stops_short_of_completed(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        importer = FakeImporter(result=FakeImportResult(status="failed"))
        builder = FakeGenerationBuilder()

        assert (
            job.run(session_factory, batch=100, importer=importer, generation_builder=builder)
            == job.EXIT_FAILED
        )

        assert state_of(session_factory) == CUTOVER_IN_PROGRESS
        assert STAGE_POPULATION_SYNCHRONIZED not in stages_of(session_factory)
        assert builder.calls == 0, "later stages ran after the population failed"

    def test_a_resume_does_not_re_import(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """The stage is persisted, so a second run skips work already done."""
        first = FakeImporter()
        job.run(
            session_factory,
            batch=100,
            importer=first,
            generation_builder=FakeGenerationBuilder(),
        )
        assert STAGE_POPULATION_SYNCHRONIZED in stages_of(session_factory)

        # A completed cutover refuses to start again; the point here is that
        # the recorded stage is what a resume would consult.
        with session_factory() as session:
            row = cutover.load_state(session)
            assert cutover.stage_done(row, STAGE_POPULATION_SYNCHRONIZED)


class TestSearchIsReconciledBeforeCompletion:
    """CV-CF-IMPL-003."""

    def test_the_cutover_builds_and_activates_a_generation(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        builder = FakeGenerationBuilder()

        assert (
            job.run(
                session_factory,
                batch=100,
                importer=FakeImporter(),
                generation_builder=builder,
            )
            == job.EXIT_OK
        )

        assert builder.calls == 1, "the Change corpus was never rebuilt"
        assert STAGE_SEARCH_RECONCILED in stages_of(session_factory)
        assert state_of(session_factory) == CUTOVER_COMPLETED

    def test_a_generation_that_does_not_activate_stops_short_of_completed(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """Otherwise search answers from a corpus describing deleted Changes.

        The cutover has by this point removed rows and dropped fields. Letting
        normal writers resume while retrieval still serves the old generation
        is exactly the semantically stale state the stage exists to prevent.
        """
        builder = FakeGenerationBuilder(
            outcome=FakeBuildOutcome(activated=False, failure_reason="incomplete")
        )

        assert (
            job.run(
                session_factory,
                batch=100,
                importer=FakeImporter(),
                generation_builder=builder,
            )
            == job.EXIT_FAILED
        )

        assert state_of(session_factory) == CUTOVER_IN_PROGRESS
        assert STAGE_SEARCH_RECONCILED not in stages_of(session_factory)

    def test_reconciliation_runs_after_the_population_is_final(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """Order matters: a corpus built before the cleanup would index rows
        the cutover is about to delete."""
        order: list[str] = []

        class OrderedImporter(FakeImporter):
            def run(self, window: Any, *, datasets: Any = None, dry_run: bool = False) -> Any:
                order.append("import")
                return super().run(window, datasets=datasets, dry_run=dry_run)

        class OrderedBuilder(FakeGenerationBuilder):
            def build(self, *, dry_run: bool = False, activate: bool = True) -> FakeBuildOutcome:
                order.append("search")
                return super().build(dry_run=dry_run, activate=activate)

        job.run(
            session_factory,
            batch=100,
            importer=OrderedImporter(),
            generation_builder=OrderedBuilder(),
        )

        assert order == ["import", "search"]


class TestEveryStageIsRecorded:
    def test_a_completed_cutover_recorded_all_of_them(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """A stage constant that nothing ever writes is the shape both of
        these findings took.

        This assertion used to carry ``- {"schema_prepared"}``. The exemption
        was the finding: a test written to prove no stage is declared without
        being recorded, with the one stage that was declared without being
        recorded subtracted from its own check. It is gone, and the cutover now
        records the stage after verifying the schema.
        """
        assert (
            job.run(
                session_factory,
                batch=100,
                importer=FakeImporter(),
                generation_builder=FakeGenerationBuilder(),
            )
            == job.EXIT_OK
        )

        recorded = stages_of(session_factory)
        missing = set(CUTOVER_STAGES) - recorded
        assert missing == set(), f"declared but never recorded: {sorted(missing)}"

    def test_the_schema_stage_is_recorded_by_the_normal_run(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        job.run(
            session_factory,
            batch=100,
            importer=FakeImporter(),
            generation_builder=FakeGenerationBuilder(),
        )

        assert STAGE_SCHEMA_PREPARED in stages_of(session_factory)

    def test_an_unprepared_schema_refuses_and_records_nothing(
        self,
        session_factory: sessionmaker[Session],
        clean: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verification failing must not record the stage that asserts it passed.

        Checked through the job rather than the helper: the question is whether
        the *caller* records unconditionally, which is the mistake the original
        contract made in a different form.
        """
        monkeypatch.setattr(
            cutover, "schema_problems", lambda session: ["change_request still carries work_start"]
        )
        importer = FakeImporter()
        builder = FakeGenerationBuilder()

        assert (
            job.run(session_factory, batch=100, importer=importer, generation_builder=builder)
            == job.EXIT_REFUSED
        )

        recorded = stages_of(session_factory)
        assert STAGE_SCHEMA_PREPARED not in recorded
        assert state_of(session_factory) == CUTOVER_IN_PROGRESS
        assert importer.calls == [], "no destructive stage may run on an unprepared schema"
        assert builder.calls == 0

    def test_completion_is_impossible_while_a_stage_is_missing(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        """Through the service, so a second caller cannot bypass it."""
        with session_factory() as session:
            cutover.begin(session)
            for stage in CUTOVER_STAGES[:-1]:
                cutover.record_stage(session, stage)
            session.commit()

            with pytest.raises(cutover.CutoverStateError, match=CUTOVER_STAGES[-1]):
                cutover.complete(session)

        assert state_of(session_factory) == CUTOVER_IN_PROGRESS


class TestTheCutoverGenerationSeesOnlyTheWindow:
    """CV-CF-CLOSE-001 at the level the finding actually bit.

    An out-of-window Change that survives cleanup does not merely sit in a
    table - it becomes a document in the corpus the cutover activates. The job
    proves the population equals the frozen window before it builds anything.
    """

    def test_an_out_of_window_change_is_removed_before_the_build(
        self, session_factory: sessionmaker[Session], clean: None
    ) -> None:
        after = "cf" + "0" * 30
        before = "cb" + "0" * 30
        with session_factory() as session:
            window = cutover.begin(session)
            session.commit()
            session.add(
                ChangeRequest(
                    sys_id=after,
                    number="CHGAFTER",
                    sys_created_on=window.cutover_at + timedelta(days=2),
                    sys_updated_on=window.cutover_at + timedelta(days=2),
                    u_state=3,
                )
            )
            session.add(
                ChangeRequest(
                    sys_id=before,
                    number="CHGBEFORE",
                    sys_created_on=window.baseline_cutoff_at - timedelta(days=2),
                    sys_updated_on=window.cutover_at,
                    u_state=3,
                )
            )
            session.commit()

        builder = FakeGenerationBuilder()
        assert (
            job.run(
                session_factory,
                batch=100,
                importer=FakeImporter(),
                generation_builder=builder,
            )
            == job.EXIT_OK
        )

        with session_factory() as session:
            assert session.get(ChangeRequest, after) is None, "the upper bound was not enforced"
            assert session.get(ChangeRequest, before) is None
        assert builder.calls == 1, "the generation is built once, after the population is right"

    def test_the_run_refuses_to_complete_on_a_violated_window(
        self,
        session_factory: sessionmaker[Session],
        clean: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With cleanup neutered, the invariant is the thing under test.

        It must stop the run before the generation is built, and leave
        ``IN_PROGRESS`` so the scheduler stays fenced.
        """
        monkeypatch.setattr(
            job.population,
            "remove_all_out_of_baseline",
            lambda session, window, batch=0: job.population.CleanupCounts(),
        )
        with session_factory() as session:
            window = cutover.begin(session)
            session.commit()
            session.add(
                ChangeRequest(
                    sys_id="cx" + "0" * 30,
                    number="CHGX",
                    sys_created_on=window.cutover_at + timedelta(days=1),
                    sys_updated_on=window.cutover_at + timedelta(days=1),
                    u_state=3,
                )
            )
            session.commit()

        builder = FakeGenerationBuilder()
        assert (
            job.run(
                session_factory,
                batch=100,
                importer=FakeImporter(),
                generation_builder=builder,
            )
            == job.EXIT_FAILED
        )

        assert builder.calls == 0, "no generation may be built from a non-compliant population"
        assert state_of(session_factory) == CUTOVER_IN_PROGRESS
        assert STAGE_SEARCH_RECONCILED not in stages_of(session_factory)
