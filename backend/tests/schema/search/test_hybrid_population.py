"""One population drives both halves of a hybrid answer.

A hybrid turn reports a number from PostgreSQL and a narrative from retrieval.
If those two are computed over different sets of records, the answer says "four
changes" and then describes a fifth - and every part of the output looks
correct, because each half is internally consistent. Nothing in the response
reveals the disagreement.

The two ways it used to be able to diverge, both fixed and both pinned here:

**Wrong column.** The semantic half bounded ``SearchDocument.source_version``,
which is the indexed document's *update* stamp, while the structured half
bounded whichever mirror column the question's ``TimeAxis`` named. For a
question about when records were opened those are different sets, and the
difference grows with every edit made after creation.

**Wrong bracket.** The structured half is half-open (``>= start``, ``< end``);
the index-metadata predicate was inclusive at the end (``<= end``). A record
landing exactly on the boundary was in one population and not the other.

Both halves now come from :func:`structured_queries.constraints`, so they are
the same predicates over the same columns by construction. These tests go
through the Phase 11 retrieval adapter rather than assembling ``SearchFilters``
by hand - the adapter is where the bug lived, and a test that bypasses it would
prove nothing about it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.services.assistant import retrieval_adapter
from app.services.assistant.plans import (
    PlanFilters,
    QuestionPlan,
    Route,
    StructuredOperation,
    StructuredRequest,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.structured_queries import eligible_identities
from app.services.search.embedding import DeterministicFakeEmbeddingBackend
from tests.schema.search.conftest import NOW, add_change, builder

pytestmark = pytest.mark.integration

TEAM_A = "a" * 32
TEAM_B = "b" * 32

WINDOW_START = NOW
WINDOW_END = NOW + timedelta(days=7)


def _hybrid_plan(
    *,
    time_range: TimeRange | None = None,
    filters: PlanFilters | None = None,
) -> QuestionPlan:
    return QuestionPlan(
        route=Route.HYBRID,
        question="מה קרה בשינויים האלה?",
        normalized_question="מה קרה בשינויים האלה?",
        semantic_query="database migration",
        source_tables=("change_request",),
        time_range=time_range,
        filters=filters or PlanFilters(),
        structured_request=StructuredRequest(
            operation=StructuredOperation.COUNT_RECORDS, table="change_request"
        ),
    )


def _structured_population(db: Session, plan: QuestionPlan) -> set[str]:
    """Exactly what the structured half would count."""
    statement = eligible_identities(
        "change_request", filters=plan.filters, time_range=plan.time_range
    )
    return set(db.execute(statement).scalars().all())


def _semantic_population(
    session_factory: sessionmaker[Session],
    backend: DeterministicFakeEmbeddingBackend,
    plan: QuestionPlan,
) -> set[str]:
    """What retrieval was allowed to rank, through the real adapter.

    ``top_k`` is well above the seeded corpus so ranking cannot be what removes
    a record - anything missing was excluded by the population, which is the
    thing under test.
    """
    outcome = retrieval_adapter.retrieve(session_factory, backend, plan, top_k=50)
    assert outcome.available, outcome.unavailable_reason
    return {result.source_identity for result in outcome.results}


def _seed(db: Session, sys_id: str, *, created, updated, team: str, title: str) -> None:
    row = add_change(
        db,
        sys_id,
        number=f"CHG{sys_id[:7]}",
        title=title,
        created=created,
        updated=updated,
    )
    row.assignment_group = team


class TestPopulationEquality:
    def test_a_created_window_selects_the_same_records_on_both_paths(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        inside = "1" * 32
        outside = "2" * 32
        _seed(
            db,
            inside,
            created=WINDOW_START + timedelta(days=1),
            updated=WINDOW_START + timedelta(days=1),
            team=TEAM_A,
            title="database migration inside",
        )
        _seed(
            db,
            outside,
            created=WINDOW_START - timedelta(days=5),
            updated=WINDOW_START - timedelta(days=5),
            team=TEAM_A,
            title="database migration outside",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        structured = _structured_population(db, plan)
        semantic = _semantic_population(session_factory, backend, plan)

        assert structured == {inside}
        assert semantic == structured, "the two halves described different records"

    def test_a_record_edited_after_the_window_stays_in_a_created_population(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The case the old implementation got wrong.

        Created inside the window, updated long after it. A semantic half
        bounded by the indexed *update* stamp drops this record; the structured
        half counts it. The number and the narrative then disagree, and the
        narrative is the one that looks incomplete.
        """
        edited = "3" * 32
        _seed(
            db,
            edited,
            created=WINDOW_START + timedelta(days=1),
            updated=WINDOW_END + timedelta(days=30),
            team=TEAM_A,
            title="database migration edited later",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        assert _structured_population(db, plan) == {edited}
        assert _semantic_population(session_factory, backend, plan) == {edited}

    def test_a_record_created_before_but_edited_inside_is_excluded(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The mirror image, and the one that silently *adds* records.

        Bounding by the update stamp would pull this into a question about
        what was opened that week.
        """
        touched = "4" * 32
        _seed(
            db,
            touched,
            created=WINDOW_START - timedelta(days=40),
            updated=WINDOW_START + timedelta(days=2),
            team=TEAM_A,
            title="database migration touched",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        assert _structured_population(db, plan) == set()
        assert _semantic_population(session_factory, backend, plan) == set()

    def test_an_updated_window_selects_the_same_records_on_both_paths(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The other supported axis, so the fix is not created-time only."""
        touched = "5" * 32
        untouched = "6" * 32
        _seed(
            db,
            touched,
            created=WINDOW_START - timedelta(days=40),
            updated=WINDOW_START + timedelta(days=2),
            team=TEAM_A,
            title="database migration touched",
        )
        _seed(
            db,
            untouched,
            created=WINDOW_START - timedelta(days=40),
            updated=WINDOW_START - timedelta(days=39),
            team=TEAM_A,
            title="database migration untouched",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.UPDATED, label="השבוע")
        )
        structured = _structured_population(db, plan)
        assert structured == {touched}
        assert _semantic_population(session_factory, backend, plan) == structured


class TestBoundaries:
    def test_the_start_instant_is_inside_both_populations(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        on_start = "7" * 32
        _seed(
            db,
            on_start,
            created=WINDOW_START,
            updated=WINDOW_START,
            team=TEAM_A,
            title="database migration on the start boundary",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        assert _structured_population(db, plan) == {on_start}
        assert _semantic_population(session_factory, backend, plan) == {on_start}

    def test_the_end_instant_is_outside_both_populations(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """Half-open, on both paths.

        The index-metadata predicate bracketed this inclusively while the
        structured query did not, so a record landing exactly here was counted
        by one half and described by the other.
        """
        on_end = "8" * 32
        _seed(
            db,
            on_end,
            created=WINDOW_END,
            updated=WINDOW_END,
            team=TEAM_A,
            title="database migration on the end boundary",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        assert _structured_population(db, plan) == set()
        assert _semantic_population(session_factory, backend, plan) == set(), (
            "the end instant was included on the semantic side only"
        )


class TestTeamAndTime:
    def test_team_and_window_together_agree(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        wanted = "9" * 32
        wrong_team = "e" * 32
        wrong_time = "f" * 32
        _seed(
            db,
            wanted,
            created=WINDOW_START + timedelta(days=1),
            updated=WINDOW_START + timedelta(days=1),
            team=TEAM_A,
            title="database migration wanted",
        )
        _seed(
            db,
            wrong_team,
            created=WINDOW_START + timedelta(days=1),
            updated=WINDOW_START + timedelta(days=1),
            team=TEAM_B,
            title="database migration other team",
        )
        _seed(
            db,
            wrong_time,
            created=WINDOW_START - timedelta(days=20),
            updated=WINDOW_START - timedelta(days=20),
            team=TEAM_A,
            title="database migration earlier",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע"),
            filters=PlanFilters(teams=(TEAM_A,)),
        )
        structured = _structured_population(db, plan)
        assert structured == {wanted}
        assert _semantic_population(session_factory, backend, plan) == structured

    def test_a_window_with_no_team_still_constrains_both(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The regression this hides behind.

        With no team the old code took the "nothing the index cannot express"
        branch and skipped the eligibility subquery entirely, falling back to
        the update-stamp predicate. So the unconstrained-team case was exactly
        the one that used the wrong column.
        """
        inside = "1" * 32
        outside = "2" * 32
        _seed(
            db,
            inside,
            created=WINDOW_START + timedelta(days=1),
            updated=WINDOW_END + timedelta(days=60),
            team=TEAM_A,
            title="database migration inside",
        )
        _seed(
            db,
            outside,
            created=WINDOW_START - timedelta(days=60),
            updated=WINDOW_START + timedelta(days=1),
            team=TEAM_B,
            title="database migration outside",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע")
        )
        structured = _structured_population(db, plan)
        assert structured == {inside}
        assert _semantic_population(session_factory, backend, plan) == structured


class TestUnconstrainedIsUnchanged:
    def test_a_plan_with_no_constraints_builds_no_subquery(self) -> None:
        """An unconstrained question should not pay for a subquery.

        It also proves the Phase 10 no-filter path is still reachable exactly
        as it was.
        """
        plan = _hybrid_plan()
        assert retrieval_adapter.eligibility_for(plan) is None
        filters = retrieval_adapter.filters_for(plan)
        assert filters.eligible_identities is None
        assert filters.updated_from is None
        assert filters.updated_to is None

    def test_a_constrained_plan_never_uses_the_update_stamp(self) -> None:
        """The corrected contract, stated directly.

        ``updated_from``/``updated_to`` bound the indexed document version.
        Whatever the question's axis, the population is decided against the
        mirror column that axis names - so these stay unset.
        """
        plan = _hybrid_plan(
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.UPDATED, label="השבוע")
        )
        filters = retrieval_adapter.filters_for(plan)
        assert filters.updated_from is None
        assert filters.updated_to is None
        assert filters.eligible_identities is not None


class TestExactRecordsAreNotWindowed:
    def test_a_named_record_survives_a_window_that_would_exclude_it(
        self,
        db: Session,
        session_factory: sessionmaker[Session],
        backend: DeterministicFakeEmbeddingBackend,
        schema_engine: Engine,
    ) -> None:
        """The window says which records to consider, not which named record
        to believe in."""
        from app.services.assistant.plans import RecordRef

        named = "d" * 32
        _seed(
            db,
            named,
            created=WINDOW_START - timedelta(days=400),
            updated=WINDOW_START - timedelta(days=400),
            team=TEAM_A,
            title="database migration long ago",
        )
        db.commit()
        assert builder(session_factory, backend).build().activated

        plan = QuestionPlan(
            route=Route.SEMANTIC,
            question="מה קרה ב-CHGddddddd?",
            normalized_question="מה קרה ב-CHGddddddd?",
            semantic_query="database migration",
            source_tables=("change_request",),
            exact_records=(RecordRef(table="change_request", sys_id=named),),
            time_range=TimeRange(WINDOW_START, WINDOW_END, TimeAxis.CREATED, label="השבוע"),
        )
        assert _semantic_population(session_factory, backend, plan) == {named}
