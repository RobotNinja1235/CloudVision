"""Were there similar activities lately? - and where an activity's nature came from.

Executed against real PostgreSQL, because both questions are a property of the data
rather than of Python: that a ``VALUES`` list joined to the mirror divides its
answers up by activity correctly, that a window of two months is half-open at the
edges the owner would argue about, and that a whole board's activities are one
statement and not one per card. A test that mocked the session would pass for a
query that got any of them wrong.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.change_analysis import (
    CLASSIFICATION_STATUS_ACCEPTED,
    CLASSIFICATION_STATUS_PENDING_DEFAULT,
    CLASSIFICATION_TYPE_CHANGE_TYPE,
    ChangeClassification,
)
from app.models.servicenow import ChangeRequest
from app.services.activity_coordination import detail, nature, similar
from app.services.activity_coordination.similar import Similar

pytestmark = pytest.mark.integration

ZONE = ZoneInfo("Asia/Jerusalem")
NOW = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)
SUBJECT_START = datetime(2026, 9, 18, 5, 0, tzinfo=UTC)
UPGRADE = "שדרוג"
MAINTENANCE = "תחזוקה"


def sys_id(n: int) -> str:
    return f"{n:032x}"


def change(
    n: int,
    *,
    start: datetime | None = SUBJECT_START,
    service: str | None = "PostgreSQL",
    nature_value: str | None = UPGRADE,
    u_state: int | None = 3,
    team: str | None = "Data",
    title: str | None = None,
) -> ChangeRequest:
    return ChangeRequest(
        sys_id=sys_id(n),
        number=f"CHG{n:07d}",
        short_description=title or f"activity {n}",
        sys_created_on=datetime(2026, 1, 1, tzinfo=UTC),
        sys_updated_on=datetime(2026, 1, 2, tzinfo=UTC),
        u_state=u_state,
        u_type=0,
        assignment_group=team,
        business_service=service,
        start_date=start,
        end_date=None if start is None else start + timedelta(hours=3),
        db_change_type=nature_value,
    )


def populate(db: Session, *rows: ChangeRequest) -> None:
    db.execute(text("DELETE FROM change_classifications"))
    db.execute(text("DELETE FROM change_request"))
    db.add_all(rows)
    db.flush()


def ask(
    db: Session,
    *ids: int,
    excluded: tuple[int, ...] = (4,),
    now: datetime = NOW,
) -> dict[str, Similar]:
    summaries = detail.read_summaries(db, [sys_id(n) for n in ids])
    return similar.read_similar(db, summaries, zone=ZONE, excluded_states=excluded, now=now)


def numbers(answer: Similar) -> list[str | None]:
    return [item.number for item in answer.items]


class TestWhatCounts:
    def test_the_same_service_and_nature_in_the_two_months_before_counts(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(2, start=SUBJECT_START - timedelta(days=10)),
            change(3, start=SUBJECT_START - timedelta(days=40)),
        )

        answer = ask(db, 1)[sys_id(1)]

        assert answer.state == "found"
        # Newest first - the one nearest the activity is the most relevant.
        assert numbers(answer) == ["CHG0000002", "CHG0000003"]
        assert answer.total == 2

    def test_another_service_does_not_count(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(2, start=SUBJECT_START - timedelta(days=5), service="OpenShift"),
        )

        assert ask(db, 1)[sys_id(1)].state == "none"

    def test_another_nature_does_not_count(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(2, start=SUBJECT_START - timedelta(days=5), nature_value=MAINTENANCE),
        )

        assert ask(db, 1)[sys_id(1)].state == "none"

    def test_a_service_written_with_stray_spaces_is_the_same_service(self, db: Session) -> None:
        populate(
            db,
            change(1, service="PostgreSQL "),
            change(2, start=SUBJECT_START - timedelta(days=5), service=" PostgreSQL"),
        )

        assert numbers(ask(db, 1)[sys_id(1)]) == ["CHG0000002"]

    def test_the_activity_itself_never_counts(self, db: Session) -> None:
        populate(db, change(1))

        assert ask(db, 1)[sys_id(1)].state == "none"

    def test_a_cancelled_activity_is_not_a_precedent_but_an_unknown_state_is(
        self, db: Session
    ) -> None:
        populate(
            db,
            change(1),
            change(2, start=SUBJECT_START - timedelta(days=5), u_state=4),
            change(3, start=SUBJECT_START - timedelta(days=6), u_state=None),
        )

        assert numbers(ask(db, 1)[sys_id(1)]) == ["CHG0000003"]

    def test_what_the_board_does_not_exclude_is_counted(self, db: Session) -> None:
        populate(db, change(1), change(2, start=SUBJECT_START - timedelta(days=5), u_state=4))

        assert numbers(ask(db, 1, excluded=())[sys_id(1)]) == ["CHG0000002"]

    def test_a_later_activity_is_never_a_precedent(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(2, start=SUBJECT_START + timedelta(days=5)),
            change(3, start=SUBJECT_START),
        )

        assert ask(db, 1)[sys_id(1)].state == "none"

    def test_an_activity_with_the_same_second_it_starts_does_not_count(self, db: Session) -> None:
        # The window is half-open at the activity's own start: two things that begin
        # together are neighbours, not a precedent.
        populate(db, change(1), change(2, start=SUBJECT_START))

        assert ask(db, 1)[sys_id(1)].state == "none"

    def test_the_window_opens_exactly_two_calendar_months_before(self, db: Session) -> None:
        opens = similar.months_before(SUBJECT_START, 2, ZONE)
        populate(
            db,
            change(1),
            change(2, start=opens),
            change(3, start=opens - timedelta(seconds=1)),
        )

        answer = ask(db, 1)[sys_id(1)]

        assert numbers(answer) == ["CHG0000002"]
        assert answer.window_start == opens
        assert answer.window_end == SUBJECT_START


class TestWhatTheNatureIs:
    def test_an_activity_nobody_classified_carries_the_default_like_everywhere_else(
        self, db: Session
    ) -> None:
        # The dashboard shows an unclassified activity as the default category, so a
        # precedent is compared by what the meeting sees on both cards.
        populate(
            db,
            change(1, nature_value=None),
            change(2, start=SUBJECT_START - timedelta(days=5), nature_value=MAINTENANCE),
            change(3, start=SUBJECT_START - timedelta(days=6), nature_value=None),
            change(4, start=SUBJECT_START - timedelta(days=7), nature_value=UPGRADE),
        )

        answer = ask(db, 1)[sys_id(1)]

        assert numbers(answer) == ["CHG0000002", "CHG0000003"]

    def test_a_precedent_is_compared_by_its_effective_nature_not_its_stored_padding(
        self, db: Session
    ) -> None:
        populate(db, change(1), change(2, start=SUBJECT_START - timedelta(days=5)))
        db.execute(
            text("UPDATE change_request SET db_change_type = :v WHERE sys_id = :s"),
            {"v": UPGRADE, "s": sys_id(2)},
        )

        assert numbers(ask(db, 1)[sys_id(1)]) == ["CHG0000002"]


class TestWhatLatelyMeans:
    def test_an_activity_that_has_not_started_looks_back_from_now(self, db: Session) -> None:
        planned = NOW + timedelta(days=7)
        populate(
            db,
            change(1, start=planned),
            # A month ago: inside, whichever way the window is drawn.
            change(2, start=NOW - timedelta(days=30)),
            # Planned for the day after tomorrow: before the activity, but it has not
            # begun, so it is not "recent".
            change(3, start=NOW + timedelta(days=2)),
            # Fifty-eight days ago: inside the last two months from now, though a
            # window drawn back from the activity's own start would have missed it.
            change(4, start=NOW - timedelta(days=58)),
            # Older than two months from now.
            change(5, start=similar.months_before(NOW, 2, ZONE) - timedelta(days=1)),
        )

        answer = ask(db, 1)[sys_id(1)]

        assert numbers(answer) == ["CHG0000002", "CHG0000004"]
        assert answer.window_end == NOW
        assert answer.window_start == similar.months_before(NOW, 2, ZONE)

    def test_an_activity_in_the_past_looks_back_from_its_own_start(self, db: Session) -> None:
        populate(
            db,
            change(1, start=SUBJECT_START),
            change(2, start=SUBJECT_START - timedelta(days=20)),
        )

        answer = ask(db, 1, now=NOW + timedelta(days=400))[sys_id(1)]

        assert answer.window_end == SUBJECT_START
        assert numbers(answer) == ["CHG0000002"]

    @pytest.mark.parametrize(
        ("moment", "expected"),
        [
            # The day is kept where it exists...
            (datetime(2026, 10, 15, 9, 0, tzinfo=ZONE), datetime(2026, 8, 15, 9, 0, tzinfo=ZONE)),
            # ...and clamped where it does not.
            (datetime(2026, 10, 31, 9, 0, tzinfo=ZONE), datetime(2026, 8, 31, 9, 0, tzinfo=ZONE)),
            (datetime(2026, 4, 30, 9, 0, tzinfo=ZONE), datetime(2026, 2, 28, 9, 0, tzinfo=ZONE)),
            (datetime(2028, 4, 30, 9, 0, tzinfo=ZONE), datetime(2028, 2, 29, 9, 0, tzinfo=ZONE)),
            # Across a year end.
            (datetime(2026, 1, 20, 9, 0, tzinfo=ZONE), datetime(2025, 11, 20, 9, 0, tzinfo=ZONE)),
            (datetime(2026, 2, 28, 9, 0, tzinfo=ZONE), datetime(2025, 12, 28, 9, 0, tzinfo=ZONE)),
        ],
    )
    def test_two_months_are_calendar_months_on_the_owners_clock(
        self, moment: datetime, expected: datetime
    ) -> None:
        assert similar.months_before(moment.astimezone(UTC), 2, ZONE) == expected.astimezone(UTC)

    def test_the_clock_time_survives_a_change_of_offset(self) -> None:
        # Israel is on winter time on 20 December and still on summer time on 20
        # October: the offset differs by an hour. Two months before 9:00 on a winter
        # morning is 9:00 on a summer morning - the clock, not the instant, is kept.
        winter = datetime(2026, 12, 20, 9, 0, tzinfo=ZONE)

        earlier = similar.months_before(winter.astimezone(UTC), 2, ZONE).astimezone(ZONE)

        assert (earlier.year, earlier.month, earlier.day, earlier.hour) == (2026, 10, 20, 9)
        assert earlier.utcoffset() != winter.utcoffset()

    def test_the_answer_says_which_window_it_searched(self, db: Session) -> None:
        populate(db, change(1))

        answer = ask(db, 1)[sys_id(1)]

        assert answer.state == "none"
        assert answer.window_end == SUBJECT_START
        assert answer.window_start == similar.months_before(SUBJECT_START, 2, ZONE)


class TestWhatCannotBeAnswered:
    @pytest.mark.parametrize(
        ("overrides", "reason"),
        [
            ({"service": None}, "no_service"),
            ({"service": "   "}, "no_service"),
            ({"start": None}, "no_planned_start"),
        ],
    )
    def test_an_activity_with_nothing_to_compare_by_says_so_rather_than_no(
        self, db: Session, overrides: dict[str, object], reason: str
    ) -> None:
        populate(db, change(1, **overrides), change(2, start=SUBJECT_START - timedelta(days=5)))

        answer = ask(db, 1)[sys_id(1)]

        assert (answer.state, answer.reason) == ("unknown", reason)
        assert answer.items == [] and answer.window_start is None

    def test_an_unanswerable_activity_costs_no_statement(self, db: Session) -> None:
        populate(db, change(1, service=None))
        # Reading the summaries is the test's own business (and costs what it costs); only the
        # question itself is counted.
        summaries = detail.read_summaries(db, [sys_id(1)])
        statements = CountStatements(db.get_bind())

        with statements:
            answers = similar.read_similar(db, summaries, zone=ZONE, excluded_states=(4,), now=NOW)

        assert answers[sys_id(1)].state == "unknown"
        assert statements.seen == 0


class TestWhatIsSent:
    def test_the_count_is_exact_and_the_list_is_the_newest(self, db: Session) -> None:
        many = similar.MAX_SIMILAR + 5
        populate(
            db,
            change(1),
            *[change(100 + i, start=SUBJECT_START - timedelta(hours=i + 1)) for i in range(many)],
        )

        answer = ask(db, 1)[sys_id(1)]

        assert answer.total == many
        assert len(answer.items) == similar.MAX_SIMILAR
        # The nearest ones: 100 is one hour before, 101 two hours before...
        assert answer.items[0].number == "CHG0000100"
        assert answer.items[-1].number == f"CHG{100 + similar.MAX_SIMILAR - 1:07d}"

    def test_each_item_carries_what_the_page_shows(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(
                2,
                start=SUBJECT_START - timedelta(days=3),
                team="  Software ",
                title="Earlier upgrade",
                u_state=3,
            ),
        )

        [item] = ask(db, 1)[sys_id(1)].items

        assert (item.sys_id, item.number, item.title) == (
            sys_id(2),
            "CHG0000002",
            "Earlier upgrade",
        )
        assert item.team == "Software"
        assert (item.planned_start, item.planned_end) == (
            SUBJECT_START - timedelta(days=3),
            SUBJECT_START - timedelta(days=3) + timedelta(hours=3),
        )
        assert (item.u_state, item.state_label) == (3, "הסתיים")


class TestSeveralActivitiesAtOnce:
    def test_each_activity_gets_its_own_answer(self, db: Session) -> None:
        populate(
            db,
            change(1),
            change(2, service="OpenShift", nature_value=MAINTENANCE),
            change(10, start=SUBJECT_START - timedelta(days=4)),
            change(
                11,
                start=SUBJECT_START - timedelta(days=4),
                service="OpenShift",
                nature_value=MAINTENANCE,
            ),
            change(12, start=SUBJECT_START - timedelta(days=9)),
        )

        answers = ask(db, 1, 2)

        assert numbers(answers[sys_id(1)]) == ["CHG0000010", "CHG0000012"]
        assert numbers(answers[sys_id(2)]) == ["CHG0000011"]

    def test_a_board_of_twenty_is_one_statement(self, db: Session) -> None:
        populate(
            db,
            *[change(i, service=f"service {i % 4}") for i in range(1, 21)],
            *[
                change(
                    100 + i, start=SUBJECT_START - timedelta(days=i + 1), service=f"service {i % 4}"
                )
                for i in range(12)
            ],
        )
        summaries = detail.read_summaries(db, [sys_id(i) for i in range(1, 21)])
        statements = CountStatements(db.get_bind())

        with statements:
            answers = similar.read_similar(db, summaries, zone=ZONE, excluded_states=(4,), now=NOW)

        assert len(answers) == 20
        assert statements.seen == 1
        # Four services, three similar activities each.
        assert {answers[sys_id(i)].total for i in range(1, 21)} == {3}

    def test_an_empty_board_asks_nothing(self, db: Session) -> None:
        statements = CountStatements(db.get_bind())

        with statements:
            answers = similar.read_similar(db, {}, zone=ZONE, now=NOW)

        assert answers == {} and statements.seen == 0

    def test_a_service_name_cannot_be_an_injection(self, db: Session) -> None:
        hostile = "x' OR 1=1; DROP TABLE change_request; --"
        populate(
            db,
            change(1, service=hostile),
            change(2, start=SUBJECT_START - timedelta(days=5), service=hostile),
        )

        answer = ask(db, 1)[sys_id(1)]

        assert numbers(answer) == ["CHG0000002"]
        assert db.execute(text("SELECT count(*) FROM change_request")).scalar_one() == 2


class TestTheNatureAndWhoDecidedIt:
    @staticmethod
    def classify(
        db: Session,
        n: int,
        value: str | None,
        *,
        status: str = CLASSIFICATION_STATUS_ACCEPTED,
        confidence: str | None = "0.9100",
        is_current: bool = True,
    ) -> None:
        db.add(
            ChangeClassification(
                change_sys_id=sys_id(n),
                classification_type=CLASSIFICATION_TYPE_CHANGE_TYPE,
                classification_value=value,
                confidence=None if confidence is None else Decimal(confidence),
                status=status,
                is_current=is_current,
                model_name="qwen",
            )
        )
        db.flush()

    def read(self, db: Session, n: int) -> nature.Nature:
        return nature.read_natures(db, detail.read_summaries(db, [sys_id(n)]))[sys_id(n)]

    def test_an_accepted_classification_is_a_model_deciding(self, db: Session) -> None:
        populate(db, change(1))
        self.classify(db, 1, UPGRADE)

        found = self.read(db, 1)

        assert (found.value, found.source, found.confidence, found.model) == (
            UPGRADE,
            "ai",
            0.91,
            "qwen",
        )
        assert found.classified_at is not None

    def test_the_default_an_activity_waits_with_is_not_called_ai(self, db: Session) -> None:
        populate(db, change(1, nature_value=MAINTENANCE))
        self.classify(
            db, 1, MAINTENANCE, status=CLASSIFICATION_STATUS_PENDING_DEFAULT, confidence=None
        )

        found = self.read(db, 1)

        assert (found.value, found.source) == (MAINTENANCE, "default")
        assert (found.confidence, found.classified_at, found.model) == (None, None, None)

    def test_a_value_nothing_vouches_for_is_unknown_not_ai(self, db: Session) -> None:
        populate(db, change(1))

        assert (self.read(db, 1).value, self.read(db, 1).source) == (UPGRADE, "unknown")

    def test_an_accepted_classification_of_another_value_does_not_vouch_for_this_one(
        self, db: Session
    ) -> None:
        populate(db, change(1, nature_value=MAINTENANCE))
        self.classify(db, 1, UPGRADE)

        assert self.read(db, 1).source == "unknown"

    def test_a_superseded_classification_is_not_the_answer(self, db: Session) -> None:
        populate(db, change(1))
        self.classify(db, 1, UPGRADE, is_current=False)

        assert self.read(db, 1).source == "unknown"

    def test_an_activity_with_no_nature_carries_the_default_and_says_it_is_one(
        self, db: Session
    ) -> None:
        # Imported before the classifier existed: no row, no value. The dashboard
        # shows the default for it, and so does the record - as a default.
        populate(db, change(1, nature_value=None))

        assert self.read(db, 1) == nature.Nature(value=MAINTENANCE, source="default")

    def test_several_activities_are_one_statement(self, db: Session) -> None:
        populate(db, *[change(i) for i in range(1, 11)])
        for i in range(1, 6):
            self.classify(db, i, UPGRADE)
        summaries = detail.read_summaries(db, [sys_id(i) for i in range(1, 11)])
        statements = CountStatements(db.get_bind())

        with statements:
            found = nature.read_natures(db, summaries)

        assert statements.seen == 1
        assert [found[sys_id(i)].source for i in range(1, 11)] == ["ai"] * 5 + ["unknown"] * 5


class CountStatements:
    """Counts the SQL statements issued on an engine inside a ``with`` block."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.seen = 0

    def _count(self, *args: object, **kwargs: object) -> None:
        self.seen += 1

    def __enter__(self) -> CountStatements:
        event.listen(self.engine, "before_cursor_execute", self._count)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(self.engine, "before_cursor_execute", self._count)
