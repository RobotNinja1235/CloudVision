"""2026-11-09: the services come without the service catalogue.

Of a service only its name and its team are wanted. The name comes with the records
(``business_service_ref``); the team is the parent of the service's knowledge category, read once a
week from ``kb_category``. The record-facts step ``service_names`` turns both into the
``cmdb_ci_service`` rows every page reads, with no request. Pinned:

* a record that names a service gives the row its identity and name, and a category of that name
  under a team gives it the team;
* a category no record names yet still becomes a service (under the category's identity), and moves
  to the record's identity when a record names it - unless something hangs on the old one;
* a row the old catalogue left is matched by name, gets the team, and is never emptied or deleted;
* only a category directly under a team (a top-level category) is a service; an inactive one is not;
* names match without case or extra spaces; a second pass writes nothing; nothing is asked of the
  instance;
* the weekly read of ``kb_category`` waits for its week on the schedule and not for a person.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import CloudServiceKnowledge
from app.models.servicenow import CmdbCiService, Incident, RequestItem
from app.models.servicenow_feed import ServiceNowFeedRow
from app.services.record_facts.feeds_step import as_step_result
from app.services.record_facts.results import STEP_FAILED
from app.services.record_facts.service_names import STEP, ServiceNamesService
from app.services.servicenow import registry
from app.services.sync import audit
from app.services.sync.feeds import (
    RUN_TYPE_FEED,
    STATUS_IDLE,
    FeedPlan,
    FeedRunResult,
    feed_by_table,
)
from app.services.sync.plan_support import NOT_DUE, STATUS_SKIPPED, PlanTableResult
from app.services.sync.results import STATUS_FAILED, STATUS_SUCCEEDED

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
BASE = "b" * 32  # the knowledge base
TEAM = "c" * 32  # the category "Storage"
OTHER_TEAM = "d" * 32
OBJECT = "e" * 32  # the category "Object Storage"
BLOCK = "f" * 32  # the category "Block Storage"
SERVICE = "1" * 32  # the service, as a record names it
OLD = "2" * 32


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE incident, sc_req_item, cmdb_ci_service, servicenow_feed_rows, "
                    "sync_runs, cloud_service_knowledge RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=schema_engine, expire_on_commit=False)


def category(
    factory: sessionmaker[Session],
    sys_id: str,
    label: str,
    *,
    parent: str,
    parent_table: str,
    active: bool = True,
    updated: datetime = NOW,
) -> None:
    with factory() as session, session.begin():
        session.add(
            ServiceNowFeedRow(
                source_table="kb_category",
                sys_id=sys_id,
                sys_updated_on=updated,
                payload={
                    "label": label,
                    "parent_id": parent,
                    "parent_table": parent_table,
                    "active": "true" if active else "false",
                },
            )
        )


def storage(factory: sessionmaker[Session]) -> None:
    """The company's shape: base > Storage > Object Storage."""
    category(factory, TEAM, "Storage", parent=BASE, parent_table="kb_knowledge_base")
    category(factory, OBJECT, "Object Storage", parent=TEAM, parent_table="kb_category")


def names_service(
    factory: sessionmaker[Session],
    service: str = SERVICE,
    label: str = "Object Storage",
    model: type = Incident,
    number: str = "INC1",
) -> None:
    with factory() as session, session.begin():
        session.add(
            model(
                sys_id=number.ljust(32, "0")[:32],
                number=number,
                short_description="a record",
                sys_updated_on=NOW,
                attributes={"business_service_ref": {"value": service, "label": label}},
            )
        )


def services(factory: sessionmaker[Session]) -> dict[str, tuple[str | None, str | None]]:
    with factory() as session:
        return {
            row.sys_id: (row.name, row.assignment_group)
            for row in session.execute(select(CmdbCiService)).scalars()
        }


