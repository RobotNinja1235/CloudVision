"""The general sync against real PostgreSQL and an in-memory instance that honours its queries.

The first sync (the owner, 2026-11-10) reads every record *created* in the last twelve months of
every table the system reads, once, in pages, and gives the hourly sync its position when it is
done. What is pinned here:

* the requests: the clock is ``sys_created_on``, both ends of the window are on every request, the
  upper end is the run's anchor, a reference table has no lower end - and no request is anything
  but a GET that the transport accepts;
* what is written: a row created inside the window is kept, one older or newer is not, a replay
  changes nothing, and a row is the same row the hourly round would have kept;
* the hand-over: each table's hourly position is placed at the anchor *where it has none*, and a
  table that is already being read keeps its own;
* a run that did not end goes on with the same window from the last page that committed, and a run
  that succeeded is not begun again unless asked;
* the hourly rounds wait while the first sync is running.
"""

from __future__ import annotations

# ruff: noqa: F811 - the fixtures are imported, and a test that asks for one redefines the name
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.servicenow import Incident
from app.models.servicenow_feed import ServiceNowFeedBaseline, ServiceNowFeedRow
from app.models.servicenow_general_sync import (
    RUN_FAILED,
    RUN_PARTIAL,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    TABLE_FAILED,
    TABLE_HANDED_OVER,
    TABLE_LOADED,
    TABLE_SKIPPED,
    ServiceNowGeneralSync,
    ServiceNowGeneralSyncTable,
)
from app.models.sync import SyncRun, SyncState
from app.services.servicenow import request_rules
from app.services.sync.cursor import closed_through
from app.services.sync.general_sync import gate
from app.services.sync.general_sync.service import (
    AlreadyCompleted,
    GeneralSyncError,
    GeneralSyncService,
)
from app.services.sync.general_sync.store import GeneralSyncStore
from tests.schema.activity_children_support import INSTANCE, FakeServiceNow, sys_id
from tests.schema.test_incremental_sync import sync_schema  # noqa: F401 - a fixture

pytestmark = pytest.mark.integration

ANCHOR = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)
URL = f"https://{INSTANCE}"


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def ago(days: int, *, hours: int = 0) -> datetime:
    return ANCHOR - timedelta(days=days, hours=hours)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_general_syncs"))
            for table in (
                "servicenow_feed_rows",
                "servicenow_feed_baselines",
                "incident_first_responses",
                "servicenow_last_requests",
                "servicenow_dispatches",
                "change_state_history",
                "source_records",
                "source_imports",
                "sync_state",
                "activity_child_rows",
                "activity_attachment_files",
                "activity_child_state",
                "activity_child_sources",
            ):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            for table in ("change_request", "incident", "problem", "sc_req_item"):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(text("DELETE FROM sync_runs"))

    wipe()
    yield
    wipe()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=schema_engine, expire_on_commit=False)


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
        "servicenow_url": URL,
        "servicenow_username": "u",
        "servicenow_password": "p",
        "servicenow_general_sync_page_size": 2,
        "servicenow_general_sync_pause_seconds": 0.0,
        **overrides,
    }
    return Settings(**values)


# --- rows as the instance holds them
# ---------------------------------------------------------------


def incident_row(
    seed: str,
    created: datetime,
    *,
    updated: datetime | None = None,
    impact: str = "3",
    caller: str = "",
    user_name: str = "",
) -> dict[str, str]:
    return {
        "sys_id": sys_id(seed),
        "sys_created_on": stamp(created),
        "sys_updated_on": stamp(updated or created),
        "number": f"INC-{seed.upper()}",
        "state": "1",
        "active": "true",
        "short_description": f"incident {seed}",
        "description": "",
        "impact": impact,
        "priority": "3",
        "urgency": "3",
        "opened_at": stamp(created),
        "caller_id": caller,
        "caller_id.user_name": user_name,
    }


def change_row(seed: str, created: datetime) -> dict[str, str]:
    return {
        "sys_id": sys_id(seed),
        "sys_created_on": stamp(created),
        "sys_updated_on": stamp(created),
        "number": f"CHG-{seed.upper()}",
        "u_state": "-3",
        "short_description": f"activity {seed}",
        "description": "",
        "start_date": stamp(created + timedelta(days=1)),
        "end_date": stamp(created + timedelta(days=1, hours=2)),
    }


def world(**tables: Sequence[dict[str, str]]) -> FakeServiceNow:
    fake = FakeServiceNow(tables=set(), dictionary={})
    fake.store = {name: [dict(row) for row in rows] for name, rows in tables.items()}
    return fake


