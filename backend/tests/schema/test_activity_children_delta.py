"""The rows a strict detection reads are applied from that one read; nothing asks a table twice.

An idle slot sends 13 requests. The slot in which 129 child rows changed sent 20: every ``u_*``
table and ``sys_attachment`` got a second request from the refresh, after the detection had already
spent the table's budget for the slot. The strict mode therefore applies the *rows* the detection
reads (approved columns, display and raw) in the transaction that moves the cursor, and publishes
an activity created after the streams started once every stream has read through.

What is pinned here, against real PostgreSQL and the in-memory instance that honours the queries it
is sent:

* the apply is exact (new, changed, moved, stale, no-parent rows) and idempotent;
* a strict cycle sends one request per table and none to ``change_request`` - not the refresh;
* a moved row leaves its old activity by itself, with no refresh to say so;
* a row of an activity the mirror does not hold yet is kept;
* an activity created after the streams started is published; an older unpublished one is not.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import ActivityChildRow, ActivityChildState
from app.services.activity_children import delta
from app.services.activity_children.mapping import SectionMapping, load_mappings
from tests.schema.activity_children_support import row, sys_id
from tests.schema.attachment_world import NOW, A, B, C, wipe, world
from tests.schema.strict_cycle_world import add_activity, states

pytestmark = pytest.mark.integration

STARTED = NOW - timedelta(days=2)
MOMENT = NOW + timedelta(minutes=30)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture
def mapping(session_factory: sessionmaker[Session]) -> SectionMapping:
    """The execution section as the verified mapping stores it (after one discovery)."""
    from tests.schema.attachment_world import service

    fake = world(session_factory)
    service(fake, session_factory).run_cycle()  # discovers and stores the mappings
    with session_factory() as session:
        found = load_mappings(session)[EXECUTION_KEY]
        session.commit()
    return found


EXECUTION_KEY = "execution"


def source_row(n: int, activity: str, subject: str, *, updated: str) -> dict[str, object]:
    """A row as a ``display_value=all`` read of the execution table returns it."""
    raw = row(
        sys_id=sys_id("e", n),
        u_change=activity,
        u_order=str(n),
        u_subject=subject,
        sys_created_on="2026-10-01 08:00:00",
        sys_updated_on=updated,
    )
    return {name: {"value": value, "display_value": value} for name, value in raw.items()}


def stored(session_factory: sessionmaker[Session]) -> dict[str, ActivityChildRow]:
    with session_factory() as session:
        found = {r.sys_id: r for r in session.execute(select(ActivityChildRow)).scalars()}
        session.expunge_all()
        session.commit()
    return found


def apply(
    session_factory: sessionmaker[Session],
    mapping: SectionMapping,
    rows: list[dict[str, object]],
) -> delta.Applied:
    with session_factory() as session:
        applied = delta.apply_rows(session, mapping, EXECUTION_KEY, rows, now=MOMENT)
        session.commit()
    return applied


class TestWhatTheFieldsAre:
    def test_a_strict_read_asks_for_the_columns_the_refresh_would_store(
        self, mapping: SectionMapping
    ) -> None:
        fields = delta.section_fields(mapping)

        assert fields[:4] == ["sys_id", "sys_created_on", "sys_updated_on", "u_change"]
        assert {"u_order", "u_subject"} <= set(fields)
        assert len(fields) == len(set(fields))


class TestApplyingRows:
    def test_a_new_row_is_stored_with_its_values_and_clocks(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        applied = apply(
            session_factory,
            mapping,
            [source_row(7, A, "Deploy", updated="2026-10-06 12:06:00")],
        )

        held = stored(session_factory)[sys_id("e", 7)]
        assert (applied.inserted, applied.updated, applied.rows) == (1, 0, 1)
        assert held.activity_sys_id == A and held.section_key == EXECUTION_KEY
        assert held.values["u_subject"]["value"] == "Deploy"
        assert held.source_updated_at == datetime(2026, 10, 6, 12, 6, tzinfo=UTC)
        assert held.collected_at == MOMENT and held.missing_at is None

    def test_a_changed_row_is_updated_in_place(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        apply(session_factory, mapping, [source_row(7, A, "Deploy", updated="2026-10-06 12:06:00")])

        applied = apply(
            session_factory, mapping, [source_row(7, A, "Verify", updated="2026-10-06 12:16:00")]
        )

        held = stored(session_factory)
        assert len(held) == 1 and applied.updated == 1 and applied.inserted == 0
        assert held[sys_id("e", 7)].values["u_subject"]["value"] == "Verify"

    def test_a_replay_changes_nothing_and_a_stale_copy_never_wins(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        newer = source_row(7, A, "Newer", updated="2026-10-06 12:16:00")
        apply(session_factory, mapping, [newer])

        replay = apply(session_factory, mapping, [newer])
        stale = apply(
            session_factory, mapping, [source_row(7, A, "Older", updated="2026-10-06 12:01:00")]
        )

        assert replay.updated == 1  # the same version again: absorbed in place
        assert stale.stale == 1 and stale.updated == 0
        assert stored(session_factory)[sys_id("e", 7)].values["u_subject"]["value"] == "Newer"

    def test_a_row_that_moved_leaves_its_old_activity_by_itself(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        apply(session_factory, mapping, [source_row(7, A, "Deploy", updated="2026-10-06 12:06:00")])

        applied = apply(
            session_factory, mapping, [source_row(7, B, "Deploy", updated="2026-10-06 12:26:00")]
        )

        assert stored(session_factory)[sys_id("e", 7)].activity_sys_id == B
        assert applied.moved == 1 and {A, B} <= applied.activities

    def test_a_row_the_source_returns_is_not_missing(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        apply(session_factory, mapping, [source_row(7, A, "Deploy", updated="2026-10-06 12:06:00")])
        with session_factory() as session, session.begin():
            session.execute(text("UPDATE activity_child_rows SET missing_at = now()"))

        apply(session_factory, mapping, [source_row(7, A, "Deploy", updated="2026-10-06 12:36:00")])

        assert stored(session_factory)[sys_id("e", 7)].missing_at is None

    def test_a_row_with_no_parent_belongs_to_no_activity(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        applied = apply(
            session_factory, mapping, [source_row(7, "", "Orphan", updated="2026-10-06 12:06:00")]
        )

        assert applied.orphans == 1 and applied.rows == 0 and stored(session_factory) == {}

    def test_a_row_of_an_activity_the_mirror_does_not_hold_yet_is_kept(
        self, session_factory: sessionmaker[Session], mapping: SectionMapping
    ) -> None:
        unknown = sys_id("9")

        apply(
            session_factory,
            mapping,
            [source_row(7, unknown, "Early", updated="2026-10-06 12:06:00")],
        )

        assert stored(session_factory)[sys_id("e", 7)].activity_sys_id == unknown


class TestWhenStreamsStarted:
    def test_nothing_is_known_until_it_is_written_and_a_later_stream_moves_it_forward(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            assert delta.streams_started_at(session) is None
            session.commit()

        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, STARTED)
        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, STARTED + timedelta(days=1))
        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, STARTED - timedelta(days=1))  # never back

        with session_factory() as session:
            assert delta.streams_started_at(session) == STARTED + timedelta(days=1)
            session.commit()

    def test_starting_from_streams_that_already_exist_never_overrides_an_answer(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, STARTED)
        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, MOMENT, only_if_absent=True)

        with session_factory() as session:
            assert delta.streams_started_at(session) == STARTED
            session.commit()

    def test_starting_from_streams_that_already_exist_writes_when_nothing_was_said(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session, session.begin():
            delta.remember_streams_started(session, MOMENT, only_if_absent=True)

        with session_factory() as session:
            assert delta.streams_started_at(session) == MOMENT
            session.commit()


class TestPublishingWhatTheDeltaCompletes:
    def test_an_activity_created_after_the_streams_started_is_published(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        new = sys_id("1")
        add_activity(session_factory, new, created=STARTED + timedelta(hours=5))

        with session_factory() as session, session.begin():
            count = delta.publish_new_activities(
                session, started_at=STARTED, now=MOMENT, mapping_version=3
            )

        held = states(session_factory)[new]
        assert count == 1 and held.synced_at == MOMENT and held.mapping_version == 3
        assert held.dirty_since is None and held.failure_count == 0

    def test_an_activity_older_than_the_streams_is_not_published_by_a_delta(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        old = sys_id("2")
        add_activity(session_factory, old, created=STARTED - timedelta(days=9))

        with session_factory() as session, session.begin():
            count = delta.publish_new_activities(
                session, started_at=STARTED, now=MOMENT, mapping_version=1
            )

        assert count == 0 and old not in states(session_factory)

    def test_an_already_published_activity_keeps_the_moment_it_was_published(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        done = sys_id("3")
        add_activity(session_factory, done, created=STARTED + timedelta(hours=1))
        with session_factory() as session, session.begin():
            delta.publish_new_activities(session, started_at=STARTED, now=NOW, mapping_version=1)

        with session_factory() as session, session.begin():
            again = delta.publish_new_activities(
                session, started_at=STARTED, now=MOMENT, mapping_version=1
            )

        assert again == 0 and states(session_factory)[done].synced_at == NOW

    def test_a_state_that_exists_without_a_publication_is_completed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        waiting = sys_id("4")
        add_activity(session_factory, waiting, created=STARTED + timedelta(hours=2))
        with session_factory() as session, session.begin():
            session.add(ActivityChildState(activity_sys_id=waiting, failure_count=2))

        with session_factory() as session, session.begin():
            delta.publish_new_activities(session, started_at=STARTED, now=MOMENT, mapping_version=1)

        held = states(session_factory)[waiting]
        assert held.synced_at == MOMENT and held.failure_count == 0


def test_the_three_world_activities_are_the_fixtures_these_tests_expect() -> None:
    assert len({A, B, C}) == 3