class TestTheRecordNamesTheServiceAndTheCategoryGivesTheTeam:
    def test_a_service_gets_its_identity_from_the_record_and_its_team_from_the_category(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        names_service(factory)

        result = ServiceNamesService(factory).run()

        assert services(factory) == {SERVICE: ("Object Storage", "Storage")}
        assert (result.step, result.detail["new"], result.detail["teams_set"]) == (STEP, 1, 1)

    def test_a_request_and_an_incident_naming_one_service_make_one_row(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        names_service(factory, number="INC1")
        names_service(factory, model=RequestItem, number="RITM1")

        ServiceNamesService(factory).run()

        assert list(services(factory)) == [SERVICE]

    def test_names_match_without_case_or_extra_spaces(self, factory: sessionmaker[Session]) -> None:
        storage(factory)
        names_service(factory, label="  object   STORAGE ")

        ServiceNamesService(factory).run()

        assert services(factory)[SERVICE][1] == "Storage"

    def test_a_service_no_category_names_has_no_team_and_the_row_is_still_made(
        self, factory: sessionmaker[Session]
    ) -> None:
        names_service(factory, label="Kafka")

        ServiceNamesService(factory).run()

        assert services(factory) == {SERVICE: ("Kafka", None)}


class TestACategoryNoRecordNamesIsAServiceToo:
    def test_it_becomes_a_row_under_the_categorys_identity(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        category(factory, BLOCK, "Block Storage", parent=TEAM, parent_table="kb_category")

        ServiceNamesService(factory).run()

        assert services(factory) == {
            OBJECT: ("Object Storage", "Storage"),
            BLOCK: ("Block Storage", "Storage"),
        }

    def test_it_moves_to_the_records_identity_when_a_record_names_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        ServiceNamesService(factory).run()
        names_service(factory)

        result = ServiceNamesService(factory).run()

        assert services(factory) == {SERVICE: ("Object Storage", "Storage")}
        assert result.detail["moved"] == 1

    def test_it_is_left_and_the_record_gets_its_own_row_when_something_hangs_on_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        ServiceNamesService(factory).run()
        with factory() as session, session.begin():
            session.add(CloudServiceKnowledge(service_id=OBJECT, internal_description="notes"))
        names_service(factory)

        ServiceNamesService(factory).run()

        assert set(services(factory)) == {OBJECT, SERVICE}  # nothing lost, nothing broken


class TestOnlyACategoryUnderATeamIsAService:
    def test_a_team_itself_is_not_a_service(self, factory: sessionmaker[Session]) -> None:
        storage(factory)

        ServiceNamesService(factory).run()

        assert "Storage" not in {name for name, _ in services(factory).values()}

    def test_a_category_deeper_than_a_service_is_not_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        category(factory, "9" * 32, "Buckets", parent=OBJECT, parent_table="kb_category")

        ServiceNamesService(factory).run()

        assert "Buckets" not in {name for name, _ in services(factory).values()}

    def test_an_inactive_category_is_ignored(self, factory: sessionmaker[Session]) -> None:
        storage(factory)
        category(
            factory, BLOCK, "Block Storage", parent=TEAM, parent_table="kb_category", active=False
        )

        ServiceNamesService(factory).run()

        assert BLOCK not in services(factory)

    def test_a_category_with_a_parent_that_is_not_in_the_read_is_ignored(
        self, factory: sessionmaker[Session]
    ) -> None:
        category(factory, OBJECT, "Object Storage", parent=OTHER_TEAM, parent_table="kb_category")

        ServiceNamesService(factory).run()

        assert services(factory) == {}


class TestWhatTheOldCatalogueLeftIsKept:
    def old_row(self, factory: sessionmaker[Session], team: str | None = "Old team") -> None:
        with factory() as session, session.begin():
            session.add(
                CmdbCiService(
                    sys_id=OLD,
                    sys_updated_on=NOW,
                    name="Object Storage",
                    number="BSN1",
                    short_description="Object storage",
                    assignment_group=team,
                )
            )

    def test_a_row_of_the_same_name_gets_the_team_and_keeps_everything_else(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.old_row(factory)
        storage(factory)

        ServiceNamesService(factory).run()

        assert services(factory) == {OLD: ("Object Storage", "Storage")}
        with factory() as session:
            row = session.get(CmdbCiService, OLD)
            assert (row.number, row.short_description) == ("BSN1", "Object storage")  # type: ignore[union-attr]

    def test_a_team_is_never_emptied_when_no_category_says_otherwise(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.old_row(factory)

        ServiceNamesService(factory).run()

        assert services(factory) == {OLD: ("Object Storage", "Old team")}

    def test_a_record_that_names_the_old_identity_adds_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.old_row(factory)
        storage(factory)
        names_service(factory, service=OLD)

        ServiceNamesService(factory).run()

        assert services(factory) == {OLD: ("Object Storage", "Storage")}


class TestItIsOnlyLocal:
    def test_a_second_pass_with_nothing_new_writes_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        storage(factory)
        names_service(factory)
        ServiceNamesService(factory).run()

        again = ServiceNamesService(factory).run()

        assert again.written == 0

    def test_it_asks_nobody(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the step reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
        storage(factory)

        assert ServiceNamesService(factory).run().written == 1


class TestTheRegistryAndTheWeeklyRead:
    def test_the_catalogue_is_not_read_and_says_where_its_content_comes_from(self) -> None:
        assert registry.table_enabled("cmdb_ci_service") is False
        assert registry.derived_from("cmdb_ci_service") == (
            "kb_category",
            "incident",
            "problem",
            "sc_req_item",
        )

    def test_the_categories_are_read_once_a_week(self) -> None:
        assert registry.table_enabled("kb_category") is True
        assert registry.refresh_every_hours("kb_category") == 168.0
        assert feed_by_table("kb_category").consumers == ("service_names",)

    @pytest.mark.parametrize(
        ("ago", "due"),
        [
            (None, True),
            (timedelta(days=1), False),
            (timedelta(hours=168, minutes=-11), False),
            (timedelta(hours=168, minutes=-9), True),
            (timedelta(days=10), True),
        ],
        ids=["never", "a-day", "11-min-early", "9-min-early", "ten-days"],
    )
    def test_its_week_is_counted_from_its_last_successful_read(
        self, factory: sessionmaker[Session], ago: timedelta | None, due: bool
    ) -> None:
        if ago is not None:
            with factory() as session:
                run = audit.start_run(
                    session, run_type=RUN_TYPE_FEED, source_table="kb_category", watermark_to=NOW
                )
                audit.finish_run(run, audit.STATUS_SUCCEEDED)
                run.started_at = run.finished_at = NOW - ago
                session.commit()
        ctx: Any = SimpleNamespace(session_factory=factory, clock=lambda: NOW)

        assert FeedPlan(feed_by_table("kb_category"))._due(ctx) is due

    def test_a_failed_read_does_not_start_the_week(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            run = audit.start_run(
                session, run_type=RUN_TYPE_FEED, source_table="kb_category", watermark_to=NOW
            )
            audit.finish_run(run, audit.STATUS_FAILED)
            run.started_at = run.finished_at = NOW - timedelta(hours=1)
            session.commit()
        ctx: Any = SimpleNamespace(session_factory=factory, clock=lambda: NOW)

        assert FeedPlan(feed_by_table("kb_category"))._due(ctx) is True

    def test_a_table_with_no_weekly_rhythm_is_always_due(
        self, factory: sessionmaker[Session]
    ) -> None:
        ctx: Any = SimpleNamespace(session_factory=factory, clock=lambda: NOW)

        assert FeedPlan(feed_by_table("task_sla"))._due(ctx) is True

    def test_a_week_that_has_not_come_is_a_wait_and_not_a_failure(self) -> None:
        """2026-11-11: once ``kb_category`` had its baseline, every hourly round counted its
        ``not_due`` as a blocked table - the round was ``partial`` and the record-facts step
        ``feeds`` ``failed``, every hour, for a table that was simply not asked yet."""
        not_yet = PlanTableResult("kb_category", status=STATUS_SKIPPED, blockage=NOT_DUE)
        asked = PlanTableResult("task_sla", requests=1)

        round_of_both = FeedRunResult(started_at=NOW, tables=[asked, not_yet])
        only_the_wait = FeedRunResult(started_at=NOW, tables=[not_yet])

        assert not_yet.waiting
        assert round_of_both.blocked == [] and round_of_both.waiting == [not_yet]
        assert round_of_both.resolve_status() == STATUS_SUCCEEDED
        assert only_the_wait.resolve_status() == STATUS_IDLE
        step = as_step_result(round_of_both)
        assert step.status != STEP_FAILED and "not_advanced" not in step.detail

    def test_a_table_that_was_blocked_is_still_a_failure_beside_a_wait(self) -> None:
        """Only the wait is excused: a table cut off in the same round still fails the step."""
        not_yet = PlanTableResult("kb_category", status=STATUS_SKIPPED, blockage=NOT_DUE)
        cut_off = PlanTableResult("task_sla", status=STATUS_FAILED, blockage="blocked_capacity")

        step = as_step_result(FeedRunResult(started_at=NOW, tables=[cut_off, not_yet]))

        assert step.status == STEP_FAILED
        assert step.detail["not_advanced"] == ["task_sla:blocked_capacity"]
