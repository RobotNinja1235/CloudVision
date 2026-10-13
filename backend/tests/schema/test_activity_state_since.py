"""When an activity entered the status it has now, executed against real PostgreSQL.

The record says how long ago an activity was approved or finished. The mirror holds only
the latest row, so the moment comes from the transitions CloudVision observed
(``change_state_history``). What matters is a property of the data: the newest entry *into
the current state* decides, a transition into another state does not count, and when the
moment was never seen the answer is "not known" - never the last update of anything else.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.models.change_analysis import ChangeStateHistory
from app.models.servicenow import (
    CHANGE_U_STATE_AWAITING_EXECUTION,
    CHANGE_U_STATE_CANCELED,
    CHANGE_U_STATE_CLOSED,
    CHANGE_U_STATE_IMPLEMENT,
    ChangeRequest,
)
from app.services.activity_coordination import detail

pytestmark = pytest.mark.integration

A = "a" * 32
B = "b" * 32
C = "c" * 32

T0 = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)


def change(seed: str, state: int | None, *, actual_end: datetime | None = None) -> ChangeRequest:
    return ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=f"activity {seed}",
        sys_created_on=datetime(2026, 9, 1, tzinfo=UTC),
        sys_updated_on=datetime(2026, 10, 7, tzinfo=UTC),  # the last change of anything
        u_state=state,
        u_type=0,
        assignment_group="Data",
        business_service="PostgreSQL",
        start_date=T0 + timedelta(days=3),
        end_date=T0 + timedelta(days=3, hours=1),
        u_duration=timedelta(hours=1),
        db_duration=timedelta(hours=1),
        db_actual_end_date=actual_end,
    )


def moved(sys_id: str, before: int | None, after: int, at: datetime) -> ChangeStateHistory:
    return ChangeStateHistory(
        change_sys_id=sys_id, previous_state=before, new_state=after, source_sys_updated_on=at
    )


def populate(db: Session, rows: list[ChangeRequest], *history: ChangeStateHistory) -> None:
    db.execute(text("DELETE FROM change_state_history"))
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()
    db.add_all(history)
    db.flush()


def since(db: Session, sys_id: str) -> datetime | None:
    row = db.execute(select(ChangeRequest).where(ChangeRequest.sys_id == sys_id)).scalar_one()
    return detail.read_state_since(db, [row]).get(sys_id)


class TestWhenTheStatusWasEntered:
    def test_it_is_the_observed_transition_into_the_current_state(self, db: Session) -> None:
        populate(
            db,
            [change("a", CHANGE_U_STATE_AWAITING_EXECUTION)],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
        )

        assert since(db, A) == T0

    def test_a_transition_into_another_state_does_not_count(self, db: Session) -> None:
        # The activity went on to Implement and was sent back: only the entry into
        # *this* state is the answer, not the later or earlier moves.
        populate(
            db,
            [change("a", CHANGE_U_STATE_AWAITING_EXECUTION)],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
            moved(
                A,
                CHANGE_U_STATE_AWAITING_EXECUTION,
                CHANGE_U_STATE_IMPLEMENT,
                T0 + timedelta(hours=1),
            ),
            moved(
                A,
                CHANGE_U_STATE_IMPLEMENT,
                CHANGE_U_STATE_AWAITING_EXECUTION,
                T0 + timedelta(hours=2),
            ),
        )

        assert since(db, A) == T0 + timedelta(hours=2)

    def test_the_newest_entry_wins_not_the_oldest(self, db: Session) -> None:
        populate(
            db,
            [change("a", CHANGE_U_STATE_AWAITING_EXECUTION)],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
            moved(
                A,
                CHANGE_U_STATE_IMPLEMENT,
                CHANGE_U_STATE_AWAITING_EXECUTION,
                T0 + timedelta(days=1),
            ),
        )

        assert since(db, A) == T0 + timedelta(days=1)

    def test_an_activity_whose_transition_was_never_seen_has_no_moment(self, db: Session) -> None:
        # It was already there when CloudVision first saw it. `sys_updated_on` is the last
        # change of anything and is not offered in its place.
        populate(db, [change("a", CHANGE_U_STATE_AWAITING_EXECUTION)])

        assert since(db, A) is None

    def test_history_of_a_different_state_alone_is_not_an_answer(self, db: Session) -> None:
        populate(
            db,
            [change("a", CHANGE_U_STATE_AWAITING_EXECUTION)],
            moved(A, -5, -2, T0),
        )

        assert since(db, A) is None

    def test_an_activity_with_no_state_has_no_moment(self, db: Session) -> None:
        populate(db, [change("a", None)])

        assert since(db, A) is None


class TestAClosedActivity:
    def test_the_observed_transition_is_preferred(self, db: Session) -> None:
        populate(
            db,
            [change("a", CHANGE_U_STATE_CLOSED, actual_end=T0 + timedelta(hours=5))],
            moved(A, CHANGE_U_STATE_IMPLEMENT, CHANGE_U_STATE_CLOSED, T0),
        )

        assert since(db, A) == T0

    def test_without_a_transition_the_actual_end_is_used(self, db: Session) -> None:
        # ChangeForge sets it to the source time of the transition into Closed.
        populate(db, [change("a", CHANGE_U_STATE_CLOSED, actual_end=T0)])

        assert since(db, A) == T0

    def test_a_closed_activity_with_neither_has_no_moment(self, db: Session) -> None:
        populate(db, [change("a", CHANGE_U_STATE_CLOSED)])

        assert since(db, A) is None

    def test_an_actual_end_means_nothing_for_an_activity_that_is_not_closed(
        self, db: Session
    ) -> None:
        populate(
            db,
            [
                change("a", CHANGE_U_STATE_CANCELED, actual_end=T0),
                change("b", CHANGE_U_STATE_AWAITING_EXECUTION, actual_end=T0),
            ],
        )

        assert since(db, A) is None
        assert since(db, B) is None


class TestSeveralActivities:
    def test_each_is_decided_by_its_own_history(self, db: Session) -> None:
        populate(
            db,
            [
                change("a", CHANGE_U_STATE_AWAITING_EXECUTION),
                change("b", CHANGE_U_STATE_AWAITING_EXECUTION),
                change("c", CHANGE_U_STATE_CLOSED),
            ],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
            moved(B, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0 + timedelta(days=2)),
        )
        rows = list(db.scalars(select(ChangeRequest).order_by(ChangeRequest.sys_id)))

        result = detail.read_state_since(db, rows)

        assert result == {A: T0, B: T0 + timedelta(days=2)}

    def test_a_whole_set_is_one_statement(self, db: Session) -> None:
        populate(
            db,
            [change("a", CHANGE_U_STATE_AWAITING_EXECUTION), change("b", CHANGE_U_STATE_CLOSED)],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
        )
        rows = list(db.scalars(select(ChangeRequest)))
        statements: list[str] = []

        def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            detail.read_state_since(db, rows)
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert len(statements) == 1

    def test_nothing_to_look_up_asks_the_database_nothing(self, db: Session) -> None:
        statements: list[str] = []

        def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert detail.read_state_since(db, []) == {}
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert statements == []


class TestOnTheSummary:
    def test_the_summary_carries_it(self, db: Session) -> None:
        populate(
            db,
            [
                change("a", CHANGE_U_STATE_AWAITING_EXECUTION),
                change("b", CHANGE_U_STATE_AWAITING_EXECUTION),
            ],
            moved(A, -2, CHANGE_U_STATE_AWAITING_EXECUTION, T0),
        )

        one = detail.read_summary(db, A)
        many = detail.read_summaries(db, [A, B])

        assert one is not None and one.state_since == T0
        assert many[A].state_since == T0
        assert many[B].state_since is None
