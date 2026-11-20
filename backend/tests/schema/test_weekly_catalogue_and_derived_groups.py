"""2026-11-07: the group names come with the records, and the service catalogue is read weekly.

Two decisions of the owner - stop asking the instance for what only fills a name dictionary or a
slow catalogue - pinned where they can go wrong:

* **The mechanism for a weekly mirror table** (since 2026-11-09 no table uses it - the service
  catalogue is not read at all, see ``test_service_names.py`` - so these tests switch the catalogue
  back on with a weekly rhythm to prove the mechanism still works).
* **The round.** A scheduled round reads the four record tables and the service catalogue only
  once a week has passed since it was last read; it never asks for ``sys_user_group``. A person who
  names a table gets it as named, and a full cycle run by hand reads every table the registry reads
  (the catalogue included, the group names not). Skipping is only waiting: the position is kept.
* **The names.** ``team_names`` writes ``sys_user_group`` from what the records say - a group's name
  and, for a request, its parent - with no request to the instance. It never empties a name, never
  forgets a group no record mentions, and does the same thing twice.
* **The registry** says so in helpers (``table_enabled``, ``refresh_every_hours``, ``derived_from``)
  that the round, the status, the audit and the queries window all read.

Real PostgreSQL: the week is counted from the stored runs, and the dictionary is SQL.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import cloudvision_doctor, refresh_record_facts
from app.jobs.dataset_selection import resolve_datasets
from app.models.servicenow import Incident, Problem, RequestItem, SysUserGroup
from app.services.record_facts.team_names import STEP, TeamNamesService
from app.services.servicenow import registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.source_schema import resolve_schema
from app.services.sync import audit
from app.services.sync.servicenow_sync import (
    RUN_TYPE_INCREMENTAL,
    SYNC_ORDER,
    ServiceNowSyncService,
)
from tests.schema.test_sync_cursor_boundaries import Instance, place_cursor

pytestmark = pytest.mark.integration

DISCOVERY = Path(__file__).resolve().parents[2].parent / "docs" / "servicenow" / "discovery.json"

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
WEEK = timedelta(hours=168)

#: The tables a scheduled round reads every time, and the catalogue it reads when its week is over.
RECORD_TABLES = ("problem", "change_request", "incident", "sc_req_item")
CATALOGUE = "cmdb_ci_service"
GROUPS = "sys_user_group"

GROUP_A, GROUP_B, GROUP_C, PARENT = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, problem, sc_req_item, change_request, cmdb_ci_service, "
                    "sys_user_group, sync_runs, sync_state, source_records, record_fact_steps "
                    "RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


@pytest.fixture
def weekly_catalogue() -> Iterator[None]:
    """The service catalogue read again, once a week: a mirror table with a weekly rhythm."""
    source = registry.get_registry().source("cmdb_ci_service")
    weekly = dataclasses.replace(
        source, enabled=True, extra={**source.extra, "refresh_every_hours": 168}
    )
    with registry.use_registry(cmdb_ci_service=weekly):
        yield


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture
def live_schema() -> Any:
    """The resolved mapping of the real instance: it has the services and the groups datasets."""
    payload = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    return resolve_schema(ServiceNowDiscoveryResult.model_validate(payload))


def make_service(
    factory: sessionmaker[Session], schema: Any, *, now: datetime = NOW
) -> tuple[ServiceNowSyncService, Instance]:
    """The real sync service against an instance that answers every table with no rows."""
    instance = Instance({})
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="fake-user",
        password="not-a-real-servicenow-password",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )
    service = ServiceNowSyncService(
        ServiceNowClient(config, transport=httpx.MockTransport(instance), sleep=lambda _s: None),
        factory,
        schema,
        page_size=500,
        overlap_seconds=0,
        clock=lambda: now,
    )
    return service, instance


def read_at(
    factory: sessionmaker[Session],
    table: str,
    when: datetime,
    *,
    status: str = audit.STATUS_SUCCEEDED,
) -> None:
    """A read of ``table`` that ended at ``when``, as the cycle records it."""
    with factory() as session:
        run = audit.start_run(
            session, run_type=RUN_TYPE_INCREMENTAL, source_table=table, watermark_to=when
        )
        audit.finish_run(run, status)
        # `audit` stamps the clock, and the clock says now: this describes a read in the past.
        run.started_at = when
        run.finished_at = when
        session.commit()


class TestTheRegistrySays:
    def test_the_group_table_is_not_read_and_says_where_its_names_come_from(self) -> None:
        assert registry.table_enabled(GROUPS) is False
        assert registry.derived_from(GROUPS) == ("incident", "problem", "sc_req_item")

    @pytest.mark.parametrize("table", [*RECORD_TABLES, "kb_category"])
    def test_a_table_that_is_read_is_enabled_and_derives_from_nothing(self, table: str) -> None:
        assert registry.table_enabled(table) is True
        assert registry.derived_from(table) == ()

    def test_a_table_no_source_names_is_not_said_to_be_off(self) -> None:
        assert registry.table_enabled("a_table_nobody_declared") is True
        assert registry.sources_of_table("a_table_nobody_declared") == []

    def test_only_the_categories_are_read_less_often_than_every_round(self) -> None:
        assert registry.refresh_every_hours("kb_category") == 168.0
        for table in (*RECORD_TABLES, GROUPS, CATALOGUE, "a_table_nobody_declared"):
            assert registry.refresh_every_hours(table) is None, table

    def test_switching_the_group_read_back_on_reads_it_again(self) -> None:
        on = dataclasses.replace(registry.get_registry().source("sys_user_group"), enabled=True)

        with registry.use_registry(sys_user_group=on):
            assert registry.table_enabled(GROUPS) is True
            assert registry.derived_from(GROUPS) == ()


@pytest.mark.usefixtures("weekly_catalogue")
class TestTheRoundReadsWhatTheRegistryReads:
    @pytest.mark.parametrize("honour_cadence", [True, False], ids=["scheduled", "by-hand"])
    def test_the_record_tables_are_always_part_of_a_round(
        self, factory: sessionmaker[Session], live_schema: Any, honour_cadence: bool
    ) -> None:
        service, _ = make_service(factory, live_schema)

        chosen = service.scheduled_datasets(NOW, honour_cadence=honour_cadence)

        assert {
            LogicalDataset.PROBLEMS,
            LogicalDataset.CHANGES,
            LogicalDataset.INCIDENTS,
            LogicalDataset.REQUEST_ITEMS,
        } <= set(chosen)

    @pytest.mark.parametrize("honour_cadence", [True, False], ids=["scheduled", "by-hand"])
    def test_the_group_names_are_never_part_of_a_round(
        self, factory: sessionmaker[Session], live_schema: Any, honour_cadence: bool
    ) -> None:
        service, _ = make_service(factory, live_schema)

        chosen = service.scheduled_datasets(NOW, honour_cadence=honour_cadence)

        assert LogicalDataset.USER_GROUPS not in chosen

    def test_a_catalogue_never_read_is_read(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        service, _ = make_service(factory, live_schema)

        assert LogicalDataset.SERVICES in service.scheduled_datasets(NOW, honour_cadence=True)

    def test_a_catalogue_read_lately_waits_on_the_schedule_and_not_for_a_person(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - timedelta(days=1))
        service, _ = make_service(factory, live_schema)

        assert LogicalDataset.SERVICES not in service.scheduled_datasets(NOW, honour_cadence=True)
        assert LogicalDataset.SERVICES in service.scheduled_datasets(NOW, honour_cadence=False)

    @pytest.mark.parametrize(
        ("age", "due"),
        [
            (timedelta(hours=100), False),
            (WEEK - timedelta(minutes=11), False),  # a little more than ten minutes early
            (WEEK - timedelta(minutes=9), True),  # a round begins on its slot, a moment early
            (WEEK, True),
            (WEEK + timedelta(days=3), True),
        ],
        ids=["100h", "11min-early", "9min-early", "a-week", "ten-days"],
    )
    def test_it_is_due_a_little_before_the_week_is_over(
        self, factory: sessionmaker[Session], live_schema: Any, age: timedelta, due: bool
    ) -> None:
        read_at(factory, CATALOGUE, NOW - age)
        service, _ = make_service(factory, live_schema)

        chosen = service.scheduled_datasets(NOW, honour_cadence=True)

        assert (LogicalDataset.SERVICES in chosen) is due

    def test_a_read_that_failed_does_not_start_the_week(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - 10 * timedelta(days=1))
        read_at(factory, CATALOGUE, NOW - HOUR, status=audit.STATUS_FAILED)
        service, _ = make_service(factory, live_schema)

        assert LogicalDataset.SERVICES in service.scheduled_datasets(NOW, honour_cadence=True)

    def test_the_week_is_counted_from_the_last_read_of_the_catalogue_itself(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        """The other tables are read every hour; their reads say nothing about the catalogue."""
        for table in RECORD_TABLES:
            read_at(factory, table, NOW - HOUR)
        service, _ = make_service(factory, live_schema)

        assert LogicalDataset.SERVICES in service.scheduled_datasets(NOW, honour_cadence=True)

    def test_the_order_is_the_order_of_the_cycle(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        service, _ = make_service(factory, live_schema)

        chosen = service.scheduled_datasets(NOW, honour_cadence=True)

        assert list(chosen) == [dataset for dataset in SYNC_ORDER if dataset in chosen]


@pytest.mark.usefixtures("weekly_catalogue")
class TestTheRequestsOfARound:
    """The property the owner asked for, measured at the transport: GETs sent, per table."""

    @pytest.fixture(autouse=True)
    def positions(self, factory: sessionmaker[Session]) -> None:
        for table in (*RECORD_TABLES, CATALOGUE, GROUPS):
            place_cursor(factory, table, NOW - 2 * HOUR)

    def asked(self, instance: Instance) -> dict[str, int]:
        return {
            table: instance.requests_for(table) for table in (*RECORD_TABLES, CATALOGUE, GROUPS)
        }

    def test_a_scheduled_round_asks_each_record_table_once_and_neither_dictionary(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - HOUR)
        service, instance = make_service(factory, live_schema)

        service.sync_all(trigger="interval")

        assert self.asked(instance) == {
            "problem": 1,
            "change_request": 1,
            "incident": 1,
            "sc_req_item": 1,
            CATALOGUE: 0,
            GROUPS: 0,
        }

    def test_the_round_in_which_the_week_ends_asks_the_catalogue_once(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - WEEK)
        service, instance = make_service(factory, live_schema)

        service.sync_all(trigger="interval")

        assert self.asked(instance)[CATALOGUE] == 1
        assert self.asked(instance)[GROUPS] == 0

    def test_the_catch_up_at_start_up_waits_for_the_week_like_the_schedule(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - HOUR)
        service, instance = make_service(factory, live_schema)

        service.sync_all(trigger="startup")

        assert self.asked(instance)[CATALOGUE] == 0

    def test_a_full_cycle_by_hand_asks_the_catalogue_whenever_it_is_run(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        read_at(factory, CATALOGUE, NOW - HOUR)
        service, instance = make_service(factory, live_schema)

        service.sync_all(trigger="manual")

        assert self.asked(instance)[CATALOGUE] == 1
        assert self.asked(instance)[GROUPS] == 0

    def test_a_table_a_person_names_is_read_as_named(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        service, instance = make_service(factory, live_schema)

        service.sync_all(datasets=[LogicalDataset.USER_GROUPS], trigger="manual")

        assert self.asked(instance) == {
            "problem": 0,
            "change_request": 0,
            "incident": 0,
            "sc_req_item": 0,
            CATALOGUE: 0,
            GROUPS: 1,
        }

    def test_skipping_the_catalogue_leaves_its_position_where_it_was(
        self, factory: sessionmaker[Session], live_schema: Any
    ) -> None:
        """Waiting, not forgetting: the week's changes arrive in the next read from here."""
        read_at(factory, CATALOGUE, NOW - HOUR)
        service, _ = make_service(factory, live_schema)

        service.sync_all(trigger="interval")

        with factory() as session:
            [position] = session.execute(
                text("SELECT last_successful_watermark FROM sync_state WHERE source_table = :t"),
                {"t": CATALOGUE},
            ).scalars()
        assert position == NOW - 2 * HOUR


