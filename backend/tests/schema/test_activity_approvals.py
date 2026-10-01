"""The coordination meeting's approvals, executed against real PostgreSQL.

What matters here is a property of the data, not of Python: that the table is
append-only, that the *latest* event decides, that an approval remembers the plan
it was given for, and that "approved for a plan that has since moved" is told
apart from "approved". A test that mocked the session would pass for a query that
got every one of those wrong - `DISTINCT ON` with the wrong ordering returns the
oldest row, and nothing short of a database notices.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.activity_coordination import (
    ACTION_APPROVED,
    ACTION_REVOKED,
    ActivityApprovalEvent,
)
from app.models.servicenow import ChangeRequest
from app.services.activity_coordination import approvals

pytestmark = pytest.mark.integration

A = "a" * 32
B = "b" * 32
C = "c" * 32

START = datetime(2026, 10, 5, 6, tzinfo=UTC)
END = datetime(2026, 10, 5, 14, tzinfo=UTC)


def change(seed: str, start: datetime | None = START, end: datetime | None = END) -> ChangeRequest:
    return ChangeRequest(
        sys_id=seed * 32,
        number=f"CHG{seed * 7}",
        short_description=f"activity {seed}",
        sys_created_on=datetime(2026, 9, 1, tzinfo=UTC),
        sys_updated_on=datetime(2026, 9, 2, tzinfo=UTC),
        u_state=3,
        u_type=0,
        assignment_group="Data",
        business_service="PostgreSQL",
        start_date=start,
        end_date=end,
        u_duration=timedelta(hours=8),
        db_duration=timedelta(hours=8),
    )


def populate(db: Session, *rows: ChangeRequest) -> None:
    db.execute(text("DELETE FROM activity_approval_events"))
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()


def events_of(db: Session, sys_id: str) -> list[ActivityApprovalEvent]:
    """Everything recorded for one Change, oldest first."""
    return list(
        db.scalars(
            select(ActivityApprovalEvent)
            .where(ActivityApprovalEvent.change_sys_id == sys_id)
            .order_by(ActivityApprovalEvent.id)
        )
    )


def now_of(db: Session, sys_id: str) -> approvals.Approval | None:
    """The Change's approval against the plan the mirror holds right now."""
    row = db.execute(
        text("SELECT start_date, end_date FROM change_request WHERE sys_id = :s"),
        {"s": sys_id},
    ).one()
    return approvals.current_approvals(db, {sys_id: (row.start_date, row.end_date)}).get(sys_id)


class TestApproving:
    def test_an_activity_is_approved_for_the_plan_the_mirror_holds(self, db: Session) -> None:
        populate(db, change("a"))

        approval = approvals.approve(db, A)

        assert approval is not None
        assert approval.planned_start == START
        assert approval.planned_end == END
        assert approval.plan_changed is False
        # The stamp is the database clock's, as stored.
        assert abs(approval.approved_at - datetime.now(UTC)) < timedelta(minutes=5)

    def test_it_is_read_back_as_approved(self, db: Session) -> None:
        populate(db, change("a"))

        approvals.approve(db, A)

        assert now_of(db, A) is not None

    def test_an_activity_the_mirror_does_not_hold_is_not_approved(self, db: Session) -> None:
        populate(db, change("a"))

        assert approvals.approve(db, B) is None
        assert events_of(db, B) == []

    def test_approving_twice_for_the_same_plan_keeps_the_first_stamp(self, db: Session) -> None:
        populate(db, change("a"))

        first = approvals.approve(db, A)
        second = approvals.approve(db, A)

        assert first is not None and second is not None
        assert second.approved_at == first.approved_at
        assert len(events_of(db, A)) == 1

    def test_an_activity_with_no_planned_window_can_still_be_approved(self, db: Session) -> None:
        # The mirror may not hold a plan; an approval is then for "no plan", and
        # stays unchanged for as long as there is still none.
        populate(db, change("a", start=None, end=None))

        approval = approvals.approve(db, A)

        assert approval is not None
        assert (approval.planned_start, approval.planned_end) == (None, None)
        assert approval.plan_changed is False


