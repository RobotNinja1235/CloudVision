"""``schema_prepared`` must mean the database can hold what the cutover writes.

The check asked whether the Change display columns existed. A database at
``0015`` answers yes to that and would still reject any team name longer than
32 characters - halfway through the authoritative import, inside a maintenance
window, holding the global sync lock.

So the shapes are constructed here rather than argued about: the columns are
narrowed back to ``VARCHAR(32)`` on the dedicated test database, the production
check is asked, and the column is restored.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.changeforge import STAGE_MAINTENANCE_ENTERED, STAGE_SCHEMA_PREPARED
from app.services.changeforge import cutover
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

CHANGE = "change_request"
DISPLAY_COLUMNS = ("assignment_group", "business_service")


def set_type(engine: Engine, column: str, ddl_type: str) -> None:
    """Reshape one Change column on the dedicated test database.

    Guarded by the shared gate rather than trusted: this is DDL, and the whole
    point of the test is to produce a schema the cutover must refuse.
    """
    assert_dedicated_test_database(engine.url, what="the schema_prepared shape tests")
    with engine.begin() as connection:
        connection.execute(
            text(f"ALTER TABLE {CHANGE} ALTER COLUMN {column} TYPE {ddl_type}")  # noqa: S608
        )


@pytest.fixture
def restore_display_columns(schema_engine: Engine) -> Iterator[None]:
    """Put both columns back to TEXT however the test leaves them."""
    yield
    for column in DISPLAY_COLUMNS:
        set_type(schema_engine, column, "TEXT")


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


def display_problems(session: Session) -> list[str]:
    """Only the problems about the display columns."""
    return [
        problem
        for problem in cutover.schema_problems(session)
        if any(column in problem for column in DISPLAY_COLUMNS)
    ]


class TestTheDisplayColumnsMustBeUnbounded:
    def test_case_a_the_migrated_shape_is_accepted(self, db: Session) -> None:
        """Both TEXT - the shape 0016 produces."""
        assert display_problems(db) == []
        assert cutover.schema_problems(db) == []

    @pytest.mark.parametrize("narrowed", DISPLAY_COLUMNS)
    def test_case_c_narrowing_either_column_alone_fails(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        restore_display_columns: None,
        narrowed: str,
    ) -> None:
        """One column right and the other wrong is still not prepared.

        Parametrised over both, because a check written for one of them would
        pass this suite while leaving the other able to reject a real name.
        """
        set_type(schema_engine, narrowed, "VARCHAR(32)")

        with session_factory() as session:
            problems = display_problems(session)

        assert len(problems) == 1
        assert narrowed in problems[0]
        assert "0016" in problems[0], "the message must say which migration is missing"

    def test_case_b_the_pre_0016_shape_fails(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        restore_display_columns: None,
    ) -> None:
        """Both VARCHAR(32) - a database at 0015.

        Every column the earlier check asked about is present, which is exactly
        why presence was not enough.
        """
        for column in DISPLAY_COLUMNS:
            set_type(schema_engine, column, "VARCHAR(32)")

        with session_factory() as session:
            problems = display_problems(session)

        assert len(problems) == 2
        assert cutover.schema_problems(session) != []

    def test_a_wider_bound_is_still_refused(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        restore_display_columns: None,
    ) -> None:
        """The requirement is unbounded, not "bigger than 32".

        A guessed 64 would only move the failure to the next longer name, and
        would pass a check written as a minimum width.
        """
        set_type(schema_engine, "assignment_group", "VARCHAR(255)")

        with session_factory() as session:
            problems = display_problems(session)

        assert len(problems) == 1
        assert "255" in problems[0]

    def test_the_other_mirrors_are_not_examined(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
    ) -> None:
        """Their VARCHAR(32) reference columns are correct and must stay.

        Asserted as the absence of a complaint while they are, in fact, bounded
        - so a check that widened its scope to every mirror would fail here.
        """
        with schema_engine.connect() as connection:
            bound = connection.execute(
                text(
                    "SELECT character_maximum_length FROM information_schema.columns "
                    "WHERE table_name = 'incident' AND column_name = 'assignment_group'"
                )
            ).scalar_one()
        assert bound == 32, "the incident mirror should still bound its reference column"

        with session_factory() as session:
            assert cutover.schema_problems(session) == []


class TestCompletionIsUnreachableFromAPartialSchema:
    """CV-CF-CLOSE-002 depends on this check being honest.

    ``complete()`` refuses until every declared stage is recorded, and
    ``schema_prepared`` is one of them. If the schema check passes a database
    that cannot hold a display name, the stage is recorded, and ``COMPLETED``
    becomes reachable from a partially migrated database - the guarantee is
    only as strong as what the check actually verifies.
    """

    def test_the_stage_is_not_recorded_when_the_shape_is_wrong(
        self,
        schema_engine: Engine,
        session_factory: sessionmaker[Session],
        restore_display_columns: None,
    ) -> None:
        set_type(schema_engine, "assignment_group", "VARCHAR(32)")

        with session_factory() as session:
            session.execute(text("DELETE FROM changeforge_cutover"))
            session.commit()
            cutover.begin(session)
            cutover.record_stage(session, STAGE_MAINTENANCE_ENTERED)
            session.commit()

            # What the job does: verify, and record only if it passed.
            problems = cutover.schema_problems(session)
            assert problems, "the wrong shape must be reported"
            if not problems:  # pragma: no cover - the job's own guard
                cutover.record_stage(session, STAGE_SCHEMA_PREPARED)
                session.commit()

            row = cutover.load_state(session)
            assert not cutover.stage_done(row, STAGE_SCHEMA_PREPARED)
            assert STAGE_SCHEMA_PREPARED in cutover.missing_required_stages(row)

            with pytest.raises(cutover.CutoverStateError, match=STAGE_SCHEMA_PREPARED):
                cutover.complete(session)

            session.execute(text("DELETE FROM changeforge_cutover"))
            session.commit()

    def test_the_stage_is_recordable_on_the_migrated_shape(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            assert cutover.schema_problems(session) == []
            session.execute(text("DELETE FROM changeforge_cutover"))
            session.commit()
            cutover.begin(session)
            cutover.record_stage(session, STAGE_SCHEMA_PREPARED)
            session.commit()

            row = cutover.load_state(session)
            assert cutover.stage_done(row, STAGE_SCHEMA_PREPARED)

            session.execute(text("DELETE FROM changeforge_cutover"))
            session.commit()