class TestTheCommandsChooseTheSameWay:
    @staticmethod
    def tables(schema: Any) -> dict[LogicalDataset, str]:
        return {dataset: table.internal_name for dataset, table in schema.tables.items()}

    def test_a_command_with_no_table_named_leaves_out_the_group_names(
        self, live_schema: Any
    ) -> None:
        chosen = resolve_datasets(None, self.tables(live_schema), SYNC_ORDER)

        assert LogicalDataset.USER_GROUPS not in chosen
        # Neither dictionary is read by a command that names no table: the names come with the
        # records, the teams from the weekly categories.
        assert LogicalDataset.SERVICES not in chosen

    @pytest.mark.parametrize("name", [GROUPS, "user_groups"])
    def test_naming_the_group_table_reads_it(self, live_schema: Any, name: str) -> None:
        chosen = resolve_datasets([name], self.tables(live_schema), SYNC_ORDER)

        assert chosen == (LogicalDataset.USER_GROUPS,)


def put(
    factory: sessionmaker[Session],
    model: type,
    sys_id: str,
    *,
    ref: dict[str, str] | None,
    updated: datetime,
    group: str | None = None,
    **attributes: Any,
) -> None:
    """A record that carries (or does not carry) the group's two-sided answer.

    ``group`` is the identity column the record is assigned by; ``ref`` is the pair kept beside it.
    """
    body: dict[str, Any] = dict(attributes)
    if ref is not None:
        body["assignment_group_ref"] = ref
    with factory() as session, session.begin():
        session.add(
            model(
                sys_id=sys_id,
                number=f"R{sys_id[:7]}",
                short_description="a record",
                sys_updated_on=updated,
                assignment_group=group,
                attributes=body,
            )
        )