class TestThePlanAnApprovalWasGivenFor:
    def test_a_reschedule_is_reported_not_hidden(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)

        db.execute(
            text("UPDATE change_request SET start_date = :s, end_date = :e WHERE sys_id = :id"),
            {"s": START + timedelta(days=2), "e": END + timedelta(days=2), "id": A},
        )
        stamped = now_of(db, A)

        # Still the meeting's approval - it did approve something - but for a
        # plan that is no longer the activity's.
        assert stamped is not None
        assert stamped.plan_changed is True
        assert stamped.planned_start == START
        assert stamped.planned_end == END

    def test_a_change_to_only_the_end_counts_too(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)

        db.execute(
            text("UPDATE change_request SET end_date = :e WHERE sys_id = :id"),
            {"e": END + timedelta(hours=1), "id": A},
        )

        stamped = now_of(db, A)
        assert stamped is not None and stamped.plan_changed is True

    def test_approving_again_is_approval_of_the_new_plan(self, db: Session) -> None:
        populate(db, change("a"))
        first = approvals.approve(db, A)
        db.execute(
            text("UPDATE change_request SET start_date = :s, end_date = :e WHERE sys_id = :id"),
            {"s": START + timedelta(days=2), "e": END + timedelta(days=2), "id": A},
        )

        again = approvals.approve(db, A)

        assert first is not None and again is not None
        assert again.plan_changed is False
        assert again.planned_start == START + timedelta(days=2)
        assert again.approved_at >= first.approved_at
        # A new event, not an edit of the old one.
        assert len(events_of(db, A)) == 2

    def test_a_plan_that_comes_back_is_unchanged_again(self, db: Session) -> None:
        # Compared with what the approval was given for, not with some earlier
        # state: moving the activity away and back leaves nothing to re-approve.
        populate(db, change("a"))
        approvals.approve(db, A)
        db.execute(
            text("UPDATE change_request SET start_date = :s WHERE sys_id = :id"),
            {"s": START + timedelta(days=1), "id": A},
        )
        moved = now_of(db, A)
        assert moved is not None and moved.plan_changed is True

        db.execute(
            text("UPDATE change_request SET start_date = :s WHERE sys_id = :id"),
            {"s": START, "id": A},
        )

        restored = now_of(db, A)
        assert restored is not None and restored.plan_changed is False


class TestTakingAnApprovalBack:
    def test_a_withdrawal_ends_the_approval(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)

        assert approvals.revoke(db, A) is True

        assert now_of(db, A) is None

    def test_nothing_is_removed(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)
        approvals.revoke(db, A)

        recorded = events_of(db, A)

        # Approved, then withdrawn: both are still on the record.
        assert [e.action for e in recorded] == [ACTION_APPROVED, ACTION_REVOKED]

    def test_withdrawing_what_is_not_approved_writes_nothing(self, db: Session) -> None:
        populate(db, change("a"))

        assert approvals.revoke(db, A) is False
        assert events_of(db, A) == []

        approvals.approve(db, A)
        approvals.revoke(db, A)
        assert approvals.revoke(db, A) is False
        # Two events, not three: a withdrawal that changed nothing is not history.
        assert len(events_of(db, A)) == 2

    def test_an_approval_can_follow_a_withdrawal(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)
        approvals.revoke(db, A)

        again = approvals.approve(db, A)

        assert again is not None
        assert now_of(db, A) is not None
        assert [e.action for e in events_of(db, A)] == [
            ACTION_APPROVED,
            ACTION_REVOKED,
            ACTION_APPROVED,
        ]

    def test_an_approval_for_a_change_the_mirror_lost_can_still_be_withdrawn(
        self, db: Session
    ) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)
        db.execute(text("DELETE FROM change_request"))

        assert approvals.revoke(db, A) is True

    def test_a_withdrawal_carries_no_plan(self, db: Session) -> None:
        populate(db, change("a"))
        approvals.approve(db, A)
        approvals.revoke(db, A)

        withdrawal = events_of(db, A)[-1]

        assert (withdrawal.planned_start, withdrawal.planned_end) == (None, None)