class Restricted(GeneralSyncService):
    """The service over only the tables a test is about (what the full set is, the registry
    says)."""

    only_tables: tuple[str, ...] = ()

    def loaders(self):  # type: ignore[no-untyped-def]
        chosen, notes = super().loaders()
        return [loader for loader in chosen if loader.table in self.only_tables], notes


def service(
    fake: FakeServiceNow,
    factory: sessionmaker[Session],
    schema: Any,
    tables: Sequence[str],
    *,
    now: datetime = ANCHOR,
    config: Settings | None = None,
    engine: Engine | None = None,
) -> GeneralSyncService:
    chosen = type("Chosen", (Restricted,), {"only_tables": tuple(tables)})
    return chosen(
        fake.client(),
        factory,
        schema,
        config or settings(),
        engine=engine,
        clock=lambda: now,
        sleep=lambda _s: None,
    )


# --- reading what the run kept
# ---------------------------------------------------------------------


def numbers(factory: sessionmaker[Session], table: str = "incident") -> set[str]:
    with factory() as session:
        found = set(session.execute(text(f"SELECT number FROM {table}")).scalars())  # noqa: S608
        session.commit()
    return found


def table_rows(
    factory: sessionmaker[Session], run_id: int
) -> dict[str, ServiceNowGeneralSyncTable]:
    with factory() as session:
        found = {
            row.source_table: row
            for row in session.execute(
                select(ServiceNowGeneralSyncTable).where(
                    ServiceNowGeneralSyncTable.run_id == run_id
                )
            ).scalars()
        }
        session.expunge_all()
        session.commit()
    return found


def position(
    factory: sessionmaker[Session], table: str, *, source: str = "servicenow"
) -> datetime | None:
    with factory() as session:
        found = session.execute(
            select(SyncState.last_successful_watermark).where(
                SyncState.source_name == source, SyncState.source_table == table
            )
        ).scalar_one_or_none()
        session.commit()
    return found


# --- the pass
# ----------------------------------------------------------------------------------------


class TestWhatIsRead:
    def test_only_what_was_created_in_the_window_is_kept(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(
            incident=[
                incident_row("a", ago(10)),
                incident_row("b", ago(200)),
                incident_row("c", ago(364)),
                # Older than twelve months, though edited yesterday: not part of the last year.
                incident_row("d", ago(400), updated=ago(1)),
                # Created after the anchor: the hourly sync's.
                incident_row("e", ANCHOR + timedelta(hours=1)),
            ]
        )

        result = service(fake, factory, sync_schema, ["incident"]).run()

        assert result.status == RUN_SUCCEEDED
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C"}

    def test_every_request_names_the_window_on_the_creation_clock_and_is_well_formed(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(
            incident=[incident_row(letter, ago(index + 1)) for index, letter in enumerate("abcde")]
        )

        service(fake, factory, sync_schema, ["incident"]).run()

        requests = fake.calls_to("incident")
        assert len(requests) == 3  # five rows, two a page, the count ends it
        for request in requests:
            query = request.url.params["sysparm_query"]
            assert "sys_updated_on" not in query
            assert request.method == "GET"
            for branch in query.split("^NQ"):
                parts = branch.split("^")
                assert f"sys_created_on<={stamp(ANCHOR)}" in parts
                assert (
                    "sys_created_on>=2025-11-10 12:00:00" in parts
                    or "sys_created_on>=2025-11-10 12:00:00" in query
                )
            assert request_rules.violations(str(request.url)) == []

    def test_a_table_is_read_page_by_page_and_every_row_arrives_once(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        # Three rows in one second, across a page boundary: the sys_id tie-breaker keeps them whole.
        crowd = ago(20)
        fake = world(
            incident=[
                incident_row("a", crowd),
                incident_row("b", crowd),
                incident_row("c", crowd),
                incident_row("d", ago(10)),
                incident_row("e", ago(5)),
            ]
        )

        result = service(fake, factory, sync_schema, ["incident"]).run()

        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D", "INC-E"}
        [outcome] = result.tables
        assert outcome.rows_received == 5 and outcome.rows_written == 5 and outcome.requests == 3

    def test_an_empty_window_is_a_loaded_table_with_one_request(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[])

        result = service(fake, factory, sync_schema, ["incident"]).run()

        [outcome] = result.tables
        assert outcome.status == TABLE_HANDED_OVER
        assert (outcome.requests, outcome.rows_received) == (1, 0)

    def test_a_row_is_the_row_the_hourly_round_would_keep(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3), impact="4", caller=sys_id("u"))])

        service(fake, factory, sync_schema, ["incident"]).run()

        with factory() as session:
            kept = session.execute(select(Incident)).scalar_one()
            identities = session.execute(
                text("SELECT count(*) FROM source_records WHERE source_table = 'incident'")
            ).scalar_one()
            session.commit()
        assert (kept.number, kept.impact) == ("INC-A", 4) and identities == 1

    def test_a_replay_changes_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3)), incident_row("b", ago(2))])
        service(fake, factory, sync_schema, ["incident"]).run()

        again = service(fake, factory, sync_schema, ["incident"]).run(new_run=True)

        assert again.status == RUN_SUCCEEDED
        assert numbers(factory) == {"INC-A", "INC-B"}
        with factory() as session:
            assert session.execute(select(func.count()).select_from(Incident)).scalar_one() == 2
            session.commit()


