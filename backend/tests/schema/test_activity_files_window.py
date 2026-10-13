"""The files of the activities from last week to next month: one list per cycle.

Executed against real PostgreSQL, with an in-memory ServiceNow that answers the encoded queries
the synchronisation really sends (and counts every request it receives).

What is pinned here is what the owner asked for: the files of the window's activities are listed
in ONE request each cycle; what is new, replaced or deleted in them is applied from that one
answer - including what the incremental scan cannot see; a list that is not provably complete
changes nothing; and nothing a person does on the page is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityAttachmentFile, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.services.activity_children import content, streams, window_files
from app.services.activity_coordination import detail, record_db
from app.services.servicenow import access
from app.services.servicenow.exceptions import ServiceNowPolicyViolation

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
#: A version older than the cursor the cycle starts from (five minutes behind NOW), and newer than
#: the first one: invisible to the incremental scan, which only reads what changed after it.
UNSEEN_V2 = "2026-10-03 09:00:00"
CONFIRM = 360


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


def cycle(fake, session_factory, minutes: int = 0, **overrides):  # noqa: ANN001, ANN201
    """One cycle of the synchronisation at ``NOW + minutes``, the files window on."""
    overrides.setdefault("activity_files_window_enabled", True)
    return service(
        fake, session_factory, now=NOW + timedelta(minutes=minutes), **overrides
    ).run_cycle()


def window_lists(fake) -> list:  # noqa: ANN001
    """The requests that list the files of named activities - what the window sends."""
    return [
        request
        for request in fake.calls_to("sys_attachment")
        if "table_sys_idIN" in request.url.params.get("sysparm_query", "")
    ]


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
    """Mark activities as published, without a cycle: what the window needs to list them."""
    with session_factory() as session:
        for activity in ids:
            session.merge(ActivityChildState(activity_sys_id=activity, synced_at=NOW))
        session.commit()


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


class TestOneListPerCycle:
    def test_an_idle_cycle_asks_one_list_for_the_files_of_every_activity_in_the_window(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        put_file(fake, 1, A, "a.txt", b"first")
        assert cycle(fake, session_factory, 0).status == "succeeded"
        fake.requests.clear()

        result = cycle(fake, session_factory, 10)

        (listing,) = window_lists(fake)
        # The whole cycle asks the files table ONCE: the window list stands in for the scan.
        assert len(fake.calls_to("sys_attachment")) == 1
        query = listing.url.params["sysparm_query"]
        assert all(activity in query for activity in (A, B, C))
        assert listing.url.params["sysparm_limit"] == str(streams.ATTACHMENT_ROWS)
        assert result.files_window is not None
        assert (result.files_window.list_requests, result.files_window.listed_activities) == (1, 3)
        assert downloads_of(fake) == 0  # nothing changed: not one byte was asked for

    def test_the_request_says_in_the_sources_own_log_what_it_is_for(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        cycle(fake, session_factory, 0)
        fake.requests.clear()

        cycle(fake, session_factory, 10)

        (listing,) = window_lists(fake)
        agent = listing.headers["User-Agent"]
        assert "context=" in agent and "purpose=files_window_list" in agent

    def test_it_is_off_when_it_is_switched_off(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        cycle(fake, session_factory, 0, activity_files_window_enabled=False)
        fake.requests.clear()

        result = cycle(fake, session_factory, 10, activity_files_window_enabled=False)

        assert window_lists(fake) == []
        assert result.files_window is None

    def test_only_the_windows_activities_are_in_the_list(
        self, session_factory: sessionmaker[Session]
    ) -> None:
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
        published(session_factory, A, B, C, far, long_ago, cancelled)

        outcome = refresh_directly(fake, session_factory, activity_coordination_excluded_states="4")

        (listing,) = window_lists(fake)
        query = listing.url.params["sysparm_query"]
        assert all(activity in query for activity in (A, B, C))
        assert not any(activity in query for activity in (far, long_ago, cancelled))
        assert outcome.activities == 3

    def test_an_activity_the_copy_has_not_published_yet_is_not_listed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # Its first refresh reads all of its files whatever their timestamps; the window is
        # for what the copy already holds.
        fake = world(session_factory)
        published(session_factory, A)

        outcome = refresh_directly(fake, session_factory)

        (listing,) = window_lists(fake)
        query = listing.url.params["sysparm_query"]
        assert A in query and B not in query and C not in query
        assert (outcome.activities, outcome.listed_activities, outcome.skipped_unpublished) == (
            3,
            1,
            2,
        )

    def test_nothing_published_asks_nothing(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)

        outcome = refresh_directly(fake, session_factory)

        assert window_lists(fake) == []
        assert outcome.list_requests == 0 and outcome.state == window_files.STATE_OK

    def test_a_window_longer_than_one_address_is_read_in_the_fewest_requests_that_fit(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A, B, C)

        outcome = refresh_directly(fake, session_factory, activity_files_window_max_activities=2)

        assert len(window_lists(fake)) == 2 == outcome.list_requests
        assert outcome.listed_activities == 3

    def test_it_never_pages(self, session_factory: sessionmaker[Session]) -> None:
        # A list that does not fit one request is split by activities, never read with an
        # offset - the answer to an offset moves under it.
        fake = world(session_factory)
        published(session_factory, A, B, C)

        refresh_directly(fake, session_factory)

        assert all("sysparm_offset" not in r.url.params for r in window_lists(fake))
        assert all(r.url.params.get("sysparm_offset", "0") == "0" for r in window_lists(fake))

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

        assert window_lists(fake) == []


class TestWhatTheListFinds:
    def test_a_file_the_incremental_scan_cannot_see_is_found(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        cycle(fake, session_factory, 0)
        # Added with a timestamp older than the scan's cursor: a scan for what changed after the
        # cursor will never meet it, and it cannot prove a list complete either way.
        new = put_file(fake, 1, A, "late.txt", b"found by the list", version="2026-10-01 07:00:00")

        control = cycle(fake, session_factory, 10, activity_files_window_enabled=False)
        assert stored_of(session_factory, new)[0] is None
        assert control.files_window is None

        result = cycle(fake, session_factory, 20)

        file, stored = stored_of(session_factory, new)
        assert (
            file is not None
            and stored is not None
            and bytes(stored.content) == b"found by the list"
        )
        assert result.files_window is not None and result.files_window.files_added == 1
        assert listed(session_factory, A) == ["late.txt"]

    def test_a_newer_version_is_applied_and_its_bytes_are_fetched_in_the_same_cycle(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        existing = put_file(fake, 1, A, "report.txt", b"version one")
        cycle(fake, session_factory, 0)
        assert downloads_of(fake, existing) == 1
        change_file(fake, existing, body=b"version two", version=UNSEEN_V2)

        result = cycle(fake, session_factory, 10)

        _, stored = stored_of(session_factory, existing)
        assert stored is not None and bytes(stored.content) == b"version two"
        assert result.files_window is not None and result.files_window.files_changed == 1
        assert downloads_of(fake, existing) == 2

    def test_a_deleted_file_is_removed_with_its_bytes(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"to be deleted")
        kept = put_file(fake, 2, A, "kept.txt", b"to be kept")
        cycle(fake, session_factory, 0)
        remove_file(fake, gone)

        result = cycle(fake, session_factory, 10)

        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is not None and stored is None
        assert stored_of(session_factory, kept)[1] is not None
        assert listed(session_factory, A) == ["kept.txt"]
        assert result.files_window is not None and result.files_window.files_retired == 1

    def test_the_only_file_of_an_activity_is_removed_by_the_next_cycle(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        # The commonest deletion there is. The batch refresh holds this for six hours as a
        # possible read problem; the window - one complete list of every activity at once, where a
        # read problem would show as many files vanishing together - does not.
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)
        remove_file(fake, only)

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

        first = cycle(fake, session_factory, 10)

        # Five of six files at once is not a deletion to believe on sight: nothing is removed,
        # the bytes stay, and the disappearance is remembered with when it was first seen.
        assert first.files_window is not None and first.files_window.files_retired == 0
        assert first.files_window.removals_pending == 5
        assert all(stored_of(session_factory, f)[1] is not None for f in ids)
        assert "files" in pending_removals(session_factory, A)

        # A later list that still reports it, past the confirmation time, applies it.
        cycle(fake, session_factory, 10 + CONFIRM + 1)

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
        cycle(fake, session_factory, 10)
        assert pending_removals(session_factory, A)
        for gone in ids[:5]:
            fake.put("sys_attachment", records[gone])

        cycle(fake, session_factory, 20)

        assert pending_removals(session_factory, A) == {}
        assert all(stored_of(session_factory, f)[0].missing_at is None for f in ids)  # type: ignore[union-attr]

    def test_a_file_that_moves_to_another_activity_follows_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        moving = put_file(fake, 1, A, "moves.txt", b"moves")
        cycle(fake, session_factory, 0)
        change_file(fake, moving, activity=B)

        cycle(fake, session_factory, 10)

        file, _ = stored_of(session_factory, moving)
        assert file is not None and file.activity_sys_id == B and file.missing_at is None
        assert listed(session_factory, A) == [] and listed(session_factory, B) == ["moves.txt"]


class TestAnUnchangedWindowCostsNothingToStore:
    def test_listing_the_same_files_again_rewrites_nothing_and_fetches_nothing(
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
        assert len(window_lists(fake)) == 3  # one list per cycle, and only that

    def test_a_file_too_big_to_store_is_not_asked_for_again_because_it_was_listed_again(
        self, session_factory: sessionmaker[Session], small_limit: int
    ) -> None:
        fake = world(session_factory)
        liar = put_file(fake, 1, A, "liar.bin", b"a" * (small_limit * 5), size="100", chunk=1_000)
        cycle(fake, session_factory, 0)
        asked = downloads_of(fake, liar)
        assert stored_of(session_factory, liar)[0].content_status == "oversize"  # type: ignore[union-attr]

        for minutes in (10, 20):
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
    def test_a_list_that_is_cut_short_is_split_until_each_piece_is_complete(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        for n, activity in enumerate((A, B, C), start=1):
            put_file(fake, n, activity, f"{n}.txt", b"x" * n)
        published(session_factory, A, B, C)
        monkeypatch.setattr(streams, "ATTACHMENT_ROWS", 2)  # three files do not fit one list

        outcome = refresh_directly(fake, session_factory)

        assert outcome.state == window_files.STATE_OK
        assert outcome.list_requests > 1
        assert outcome.rows == 3 and outcome.files_added == 3

    def test_an_activity_whose_files_do_not_fit_one_list_is_left_as_it_was(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        for n in range(1, 4):
            put_file(fake, n, A, f"{n}.txt", b"x" * n)
        published(session_factory, A)
        monkeypatch.setattr(streams, "ATTACHMENT_ROWS", 2)

        outcome = refresh_directly(fake, session_factory)

        assert outcome.state == window_files.STATE_FAILED
        assert outcome.incomplete_activities == 1
        assert outcome.files_added == 0
        assert file_count(session_factory) == 0  # nothing concluded from a cut list

    def test_an_incomplete_list_removes_nothing(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"{n}.txt", b"x" * n) for n in range(1, 4)]
        cycle(fake, session_factory, 0)
        monkeypatch.setattr(streams, "ATTACHMENT_ROWS", 2)

        outcome = refresh_directly(fake, session_factory, minutes=10)

        assert outcome.incomplete_activities == 1 and outcome.files_retired == 0
        assert all(stored_of(session_factory, f)[0].missing_at is None for f in ids)  # type: ignore[union-attr]

    def test_a_failed_request_changes_nothing(self, session_factory: sessionmaker[Session]) -> None:
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"bytes")
        cycle(fake, session_factory, 0)
        remove_file(fake, gone)  # deleted at the source - but the list cannot be had
        fake.failing["sys_attachment"] = 500

        outcome = refresh_directly(fake, session_factory, minutes=10)

        assert outcome.state == window_files.STATE_FAILED
        assert outcome.files_retired == 0
        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is None and stored is not None

    def test_a_count_that_is_missing_or_larger_than_the_rows_is_not_a_complete_list(self) -> None:
        class Source:
            def __init__(self, total: int | None) -> None:
                self.total = total

            def get_records_page(self, *_a: object, **_k: object):  # noqa: ANN202
                return [{"sys_id": "1"}, {"sys_id": "2"}], self.total

        assert window_files._list_files(Source(2), ["a"])[1] is True  # type: ignore[arg-type]  # noqa: SLF001
        assert window_files._list_files(Source(None), ["a"])[1] is False  # type: ignore[arg-type]  # noqa: SLF001
        assert window_files._list_files(Source(3), ["a"])[1] is False  # type: ignore[arg-type]  # noqa: SLF001

    def test_a_file_listed_for_an_activity_that_was_not_asked_about_is_ignored(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        published(session_factory, A)
        stray = put_file(fake, 1, B, "stray.txt", b"not ours")  # B is not published: not asked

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
        assert entry["rows"] == 1 and entry["activities"] == 3
        assert entry["start_date"] == "2026-09-27"