class TestTheBoardsQuery:
    def test_it_returns_only_what_is_approved_now(self, db: Session) -> None:
        populate(db, change("a"), change("b"), change("c"))
        approvals.approve(db, A)
        approvals.approve(db, B)
        approvals.revoke(db, B)

        plans = {A: (START, END), B: (START, END), C: (START, END)}

        assert set(approvals.current_approvals(db, plans)) == {A}

    def test_each_activity_is_decided_by_its_own_latest_event(self, db: Session) -> None:
        # The ordering the whole query rests on: a Change approved, withdrawn and
        # approved again is approved - and the newest row, not the oldest, decides.
        populate(db, change("a"), change("b"))
        approvals.approve(db, A)
        approvals.revoke(db, A)
        approvals.approve(db, A)
        approvals.approve(db, B)
        approvals.revoke(db, B)

        result = approvals.current_approvals(db, {A: (START, END), B: (START, END)})

        assert set(result) == {A}

    def test_activities_are_independent(self, db: Session) -> None:
        populate(db, change("a"), change("b"))
        approvals.approve(db, A)

        plans = {A: (START, END), B: (START, END)}

        assert set(approvals.current_approvals(db, plans)) == {A}
        assert B not in approvals.current_approvals(db, plans)

    def test_an_activity_not_asked_about_is_not_returned(self, db: Session) -> None:
        populate(db, change("a"), change("b"))
        approvals.approve(db, A)
        approvals.approve(db, B)

        assert set(approvals.current_approvals(db, {A: (START, END)})) == {A}

    def test_each_activity_is_compared_with_its_own_plan(self, db: Session) -> None:
        populate(db, change("a"), change("b"))
        approvals.approve(db, A)
        approvals.approve(db, B)

        result = approvals.current_approvals(
            db, {A: (START, END), B: (START + timedelta(days=1), END)}
        )

        assert result[A].plan_changed is False
        assert result[B].plan_changed is True

    def test_no_activities_asks_the_database_nothing(self, db: Session) -> None:
        statements: list[str] = []

        def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert approvals.current_approvals(db, {}) == {}
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert statements == []

    def test_a_whole_window_is_one_statement(self, db: Session) -> None:
        # Not one query per card: the board asks for every activity's approval at
        # once, however many there are.
        rows = []
        for index in range(30):
            row = change("a")
            row.sys_id = f"{index:032x}"
            row.number = f"CHG{index:07d}"
            rows.append(row)
        populate(db, *rows)
        plans = {row.sys_id: (START, END) for row in rows}
        for sys_id in list(plans)[:10]:
            approvals.approve(db, sys_id)

        statements: list[str] = []

        def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            result = approvals.current_approvals(db, plans)
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert len(result) == 10
        assert len(statements) == 1


class TestTheTableItself:
    def test_it_is_only_ever_appended_to(self, db: Session) -> None:
        populate(db, change("a"))
        statements: list[str] = []

        def record(_c: object, _cur: object, statement: str, *_a: object) -> None:
            statements.append(statement.strip().split()[0].upper())

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            approvals.approve(db, A)
            approvals.revoke(db, A)
            approvals.approve(db, A)
            approvals.current_approvals(db, {A: (START, END)})
        finally:
            event.remove(engine, "before_cursor_execute", record)

        # Reads and inserts. No UPDATE and no DELETE ever touches the history.
        assert "UPDATE" not in statements
        assert "DELETE" not in statements

    def test_an_action_the_model_does_not_know_is_refused_by_the_database(
        self, db: Session
    ) -> None:
        db.execute(text("DELETE FROM activity_approval_events"))

        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    "INSERT INTO activity_approval_events (change_sys_id, action) "
                    "VALUES (:id, 'rubber-stamped')"
                ),
                {"id": A},
            )
        db.rollback()

    def test_it_holds_no_foreign_key_to_the_mirror(self, schema_engine: Engine) -> None:
        # A re-import rebuilds the mirror; an approval is something a person did
        # here and must outlive it.
        foreign = inspect(schema_engine).get_foreign_keys("activity_approval_events")

        assert foreign == []

    def test_the_latest_event_lookup_is_indexed(self, schema_engine: Engine) -> None:
        indexes = {
            index["name"]: index["column_names"]
            for index in inspect(schema_engine).get_indexes("activity_approval_events")
        }

        assert indexes["ix_activity_approval_events_change"] == ["change_sys_id", "id"]