class TestTheHandOver:
    def test_the_hourly_position_is_the_anchor_not_the_moment_the_pass_ended(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))], change_request=[change_row("c", ago(4))])
        # The pass takes an hour: the clock is later when it ends than when it began.
        clock = iter([ANCHOR, ANCHOR + timedelta(hours=1), ANCHOR + timedelta(hours=1)] * 50)
        chosen = type("Chosen", (Restricted,), {"only_tables": ("incident", "change_request")})
        sync = chosen(
            fake.client(),
            factory,
            sync_schema,
            settings(),
            engine=None,
            clock=lambda: next(clock),
            sleep=lambda _s: None,
        )

        result = sync.run()

        placed = closed_through(ANCHOR, timedelta(seconds=1))
        assert position(factory, "incident") == placed
        assert position(factory, "change_request") == placed
        assert result.handover_at == placed
        run = GeneralSyncStore(factory).latest(INSTANCE)
        assert run is not None and run.window.anchor == ANCHOR and run.handover_at == placed
        assert run.finished_at is not None

    def test_a_table_that_already_has_a_position_keeps_it(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """The hourly sync is reading it: moving it forward would skip what changed in the gap."""
        own = ANCHOR - timedelta(hours=7)
        with factory() as session:
            session.add(
                SyncState(
                    source_name="servicenow", source_table="incident", last_successful_watermark=own
                )
            )
            session.commit()
        fake = world(incident=[incident_row("a", ago(3))])

        service(fake, factory, sync_schema, ["incident"]).run()

        assert position(factory, "incident") == own
        assert numbers(factory) == {"INC-A"}

    def test_the_audit_trail_records_the_pass_of_each_table(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3)), incident_row("b", ago(2))])

        service(fake, factory, sync_schema, ["incident"]).run()

        with factory() as session:
            run = session.execute(
                select(SyncRun).where(SyncRun.run_type == "general_sync")
            ).scalar_one()
            session.commit()
        assert run.source_table == "incident" and run.status == "succeeded"
        assert run.records_seen == 2 and run.watermark_to == ANCHOR

    def test_the_baseline_marker_the_rest_of_the_system_asks_about_is_written(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))])

        service(fake, factory, sync_schema, ["incident"]).run()

        with factory() as session:
            marker = session.execute(
                text("SELECT status FROM source_imports WHERE source_identifier LIKE 'initial%'")
            ).scalar_one()
            session.commit()
        assert marker == "succeeded"