def names(factory: sessionmaker[Session]) -> dict[str, tuple[str | None, str | None]]:
    with factory() as session:
        return {
            row.sys_id: (row.name, row.parent)
            for row in session.execute(select(SysUserGroup)).scalars()
        }


def sys_id_of(letter: str, n: int = 1) -> str:
    return f"{letter}{n:031d}"


class TestTheNamesComeWithTheRecords:
    def test_every_group_a_record_names_gets_its_name(self, factory: sessionmaker[Session]) -> None:
        put(
            factory,
            Incident,
            sys_id_of("1"),
            ref={"value": GROUP_A, "label": "Network"},
            updated=NOW,
        )
        put(
            factory,
            Problem,
            sys_id_of("2"),
            ref={"value": GROUP_B, "label": "Storage"},
            updated=NOW,
        )
        put(
            factory,
            RequestItem,
            sys_id_of("3"),
            ref={"value": GROUP_C, "label": "Compute"},
            updated=NOW,
        )

        result = TeamNamesService(factory).run()

        assert names(factory) == {
            GROUP_A: ("Network", None),
            GROUP_B: ("Storage", None),
            GROUP_C: ("Compute", None),
        }
        assert (result.step, result.considered, result.written) == (STEP, 3, 3)
        assert result.detail["new"] == 3

    def test_the_newest_record_gives_the_name_and_a_later_one_renames_the_group(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            Incident,
            sys_id_of("1"),
            ref={"value": GROUP_A, "label": "Network"},
            updated=NOW - 2 * HOUR,
        )
        put(
            factory,
            Incident,
            sys_id_of("2"),
            ref={"value": GROUP_A, "label": "Ancient name"},
            updated=NOW - 9 * HOUR,
        )
        TeamNamesService(factory).run()
        assert names(factory)[GROUP_A][0] == "Network"

        put(
            factory,
            Problem,
            sys_id_of("3"),
            ref={"value": GROUP_A, "label": "Network Operations"},
            updated=NOW,
        )
        result = TeamNamesService(factory).run()

        assert names(factory)[GROUP_A][0] == "Network Operations"
        assert (result.detail["new"], result.detail["renamed"]) == (0, 1)

    def test_it_never_empties_a_name_and_leaves_a_group_no_record_mentions(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The rows the old mirror left stay until a record says otherwise."""
        with factory() as session, session.begin():
            session.add(SysUserGroup(sys_id=GROUP_A, sys_updated_on=NOW, name="Mirror name"))
            session.add(SysUserGroup(sys_id=GROUP_B, sys_updated_on=NOW, name="Never named again"))
        put(factory, Incident, sys_id_of("1"), ref={"value": GROUP_A, "label": ""}, updated=NOW)
        put(factory, Incident, sys_id_of("2"), ref={"value": GROUP_A, "label": "   "}, updated=NOW)
        put(factory, Incident, sys_id_of("3"), ref=None, updated=NOW)

        result = TeamNamesService(factory).run()

        assert names(factory) == {
            GROUP_A: ("Mirror name", None),
            GROUP_B: ("Never named again", None),
        }
        assert result.written == 0

    def test_a_request_gives_the_groups_parent_and_the_parent_gets_a_row(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            RequestItem,
            sys_id_of("3"),
            ref={"value": GROUP_C, "label": "Customers-A"},
            updated=NOW,
            group_parent={"value": PARENT, "label": "Customers"},
        )

        result = TeamNamesService(factory).run()

        assert names(factory) == {GROUP_C: ("Customers-A", PARENT), PARENT: ("Customers", None)}
        assert (result.detail["parents_added"], result.detail["reparented"]) == (1, 1)

    def test_a_group_with_no_parent_is_stored_with_none_and_an_unread_one_is_left_alone(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session, session.begin():
            session.add(SysUserGroup(sys_id=GROUP_A, sys_updated_on=NOW, name="Top", parent=PARENT))
            session.add(
                SysUserGroup(sys_id=GROUP_B, sys_updated_on=NOW, name="Kept", parent=PARENT)
            )
        # The request's read carried the parent: JSON null is "this group has none".
        put(
            factory,
            RequestItem,
            sys_id_of("1"),
            ref={"value": GROUP_A, "label": "Top"},
            updated=NOW,
            group_parent=None,
        )
        # This request's read did not carry it (the key is absent): nothing is said of the parent.
        put(
            factory,
            RequestItem,
            sys_id_of("2"),
            ref={"value": GROUP_B, "label": "Kept"},
            updated=NOW,
        )

        TeamNamesService(factory).run()

        assert names(factory) == {GROUP_A: ("Top", None), GROUP_B: ("Kept", PARENT)}

    def test_the_parent_comes_from_the_newest_request_that_carries_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        other = "e" * 32
        put(
            factory,
            RequestItem,
            sys_id_of("1"),
            ref={"value": GROUP_C, "label": "Customers-A"},
            updated=NOW - 3 * HOUR,
            group_parent={"value": PARENT, "label": "Customers"},
        )
        put(
            factory,
            RequestItem,
            sys_id_of("2"),
            ref={"value": GROUP_C, "label": "Customers-A"},
            updated=NOW,
            group_parent={"value": other, "label": "Moved to"},
        )

        TeamNamesService(factory).run()

        assert names(factory)[GROUP_C] == ("Customers-A", other)

    def test_a_second_pass_with_nothing_new_writes_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            RequestItem,
            sys_id_of("3"),
            ref={"value": GROUP_C, "label": "Customers-A"},
            updated=NOW,
            group_parent={"value": PARENT, "label": "Customers"},
        )
        TeamNamesService(factory).run()
        before = names(factory)

        again = TeamNamesService(factory).run()

        assert again.written == 0
        assert names(factory) == before

    def test_an_identity_that_is_not_a_sys_id_is_ignored(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            Incident,
            sys_id_of("1"),
            ref={"value": "not-an-id", "label": "Odd"},
            updated=NOW,
        )
        put(
            factory,
            Incident,
            sys_id_of("2"),
            ref={"value": GROUP_A.upper(), "label": "Loud"},
            updated=NOW,
        )

        result = TeamNamesService(factory).run()

        assert names(factory) == {}
        assert result.considered == 0

    def test_a_name_longer_than_the_column_is_cut_not_refused(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            Incident,
            sys_id_of("1"),
            ref={"value": GROUP_A, "label": "N" * 200},
            updated=NOW,
        )

        TeamNamesService(factory).run()

        assert names(factory)[GROUP_A][0] == "N" * 80

    def test_it_asks_nobody(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Local only: filling the names must work with the instance unreachable."""

        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the step reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
        put(
            factory,
            Incident,
            sys_id_of("1"),
            ref={"value": GROUP_A, "label": "Network"},
            updated=NOW,
        )

        assert TeamNamesService(factory).run().written == 1

    def test_the_record_facts_job_runs_the_step(self) -> None:
        assert STEP in refresh_record_facts.STEPS


class TestTheDoctorWatchesTheNames:
    """Nothing else reports a record that was not read since the group name was added, or a parent
    the integration user cannot read: the pages would just call every request a customer's."""

    def checks(self, factory: sessionmaker[Session]) -> dict[str, Any]:
        with factory() as session:
            return {item.name: item for item in cloudvision_doctor.names_checks(session)}

    def test_with_no_record_there_is_nothing_to_say(self, factory: sessionmaker[Session]) -> None:
        found = self.checks(factory)

        assert found["team names"].status == "info"
        assert found["customers and supporters"].status == "info"

    def test_records_read_before_the_field_existed_are_told_how_to_be_read_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(factory, Incident, sys_id_of("1"), ref=None, updated=NOW, group=GROUP_A)

        found = self.checks(factory)["team names"]

        assert found.status == "warn"
        assert "none of 1 records carries its group's name" in found.detail
        assert "--refresh-existing" in found.detail and "--only team_names" in found.detail

    def test_records_that_carry_the_name_are_fine_and_a_partial_state_is_only_said(
        self, factory: sessionmaker[Session]
    ) -> None:
        pair_a = {"value": GROUP_A, "label": "Network"}
        pair_b = {"value": GROUP_B, "label": "Storage"}
        put(factory, Incident, sys_id_of("1"), ref=pair_a, updated=NOW, group=GROUP_A)
        put(factory, Problem, sys_id_of("2"), ref=pair_b, updated=NOW, group=GROUP_B)

        done = self.checks(factory)["team names"]
        assert done.status == "ok"
        assert "all 2 records carry their group's name" in done.detail

        put(factory, RequestItem, sys_id_of("3"), ref=None, updated=NOW, group=GROUP_C)

        partial = self.checks(factory)["team names"]
        assert partial.status == "info"
        assert "2 of 3 records carry their group's name" in partial.detail

    def test_a_record_with_no_group_is_not_counted(self, factory: sessionmaker[Session]) -> None:
        put(factory, Incident, sys_id_of("1"), ref=None, updated=NOW)

        assert self.checks(factory)["team names"].status == "info"
        assert "no record names a group yet" in self.checks(factory)["team names"].detail

    def test_requests_without_the_parent_are_told_how_to_be_read_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            RequestItem,
            sys_id_of("1"),
            ref={"value": GROUP_C, "label": "A"},
            updated=NOW,
            group=GROUP_C,
        )

        found = self.checks(factory)["customers and supporters"]

        assert found.status == "warn"
        assert "no request carries its group's parent yet" in found.detail

    def test_a_parent_nobody_has_means_every_request_would_be_a_customers(
        self, factory: sessionmaker[Session]
    ) -> None:
        for number in ("1", "2"):
            put(
                factory,
                RequestItem,
                sys_id_of(number),
                ref={"value": GROUP_C, "label": "A"},
                updated=NOW,
                group=GROUP_C,
                group_parent=None,
            )

        found = self.checks(factory)["customers and supporters"]

        assert found.status == "warn"
        assert "none of 2 requests has a group parent" in found.detail
        assert "assignment_group.parent" in found.detail

    def test_some_parents_are_what_a_working_split_looks_like(
        self, factory: sessionmaker[Session]
    ) -> None:
        put(
            factory,
            RequestItem,
            sys_id_of("1"),
            ref={"value": GROUP_C, "label": "A"},
            updated=NOW,
            group=GROUP_C,
            group_parent={"value": PARENT, "label": "Support"},
        )
        put(
            factory,
            RequestItem,
            sys_id_of("2"),
            ref={"value": GROUP_B, "label": "B"},
            updated=NOW,
            group=GROUP_B,
            group_parent=None,
        )

        found = self.checks(factory)["customers and supporters"]

        assert found.status == "ok"
        assert "1 of 2 requests have a group parent" in found.detail

    def test_nothing_is_said_when_the_group_table_is_read_from_the_instance(
        self, factory: sessionmaker[Session]
    ) -> None:
        on = dataclasses.replace(registry.get_registry().source("sys_user_group"), enabled=True)

        with registry.use_registry(sys_user_group=on), factory() as session:
            assert cloudvision_doctor.names_checks(session) == []
