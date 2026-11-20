"""The files of the activities the round pulled: one list per cycle, and never a list of everything.

Executed against real PostgreSQL, with an in-memory ServiceNow that answers the encoded queries
the synchronisation really sends (and counts every request it receives).

What is pinned here is what the owner asked for (2026-11-06): the files of the activities the
Change mirror pulled in the round are listed - all of them - in ONE request each cycle, beside the
files that changed by the attachment table's own clock, and the request names no other activity and
no ``sysparm_limit``; what is new, replaced or deleted in them is applied from that one answer; a
list that is not provably complete changes nothing and moves no position; and nothing a person does
on the page is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityAttachmentFile, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncState
from app.services.activity_children import content, window_files
from app.services.activity_children.mapping import SOURCE_NAME
from app.services.activity_coordination import detail, record_db
from app.services.servicenow import access
from app.services.servicenow.client import RecordsPage
from app.services.servicenow.exceptions import ServiceNowPolicyViolation
from app.services.sync import watermark

from .activity_children_support import sys_id
from .attachment_world import (
    INSTANCE,
    NOW,
    A,
    B,
    C,
    change_file,
    downloads_of,
    put_file,
    remove_file,
    service,
    settings,
    stored_of,
    wipe,
    world,
)

pytestmark = pytest.mark.integration

ZONE = "Asia/Jerusalem"
#: A version older than any position the files read stands at: invisible to the attachment table's
#: own window, which only reads what changed after its position. Such a file is found only when its
#: activity is one the round pulled.
UNSEEN_V2 = "2026-10-03 09:00:00"
CONFIRM = 360
OVERLAP = timedelta(seconds=300)
MIRROR_TABLE = "change_request"


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


def _forget_the_mirror_position(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            delete(SyncState).where(
                SyncState.source_name == "servicenow", SyncState.source_table == MIRROR_TABLE
            )
        )


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    _forget_the_mirror_position(schema_engine)
    yield
    wipe(schema_engine)
    _forget_the_mirror_position(schema_engine)


def cycle(fake, session_factory, minutes: int = 0, **overrides):  # noqa: ANN001, ANN201
    """One cycle of the synchronisation at ``NOW + minutes``, the files window on."""
    overrides.setdefault("activity_files_window_enabled", True)
    return service(
        fake, session_factory, now=NOW + timedelta(minutes=minutes), **overrides
    ).run_cycle()


def lists(fake) -> list:  # noqa: ANN001
    """Every request that lists files: the one the files read sends (downloads are not tables)."""
    return fake.calls_to("sys_attachment")


def refresh_directly(fake, session_factory, *, minutes: int = 0, **overrides):  # noqa: ANN001, ANN201
    overrides.setdefault("activity_files_window_enabled", True)
    return window_files.refresh_window_files(
        fake.client(),
        session_factory,
        settings(**overrides),
        instance=INSTANCE,
        now=NOW + timedelta(minutes=minutes),
    )


def published(session_factory: sessionmaker[Session], *ids: str) -> None:
    """Mark activities as published, without a cycle: what the files read needs to list them."""
    with session_factory() as session:
        for activity in ids:
            session.merge(ActivityChildState(activity_sys_id=activity, synced_at=NOW))
        session.commit()


def pulled(
    session_factory: sessionmaker[Session],
    *ids: str,
    at: datetime,
    mirror_at: datetime | None = None,
) -> None:
    """The Change mirror pulled these activities: they moved at ``at``; the mirror stands there
    (or at ``mirror_at``, when it has read on past them)."""
    with session_factory() as session:
        for activity in ids:
            session.get(ChangeRequest, activity).sys_updated_on = at  # type: ignore[union-attr]
        watermark.set_watermark(session, source_table=MIRROR_TABLE, watermark=mirror_at or at)
        session.commit()


def positions(
    session_factory: sessionmaker[Session], *, cohort: datetime | None, files: datetime | None
) -> None:
    """Where the two positions of the files read stand (None: not set, the first round)."""
    with session_factory() as session:
        if cohort is not None:
            watermark.set_watermark(
                session,
                source_table=window_files.COHORT_POSITION,
                watermark=cohort,
                source_name=SOURCE_NAME,
            )
        if files is not None:
            watermark.set_watermark(
                session,
                source_table=window_files.FILES_POSITION,
                watermark=files,
                source_name=SOURCE_NAME,
            )
        session.commit()


def position_of(session_factory: sessionmaker[Session], table: str) -> datetime | None:
    with session_factory() as session:
        value = watermark.get_watermark(session, source_table=table, source_name=SOURCE_NAME)
        session.commit()
    return value


def listed(session_factory: sessionmaker[Session], activity: str) -> list[str]:
    with session_factory() as session:
        record = record_db.read_records_db(
            session, detail.read_summaries(session, [activity]), instance=INSTANCE
        )[activity]
        session.commit()
    return [f.file_name for g in record.attachments.groups for f in g.files]


def pending_removals(session_factory: sessionmaker[Session], activity: str) -> dict[str, object]:
    with session_factory() as session:
        state = session.get(ActivityChildState, activity)
        session.commit()
        return dict(state.pending_removals) if state else {}


def collected_at(session_factory: sessionmaker[Session], file_id: str) -> datetime:
    with session_factory() as session:
        value = session.execute(
            select(ActivityAttachmentFile.collected_at).where(
                ActivityAttachmentFile.sys_id == file_id
            )
        ).scalar_one()
        session.commit()
    return value


def settled(fake, session_factory, *activities: str):  # noqa: ANN001, ANN201
    """A world after its first cycle: every activity published, both positions standing at NOW."""
    cycle(fake, session_factory, 0)
    fake.requests.clear()
    return activities


class TestTheWindowItself:
    def window(self, now: datetime, *, past: int = 7, future: int = 1) -> window_files.FilesWindow:
        return window_files.files_window(now, timezone=ZONE, past_days=past, future_months=future)

    def test_it_is_last_week_to_next_month_widened_to_whole_weeks(self) -> None:
        # Thursday 8 October: a week back is 1 October, a month ahead is 8 November. Each end
        # moves outward to its week (Sunday to Saturday), so the 8th - a Sunday - brings the whole
        # week that begins on it, and the 1st brings the week that began on 27 September.
        window = self.window(datetime(2026, 10, 8, 10, tzinfo=UTC))

        assert window.start_date == date(2026, 9, 27)
        assert window.end_date_exclusive == date(2026, 11, 15)
        assert window.timezone == ZONE

    def test_both_ends_are_sundays_so_it_is_whole_weeks(self) -> None:
        for day in range(1, 29):
            window = self.window(datetime(2026, 10, day, 10, tzinfo=UTC))

            assert window.start_date.weekday() == 6  # Sunday
            assert window.end_date_exclusive.weekday() == 6
            assert (window.end_date_exclusive - window.start_date).days % 7 == 0

    def test_a_reader_inside_the_window_gets_the_whole_of_his_week(self) -> None:
        now = datetime(2026, 10, 8, 10, tzinfo=UTC)
        window = self.window(now)
        first, after = window.start_date, window.end_date_exclusive

        # The first and last dates of the requested span, and every date between them, sit in a
        # week the window holds in full.
        for reached in (date(2026, 10, 1), date(2026, 11, 8), date(2026, 10, 20)):
            sunday = reached - timedelta(days=(reached.weekday() + 1) % 7)
            assert first <= sunday and sunday + timedelta(days=7) <= after

    def test_the_date_is_the_one_on_the_clock_in_israel(self) -> None:
        # 23:30 on Saturday 10 October in Israel is 20:30 UTC; half an hour later it is Sunday
        # 11 October there (21:30 UTC) - and the window moves a week.
        saturday = self.window(datetime(2026, 10, 10, 20, 30, tzinfo=UTC))
        sunday = self.window(datetime(2026, 10, 10, 21, 30, tzinfo=UTC))

        assert saturday.start_date == date(2026, 9, 27)
        assert sunday.start_date == date(2026, 10, 4)

    def test_a_shorter_month_is_clamped_not_overflowed(self) -> None:
        # 31 January plus a month is 28 February 2027 (a Sunday), not a date in March.
        window = self.window(datetime(2027, 1, 31, 10, tzinfo=UTC))

        assert window.end_date_exclusive == date(2027, 3, 7)

    def test_no_reach_at_all_is_the_current_week(self) -> None:
        window = self.window(datetime(2026, 10, 8, 10, tzinfo=UTC), past=0, future=0)

        assert (window.start_date, window.end_date_exclusive) == (
            date(2026, 10, 4),
            date(2026, 10, 11),
        )

    def test_the_dates_are_the_boards_own_window(self) -> None:
        window = self.window(datetime(2026, 10, 8, 10, tzinfo=UTC))

        dates = window.dates()

        assert (dates.start_date, dates.end_date_exclusive) == (
            window.start_date,
            window.end_date_exclusive,
        )
        assert dates.start < dates.end


class TestWhatTheRequestNames:
    """The owner's rule (2026-11-06): the activities the round pulled, never every activity."""

    def test_it_names_the_pulled_activities_and_the_files_own_window_and_nothing_more(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)
        pulled(session_factory, A, B, at=NOW - timedelta(minutes=10))
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))

        outcome = refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        first, second = listing.url.params["sysparm_query"].split("^NQ")
        # C was not pulled: it is named nowhere. The two others are named, in the first branch only.
        assert A in first and B in first and C not in listing.url.params["sysparm_query"]
        assert "table_sys_idIN" in first and "table_sys_idIN" not in second
        # The second branch is the attachment table's own clock, from its position to the round.
        assert f"sys_updated_on>={stamp(NOW - timedelta(hours=1) - OVERLAP)}" in second
        assert f"sys_updated_on<={stamp(NOW)}" in second
        # Both branches carry the scope (a condition on one branch of a union narrows no other).
        assert all("table_nameINchange_request,ZZ_YYchange_request" in b for b in (first, second))
        assert (outcome.activities, outcome.listed_activities, outcome.list_requests) == (2, 2, 1)

    def test_it_sends_no_sysparm_limit(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)
        published(session_factory, A)
        pulled(session_factory, A, at=NOW - timedelta(minutes=10))
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))

        refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        assert "sysparm_limit" not in listing.url.params
        assert "sysparm_offset" not in listing.url.params  # and it never pages

    def test_an_hour_in_which_nothing_was_pulled_names_no_activity_at_all(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)
        pulled(session_factory, A, B, C, at=NOW - timedelta(days=1))  # long before the position
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))

        outcome = refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        query = listing.url.params["sysparm_query"]
        assert "table_sys_idIN" not in query and "^NQ" not in query
        assert query.startswith("table_nameINchange_request,ZZ_YYchange_request^sys_updated_on>=")
        assert (outcome.activities, outcome.listed_activities) == (0, 0)
        assert outcome.list_requests == 1  # the files that changed are still asked for

    def test_an_idle_cycle_asks_one_list_and_no_list_of_activities(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "a.txt", b"first")
        settled(fake, session_factory)

        result = cycle(fake, session_factory, 10)

        # The whole cycle asks the files table ONCE, and that request names no activity.
        (listing,) = lists(fake)
        assert len(lists(fake)) == 1
        assert "table_sys_idIN" not in listing.url.params["sysparm_query"]
        assert "sysparm_limit" not in listing.url.params
        assert result.files_window is not None
        assert (result.files_window.list_requests, result.files_window.listed_activities) == (1, 0)
        assert downloads_of(fake) == 0  # nothing changed: not one byte was asked for

    def test_the_request_says_in_the_sources_own_log_what_it_is_for(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        settled(fake, session_factory)

        cycle(fake, session_factory, 10)

        (listing,) = lists(fake)
        agent = listing.headers["User-Agent"]
        assert "context=" in agent and "purpose=files_window_list" in agent

    def test_it_is_off_when_it_is_switched_off(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        cycle(fake, session_factory, 0, activity_files_window_enabled=False)
        fake.requests.clear()

        result = cycle(fake, session_factory, 10, activity_files_window_enabled=False)

        assert result.files_window is None
        assert not any("purpose=files_window_list" in r.headers["User-Agent"] for r in lists(fake))

    def test_the_activity_is_listed_whatever_its_dates_and_state(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """The board's window decides whose bytes come first, not which activity is listed."""
        fake = world(session_factory)
        far, long_ago, cancelled = sys_id("d"), sys_id("e"), sys_id("f")
        with session_factory() as session:
            for activity, start, state in (
                (far, NOW + timedelta(days=90), -3),
                (long_ago, NOW - timedelta(days=90), 3),
                (cancelled, NOW + timedelta(days=2), 4),
            ):
                session.add(
                    ChangeRequest(
                        sys_id=activity,
                        number=f"CHG{activity[:6]}",
                        short_description="x",
                        sys_created_on=NOW - timedelta(days=100),
                        sys_updated_on=NOW,
                        u_state=state,
                        u_type=0,
                        start_date=start,
                        end_date=start + timedelta(hours=2),
                    )
                )
            session.commit()
        published(session_factory, A, far, long_ago, cancelled)
        pulled(session_factory, A, far, long_ago, cancelled, at=NOW - timedelta(minutes=5))
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))

        outcome = refresh_directly(fake, session_factory, activity_coordination_excluded_states="4")

        (listing,) = lists(fake)
        query = listing.url.params["sysparm_query"]
        assert all(activity in query for activity in (A, far, long_ago, cancelled))
        assert outcome.listed_activities == 4

    def test_an_activity_the_copy_has_not_published_yet_is_not_listed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # Its first refresh reads all of its files whatever their timestamps; the files read is for
        # what the copy already holds.
        fake = world(session_factory)
        published(session_factory, A)
        pulled(session_factory, A, B, C, at=NOW - timedelta(minutes=10))
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))

        outcome = refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        query = listing.url.params["sysparm_query"]
        assert A in query and B not in query and C not in query
        assert (outcome.activities, outcome.listed_activities, outcome.skipped_unpublished) == (
            3,
            1,
            2,
        )

    def test_more_pulled_than_one_address_names_wait_for_the_next_round(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)
        for activity, minutes in ((A, 50), (B, 40), (C, 30)):
            pulled(session_factory, activity, at=NOW - timedelta(minutes=minutes))
        pulled(session_factory, A, at=NOW - timedelta(minutes=50))  # (the mirror stands at C's)
        positions(session_factory, cohort=NOW - timedelta(hours=2), files=NOW - timedelta(hours=1))

        first = refresh_directly(fake, session_factory, activity_files_window_max_activities=2)

        (listing,) = lists(fake)
        assert A in listing.url.params["sysparm_query"] and B in listing.url.params["sysparm_query"]
        assert C not in listing.url.params["sysparm_query"]
        assert (first.listed_activities, first.truncated, first.list_requests) == (2, 1, 1)
        assert first.complete is False  # a backlog is said, not hidden
        # The position stopped at the last one named - nothing is forgotten.
        assert position_of(session_factory, window_files.COHORT_POSITION) == NOW - timedelta(
            minutes=40
        )

        fake.requests.clear()
        second = refresh_directly(
            fake, session_factory, minutes=10, activity_files_window_max_activities=2
        )

        (again,) = lists(fake)
        assert C in again.url.params["sysparm_query"]
        assert second.truncated == 0
        assert position_of(session_factory, window_files.COHORT_POSITION) == NOW - timedelta(
            minutes=30
        )

    def test_a_second_is_never_cut_in_two_when_more_are_pulled_than_one_address_names(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """The position is a time: the half of a second left behind would be named first, always."""
        fake = world(session_factory)
        published(session_factory, A, B, C)
        same = NOW - timedelta(minutes=30)
        pulled(session_factory, A, B, at=same)
        pulled(session_factory, C, at=NOW - timedelta(minutes=20))
        positions(session_factory, cohort=NOW - timedelta(hours=2), files=NOW - timedelta(hours=1))

        # The limit is one, yet A and B moved in the same second: both are named, C waits.
        outcome = refresh_directly(fake, session_factory, activity_files_window_max_activities=1)

        (listing,) = lists(fake)
        query = listing.url.params["sysparm_query"]
        assert A in query and B in query and C not in query
        assert (outcome.listed_activities, outcome.truncated) == (2, 1)
        assert position_of(session_factory, window_files.COHORT_POSITION) == same

    def test_a_request_a_person_made_cannot_make_it_happen(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # Nothing but the synchronisation's own contexts may read the source: serving an HTTP
        # request - loading the page, using its filters, opening a record - is refused like any
        # other caller, and nothing leaves.
        fake = world(session_factory)
        published(session_factory, A)

        tokens = access.enter_http_request()
        try:
            with pytest.raises(ServiceNowPolicyViolation):
                refresh_directly(fake, session_factory)
        finally:
            access.leave(tokens)

        assert lists(fake) == []


class TestThePositions:
    def test_the_first_round_starts_from_now_and_names_no_activity(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)
        pulled(
            session_factory, A, B, C, at=NOW - timedelta(days=3), mirror_at=NOW - timedelta(days=1)
        )

        outcome = refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        assert "table_sys_idIN" not in listing.url.params["sysparm_query"]
        assert outcome.state == window_files.STATE_OK
        # Both positions are written: the next round has somewhere to start from.
        assert position_of(session_factory, window_files.COHORT_POSITION) == NOW - timedelta(days=1)
        assert position_of(session_factory, window_files.FILES_POSITION) == NOW

    def test_the_positions_move_only_after_a_complete_answer(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A)
        pulled(session_factory, A, at=NOW - timedelta(minutes=10))
        before = NOW - timedelta(hours=1)
        positions(session_factory, cohort=before, files=before)
        fake.failing["sys_attachment"] = 500

        outcome = refresh_directly(fake, session_factory)

        assert outcome.state == window_files.STATE_FAILED
        assert position_of(session_factory, window_files.COHORT_POSITION) == before
        assert position_of(session_factory, window_files.FILES_POSITION) == before

    def test_a_late_round_asks_for_the_whole_gap(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """After a night asleep the next round reaches back to the last complete one."""
        fake = world(session_factory)
        published(session_factory, A, B)
        pulled(session_factory, A, at=NOW - timedelta(hours=9))
        pulled(session_factory, B, at=NOW - timedelta(hours=2))
        positions(
            session_factory, cohort=NOW - timedelta(hours=10), files=NOW - timedelta(hours=10)
        )

        refresh_directly(fake, session_factory)

        (listing,) = lists(fake)
        first, second = listing.url.params["sysparm_query"].split("^NQ")
        assert A in first and B in first
        assert f"sys_updated_on>={stamp(NOW - timedelta(hours=10) - OVERLAP)}" in second


class TestWhatTheListFinds:
    def test_a_file_added_to_a_pulled_activity_is_found_even_with_an_old_clock(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)
        positions(session_factory, cohort=NOW - timedelta(hours=1), files=NOW - timedelta(hours=1))
        # Its own clock is older than the files position: the attachment table's window will never
        # meet it. It is found because its activity is one the round pulled.
        new = put_file(fake, 1, A, "late.txt", b"found by the list", version="2026-10-01 07:00:00")
        control = refresh_directly(fake, session_factory)
        assert stored_of(session_factory, new)[0] is None  # nothing was pulled: nothing found
        assert control.files_added == 0

        pulled(session_factory, A, at=NOW + timedelta(minutes=5))
        result = refresh_directly(fake, session_factory, minutes=10)

        file, _ = stored_of(session_factory, new)
        assert file is not None and file.content_status == "pending"  # its bytes come next
        assert result.files_added == 1 and result.listed_activities == 1
        assert listed(session_factory, A) == ["late.txt"]

    def test_a_file_added_to_an_activity_nobody_touched_is_found_by_its_own_clock(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        settled(fake, session_factory)
        # Attaching a file does not move the activity's own clock: the file's does the finding.
        new = put_file(
            fake, 1, A, "own.txt", b"by its own clock", version=stamp(NOW + timedelta(minutes=7))
        )

        result = cycle(fake, session_factory, 10)

        file, stored = stored_of(session_factory, new)
        assert file is not None and stored is not None
        assert bytes(stored.content) == b"by its own clock"
        assert result.files_window is not None
        assert result.files_window.files_added == 1
        assert result.files_window.files_from_own_clock == 1
        assert result.files_window.listed_activities == 0  # no activity was pulled, none named
        assert listed(session_factory, A) == ["own.txt"]

    def test_a_newer_version_is_applied_and_its_bytes_are_fetched_in_the_same_cycle(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        existing = put_file(fake, 1, A, "report.txt", b"version one")
        cycle(fake, session_factory, 0)
        assert downloads_of(fake, existing) == 1
        change_file(fake, existing, body=b"version two", version=UNSEEN_V2)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        cycle(fake, session_factory, 10)

        _, stored = stored_of(session_factory, existing)
        assert stored is not None and bytes(stored.content) == b"version two"
        assert downloads_of(fake, existing) == 2

    def test_the_list_applies_a_newer_version_of_a_pulled_activitys_file(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        existing = put_file(fake, 1, A, "report.txt", b"version one")
        cycle(fake, session_factory, 0)
        change_file(fake, existing, body=b"version two", version=UNSEEN_V2)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        result = refresh_directly(fake, session_factory, minutes=10)

        assert result.files_changed == 1 and result.files_added == 0
        file, _ = stored_of(session_factory, existing)
        assert file is not None and file.content_status == "pending"

    def test_a_deleted_file_is_removed_with_its_bytes_when_its_activity_is_pulled(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"to be deleted")
        kept = put_file(fake, 2, A, "kept.txt", b"to be kept")
        cycle(fake, session_factory, 0)
        remove_file(fake, gone)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        result = refresh_directly(fake, session_factory, minutes=10)

        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is not None and stored is None
        assert stored_of(session_factory, kept)[1] is not None
        assert listed(session_factory, A) == ["kept.txt"]
        assert result.files_retired == 1

    def test_a_deletion_on_an_activity_nobody_touched_waits_until_it_moves(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        """A deleted file leaves no row for a clock to find: only a whole list of the activity can
        say it is gone, and that list is asked for when the activity moves."""
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"to be deleted")
        cycle(fake, session_factory, 0)
        remove_file(fake, gone)

        cycle(fake, session_factory, 10)

        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is None and stored is not None

        pulled(session_factory, A, at=NOW + timedelta(minutes=18))
        cycle(fake, session_factory, 20)

        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is not None and stored is None

    def test_the_only_file_of_an_activity_is_removed_by_the_next_cycle(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # The commonest deletion there is. The batch refresh holds this for six hours as a
        # possible read problem; the files read - one complete list of every pulled activity at
        # once, where a read problem would show as many files vanishing together - does not.
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)
        remove_file(fake, only)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        cycle(fake, session_factory, 10)

        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is not None and stored is None
        assert listed(session_factory, A) == []
        assert pending_removals(session_factory, A) == {}

    def test_many_files_vanishing_at_once_are_held_like_a_read_problem(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.txt", b"x" * n) for n in range(1, 7)]
        cycle(fake, session_factory, 0)
        for gone in ids[:5]:
            remove_file(fake, gone)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        first = cycle(fake, session_factory, 10)

        # Five of six files at once is not a deletion to believe on sight: nothing is removed,
        # the bytes stay, and the disappearance is remembered with when it was first seen.
        assert first.files_window is not None and first.files_window.files_retired == 0
        assert first.files_window.removals_pending == 5
        assert all(stored_of(session_factory, f)[1] is not None for f in ids)
        assert "files" in pending_removals(session_factory, A)

        # A later list that still reports it, past the confirmation time, applies it.
        later = 10 + CONFIRM + 1
        pulled(session_factory, A, at=NOW + timedelta(minutes=later - 2))
        cycle(fake, session_factory, later)

        assert all(stored_of(session_factory, f)[1] is None for f in ids[:5])
        assert stored_of(session_factory, ids[5])[1] is not None

    def test_a_removal_that_reverses_is_forgotten(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.txt", b"x" * n) for n in range(1, 7)]
        records = {
            f: next(r for r in fake.store["sys_attachment"] if r["sys_id"] == f) for f in ids
        }
        cycle(fake, session_factory, 0)
        for gone in ids[:5]:
            remove_file(fake, gone)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))
        cycle(fake, session_factory, 10)
        assert pending_removals(session_factory, A)
        for gone in ids[:5]:
            fake.put("sys_attachment", records[gone])
        pulled(session_factory, A, at=NOW + timedelta(minutes=18))

        cycle(fake, session_factory, 20)

        assert pending_removals(session_factory, A) == {}
        assert all(stored_of(session_factory, f)[0].missing_at is None for f in ids)  # type: ignore[union-attr]

    def test_a_file_that_moves_to_another_activity_follows_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        moving = put_file(fake, 1, A, "moves.txt", b"moves")
        cycle(fake, session_factory, 0)
        change_file(fake, moving, activity=B, version=stamp(NOW + timedelta(minutes=7)))

        cycle(fake, session_factory, 10)

        file, _ = stored_of(session_factory, moving)
        assert file is not None and file.activity_sys_id == B and file.missing_at is None
        assert listed(session_factory, A) == [] and listed(session_factory, B) == ["moves.txt"]


class TestAnUnchangedHourCostsNothingToStore:
    def test_listing_nothing_again_rewrites_nothing_and_fetches_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        one = put_file(fake, 1, A, "a.txt", b"first")
        cycle(fake, session_factory, 0)
        before = collected_at(session_factory, one)
        fake.requests.clear()

        for minutes in (10, 20, 30):
            result = cycle(fake, session_factory, minutes)
            assert result.files_window is not None
            assert (result.files_window.files_added, result.files_window.files_changed) == (0, 0)

        assert collected_at(session_factory, one) == before  # the wait for bytes is not restarted
        assert downloads_of(fake) == 0
        assert len(lists(fake)) == 3  # one list per cycle, and only that

    def test_a_pulled_activity_whose_files_did_not_change_is_listed_and_rewrites_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        one = put_file(fake, 1, A, "a.txt", b"first")
        cycle(fake, session_factory, 0)
        before = collected_at(session_factory, one)
        fake.requests.clear()
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))

        result = cycle(fake, session_factory, 10)

        assert result.files_window is not None
        assert result.files_window.listed_activities == 1 and result.files_window.rows == 1
        assert (result.files_window.files_added, result.files_window.files_changed) == (0, 0)
        assert collected_at(session_factory, one) == before
        assert downloads_of(fake) == 0

    def test_a_file_too_big_to_store_is_not_asked_for_again_because_it_was_listed_again(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        liar = put_file(fake, 1, A, "liar.bin", b"a" * (small_limit * 5), size="100", chunk=1_000)
        cycle(fake, session_factory, 0)
        asked = downloads_of(fake, liar)
        assert stored_of(session_factory, liar)[0].content_status == "oversize"  # type: ignore[union-attr]

        for minutes in (10, 20):
            pulled(session_factory, A, at=NOW + timedelta(minutes=minutes - 2))
            cycle(fake, session_factory, minutes)

        assert downloads_of(fake, liar) == asked

    def test_a_failed_download_keeps_its_back_off_when_it_is_listed_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        flaky = put_file(fake, 1, A, "flaky.txt", b"later", status=500)
        cycle(fake, session_factory, 0)
        file, _ = stored_of(session_factory, flaky)
        assert file is not None and file.content_status == "failed"
        retry_after = file.content_retry_after
        asked = downloads_of(fake, flaky)
        pulled(session_factory, A, at=NOW + timedelta(seconds=30))

        cycle(fake, session_factory, 1)  # inside the back-off

        file, _ = stored_of(session_factory, flaky)
        assert file is not None and file.content_status == "failed"
        assert file.content_retry_after == retry_after
        assert downloads_of(fake, flaky) == asked


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> int:
    limit = 10_000
    monkeypatch.setattr("app.services.activity_children.content.MAX_FILE_BYTES", limit)
    monkeypatch.setattr("app.services.activity_children.refresh.MAX_FILE_BYTES", limit)
    return limit


class TestACompleteAnswerOrNothing:
    def test_an_answer_the_instance_cut_off_is_not_applied_and_moves_no_position(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        for n, activity in enumerate((A, B, C), start=1):
            put_file(fake, n, activity, f"{n}.txt", b"x" * n)
        published(session_factory, A, B, C)
        pulled(session_factory, A, B, C, at=NOW - timedelta(minutes=10))
        before = NOW - timedelta(hours=1)
        positions(session_factory, cohort=before, files=before)
        fake.default_limit = 2  # the instance's own page holds two of the three (and says so)

        outcome = refresh_directly(fake, session_factory)

        assert outcome.state == window_files.STATE_FAILED
        assert outcome.incomplete_activities == 3
        assert outcome.files_added == 0
        assert file_count(session_factory) == 0  # nothing concluded from a cut list
        assert position_of(session_factory, window_files.COHORT_POSITION) == before
        assert position_of(session_factory, window_files.FILES_POSITION) == before

    def test_an_incomplete_list_removes_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"{n}.txt", b"x" * n) for n in range(1, 4)]
        cycle(fake, session_factory, 0)
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))
        fake.default_limit = 2

        outcome = refresh_directly(fake, session_factory, minutes=10)

        assert outcome.incomplete_activities == 1 and outcome.files_retired == 0
        assert all(stored_of(session_factory, f)[0].missing_at is None for f in ids)  # type: ignore[union-attr]

    def test_a_failed_request_changes_nothing(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"bytes")
        cycle(fake, session_factory, 0)
        remove_file(fake, gone)  # deleted at the source - but the list cannot be had
        pulled(session_factory, A, at=NOW + timedelta(minutes=8))
        fake.failing["sys_attachment"] = 500

        outcome = refresh_directly(fake, session_factory, minutes=10)

        assert outcome.state == window_files.STATE_FAILED
        assert outcome.files_retired == 0
        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is None and stored is not None

    def test_a_count_that_is_missing_or_different_from_the_rows_is_not_a_complete_list(
        self,
    ) -> None:
        class Source:
            def __init__(
                self, total: int | None, *, state: str = "present", has_next: bool = False
            ) -> None:
                self.page = RecordsPage(
                    rows=[{"sys_id": "1"}, {"sys_id": "2"}],
                    total=total,
                    total_state=state,
                    has_next=has_next,
                )

            def get_records_envelope(self, *_a: object, **_k: object) -> RecordsPage:
                return self.page

        assert window_files._list_files(Source(2), "q")[1] is True  # type: ignore[arg-type]  # noqa: SLF001
        assert window_files._list_files(Source(None, state="absent"), "q")[1] is False  # type: ignore[arg-type]  # noqa: SLF001
        assert window_files._list_files(Source(3), "q")[1] is False  # type: ignore[arg-type]  # noqa: SLF001
        # A count below the rows contradicts them, and a named next page says there is more.
        assert window_files._list_files(Source(1), "q")[1] is False  # type: ignore[arg-type]  # noqa: SLF001
        assert window_files._list_files(Source(2, has_next=True), "q")[1] is False  # type: ignore[arg-type]  # noqa: SLF001

    def test_a_file_listed_for_an_activity_that_was_not_published_is_ignored(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A)
        # B is not published: its file comes by its own clock and is still not ours to store.
        stray = put_file(
            fake, 1, B, "stray.txt", b"not ours", version=stamp(NOW - timedelta(minutes=1))
        )
        positions(session_factory, cohort=None, files=NOW - timedelta(hours=1))

        refresh_directly(fake, session_factory)

        assert stored_of(session_factory, stray)[0] is None


def file_count(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        count = len(list(session.execute(select(ActivityAttachmentFile.sys_id)).scalars()))
        session.commit()
    return count


class TestTheFilesOfTheWindowAreFetchedFirst:
    def test_a_backlog_outside_the_window_does_not_keep_the_windows_files_waiting(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        far = sys_id("d")
        with session_factory() as session:
            session.add(
                ChangeRequest(
                    sys_id=far,
                    number="CHGFAR",
                    short_description="far",
                    sys_created_on=NOW - timedelta(days=100),
                    sys_updated_on=NOW,
                    u_state=-3,
                    u_type=0,
                    start_date=NOW + timedelta(days=90),
                    end_date=NOW + timedelta(days=90, hours=2),
                )
            )
            session.commit()
        old = put_file(fake, 1, far, "old.txt", b"outside")
        inside = put_file(fake, 2, A, "inside.txt", b"inside")
        with session_factory() as session:
            for file_id, activity, observed in (
                (old, far, NOW - timedelta(days=2)),
                (inside, A, NOW),
            ):
                session.add(
                    ActivityAttachmentFile(
                        source_instance=INSTANCE,
                        sys_id=file_id,
                        activity_sys_id=activity,
                        table_name="change_request",
                        file_name="x",
                        size_bytes=3,
                        source_updated_at=NOW - timedelta(days=5),
                        source_updated_raw="2026-10-01 08:00:00",
                        collected_at=observed,
                        content_status="pending",
                    )
                )
            session.commit()
        window = window_files.files_window(NOW, timezone=ZONE, past_days=7, future_months=1)

        plain, _ = content.eligible_files(session_factory, INSTANCE, NOW, 1)
        first, _ = content.eligible_files(
            session_factory, INSTANCE, NOW, 1, prefer=window_files.in_window(window, set())
        )

        assert [w.sys_id for w in plain] == [old]  # the oldest wait goes first, as it always did
        assert [w.sys_id for w in first] == [
            inside
        ]  # unless the window's files are asked for first


class TestWhatThePageReads:
    def read(self, session_factory: sessionmaker[Session], *, now: datetime = NOW, **overrides):  # noqa: ANN001, ANN201
        overrides.setdefault("activity_files_window_enabled", True)
        with session_factory() as session:
            value = window_files.status(session, settings(**overrides), now=now)
            session.commit()
        return value

    def test_nothing_yet_says_so(self, session_factory: sessionmaker[Session]) -> None:
        current = self.read(session_factory)

        assert current.state == window_files.STATE_NEVER
        assert current.refreshed_at is None
        assert (current.window.start_date, current.window.end_date_exclusive) == (
            date(2026, 9, 27),
            date(2026, 11, 8),
        )

    def test_a_complete_list_is_when_the_files_were_last_refreshed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "a.txt", b"x")
        cycle(fake, session_factory, 0)
        pulled(session_factory, A, B, C, at=NOW + timedelta(minutes=8))
        cycle(fake, session_factory, 10)

        current = self.read(session_factory, now=NOW + timedelta(minutes=11))

        assert current.state == window_files.STATE_OK
        assert current.refreshed_at == NOW + timedelta(minutes=10)
        assert (current.activities, current.files) == (3, 1)

    def test_a_failed_attempt_after_a_good_one_keeps_the_time_of_the_good_one(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        cycle(fake, session_factory, 0)
        fake.failing["sys_attachment"] = 500
        cycle(fake, session_factory, 10)

        current = self.read(session_factory, now=NOW + timedelta(minutes=11))

        assert current.state == window_files.STATE_FAILED
        assert current.attempted_at == NOW + timedelta(minutes=10)
        assert current.refreshed_at is not None and current.refreshed_at < current.attempted_at

    def test_switched_off_says_so(self, session_factory: sessionmaker[Session]) -> None:
        assert (
            self.read(session_factory, activity_files_window_enabled=False).state
            == window_files.STATE_DISABLED
        )

    def test_the_cycles_own_record_carries_what_the_list_did(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "a.txt", b"x")
        result = cycle(fake, session_factory, 0)

        with session_factory() as session:
            from app.models.sync import SyncRun

            run = session.get(SyncRun, result.run_id)
            entry = run.extra[window_files.EXTRA_KEY] if run else None
            session.commit()

        assert entry is not None
        assert entry["complete"] is True and entry["list_requests"] == 1
        assert entry["start_date"] == "2026-09-27"
        assert "files_from_own_clock" in entry and "truncated" in entry