class TestARunThatDidNotEnd:
    def failing(self, fake: FakeServiceNow) -> None:
        fake.fail_after["incident"] = 1  # the second request of the table is a 500

    def test_it_goes_on_with_the_same_window_from_the_last_page_that_committed(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(
            incident=[incident_row(letter, ago(index + 1)) for index, letter in enumerate("abcde")]
        )
        self.failing(fake)

        first = service(fake, factory, sync_schema, ["incident"]).run()

        assert first.status == RUN_FAILED
        [outcome] = first.tables
        assert outcome.status == TABLE_FAILED and outcome.rows_written == 2
        assert len(numbers(factory)) == 2
        # The table has no position: the hourly sync is not given what is not there.
        assert position(factory, "incident") is None
        run = GeneralSyncStore(factory).latest(INSTANCE)
        assert run is not None and run.status == RUN_FAILED

        fake.fail_after.clear()
        later = ANCHOR + timedelta(hours=3)
        second = service(fake, factory, sync_schema, ["incident"], now=later).run()

        assert second.status == RUN_SUCCEEDED
        # The same run, the same window: the anchor is the one the first pass began with.
        assert second.run is not None and second.run.id == first.run.id  # type: ignore[union-attr]
        assert second.run.window.anchor == ANCHOR
        assert numbers(factory) == {"INC-A", "INC-B", "INC-C", "INC-D", "INC-E"}
        [done] = second.tables
        assert done.status == TABLE_HANDED_OVER and done.rows_written == 5
        assert position(factory, "incident") is not None

    def test_the_resumed_read_continues_after_the_last_row_it_kept(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(
            incident=[incident_row(letter, ago(10 - index)) for index, letter in enumerate("abcde")]
        )
        self.failing(fake)
        service(fake, factory, sync_schema, ["incident"]).run()
        fake.fail_after.clear()
        before = len(fake.calls_to("incident"))

        service(fake, factory, sync_schema, ["incident"], now=ANCHOR + timedelta(hours=1)).run()

        first_again = fake.calls_to("incident")[before].url.params["sysparm_query"]
        # Two rows were kept (a, b): the next request starts after the second.
        assert first_again.split("^NQ")[1].startswith(f"sys_created_on={stamp(ago(9))}^sys_id>")

    def test_an_authentication_failure_ends_the_run_and_the_other_tables_are_not_tried(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))], change_request=[change_row("c", ago(4))])
        fake.failing["change_request"] = 401

        result = service(fake, factory, sync_schema, ["change_request", "incident"]).run()

        assert result.status == RUN_FAILED
        states = {outcome.table: outcome.status for outcome in result.tables}
        assert states["change_request"] == TABLE_FAILED
        assert "incident" not in states or states["incident"] != TABLE_HANDED_OVER
        assert fake.calls_to("incident") == []
        assert numbers(factory) == set()

    def test_one_table_failing_does_not_keep_the_others_from_the_hourly_sync(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))], change_request=[change_row("c", ago(4))])
        fake.failing["incident"] = 403  # read access is granted per table

        result = service(fake, factory, sync_schema, ["incident", "change_request"]).run()

        assert result.status == RUN_PARTIAL
        assert {o.table: o.status for o in result.tables} == {
            "incident": TABLE_FAILED,
            "change_request": TABLE_HANDED_OVER,
        }
        assert position(factory, "change_request") is not None
        assert position(factory, "incident") is None

    def test_one_table_can_be_gone_on_with_by_itself(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))], change_request=[change_row("c", ago(4))])
        fake.failing["incident"] = 403
        service(fake, factory, sync_schema, ["incident", "change_request"]).run()
        fake.failing.clear()

        result = service(fake, factory, sync_schema, ["incident", "change_request"]).run(
            only=["incident"]
        )

        assert result.status == RUN_SUCCEEDED
        assert {o.table: o.status for o in result.tables} == {
            "incident": TABLE_HANDED_OVER,
            "change_request": TABLE_HANDED_OVER,
        }

    def test_a_table_the_general_sync_does_not_read_here_is_refused_by_name(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[])

        with pytest.raises(GeneralSyncError, match="not a table of the general sync"):
            service(fake, factory, sync_schema, ["incident"]).run(only=["nope"])


class TestARowThatCannotBeConverted:
    def test_it_is_counted_and_kept_apart_and_the_others_are_loaded(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        bad = incident_row("b", ago(4))
        bad["impact"] = "not-a-number"
        fake = world(incident=[incident_row("a", ago(3)), bad])

        result = service(fake, factory, sync_schema, ["incident"]).run()

        assert result.status == RUN_SUCCEEDED
        [outcome] = result.tables
        assert (outcome.rows_received, outcome.rows_written, outcome.rows_failed) == (2, 1, 1)
        assert numbers(factory) == {"INC-A"}
        assert result.run is not None
        detail = table_rows(factory, result.run.id)["incident"].detail
        assert detail["failures"][0].startswith(sys_id("b"))

    def test_the_reasons_are_gathered_over_all_the_pages(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        rows = [incident_row(letter, ago(10 - index)) for index, letter in enumerate("abcd")]
        for bad in (rows[1], rows[3]):
            bad["impact"] = "not-a-number"
        fake = world(incident=rows)

        result = service(fake, factory, sync_schema, ["incident"]).run()

        [outcome] = result.tables
        assert (outcome.rows_received, outcome.rows_written, outcome.rows_failed) == (4, 2, 2)
        assert result.run is not None
        detail = table_rows(factory, result.run.id)["incident"].detail
        # Two pages of two rows, a bad row on each: the reasons of both are kept.
        assert [line.split(":")[0] for line in detail["failures"]] == [sys_id("b"), sys_id("d")]


class TestARunThatEnded:
    def test_it_is_not_begun_again_unless_asked(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))])
        service(fake, factory, sync_schema, ["incident"]).run()

        with pytest.raises(AlreadyCompleted):
            service(fake, factory, sync_schema, ["incident"]).run()

    def test_another_pass_has_its_own_window(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))])
        first = service(fake, factory, sync_schema, ["incident"]).run()
        later = ANCHOR + timedelta(days=2)

        second = service(fake, factory, sync_schema, ["incident"], now=later).run(new_run=True)

        assert second.run is not None and first.run is not None
        assert second.run.id != first.run.id and second.run.window.anchor == later

    def test_the_months_are_the_settings_and_can_be_named(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(100)), incident_row("b", ago(20))])

        result = service(fake, factory, sync_schema, ["incident"]).run(months=2)

        assert numbers(factory) == {"INC-B"}
        assert result.run is not None and result.run.window.months == 2


