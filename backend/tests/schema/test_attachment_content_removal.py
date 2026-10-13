"""A file leaves the copy only when the source's absence is confirmed - and its bytes leave with it.

Executed against real PostgreSQL. ServiceNow gives a deleted row no ``sys_updated_on`` to
find, so deletion is discovered by the nightly comparison, and a disappearance that might be
a read problem rather than a deletion is **held back** (``pending_removals``) until a later
complete read, at least the confirmation time after the first, still reports it. What is
pinned here is that this protection reaches the stored bytes:

* a confirmed removal removes the file from the listing *and* deletes its bytes, in one
  transaction; nothing keeps them as a hidden archive;
* a failed, refused, truncated or empty read never removes anything, bytes included;
* a disappearance that reverses before it is confirmed leaves everything, and nothing is
  downloaded again;
* time is the injected clock - no test sleeps six hours.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityAttachmentContent, ActivityChildState
from app.services.activity_children import reconcile
from app.services.activity_coordination import detail, record_db

from .attachment_world import (
    INSTANCE,
    NOW,
    V2,
    A,
    B,
    C,
    change_file,
    downloads_of,
    put_file,
    remove_file,
    service,
    stored_of,
    wipe,
    world,
)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
CONFIRM = 360  # the default confirmation time, in minutes


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


def night(fake, session_factory, minutes: int, **overrides):  # noqa: ANN001, ANN201
    """The nightly comparison, run at ``NOW + minutes``, and the refresh that follows it."""
    return service(
        fake, session_factory, now=NOW + timedelta(minutes=minutes), **overrides
    ).run_reconcile(force=True)


def cycle(fake, session_factory, minutes: int, **overrides):  # noqa: ANN001, ANN201
    return service(
        fake, session_factory, now=NOW + timedelta(minutes=minutes), **overrides
    ).run_cycle()


def pending(session_factory: sessionmaker[Session], activity: str) -> dict[str, object]:
    with session_factory() as session:
        state = session.get(ActivityChildState, activity)
        session.commit()
        return dict(state.pending_removals) if state else {}


def stored_count(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        count = session.execute(
            select(func.count()).select_from(ActivityAttachmentContent)
        ).scalar_one()
        session.commit()
    return int(count)


def listed(session_factory: sessionmaker[Session], activity: str) -> list[str]:
    with session_factory() as session:
        record = record_db.read_records_db(
            session, detail.read_summaries(session, [activity]), instance=INSTANCE
        )[activity]
        session.commit()
    return [f.file_name for g in record.attachments.groups for f in g.files]


class TestAConfirmedDeletion:
    def test_one_of_several_files_is_removed_with_its_bytes_and_the_others_are_untouched(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        gone = put_file(fake, 1, A, "gone.txt", b"to be deleted")
        kept = put_file(fake, 2, A, "kept.txt", b"to be kept")
        cycle(fake, session_factory, 0)
        assert stored_count(session_factory) == 2
        asked = downloads_of(fake)

        remove_file(fake, gone)
        result = night(fake, session_factory, 12 * 60)

        assert result.status == "succeeded"
        file, stored = stored_of(session_factory, gone)
        assert file is not None and file.missing_at is not None  # the tombstone
        assert stored is None  # the bytes are gone
        assert stored_count(session_factory) == 1
        assert listed(session_factory, A) == ["kept.txt"]
        _, still = stored_of(session_factory, kept)
        assert still is not None and bytes(still.content) == b"to be kept"
        assert downloads_of(fake) == asked  # nothing was fetched to find this out

    def test_the_only_file_of_an_activity_is_held_until_a_later_read_still_reports_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)

        remove_file(fake, only)
        first = night(fake, session_factory, 12 * 60)

        # Held: still listed, still served, with its bytes - and remembered.
        assert first.comparison is not None
        assert "files" in pending(session_factory, A)
        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is None
        assert stored is not None and bytes(stored.content) == b"the only one"
        assert listed(session_factory, A) == ["only.txt"]

        # Not yet confirmed one minute short of the confirmation time...
        cycle(fake, session_factory, 12 * 60 + CONFIRM - 1)
        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is None and stored is not None

        # ...and applied by the first complete read after it.
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 1)
        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is not None
        assert stored is None and stored_count(session_factory) == 0
        assert listed(session_factory, A) == []
        assert pending(session_factory, A) == {}

    def test_a_removal_that_is_confirmed_stays_removed_on_later_cycles(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)
        remove_file(fake, only)
        night(fake, session_factory, 12 * 60)
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 1)

        for minutes in (20 * 60, 30 * 60):
            cycle(fake, session_factory, minutes)

        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is not None and stored is None

    def test_a_file_that_comes_back_after_a_confirmed_removal_is_fetched_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)
        remove_file(fake, only)
        night(fake, session_factory, 12 * 60)
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 1)
        assert stored_of(session_factory, only)[1] is None

        # Restored at the source, with a new modification time.
        put_file(fake, 1, A, "only.txt", b"the only one", version="2026-10-07 09:00:00")
        night(fake, session_factory, 40 * 60)

        file, stored = stored_of(session_factory, only)
        assert file is not None and file.missing_at is None
        assert stored is not None and bytes(stored.content) == b"the only one"

    def test_the_whole_activity_deleted_at_the_source_goes_the_same_way(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        one = put_file(fake, 1, B, "one.txt", b"one")
        two = put_file(fake, 2, B, "two.txt", b"two")
        cycle(fake, session_factory, 0)

        # ServiceNow deletes the Change, and with it its files.
        fake.store["change_request"] = [r for r in fake.store["change_request"] if r["sys_id"] != B]
        remove_file(fake, one)
        remove_file(fake, two)
        night(fake, session_factory, 12 * 60)
        assert stored_count(session_factory) == 2  # emptied: held, not applied
        night(fake, session_factory, 12 * 60 + CONFIRM + 1)

        assert stored_count(session_factory) == 0
        for file_id in (one, two):
            file, _ = stored_of(session_factory, file_id)
            assert file is not None and file.missing_at is not None


class TestAFileThatLeavesTheChangeTables:
    def test_a_file_moved_to_another_table_is_removed_by_the_comparison_like_a_deleted_one(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        leaving = put_file(fake, 1, A, "leaving.txt", b"leaving")
        put_file(fake, 2, A, "staying.txt", b"staying")
        cycle(fake, session_factory, 0)

        # It is re-filed under an incident: no longer one of this domain's attachments.
        change_file(fake, leaving, version=V2)
        record = next(r for r in fake.store["sys_attachment"] if r["sys_id"] == leaving)
        record["table_name"] = "incident"
        night(fake, session_factory, 12 * 60)

        file, stored = stored_of(session_factory, leaving)
        assert file is not None and file.missing_at is not None and stored is None
        assert listed(session_factory, A) == ["staying.txt"]


class TestWhatLooksLikeAReadProblem:
    def test_every_file_vanishing_at_once_is_held_back_and_nothing_is_removed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [
            put_file(fake, n, a, f"f{n}.txt", f"body {n}".encode())
            for n, a in enumerate((A, B, C), 1)
        ]
        cycle(fake, session_factory, 0)
        saved = list(fake.store["sys_attachment"])

        fake.store["sys_attachment"] = []  # the account suddenly sees none of them
        result = night(fake, session_factory, 12 * 60)

        assert result.comparison is not None
        files = next(s for s in result.comparison.streams if s.stream == "sys_attachment")
        assert files.verdict == "suspect"
        for file_id in ids:
            file, stored = stored_of(session_factory, file_id)
            assert file is not None and file.missing_at is None and stored is not None
        assert all("files" in pending(session_factory, a) for a in (A, B, C))

        # The access comes back before the confirmation time: the removals are cancelled.
        fake.store["sys_attachment"] = saved
        asked = downloads_of(fake)
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 10)
        assert [pending(session_factory, a) for a in (A, B, C)] == [{}, {}, {}]
        assert stored_count(session_factory) == 3
        assert downloads_of(fake) == asked  # and nothing was fetched again

    def test_every_file_still_gone_after_the_confirmation_time_is_removed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        for n, a in enumerate((A, B, C), 1):
            put_file(fake, n, a, f"f{n}.txt", f"body {n}".encode())
        cycle(fake, session_factory, 0)

        fake.store["sys_attachment"] = []
        night(fake, session_factory, 12 * 60)
        assert stored_count(session_factory) == 3
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 1)

        # From CloudVision's side a persistent empty answer and a deletion are one fact; the
        # limit of that is documented, not hidden.
        assert stored_count(session_factory) == 0

    def test_a_large_share_of_one_activitys_files_vanishing_is_held_even_though_it_keeps_some(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        ids = [put_file(fake, n, A, f"f{n}.txt", f"body {n}".encode()) for n in range(1, 13)]
        cycle(fake, session_factory, 0)

        for file_id in ids[:6]:
            remove_file(fake, file_id)
        night(fake, session_factory, 12 * 60)

        assert stored_count(session_factory) == 12  # none applied yet
        assert "files" in pending(session_factory, A)
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 1)
        assert stored_count(session_factory) == 6
        assert len(listed(session_factory, A)) == 6

    def test_a_disappearance_that_reverses_cancels_the_removal_and_changes_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = world(session_factory)
        only = put_file(fake, 1, A, "only.txt", b"the only one")
        cycle(fake, session_factory, 0)
        _, before = stored_of(session_factory, only)
        assert before is not None
        record = next(r for r in fake.store["sys_attachment"] if r["sys_id"] == only)
        blob = fake.blobs[only]

        fake.store["sys_attachment"].remove(record)
        night(fake, session_factory, 12 * 60)
        assert "files" in pending(session_factory, A)
        fake.store["sys_attachment"].append(record)  # it was only a read problem
        cycle(fake, session_factory, 12 * 60 + CONFIRM + 10)  # revisited when due

        assert pending(session_factory, A) == {}
        file, after = stored_of(session_factory, only)
        assert file is not None and file.missing_at is None
        assert after is not None and after.published_at == before.published_at  # not rewritten
        assert downloads_of(fake, only) == 1
        assert blob.pulled == len(b"the only one")

    @pytest.mark.parametrize("how", ["refused", "second-page-fails", "page-cap"])
    def test_an_inventory_that_could_not_be_read_removes_nothing(
        self,
        session_factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
        how: str,
    ) -> None:
        fake = world(session_factory)
        ids = [
            put_file(fake, n, a, f"f{n}.txt", f"body {n}".encode())
            for n, a in enumerate((A, B, C), 1)
        ]
        cycle(fake, session_factory, 0)
        for file_id in ids:  # one of them really is gone - which must not be concluded either
            remove_file(fake, file_id)
            break
        overrides: dict[str, object] = {}
        if how == "refused":
            fake.failing["sys_attachment"] = 403
        elif how == "second-page-fails":
            fake.fail_after["sys_attachment"] = len(fake.calls_to("sys_attachment")) + 1
            overrides["activity_children_page_size"] = 1
        else:
            monkeypatch.setattr(reconcile, "MAX_PAGES", 1)
            overrides["activity_children_page_size"] = 1

        result = night(fake, session_factory, 12 * 60, **overrides)

        assert result.comparison is not None
        files = next(s for s in result.comparison.streams if s.stream == "sys_attachment")
        assert files.verdict == "incomplete"
        assert result.status != "succeeded"  # reported, not hidden
        assert stored_count(session_factory) == 3
        for file_id in ids:
            file, stored = stored_of(session_factory, file_id)
            assert file is not None and file.missing_at is None and stored is not None


class TestAnActivityThatIsNotInTheMirror:
    def test_its_files_are_not_served_and_not_removed_by_a_comparison_that_cannot_see_them(
        self, session_factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        from sqlalchemy import text

        fake = world(session_factory)
        kept = put_file(fake, 1, A, "kept.txt", b"kept")
        cycle(fake, session_factory, 0)

        # The mirror loses the activity's row (a scope change on this side).
        with schema_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM change_classifications WHERE change_sys_id = :a"), {"a": A}
            )
            connection.execute(text("DELETE FROM change_request WHERE sys_id = :a"), {"a": A})
        night(fake, session_factory, 12 * 60)

        # The comparison covers only the mirror's scope, so it concludes nothing about a
        # file whose activity is outside it; the bytes stay until the activity is back.
        file, stored = stored_of(session_factory, kept)
        assert file is not None and file.missing_at is None and stored is not None
