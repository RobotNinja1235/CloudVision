"""The activity record's related data, synchronised into PostgreSQL.

Executed against real PostgreSQL and an in-memory ServiceNow that honours the queries
the synchronisation really sends. What is pinned here is behaviour that would be easy
to get quietly wrong:

* the first fill publishes every activity *whole* - and a batch of activities costs a
  few requests, not a few per activity;
* a child row changing - with its Change untouched - is found, and so is a row that
  moved from one activity to another;
* a stream that fails leaves the previous complete version as it was: nothing from a
  failed batch is published, and the failure is remembered so the next cycle backs off;
* a row ServiceNow deleted is invisible to the cursor and found only by the nightly
  comparison - and a comparison that could not finish, or that would retire an
  implausible share at once, concludes nothing;
* a mapping that moved halts the section rather than being followed silently;
* the page's reads of what was synchronised make no ServiceNow request at all.

Whether the company's six tables look like the ones modelled here is a question for
the company instance, and nothing here claims to answer it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.activity_children import (
    KEY_FILES,
    KEY_FORM,
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildState,
)
from app.models.servicenow import ChangeRequest
from app.services.activity_children import detect, reconcile, refresh
from app.services.activity_children.mapping import SOURCE_NAME, load_mappings
from app.services.activity_children.service import (
    ActivityChildrenSyncService,
    local_reconcile_date,
)
from app.services.activity_coordination import detail, record_db, related
from app.services.sync.cursor import SyncCursor
from app.services.sync.watermark import get_watermark, set_cursor

from .activity_children_support import INSTANCE, FakeServiceNow, dictionary_entry, row, sys_id

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)
CHANGE = "change_request"
EXECUTION = "u_perform_change"
ROLLBACK = "u_roll_back"
A, B, C = sys_id("a"), sys_id("b"), sys_id("c")
FILE_COLUMN = "u_previous_a"


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            for table in (
                "activity_child_rows",
                "activity_attachment_files",
                "activity_child_state",
                "activity_child_sources",
                "change_classifications",
                "change_request",
            ):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = :s"), {"s": SOURCE_NAME}
            )
            connection.execute(
                text("DELETE FROM sync_runs WHERE source_name = :s"), {"s": SOURCE_NAME}
            )

    wipe()
    yield
    wipe()


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "servicenow_url": None,
        "activity_children_batch_size": 20,
        "activity_children_page_size": 200,
        "activity_children_concurrency": 2,
        # The files window has its own tests (test_activity_files_window.py); the cycle tests
        # here are about the fill, so its one extra list is off unless a test turns it on.
        "activity_files_window_enabled": False,
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


def mirror(session_factory: sessionmaker[Session], *ids: str) -> None:
    with session_factory() as session:
        for index, activity in enumerate(ids):
            session.add(
                ChangeRequest(
                    sys_id=activity,
                    number=f"CHG{index:07d}",
                    short_description=f"activity {index}",
                    description="<p>Move the <b>workloads</b></p>",
                    sys_created_on=NOW - timedelta(days=30),
                    sys_updated_on=NOW - timedelta(days=1),
                    u_state=-3,
                    u_type=0,
                    assignment_group="Data",
                    business_service="PostgreSQL",
                    start_date=NOW + timedelta(days=index + 1),
                    end_date=NOW + timedelta(days=index + 1, hours=3),
                    u_duration=timedelta(hours=3),
                )
            )
        session.commit()


def instance() -> FakeServiceNow:
    """An instance with two of the six tables: one mapped, one ambiguous."""
    fake = FakeServiceNow(
        tables={CHANGE, EXECUTION, ROLLBACK},
        dictionary={
            CHANGE: [
                dictionary_entry(CHANGE, "number", "string", "Number"),
                dictionary_entry(CHANGE, "short_description", "string", "Short description"),
                dictionary_entry(CHANGE, "description", "html", "Description"),
                dictionary_entry(CHANGE, "u_state", "integer", "סטטוס פעילות"),
                dictionary_entry(CHANGE, "start_date", "glide_date_time", "Planned start date"),
                dictionary_entry(CHANGE, FILE_COLUMN, "file_attachment", "תחקירים קודמים"),
            ],
            EXECUTION: [
                dictionary_entry(EXECUTION, "u_change", "reference", "Change", CHANGE),
                dictionary_entry(EXECUTION, "u_order", "integer", "Order"),
                dictionary_entry(EXECUTION, "u_subject", "string", "Subject"),
            ],
            ROLLBACK: [
                dictionary_entry(ROLLBACK, "u_change", "reference", "Change", CHANGE),
                dictionary_entry(ROLLBACK, "u_origin", "reference", "Origin", CHANGE),
                dictionary_entry(ROLLBACK, "u_subject", "string", "Subject"),
            ],
        },
        list_layouts={EXECUTION: ["u_order", "u_subject"]},
    )
    fake.store = {
        CHANGE: [row(sys_id=a, **{FILE_COLUMN: ""}) for a in (A, B, C)],
        EXECUTION: [],
        "sys_attachment": [],
    }
    return fake


def step(
    n: int, activity: str, subject: str, *, updated: str = "2026-10-05 08:00:00"
) -> dict[str, str]:
    return row(
        sys_id=sys_id("e", n),
        u_change=activity,
        u_order=str(n),
        u_subject=subject,
        sys_created_on="2026-10-01 08:00:00",
        sys_updated_on=updated,
    )


def attachment(n: int, activity: str, name: str, *, table: str = CHANGE) -> dict[str, str]:
    return row(
        sys_id=sys_id("f", n),
        table_name=table,
        table_sys_id=activity,
        file_name=name,
        content_type="text/plain",
        size_bytes="1536",
        sys_created_on="2026-10-02 08:15:00",
        sys_created_by="harel",
        sys_updated_on="2026-10-02 08:15:00",
    )


def service(
    fake: FakeServiceNow,
    session_factory: sessionmaker[Session],
    *,
    now: datetime = NOW,
    **overrides: object,
) -> ActivityChildrenSyncService:
    return ActivityChildrenSyncService(
        fake.client(), session_factory, settings(**overrides), clock=lambda: now
    )


def states(session_factory: sessionmaker[Session]) -> dict[str, ActivityChildState]:
    with session_factory() as session:
        return {s.activity_sys_id: s for s in session.execute(select(ActivityChildState)).scalars()}


def held(
    session_factory: sessionmaker[Session], table: str, *, live: bool = True
) -> list[ActivityChildRow]:
    with session_factory() as session:
        statement = select(ActivityChildRow).where(ActivityChildRow.source_table == table)
        if live:
            statement = statement.where(ActivityChildRow.missing_at.is_(None))
        return list(session.execute(statement.order_by(ActivityChildRow.sys_id)).scalars())


def full_world(session_factory: sessionmaker[Session]) -> FakeServiceNow:
    fake = instance()
    mirror(session_factory, A, B, C)
    fake.store[EXECUTION] = [
        step(1, A, "Deploy"),
        step(2, A, "Verify"),
        step(3, B, "Cut over"),
    ]
    fake.store["sys_attachment"] = [
        attachment(1, A, "perfect.txt"),
        attachment(2, A, FILE_COLUMN, table="ZZ_YYchange_request"),
    ]
    fake.store[CHANGE][0][FILE_COLUMN] = sys_id("f", 2)
    return fake


# --- the mapping -----------------------------------------------------------------------


class TestTheMapping:
    def test_discovery_stores_what_the_instance_says_and_never_guesses(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(fake, session_factory).discover()

        with session_factory() as session:
            mappings = load_mappings(session)
        execution = mappings["execution"]
        assert (execution.state, execution.parent_field) == ("mapped", "u_change")
        assert execution.relationship_source == "dictionary_reference"
        assert execution.order_field == "u_order"
        assert [c.name for c in execution.columns] == ["u_order", "u_subject"]
        # Two references to a Change and no form entry: not read on a guess.
        assert (mappings["rollback"].state, mappings["rollback"].reason) == (
            "unmapped",
            "ambiguous_parent_reference",
        )
        # A table the instance does not have is unavailable, not empty.
        assert (mappings["participants"].state, mappings["participants"].reason) == (
            "unavailable",
            "table_not_found",
        )
        assert [c.name for c in mappings[KEY_FILES].columns] == [FILE_COLUMN]
        assert "number" in [c.name for c in mappings[KEY_FORM].columns]

    def test_a_configured_override_names_the_parent_when_the_metadata_cannot(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(
            fake, session_factory, activity_children_parent_overrides=f"{ROLLBACK}=u_origin"
        ).discover()

        with session_factory() as session:
            rollback = load_mappings(session)["rollback"]
        assert (rollback.state, rollback.parent_field, rollback.relationship_source) == (
            "mapped",
            "u_origin",
            "configured_override",
        )

    def test_an_override_that_agrees_with_the_metadata_is_recorded_as_the_decision(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(
            fake, session_factory, activity_children_parent_overrides=f"{EXECUTION}=u_change"
        ).discover()

        with session_factory() as session:
            execution = load_mappings(session)["execution"]
        assert (execution.state, execution.parent_field) == ("mapped", "u_change")
        assert execution.relationship_source == "configured_override"

    def test_an_override_that_disagrees_with_the_metadata_reads_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(
            fake, session_factory, activity_children_parent_overrides=f"{EXECUTION}=u_subject"
        ).discover()

        with session_factory() as session:
            execution = load_mappings(session)["execution"]
        assert (execution.state, execution.reason) == (
            "unmapped",
            "override_disagrees_with_metadata",
        )
        assert not execution.readable

    def test_a_moved_parent_column_halts_the_section_instead_of_being_followed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        svc.discover()
        # An administrator re-points the table at another column.
        fake.dictionary[EXECUTION][0] = dictionary_entry(
            EXECUTION, "u_other", "reference", "Change", CHANGE
        )

        report = svc.discover()

        with session_factory() as session:
            execution = load_mappings(session)["execution"]
        assert any(r.key == "execution" and r.action == "changed" for r in report.results)
        assert execution.state == "changed"
        assert execution.parent_field == "u_change"  # what was verified, unchanged
        assert execution.proposed and execution.proposed["parent_field"] == "u_other"
        assert not execution.readable

    def test_added_columns_are_proposed_but_never_picked_up(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        svc.discover()
        fake.dictionary[EXECUTION].append(
            dictionary_entry(EXECUTION, "u_secret", "string", "Secret")
        )
        fake.list_layouts[EXECUTION] = ["u_order", "u_subject", "u_secret"]

        svc.discover()

        with session_factory() as session:
            execution = load_mappings(session)["execution"]
        assert execution.state == "mapped"
        assert [c.name for c in execution.columns] == ["u_order", "u_subject"]
        assert execution.proposed is not None

    def test_accepting_adopts_the_new_mapping_and_bumps_its_version(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        svc.discover()
        fake.dictionary[EXECUTION][0] = dictionary_entry(
            EXECUTION, "u_other", "reference", "Change", CHANGE
        )
        svc.discover()

        svc.discover(accept=True)

        with session_factory() as session:
            execution = load_mappings(session)["execution"]
        assert (execution.state, execution.parent_field, execution.mapping_version) == (
            "mapped",
            "u_other",
            2,
        )


# --- the first fill ------------------------------------------------------------------------


class TestTheFirstFill:
    def test_every_activity_is_published_whole_in_a_few_requests(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)

        result = service(fake, session_factory).run_cycle()

        assert result.status == "succeeded"
        published = states(session_factory)
        assert set(published) == {A, B, C}
        assert all(s.synced_at is not None and s.dirty_since is None for s in published.values())
        # The rows, with their approved columns, and the file's metadata.
        steps = held(session_factory, EXECUTION)
        assert [(r.activity_sys_id, r.values["u_subject"]["value"]) for r in steps] == [
            (A, "Deploy"),
            (A, "Verify"),
            (B, "Cut over"),
        ]
        with session_factory() as session:
            files = list(session.execute(select(ActivityAttachmentFile)).scalars())
        assert sorted(f.file_name for f in files) == ["perfect.txt", FILE_COLUMN]
        assert published[A].file_columns == {FILE_COLUMN: sys_id("f", 2)}
        # Three activities, one request per stream - not one per activity.
        reads = [q for q in fake.queries_for(EXECUTION) if "u_changeIN" in q]
        assert len(reads) == 1
        assert all(activity in reads[0] for activity in (A, B, C))

    def test_nearest_upcoming_activities_are_filled_first_and_the_budget_continues_later(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory, activity_children_batch_size=1)
        svc.discover()
        with session_factory() as session:
            mappings = load_mappings(session)
        from app.services.activity_children.mapping import required_version

        order = svc.pending(3, now=NOW, version=required_version(mappings))

        assert order == [A, B, C]  # starts in 1, 2, 3 days

    def test_a_cycle_that_runs_out_of_budget_leaves_the_rest_for_the_next(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(
            fake,
            session_factory,
            activity_children_batch_size=1,
            activity_children_cycle_budget_seconds=1,
        )
        # The cycle began long ago: its budget is spent before the first batch.
        result = svc._cycle("test", started=-10_000.0)

        assert result.refreshed == 0
        assert result.remaining == 3
        assert states(session_factory) == {}

    def test_without_a_mapping_nothing_is_published_as_complete(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_dictionary"] = 500

        result = service(fake, session_factory).run_cycle()

        assert result.status == "failed"
        assert states(session_factory) == {}


# --- the page's reads --------------------------------------------------------------------


class TestReadingWhatWasSynchronised:
    def test_the_record_comes_from_postgresql_with_no_servicenow_request(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(fake, session_factory).run_cycle()
        asked = len(fake.requests)

        with session_factory() as session:
            summaries = detail.read_summaries(session, [A, B, C])
            records = record_db.read_records_db(session, summaries, instance=INSTANCE)

        assert len(fake.requests) == asked
        record = records[A]
        assert record.form.state == "loaded"
        by_name = {f.name: f for f in record.form.fields}
        # The description is reduced to plain text, as the live record reduces it.
        assert by_name["description"].value == "Move the workloads"
        assert by_name["number"].label == "Number"
        assert by_name["u_state"].display == "ממתין לביצוע"
        # The kind the live record gives it: from the dictionary's type.
        assert by_name["u_state"].kind == "number"
        assert by_name["description"].kind == "text"
        sections = {s.spec.key: s for s in record.sections}
        execution = sections["execution"]
        assert execution.state == "loaded" and execution.total == 2
        assert [cell.display for cell in execution.rows[0].cells] == ["1", "Deploy"]
        assert sections["participants"].state == "unavailable"
        assert (sections["rollback"].state, sections["rollback"].reason) == (
            "unmapped",
            "ambiguous_parent_reference",
        )
        groups = {g.field: g for g in record.attachments.groups}
        assert [f.file_name for f in groups[FILE_COLUMN].files] == [FILE_COLUMN]
        assert [f.file_name for f in groups[None].files] == ["perfect.txt"]

    def test_an_activity_that_was_never_published_says_so_instead_of_showing_empty_tables(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        svc.discover()

        with session_factory() as session:
            records = record_db.read_records_db(
                session, detail.read_summaries(session, [A]), instance=INSTANCE
            )

        record = records[A]
        assert record.attachments.state == "not_synced"
        sections = {s.spec.key: s.state for s in record.sections}
        # A mapped section of an unpublished activity is "not synced"; one the
        # instance does not have is still honestly unavailable.
        assert sections["execution"] == "not_synced"
        assert sections["participants"] == "unavailable"

    def test_a_section_pages_from_the_copy(self, session_factory: sessionmaker[Session]) -> None:
        fake = full_world(session_factory)
        service(fake, session_factory).run_cycle()

        with session_factory() as session:
            spec = related.SECTIONS_BY_KEY["execution"]
            second = record_db.read_section_db(session, spec, A, offset=1, limit=1)

        assert second.state == "loaded" and second.total == 2
        assert [r.cells[1].display for r in second.rows] == ["Verify"]


# --- finding changes -----------------------------------------------------------------------


class TestFindingChanges:
    def synced(
        self, session_factory: sessionmaker[Session]
    ) -> tuple[FakeServiceNow, ActivityChildrenSyncService]:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        assert svc.run_cycle().status == "succeeded"
        return fake, svc

    def test_a_child_changing_with_its_change_untouched_is_found_and_published(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        later = NOW + timedelta(minutes=10)
        fake.put(EXECUTION, step(2, A, "Verify twice", updated="2026-10-06 12:07:00"))
        svc = service(fake, session_factory, now=later)

        result = svc.run_cycle()

        assert result.status == "succeeded" and result.refreshed == 1
        subjects = [
            r.values["u_subject"]["value"]
            for r in held(session_factory, EXECUTION)
            if r.activity_sys_id == A
        ]
        assert subjects == ["Deploy", "Verify twice"]
        # Only that activity was read again.
        assert fake.queries_for(EXECUTION)[-1].startswith(f"u_changeIN{A}^")

    def test_the_first_cycle_only_starts_a_cursor_and_the_second_walks_from_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, svc = self.synced(session_factory)
        with session_factory() as session:
            first = get_watermark(session, source_table=EXECUTION, source_name=SOURCE_NAME)
        assert first == NOW - timedelta(minutes=5)

        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        with session_factory() as session:
            assert (
                get_watermark(session, source_table=EXECUTION, source_name=SOURCE_NAME) is not None
            )

    def test_a_row_that_moved_between_activities_refreshes_both(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        moved = step(3, C, "Cut over", updated="2026-10-06 12:06:00")
        fake.put(EXECUTION, moved)

        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        owners = {r.sys_id: r.activity_sys_id for r in held(session_factory, EXECUTION)}
        assert owners[sys_id("e", 3)] == C
        published = states(session_factory)
        assert all(s.dirty_since is None for s in published.values())
        # B lost its only row; it is published empty, not left showing the old one.
        assert [r for r in held(session_factory, EXECUTION) if r.activity_sys_id == B] == []

    def test_a_new_file_is_found_by_its_own_stream(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        late = attachment(9, B, "late.txt")
        late["sys_updated_on"] = "2026-10-06 12:05:00"
        fake.put("sys_attachment", late)

        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        with session_factory() as session:
            names = sorted(
                f.file_name
                for f in session.execute(
                    select(ActivityAttachmentFile).where(
                        ActivityAttachmentFile.activity_sys_id == B
                    )
                ).scalars()
            )
        assert names == ["late.txt"]

    def test_a_change_to_a_file_column_is_found_by_the_changes_own_edit(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        # The Change was edited after its data was published (its mirror row says so).
        with session_factory() as session:
            change = session.get(ChangeRequest, B)
            assert change is not None
            change.sys_updated_on = NOW + timedelta(minutes=5)
            session.commit()
        fake.store[CHANGE][1][FILE_COLUMN] = sys_id("f", 7)
        fake.put("sys_attachment", attachment(7, B, FILE_COLUMN, table="ZZ_YYchange_request"))

        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        assert states(session_factory)[B].file_columns == {FILE_COLUMN: sys_id("f", 7)}


# --- failure --------------------------------------------------------------------------------


class TestAFailedBatch:
    def test_nothing_of_it_is_published_and_the_previous_version_stays(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        assert svc.run_cycle().status == "succeeded"
        before = [
            (r.sys_id, r.values["u_subject"]["value"]) for r in held(session_factory, EXECUTION)
        ]
        # A new row appears, and the files stream goes down in the same batch.
        fake.put(EXECUTION, step(5, A, "Brand new", updated="2026-10-06 12:06:00"))
        fake.failing["sys_attachment"] = 500

        result = service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()

        assert result.status in {"partial", "failed"}
        after = [
            (r.sys_id, r.values["u_subject"]["value"]) for r in held(session_factory, EXECUTION)
        ]
        assert after == before  # the table that did arrive was NOT published without the files
        state = states(session_factory)[A]
        assert state.dirty_since is not None  # still waiting
        assert state.failure_count == 1 and state.last_error
        assert state.synced_at is not None  # the previous complete publication

    def test_a_failing_activity_backs_off_instead_of_being_hammered(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_attachment"] = 500
        svc = service(fake, session_factory)

        first = svc.run_cycle()
        asked = len(fake.requests)
        second = service(fake, session_factory, now=NOW + timedelta(seconds=30)).run_cycle()

        assert first.failed == 3
        # Within the back-off the second cycle does not read them again.
        assert second.refreshed == 0 and second.failed == 0
        assert len(fake.requests) < asked * 2

    def test_a_table_larger_than_one_read_splits_the_batch_and_never_accepts_a_capped_read(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.activity_children import streams

        fake = full_world(session_factory)
        monkeypatch.setattr(streams, "MAX_PAGES", 1)
        svc = service(fake, session_factory, activity_children_page_size=2)

        result = svc.run_cycle()

        # Three steps at two per page, one page: capped for the batch of three, so it
        # is split, and each half is small enough to read whole.
        assert result.status == "succeeded"
        assert len(held(session_factory, EXECUTION)) == 3
        assert all(s.synced_at is not None for s in states(session_factory).values())

    def test_an_activity_that_alone_exceeds_the_cap_fails_rather_than_being_cut_short(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.activity_children import streams

        fake = full_world(session_factory)
        monkeypatch.setattr(streams, "MAX_PAGES", 1)
        svc = service(fake, session_factory, activity_children_page_size=1)

        result = svc.run_cycle()

        # A has two steps: one page of one row cannot hold them.
        assert states(session_factory)[A].synced_at is None
        assert "more related rows" in (states(session_factory)[A].last_error or "")
        assert result.failed >= 1


# --- the nightly comparison -----------------------------------------------------------------


class TestTheNightlyComparison:
    def synced(
        self, session_factory: sessionmaker[Session]
    ) -> tuple[FakeServiceNow, ActivityChildrenSyncService]:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        assert svc.run_cycle().status == "succeeded"
        return fake, svc

    def run(
        self, fake: FakeServiceNow, session_factory: sessionmaker[Session], **kw: object
    ) -> reconcile.ReconcileOutcome:
        with session_factory() as session:
            mappings = load_mappings(session)
        return reconcile.reconcile(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=200,
            max_removal_fraction=float(kw.get("fraction", 0.2)),
            now=NOW + timedelta(hours=12),
        )

    def test_a_deleted_row_is_invisible_to_the_cursor_and_found_by_the_comparison(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, svc = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        # The cursor sees nothing: a deleted row has no new timestamp.
        service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()
        assert len(held(session_factory, EXECUTION)) == 3

        outcome = self.run(fake, session_factory)

        assert outcome.problems == []
        assert states(session_factory)[A].dirty_since is not None
        service(fake, session_factory, now=NOW + timedelta(hours=12)).run_cycle()
        # Kept, but no longer shown.
        assert len(held(session_factory, EXECUTION, live=False)) == 3
        live = held(session_factory, EXECUTION)
        assert [r.sys_id for r in live if r.activity_sys_id == A] == [sys_id("e", 1)]
        gone = [r for r in held(session_factory, EXECUTION, live=False) if r.missing_at is not None]
        assert [r.sys_id for r in gone] == [sys_id("e", 2)]

    def test_a_read_that_could_not_finish_concludes_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        fake.failing[EXECUTION] = 500

        outcome = self.run(fake, session_factory)

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert (execution.status, execution.verdict) == ("failed", "incomplete")
        assert states(session_factory)[A].dirty_since is None  # nothing was marked

    def test_a_row_changed_while_the_cursor_missed_it_is_caught(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.put(EXECUTION, step(1, A, "Deploy (edited long ago)", updated="2026-10-06 09:00:00"))

        outcome = self.run(fake, session_factory)

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert execution.changed == 1
        assert states(session_factory)[A].dirty_since is not None


# --- when the comparison is due ------------------------------------------------------------------


class TestWhenTheComparisonIsDue:
    def test_the_business_date_is_the_date_on_a_clock_in_israel(self) -> None:
        # 23:30 UTC on the 5th is already the 6th in Israel (UTC+3 in summer).
        assert local_reconcile_date(datetime(2026, 10, 5, 23, 30, tzinfo=UTC)) == "2026-10-06"
        # After the clocks go back (25 October, UTC+2) the same wall time is an hour later.
        assert local_reconcile_date(datetime(2026, 10, 25, 22, 30, tzinfo=UTC)) == "2026-10-26"
        assert local_reconcile_date(datetime(2026, 10, 25, 21, 30, tzinfo=UTC)) == "2026-10-25"

    def due(
        self, svc: ActivityChildrenSyncService, now: datetime, **kw: object
    ) -> tuple[bool, str | None, int]:
        return svc.reconcile_due(now=now, **kw)  # type: ignore[arg-type]

    def test_it_is_due_once_a_night_and_not_again_after_it_succeeded(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        night = datetime(2026, 10, 6, 0, 0, tzinfo=UTC)  # 03:00 in Israel
        svc = service(fake, session_factory, now=night)
        assert self.due(svc, night)[0] is True

        result = svc.run_reconcile()
        assert result.status in {"succeeded", "partial"}

        again = self.due(svc, night + timedelta(minutes=30))
        assert again[0] is False
        if result.status == "succeeded":
            assert again[1] == "already_done_today"

    def test_a_failed_night_is_retried_a_few_times_and_then_left(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_dictionary"] = 500  # discovery cannot be read: the run fails
        night = datetime(2026, 10, 6, 0, 0, tzinfo=UTC)
        svc = service(fake, session_factory, now=night)

        statuses = [svc.run_reconcile().status for _ in range(3)]
        fourth = svc.run_reconcile()

        assert statuses == ["failed", "failed", "failed"]
        assert (fourth.status, fourth.reason) == ("not_due", "attempts_exhausted")

    def test_a_missed_night_is_not_run_in_the_middle_of_the_day(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        noon = datetime(2026, 10, 6, 9, 0, tzinfo=UTC)  # 12:00 in Israel
        svc = service(fake, session_factory, now=noon)

        result = svc.run_reconcile()

        assert (result.status, result.reason) == ("not_due", "outside_window")
        assert len(fake.requests) == 0

    def test_a_manual_run_may_ignore_the_window(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        noon = datetime(2026, 10, 6, 9, 0, tzinfo=UTC)
        svc = service(fake, session_factory, now=noon)

        assert svc.run_reconcile(trigger="manual", force=True).status != "not_due"


# --- the cursor is a position, not a clock --------------------------------------------------------


class TestTheCursor:
    def test_detect_never_copies_rows_it_only_marks_activities_waiting(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        svc.run_cycle()
        fake.put(EXECUTION, step(9, C, "Surprise", updated="2026-10-06 12:04:00"))
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = detect.detect_changes(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=200,
            now=NOW + timedelta(minutes=10),
        )

        assert outcome.failed == []
        assert states(session_factory)[C].dirty_since is not None
        assert [r.sys_id for r in held(session_factory, EXECUTION) if r.activity_sys_id == C] == []

    def test_a_failed_stream_keeps_its_position_and_the_others_carry_on(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        service(fake, session_factory).run_cycle()
        with session_factory() as session:
            before = get_watermark(session, source_table=EXECUTION, source_name=SOURCE_NAME)
        fake.put(EXECUTION, step(9, C, "Surprise", updated="2026-10-06 12:04:00"))
        fake.failing[EXECUTION] = 500
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = detect.detect_changes(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=200,
            now=NOW + timedelta(minutes=10),
        )

        assert [s.stream for s in outcome.failed] == [EXECUTION]
        with session_factory() as session:
            assert get_watermark(session, source_table=EXECUTION, source_name=SOURCE_NAME) == before
            assert get_watermark(session, source_table="sys_attachment", source_name=SOURCE_NAME)


def test_refresh_reads_only_the_columns_the_mapping_names(
    session_factory: sessionmaker[Session],
) -> None:
    fake = full_world(session_factory)
    svc = service(fake, session_factory)
    svc.discover()
    with session_factory() as session:
        mappings = load_mappings(session)

    refresh.refresh_activities(
        fake.client(),
        session_factory,
        mappings,
        [A],
        instance=INSTANCE,
        page_size=200,
        concurrency=1,
        now=NOW,
    )

    request = fake.data_requests_for(EXECUTION)[-1]
    fields = fake.param(request, "sysparm_fields").split(",")
    assert set(fields) == {
        "sys_id",
        "sys_created_on",
        "sys_updated_on",
        "u_change",
        "u_order",
        "u_subject",
    }
    assert fake.param(request, "sysparm_display_value") == "all"
    assert request.method == "GET"


# --- removals: what is applied at once, what is held back, what is never concluded -----------

HOURS = timedelta(hours=1)


class TestRemovals:
    """What the copy does when the source stops returning rows.

    A deletion and a read problem look the same from here - an absent row - so what
    can be done is to apply the plausible ones, hold back the ones that look like a
    read problem until a later complete read still reports them, and conclude nothing
    from a read that did not complete.
    """

    def synced(
        self, session_factory: sessionmaker[Session]
    ) -> tuple[FakeServiceNow, ActivityChildrenSyncService]:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        assert svc.run_cycle().status == "succeeded"
        return fake, svc

    def night(
        self,
        fake: FakeServiceNow,
        session_factory: sessionmaker[Session],
        *,
        at: timedelta = 12 * HOURS,
    ) -> ActivityChildrenSyncService:
        """Compare, then let the refresh that follows act on it."""
        with session_factory() as session:
            mappings = load_mappings(session)
        reconcile.reconcile(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=200,
            max_removal_fraction=0.2,
            now=NOW + at,
        )
        later = service(fake, session_factory, now=NOW + at)
        later.run_cycle()
        return later

    def live(self, session_factory: sessionmaker[Session], activity: str = A) -> list[str]:
        return [r.sys_id for r in held(session_factory, EXECUTION) if r.activity_sys_id == activity]

    def test_one_deleted_child_of_an_activity_that_keeps_others_is_applied_at_once(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))

        self.night(fake, session_factory)

        assert self.live(session_factory) == [sys_id("e", 1)]
        assert states(session_factory)[A].pending_removals == {}

    def test_one_deleted_file_of_an_activity_that_keeps_another_is_applied_at_once(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove("sys_attachment", sys_id("f", 1))  # perfect.txt; the column file stays

        self.night(fake, session_factory)

        with session_factory() as session:
            files = {f.sys_id: f for f in session.execute(select(ActivityAttachmentFile)).scalars()}
        assert files[sys_id("f", 1)].missing_at is not None
        assert files[sys_id("f", 2)].missing_at is None
        # Retired, not erased.
        assert files[sys_id("f", 1)].file_name == "perfect.txt"

    def test_a_section_that_was_populated_and_reads_empty_is_held_back_not_hidden(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 1))
        fake.remove(EXECUTION, sys_id("e", 2))  # A's whole section: a 200 with no rows

        self.night(fake, session_factory)

        # Still shown: an empty answer is not yet believed.
        assert self.live(session_factory) == [sys_id("e", 1), sys_id("e", 2)]
        state = states(session_factory)[A]
        assert list(state.pending_removals) == ["execution"]
        assert state.dirty_since is None  # not 'changed': it is revisited when the removal is due

    def test_it_is_applied_once_a_later_complete_read_still_reports_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 1))
        fake.remove(EXECUTION, sys_id("e", 2))
        self.night(fake, session_factory)

        # An hour later: inside the confirmation time, nothing changes.
        service(fake, session_factory, now=NOW + 13 * HOURS).run_cycle()
        assert len(self.live(session_factory)) == 2

        # Past it (six hours after it was first seen): the same read now stands.
        service(fake, session_factory, now=NOW + 19 * HOURS).run_cycle()
        assert self.live(session_factory) == []
        assert states(session_factory)[A].pending_removals == {}
        assert len(held(session_factory, EXECUTION, live=False)) == 3  # nothing erased

    def test_rows_that_come_back_before_then_clear_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        first, second = step(1, A, "Deploy"), step(2, A, "Verify")
        fake.remove(EXECUTION, sys_id("e", 1))
        fake.remove(EXECUTION, sys_id("e", 2))
        self.night(fake, session_factory)
        assert states(session_factory)[A].pending_removals

        fake.put(EXECUTION, first)
        fake.put(EXECUTION, second)
        # The removal is revisited when it falls due (six hours after it was first seen);
        # the rows are there then, so it is cleared and nothing was ever hidden.
        service(fake, session_factory, now=NOW + 19 * HOURS).run_cycle()

        assert states(session_factory)[A].pending_removals == {}
        assert len(self.live(session_factory)) == 2

    def reads_of(self, fake: FakeServiceNow, activity: str) -> int:
        return sum(1 for r in fake.data_requests() if activity in str(r.url.query, "utf-8"))

    def test_the_activity_is_not_read_again_until_the_removal_is_due(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 1))
        fake.remove(EXECUTION, sys_id("e", 2))
        self.night(fake, session_factory)
        before = self.reads_of(fake, A)

        for hours in (12.5, 13, 14, 16, 17.5):  # the ten-minute cycles in between
            service(fake, session_factory, now=NOW + timedelta(hours=hours)).run_cycle()
        assert self.reads_of(fake, A) == before  # nothing it could decide: not read

        service(fake, session_factory, now=NOW + 18.2 * HOURS).run_cycle()
        assert self.reads_of(fake, A) > before  # due: read, and the removal stands
        assert self.live(session_factory) == []
        assert states(session_factory)[A].pending_removals == {}

    def test_a_real_change_to_the_activity_is_read_at_once_before_the_removal_is_due(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 1))
        fake.remove(EXECUTION, sys_id("e", 2))
        self.night(fake, session_factory)
        # Written after the night's cycle (at NOW + 12 h, past midnight): a row stamped before it
        # would sit behind the position that cycle closed.
        fake.put(EXECUTION, step(3, A, "Added meanwhile", updated="2026-10-07 01:00:00"))

        service(fake, session_factory, now=NOW + 14 * HOURS).run_cycle()

        # Read now, not at the removal's due time: the new row is published at once. The
        # section is no longer empty, so the two missing rows are an ordinary deletion.
        assert self.live(session_factory) == [sys_id("e", 3)]
        assert states(session_factory)[A].pending_removals == {}

    def test_a_collapse_of_the_whole_table_while_the_parents_are_unchanged_is_held_back(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        for n in (1, 2, 3):
            fake.remove(EXECUTION, sys_id("e", n))
        fake.remove("sys_attachment", sys_id("f", 1))
        fake.remove("sys_attachment", sys_id("f", 2))

        self.night(fake, session_factory)

        # Every parent is as it was; every child read came back empty. Nothing is hidden.
        assert len(held(session_factory, EXECUTION)) == 3
        with session_factory() as session:
            assert all(
                f.missing_at is None
                for f in session.execute(select(ActivityAttachmentFile)).scalars()
            )
        assert {k for s in states(session_factory).values() for k in s.pending_removals} == {
            "execution",
            "files",
        }

    def test_a_permission_that_goes_is_an_incomplete_read_and_marks_nothing(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        fake.failing[EXECUTION] = 403
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = reconcile.reconcile(
            fake.client(), session_factory, mappings, instance=INSTANCE, page_size=200,
            max_removal_fraction=0.2, now=NOW + 12 * HOURS,
        )  # fmt: skip

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert (execution.status, execution.verdict) == ("failed", "incomplete")
        assert states(session_factory)[A].dirty_since is None
        assert len(held(session_factory, EXECUTION)) == 3

    def test_a_refresh_that_could_not_read_a_table_publishes_nothing_for_it(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        with session_factory() as session:
            waiting = session.get(ActivityChildState, A)
            assert waiting is not None
            waiting.dirty_since = NOW  # something reported a change to this activity
            session.commit()
        fake.failing[EXECUTION] = 403  # and the account lost the table

        result = service(fake, session_factory, now=NOW + 10 * timedelta(minutes=1)).run_cycle()

        assert result.status in {"partial", "failed"}
        assert len(self.live(session_factory)) == 2  # not emptied by an error
        assert states(session_factory)[A].last_error

    def test_a_page_that_fails_part_way_through_the_inventory_is_incomplete(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        fake.fail_after[EXECUTION] = len(fake.calls_to(EXECUTION)) + 1  # page 1 ok, page 2 down
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = reconcile.reconcile(
            fake.client(), session_factory, mappings, instance=INSTANCE, page_size=1,
            max_removal_fraction=0.2, now=NOW + 12 * HOURS,
        )  # fmt: skip

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert (execution.status, execution.verdict) == ("failed", "incomplete")
        assert states(session_factory)[A].dirty_since is None

    def test_an_inventory_that_hits_its_page_cap_is_not_a_complete_inventory(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        monkeypatch.setattr(reconcile, "MAX_PAGES", 1)
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = reconcile.reconcile(
            fake.client(), session_factory, mappings, instance=INSTANCE, page_size=1,
            max_removal_fraction=0.2, now=NOW + 12 * HOURS,
        )  # fmt: skip

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert execution.verdict == "incomplete"
        assert states(session_factory)[A].dirty_since is None

    def test_a_row_that_disappeared_and_came_back_is_shown_again(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake, _ = self.synced(session_factory)
        fake.remove(EXECUTION, sys_id("e", 2))
        self.night(fake, session_factory)
        assert self.live(session_factory) == [sys_id("e", 1)]

        fake.put(EXECUTION, step(2, A, "Verify (restored)", updated="2026-10-07 09:00:00"))
        service(fake, session_factory, now=NOW + 24 * HOURS).run_cycle()

        rows = {r.sys_id: r for r in held(session_factory, EXECUTION, live=False)}
        assert rows[sys_id("e", 2)].missing_at is None
        assert rows[sys_id("e", 2)].values["u_subject"]["value"] == "Verify (restored)"


class TestRetryAndRecovery:
    def test_a_failed_activity_is_read_again_once_the_back_off_has_passed(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_attachment"] = 500
        assert service(fake, session_factory).run_cycle().failed == 3

        fake.failing.clear()
        too_soon = service(fake, session_factory, now=NOW + timedelta(seconds=30)).run_cycle()
        later = service(fake, session_factory, now=NOW + timedelta(minutes=3)).run_cycle()

        assert too_soon.refreshed == 0
        assert later.status == "succeeded" and later.refreshed == 3
        published = states(session_factory)
        assert all(s.failure_count == 0 and s.last_error is None for s in published.values())

    def test_the_wait_grows_with_the_failures_and_is_capped_at_an_hour(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        fake.failing["sys_attachment"] = 500
        svc = service(fake, session_factory)
        svc.discover()
        with session_factory() as session:
            from app.services.activity_children.mapping import required_version

            version = required_version(load_mappings(session))
        refresh.record_failure(session_factory, [A], "x", now=NOW)
        refresh.record_failure(session_factory, [A], "x", now=NOW)
        refresh.record_failure(session_factory, [A], "x", now=NOW)  # three failures: 8 minutes

        assert A not in svc.pending(10, now=NOW + timedelta(minutes=7), version=version)
        assert A in svc.pending(10, now=NOW + timedelta(minutes=9), version=version)
        for _ in range(10):
            refresh.record_failure(session_factory, [A], "x", now=NOW)  # far beyond an hour
        assert A not in svc.pending(10, now=NOW + timedelta(minutes=59), version=version)
        assert A in svc.pending(10, now=NOW + timedelta(minutes=61), version=version)

    def test_pending_work_survives_a_cycle_that_crashed_and_is_picked_up_next(
        self, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = full_world(session_factory)
        svc = service(fake, session_factory)
        assert svc.run_cycle().status == "succeeded"
        fake.put(EXECUTION, step(2, A, "Changed", updated="2026-10-06 12:06:00"))

        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("the process was interrupted")

        monkeypatch.setattr(refresh, "_publish", boom)
        crashed = service(fake, session_factory, now=NOW + timedelta(minutes=10)).run_cycle()
        monkeypatch.undo()

        assert crashed.status == "failed"
        assert states(session_factory)[A].dirty_since is not None  # still waiting
        recovered = service(fake, session_factory, now=NOW + timedelta(minutes=20)).run_cycle()
        assert recovered.status == "succeeded"
        assert states(session_factory)[A].dirty_since is None

    def test_a_run_a_dead_process_left_running_is_closed_and_does_not_block_the_retry(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        from app.models.sync import SyncRun

        fake = full_world(session_factory)
        night = datetime(2026, 10, 6, 0, 0, tzinfo=UTC)
        with session_factory() as session:
            session.add(
                SyncRun(
                    source_name=SOURCE_NAME,
                    run_type="activity_children_reconcile",
                    status="running",
                    started_at=night - timedelta(hours=3),
                    extra={"local_date": "2026-10-06", "attempt": 1},
                )
            )
            session.commit()
        svc = service(fake, session_factory, now=night)

        due = svc.reconcile_due(now=night)
        result = svc.run_reconcile()

        assert due[0] is True  # three hours old: not alive any more
        assert result.status in {"succeeded", "partial"}
        with session_factory() as session:
            old = session.execute(
                select(SyncRun).where(SyncRun.started_at == night - timedelta(hours=3))
            ).scalar_one()
        assert old.status == "failed" and "abandoned" in (old.error_summary or "")

    def test_a_run_that_is_still_alive_blocks_a_second(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        from app.models.sync import SyncRun

        fake = full_world(session_factory)
        night = datetime(2026, 10, 6, 0, 30, tzinfo=UTC)
        with session_factory() as session:
            session.add(
                SyncRun(
                    source_name=SOURCE_NAME,
                    run_type="activity_children_reconcile",
                    status="running",
                    started_at=night - timedelta(minutes=20),
                    extra={"local_date": "2026-10-06", "attempt": 1},
                )
            )
            session.commit()

        due = service(fake, session_factory, now=night).reconcile_due(now=night)

        assert due[:2] == (False, "already_running")


class TestDetectionPaging:
    def test_every_change_in_a_shared_second_is_found_across_pages(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        # Five rows, one second, one at a time (page size 2): the walk must drain the
        # second rather than step past it after the first page.
        for n in range(10, 15):
            fake.put(EXECUTION, step(n, C, f"bulk {n}", updated="2026-10-06 12:05:00"))
        with session_factory() as session:
            mappings = load_mappings(session)

        outcome = detect.detect_changes(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=2,
            now=NOW + timedelta(minutes=10),
        )

        execution = next(s for s in outcome.streams if s.stream == EXECUTION)
        assert execution.rows_seen == 5 and execution.pages >= 3
        assert states(session_factory)[C].dirty_since is not None


class TestOneRequestPerStreamPage:
    """A stream asks for "everything after my cursor" once per page, scope on both branches."""

    def detect(
        self,
        fake: FakeServiceNow,
        session_factory: sessionmaker[Session],
        *,
        page_size: int = 200,
    ) -> detect.DetectOutcome:
        with session_factory() as session:
            mappings = load_mappings(session)
        fake.requests.clear()
        return detect.detect_changes(
            fake.client(),
            session_factory,
            mappings,
            instance=INSTANCE,
            page_size=page_size,
            now=NOW + timedelta(minutes=10),
        )

    def exact_cursor(
        self, session_factory: sessionmaker[Session], moment: datetime, sys_id_: str
    ) -> None:
        """Put the attachment stream's cursor on a named row, as it is after a changed file."""
        with session_factory() as session:
            set_cursor(
                session,
                source_table=detect.STREAM_ATTACHMENTS,
                cursor=SyncCursor(updated_at=moment, sys_id=sys_id_),
                source_name=SOURCE_NAME,
            )
            session.commit()

    def test_an_idle_cycle_is_one_request_for_each_stream(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        self.exact_cursor(session_factory, NOW + timedelta(minutes=1), sys_id("f", 1))

        self.detect(fake, session_factory)

        asked = [r.url.path.removeprefix("/api/now/table/") for r in fake.data_requests()]
        assert asked.count("sys_attachment") == 1  # an exact cursor, and still one request
        assert all(asked.count(table) == 1 for table in set(asked)), asked

    def test_the_attachment_stream_keeps_its_table_filter_on_both_branches_of_its_query(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        self.exact_cursor(session_factory, NOW + timedelta(minutes=1), sys_id("f", 1))

        self.detect(fake, session_factory)

        (request,) = fake.calls_to("sys_attachment")
        query = request.url.params["sysparm_query"]
        scope = "table_nameINchange_request,ZZ_YYchange_request"
        assert "^NQ" in query, query
        first, second = query.split("^NQ")
        assert f"^{scope}" in first and f"^{scope}" in second
        assert "sys_updated_on<=" in first and "sys_updated_on<=" in second

    def test_a_file_in_the_cursors_own_second_and_a_later_one_come_in_the_same_request(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        fake = full_world(session_factory)
        assert service(fake, session_factory).run_cycle().status == "succeeded"
        second = datetime(2026, 10, 6, 12, 1, 0, tzinfo=UTC)
        stamp = "2026-10-06 12:01:00"
        self.exact_cursor(session_factory, second, sys_id("f", 50))
        for n, name, updated in (
            (60, "same-second.txt", stamp),
            (61, "later.txt", "2026-10-06 12:03:00"),
        ):
            changed = attachment(n, A, name)
            changed["sys_updated_on"] = updated
            fake.put("sys_attachment", changed)
        earlier = attachment(40, B, "not-new.txt")  # sorts before the cursor row in its second
        earlier["sys_updated_on"] = stamp
        fake.put("sys_attachment", earlier)

        outcome = self.detect(fake, session_factory)

        stream = next(s for s in outcome.streams if s.stream == detect.STREAM_ATTACHMENTS)
        assert len(fake.calls_to("sys_attachment")) == 1
        assert stream.rows_seen == 2  # the same-second row after the cursor, and the later one