class TestWhatIsLeftOutAndWhy:
    def test_a_dry_run_asks_for_the_counts_and_writes_nothing(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(
            incident=[incident_row("a", ago(3)), incident_row("b", ago(5))],
            change_request=[change_row("c", ago(4))],
        )

        window, tables, _notes = service(
            fake, factory, sync_schema, ["incident", "change_request"]
        ).dry_run()

        counts = {item.table: item.total for item in tables}
        assert counts == {"incident": 2, "change_request": 1}
        assert window.anchor == ANCHOR
        assert numbers(factory) == set()
        with factory() as session:
            assert (
                session.execute(
                    select(func.count()).select_from(ServiceNowGeneralSync)
                ).scalar_one()
                == 0
            )
            session.commit()
        # One request per table, one row of answer, and a query the transport accepts.
        for table in ("incident", "change_request"):
            [request] = fake.calls_to(table)
            assert request.url.params["sysparm_limit"] == "1"
            assert request_rules.violations(str(request.url)) == []


class TestTheHourlyRoundsWait:
    def run_row(self, factory: sessionmaker[Session], *, status: str, updated: datetime) -> None:
        with factory() as session:
            session.add(
                ServiceNowGeneralSync(
                    source_instance=INSTANCE,
                    status=status,
                    months=12,
                    window_from=ago(365),
                    anchor_at=ANCHOR,
                    updated_at=updated,
                )
            )
            session.commit()

    def test_an_empty_database_whose_first_sync_has_not_begun_waits_for_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        assert gate.waiting_reason(factory, INSTANCE, now=ANCHOR) == gate.REASON_NOT_BEGUN

    def test_a_database_that_was_loaded_another_way_is_not_held(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add(
                SyncState(
                    source_name="servicenow",
                    source_table="incident",
                    last_successful_watermark=ago(1),
                )
            )
            session.commit()

        assert gate.waiting_reason(factory, INSTANCE, now=ANCHOR) is None

    def test_a_pass_that_is_running_holds_the_rounds_up(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.run_row(factory, status=RUN_RUNNING, updated=ANCHOR - timedelta(minutes=5))

        assert gate.waiting_reason(factory, INSTANCE, now=ANCHOR) == gate.REASON_RUNNING

    def test_a_pass_that_has_gone_quiet_for_hours_was_abandoned_and_holds_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.run_row(
            factory,
            status=RUN_RUNNING,
            updated=ANCHOR - gate.ABANDONED_AFTER - timedelta(minutes=1),
        )

        assert gate.waiting_reason(factory, INSTANCE, now=ANCHOR) is None

    @pytest.mark.parametrize("status", [RUN_SUCCEEDED, RUN_PARTIAL, RUN_FAILED])
    def test_a_pass_that_ended_holds_nothing_whatever_it_ended_as(
        self, factory: sessionmaker[Session], status: str
    ) -> None:
        self.run_row(factory, status=status, updated=ANCHOR - timedelta(minutes=1))

        assert gate.waiting_reason(factory, INSTANCE, now=ANCHOR) is None

    def test_no_instance_is_no_reason_to_wait(self, factory: sessionmaker[Session]) -> None:
        assert gate.waiting_reason(factory, "", now=ANCHOR) is None


def test_a_table_skipped_says_why_and_counts_as_done(
    factory: sessionmaker[Session], sync_schema: Any
) -> None:
    """The journal of a window with no Urgent ticket owed an answer reads nothing."""
    fake = world(incident=[incident_row("a", ago(3))], sys_journal_field=[])

    result = service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

    assert result.status == RUN_SUCCEEDED
    outcomes = {o.table: o for o in result.tables}
    assert outcomes["sys_journal_field"].status == TABLE_SKIPPED
    assert "no Urgent ticket" in outcomes["sys_journal_field"].detail["reason"]
    assert fake.calls_to("sys_journal_field") == []
    assert TABLE_LOADED  # the states a table walks are the model's
    _ = ServiceNowFeedBaseline, ServiceNowFeedRow
