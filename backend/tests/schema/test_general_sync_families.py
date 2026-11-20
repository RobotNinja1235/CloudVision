"""How each kind of table is written by the general sync, and how its position is handed over.

The staged tables (the two SLA definitions of ``task_sla``, ``kb_category``), the Urgent tickets'
journal and the activity's related tables and files each have one correct way the hourly sync keeps
them, and the general sync writes them that way: so what the first sync reads is what the hourly
sync would have kept.
"""

from __future__ import annotations

# ruff: noqa: F811 - the fixtures are imported, and a test that asks for one redefines the name
import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.activity_children import (
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildState,
)
from app.models.record_facts import IncidentFirstResponse, IncidentSlaResponse
from app.models.servicenow_feed import ServiceNowFeedBaseline, ServiceNowFeedRow
from app.models.servicenow_general_sync import (
    RUN_PARTIAL,
    RUN_SUCCEEDED,
    TABLE_FAILED,
    TABLE_HANDED_OVER,
    TABLE_SKIPPED,
)
from app.models.sync import SyncState
from app.services.activity_children import delta
from app.services.activity_children.mapping import SOURCE_NAME, STREAM_ATTACHMENTS
from app.services.servicenow import registry, request_rules
from app.services.sync import sla_response, sla_scope
from app.services.sync.cursor import closed_through
from app.services.sync.general_sync.service import GeneralSyncService
from tests.schema.activity_children_support import INSTANCE, FakeServiceNow, row, sys_id
from tests.schema.attachment_world import CHANGE, EXECUTION, A, B, C
from tests.schema.attachment_world import service as children_service
from tests.schema.attachment_world import world as children_world
from tests.schema.test_general_sync import (
    ANCHOR,
    Restricted,
    ago,
    change_row,
    factory,  # noqa: F401 - fixtures
    incident_row,
    numbers,
    position,
    service,
    settings,
    stamp,
    sync_schema,  # noqa: F401
    table_rows,
    world,
)

pytestmark = pytest.mark.integration

IRON = "9dff9923c3bb8f94d3819a2ed4013180"
RESOLVED = "ab12cd34ef56ab12cd34ef56ab12cd34"
OTHER = "2ca94b74c3143200b6dcdfdc64d3ae93"


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    from tests.schema.attachment_world import wipe

    def empty() -> None:
        wipe(schema_engine)
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM servicenow_general_syncs"))
            for table in (
                "servicenow_feed_rows",
                "servicenow_feed_baselines",
                "incident_first_responses",
                "incident_sla_responses",
                "servicenow_last_requests",
                "servicenow_dispatches",
                "source_records",
                "source_imports",
                "sync_state",
            ):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            for table in ("incident", "problem", "sc_req_item"):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed list
            connection.execute(text("DELETE FROM sync_runs"))

    empty()
    yield
    empty()


@pytest.fixture
def both_definitions(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The two SLA definitions known by their ids, as the owner writes them."""
    chosen = settings(false_urgent_sla_sys_id=IRON, resolved_incident_sla_sys_id=RESOLVED)
    monkeypatch.setattr(sla_scope, "get_settings", lambda: chosen)
    return chosen


def sla_row(seed: str, created: datetime, definition: str, *, task: str = "") -> dict[str, str]:
    return {
        "sys_id": sys_id(seed),
        "sys_created_on": stamp(created),
        "sys_updated_on": stamp(created),
        "task": task or sys_id("t"),
        "sla": definition,
    }


def staged(factory: sessionmaker[Session], table: str) -> list[ServiceNowFeedRow]:
    with factory() as session:
        found = list(
            session.execute(
                select(ServiceNowFeedRow)
                .where(ServiceNowFeedRow.source_table == table)
                .order_by(ServiceNowFeedRow.sys_id)
            ).scalars()
        )
        session.expunge_all()
        session.commit()
    return found


class TestTheSlaRows:
    def test_only_the_two_definitions_of_the_window_are_asked_for_and_kept(
        self, factory: sessionmaker[Session], sync_schema: Any, both_definitions: Any
    ) -> None:
        fake = world(
            task_sla=[
                sla_row("1", ago(5), IRON),
                sla_row("2", ago(4), RESOLVED),
                sla_row("3", ago(3), OTHER),
                sla_row("4", ago(400), IRON),
            ]
        )

        result = service(fake, factory, sync_schema, ["task_sla"], config=both_definitions).run()

        assert result.status == RUN_SUCCEEDED
        assert {r.payload["sla"] for r in staged(factory, "task_sla")} == {IRON, RESOLVED}
        assert len(staged(factory, "task_sla")) == 2
        [request] = fake.calls_to("task_sla")
        query = request.url.params["sysparm_query"]
        assert f"slaIN{IRON},{RESOLVED}" in query.split("^")
        assert "sys_created_on>=2025-11-10 12:00:00" in query
        assert request_rules.violations(str(request.url)) == []

    def test_the_hourly_feed_continues_from_the_anchor(
        self, factory: sessionmaker[Session], sync_schema: Any, both_definitions: Any
    ) -> None:
        fake = world(task_sla=[sla_row("1", ago(5), IRON)])

        service(fake, factory, sync_schema, ["task_sla"], config=both_definitions).run()

        placed = closed_through(ANCHOR, timedelta(seconds=1))
        with factory() as session:
            baseline = session.get(ServiceNowFeedBaseline, "task_sla")
            session.commit()
        # The coverage begins where the first sync began reading; the position is the hand-over.
        assert baseline is not None and baseline.mode == "since"
        assert baseline.baseline_at == datetime(2025, 11, 10, 12, 0, tzinfo=UTC)
        assert position(factory, "task_sla", source="servicenow_feed") == placed

    def test_an_instance_that_ignores_the_condition_is_refused_and_nothing_is_kept(
        self,
        factory: sessionmaker[Session],
        sync_schema: Any,
        both_definitions: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """It answers with every SLA: the rows are not the ones asked for."""
        monkeypatch.setattr(sla_scope, "task_sla_scope", lambda *_: "")
        from app.services.sync import feeds

        monkeypatch.setattr(
            feeds,
            "FEEDS",
            (
                feeds.FeedSpec(
                    "task_sla",
                    ("task", "sla"),
                    consumers=("sla_matches",),
                    unexpected_of=sla_scope.unexpected_definitions,
                ),
                *feeds.FEEDS[1:],
            ),
        )
        monkeypatch.setattr(feeds, "ALL_FEEDS", (*feeds.FEEDS, *feeds.SERVICE_FEEDS))
        fake = world(task_sla=[sla_row("1", ago(5), IRON), sla_row("3", ago(3), OTHER)])

        result = service(fake, factory, sync_schema, ["task_sla"], config=both_definitions).run()

        [outcome] = result.tables
        assert outcome.status == TABLE_FAILED
        assert "did not apply the condition" in (outcome.error or "")
        assert staged(factory, "task_sla") == []
        assert position(factory, "task_sla", source="servicenow_feed") is None

    def test_the_definitions_table_is_not_read_when_the_ids_are_given(
        self, factory: sessionmaker[Session], sync_schema: Any, both_definitions: Any
    ) -> None:
        fake = world(
            task_sla=[sla_row("1", ago(5), IRON)],
            contract_sla=[
                {
                    "sys_id": IRON,
                    "name": "x",
                    "sys_created_on": stamp(ago(900)),
                    "sys_updated_on": stamp(ago(900)),
                }
            ],
        )
        full = GeneralSyncService(
            fake.client(), factory, sync_schema, both_definitions, clock=lambda: ANCHOR
        )

        tables = [loader.table for loader in full.loaders()[0]]

        assert "task_sla" in tables and "contract_sla" not in tables


FOUR_SLAS = tuple(f"{number:032x}" for number in (0xA1, 0xB2, 0xC3, 0xD4))
LOW_SLA, MODERATE_SLA, HIGH_SLA, CRITICAL_SLA = FOUR_SLAS
ANOTHER_SLA = f"{0xE5:032x}"


def ticket_of(name: str) -> str:
    return hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()


@pytest.fixture
def company_with_four(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The company's registry, with the four Priority definitions named as the owner writes them."""
    chosen = settings(first_response_sla_sys_ids=",".join(FOUR_SLAS))
    monkeypatch.setattr(sla_response, "get_settings", lambda: chosen)
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        yield chosen


def cycle_row(
    seed: str,
    created: datetime,
    ticket: str,
    definition: str,
    started: str,
    stopped: str | None,
    *,
    stage: str = "completed",
) -> dict[str, str]:
    """One row of ``task_sla`` as the instance holds it: a cycle of a ticket's SLA."""
    return {
        "sys_id": hashlib.md5(f"row-{seed}".encode(), usedforsecurity=False).hexdigest(),
        "sys_created_on": stamp(created),
        "sys_updated_on": stamp(created),
        "task": ticket_of(ticket),
        "sla": definition,
        "stage": stage,
        "start_time": started,
        "end_time": stopped or "",
    }


def sla_answers(factory: sessionmaker[Session]) -> dict[str, tuple[datetime, datetime]]:
    with factory() as session:
        found = {
            row.incident_sys_id: (row.cycle_started_at, row.first_response_at)
            for row in session.execute(select(IncidentSlaResponse)).scalars()
        }
        session.commit()
    return found


class TestTheFirstAnswerFromTheSlas:
    """The company's first sync: ``task_sla`` read by the window, judged in memory, one row kept."""

    def world(self) -> Any:
        return world(
            task_sla=[
                # Ticket A: opened High, raised to Low's definition (a priority change: two
                # definitions, one start); a later cycle on the next page.
                cycle_row(
                    "a1", ago(20), "A", HIGH_SLA, "2026-11-01 08:00:00", "2026-11-01 08:10:00"
                ),
                cycle_row(
                    "a2", ago(19), "A", LOW_SLA, "2026-11-01 08:00:00", "2026-11-01 08:15:00"
                ),
                cycle_row(
                    "a3", ago(18), "A", LOW_SLA, "2026-11-03 09:00:00", "2026-11-03 09:05:00"
                ),
                # Ticket B: two cycles, the second created after the page boundary.
                cycle_row(
                    "b1", ago(17), "B", CRITICAL_SLA, "2026-11-02 10:00:00", "2026-11-02 10:03:00"
                ),
                cycle_row(
                    "b2", ago(16), "B", CRITICAL_SLA, "2026-11-02 10:05:00", "2026-11-02 10:09:00"
                ),
                # Never asked for: running, cancelled, another definition, older than the window.
                cycle_row(
                    "r1", ago(15), "C", LOW_SLA, "2026-11-04 08:00:00", None, stage="in_progress"
                ),
                cycle_row(
                    "r2",
                    ago(14),
                    "C",
                    LOW_SLA,
                    "2026-11-04 08:00:00",
                    "2026-11-04 08:30:00",
                    stage="cancelled",
                ),
                cycle_row(
                    "r3", ago(13), "C", ANOTHER_SLA, "2026-11-04 08:00:00", "2026-11-04 08:30:00"
                ),
                cycle_row(
                    "r4", ago(400), "D", LOW_SLA, "2025-09-01 08:00:00", "2025-09-01 08:30:00"
                ),
            ]
        )

    def test_each_ticket_keeps_the_end_of_its_first_cycle_whatever_page_its_rows_were_on(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        fake = self.world()

        result = service(fake, factory, sync_schema, ["task_sla"], config=company_with_four).run()

        assert result.status == RUN_SUCCEEDED
        # Pages of two (the test settings): the rows of ticket A are on two pages.
        assert len(fake.calls_to("task_sla")) >= 3
        assert sla_answers(factory) == {
            ticket_of("A"): (
                datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
                datetime(2026, 11, 1, 8, 15, tzinfo=UTC),
            ),
            ticket_of("B"): (
                datetime(2026, 11, 2, 10, 0, tzinfo=UTC),
                datetime(2026, 11, 2, 10, 3, tzinfo=UTC),
            ),
        }

    def test_nothing_of_the_rows_is_staged(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        service(self.world(), factory, sync_schema, ["task_sla"], config=company_with_four).run()

        assert staged(factory, "task_sla") == []

    def test_the_request_names_the_four_definitions_the_completed_stage_and_the_window(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        fake = self.world()

        service(fake, factory, sync_schema, ["task_sla"], config=company_with_four).run()

        for request in fake.calls_to("task_sla"):
            query = request.url.params["sysparm_query"]
            assert f"slaIN{','.join(FOUR_SLAS)}" in query
            assert "stage=completed" in query
            assert "sys_created_on>=2025-11-10 12:00:00" in query
            assert request_rules.violations(str(request.url)) == []
            assert "sysparm_limit" in str(request.url)  # the first sync pages; the hourly does not

    def test_what_the_pass_counted_is_in_its_record(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        result = service(
            self.world(), factory, sync_schema, ["task_sla"], config=company_with_four
        ).run()

        assert result.run is not None
        state = table_rows(factory, result.run.id)["task_sla"]
        assert state.status == TABLE_HANDED_OVER
        assert state.detail["rows"] == 5 and state.detail["kept"] == 2
        assert state.detail["stored"] == 2 and state.detail["later_cycle"] == 2
        assert state.detail["multi_definition_cycles"] == 1
        assert "incidents" not in state.detail

    def test_the_hourly_read_continues_from_the_anchor(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        service(self.world(), factory, sync_schema, ["task_sla"], config=company_with_four).run()

        placed = closed_through(ANCHOR, timedelta(seconds=1))
        with factory() as session:
            baseline = session.get(ServiceNowFeedBaseline, "task_sla")
            session.commit()
        # The coverage begins where the first sync began reading; the position is the hand-over.
        assert baseline is not None and baseline.mode == "since"
        assert baseline.baseline_at == datetime(2025, 11, 10, 12, 0, tzinfo=UTC)
        assert position(factory, "task_sla", source="servicenow_feed") == placed

    def test_an_instance_that_ignores_the_condition_is_refused_and_nothing_is_kept(
        self,
        factory: sessionmaker[Session],
        sync_schema: Any,
        company_with_four: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """It answers with every SLA: the rows are not the ones asked for. The page that holds the
        other definition is refused whole; pages before it held only the named ones' rows."""
        monkeypatch.setattr(sla_response, "scope", lambda *_: "")
        fake = world(
            task_sla=[
                cycle_row(
                    "r3", ago(25), "C", ANOTHER_SLA, "2026-11-04 08:00:00", "2026-11-04 08:30:00"
                ),
                cycle_row(
                    "a1", ago(20), "A", HIGH_SLA, "2026-11-01 08:00:00", "2026-11-01 08:10:00"
                ),
            ]
        )

        result = service(fake, factory, sync_schema, ["task_sla"], config=company_with_four).run()

        [outcome] = result.tables
        assert outcome.status == TABLE_FAILED
        assert "did not apply the condition" in (outcome.error or "")
        assert sla_answers(factory) == {}
        assert position(factory, "task_sla", source="servicenow_feed") is None

    def test_the_company_pass_reads_task_sla_for_the_answers_and_neither_journal_nor_definitions(
        self, factory: sessionmaker[Session], sync_schema: Any, company_with_four: Any
    ) -> None:
        full = GeneralSyncService(
            self.world().client(), factory, sync_schema, company_with_four, clock=lambda: ANCHOR
        )

        loaders, _notes = full.loaders()

        tables = [loader.table for loader in loaders]
        assert tables.count("task_sla") == 1
        assert "sys_journal_field" not in tables and "contract_sla" not in tables
        [loader] = [item for item in loaders if item.table == "task_sla"]
        assert type(loader).__name__ == "SlaResponseLoader"
        assert loader.after == ("incident",)

    def test_without_the_definitions_named_the_table_is_not_read_at_all(
        self, factory: sessionmaker[Session], sync_schema: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        none = settings()
        monkeypatch.setattr(sla_response, "get_settings", lambda: none)
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            full = GeneralSyncService(
                self.world().client(), factory, sync_schema, none, clock=lambda: ANCHOR
            )

            tables = [loader.table for loader in full.loaders()[0]]

        assert "task_sla" not in tables


CARD_SLA = f"{0xC9:032x}"


@pytest.fixture
def demo_with_four(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The demonstration: the four named and the False Urgent card's own definition known by id."""
    chosen = settings(
        first_response_sla_sys_ids=",".join(FOUR_SLAS),
        false_urgent_sla_sys_id=CARD_SLA,
        resolved_incident_sla_sys_id=f"{0xAB:032x}",
    )
    monkeypatch.setattr(sla_response, "get_settings", lambda: chosen)
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
        yield chosen


class TestTheDemonstrationsFirstSyncServesTheCardToo:
    """2026-11-19: the demonstration has the False Urgent card on and the four definitions named.
    One request asks for both (every stage); each row is then used for what it is."""

    def test_the_answers_come_from_the_completed_rows_and_the_card_gets_its_own_rows(
        self, factory: sessionmaker[Session], sync_schema: Any, demo_with_four: Any
    ) -> None:
        fake = world(
            task_sla=[
                cycle_row(
                    "a1", ago(20), "A", LOW_SLA, "2026-11-01 08:00:00", "2026-11-01 08:15:00"
                ),
                cycle_row(
                    "c1", ago(15), "C", LOW_SLA, "2026-11-04 08:00:00", None, stage="in_progress"
                ),
                cycle_row(
                    "c2",
                    ago(14),
                    "C",
                    LOW_SLA,
                    "2026-11-04 08:00:00",
                    "2026-11-04 08:30:00",
                    stage="cancelled",
                ),
                cycle_row(
                    "k1", ago(13), "K", CARD_SLA, "2026-11-05 08:00:00", None, stage="in_progress"
                ),
            ]
        )

        result = service(fake, factory, sync_schema, ["task_sla"], config=demo_with_four).run()

        assert result.status == RUN_SUCCEEDED
        [*requests] = fake.calls_to("task_sla")
        query = requests[0].url.params["sysparm_query"]
        assert f"slaIN{','.join((*FOUR_SLAS, CARD_SLA, f'{0xAB:032x}'))}" in query.split("^")
        assert "stage=" not in query
        # The one completed row of the four is the one answer; a cancelled row is none.
        assert sla_answers(factory) == {
            ticket_of("A"): (
                datetime(2026, 11, 1, 8, 0, tzinfo=UTC),
                datetime(2026, 11, 1, 8, 15, tzinfo=UTC),
            )
        }
        # The card's definition is staged whatever its stage, and only it.
        rows = staged(factory, "task_sla")
        assert {(r.payload["sla"], r.payload["task"]) for r in rows} == {(CARD_SLA, ticket_of("K"))}


class TestTheCategories:
    def test_a_reference_table_is_read_whole_however_old_a_row_is(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """A category made three years ago is still the answer to what a service's team is."""
        fake = world(
            kb_category=[
                {
                    "sys_id": sys_id("1"),
                    "sys_created_on": stamp(ago(1100)),
                    "sys_updated_on": stamp(ago(1100)),
                    "label": "Storage",
                    "value": "storage",
                    "parent_id": "",
                    "parent_table": "kb_knowledge_base",
                    "active": "true",
                },
                {
                    "sys_id": sys_id("2"),
                    "sys_created_on": stamp(ago(20)),
                    "sys_updated_on": stamp(ago(20)),
                    "label": "Object Storage",
                    "value": "object",
                    "parent_id": sys_id("1"),
                    "parent_table": "kb_category",
                    "active": "true",
                },
            ]
        )

        result = service(fake, factory, sync_schema, ["kb_category"]).run()

        assert result.status == RUN_SUCCEEDED
        assert len(staged(factory, "kb_category")) == 2
        [request] = fake.calls_to("kb_category")
        query = request.url.params["sysparm_query"]
        assert ">=" not in query and query.startswith("sys_created_on<=")
        assert request_rules.violations(str(request.url)) == []
        # Read whole, it has no window: its coverage begins at the hand-over like its position.
        placed = closed_through(ANCHOR, timedelta(seconds=1))
        with factory() as session:
            baseline = session.get(ServiceNowFeedBaseline, "kb_category")
            session.commit()
        assert baseline is not None and baseline.baseline_at == placed


# --- the Urgent tickets' journal
# ---------------------------------------------------------------------


def comment(seed: str, ticket: str, created: datetime, author: str) -> dict[str, str]:
    return {
        "sys_id": sys_id(seed),
        "element_id": ticket,
        "name": "incident",
        "element": "comments",
        "sys_created_on": stamp(created),
        "sys_created_by": author,
        "value": "text that is never asked for",
    }


def answers(factory: sessionmaker[Session]) -> dict[str, IncidentFirstResponse]:
    with factory() as session:
        found = {
            row.incident_sys_id: row
            for row in session.execute(select(IncidentFirstResponse)).scalars()
        }
        session.expunge_all()
        session.commit()
    return found


class TestTheJournal:
    def tickets(self) -> list[dict[str, str]]:
        return [
            # Urgent, answered by an agent after the caller's own comment.
            incident_row("a", ago(10), impact="4", caller=sys_id("c"), user_name="customer1"),
            # Urgent, only the caller has written.
            incident_row("b", ago(9), impact="4", caller=sys_id("c"), user_name="customer1"),
            # Not Urgent: no first-response measurement.
            incident_row("d", ago(8), impact="2", caller=sys_id("c"), user_name="customer1"),
        ]

    def journal(self) -> list[dict[str, str]]:
        u, v, n = sys_id("a"), sys_id("b"), sys_id("d")
        return [
            comment("1", u, ago(10) + timedelta(minutes=1), "customer1"),
            comment("2", u, ago(10) + timedelta(minutes=5), "system"),
            comment("3", u, ago(10) + timedelta(minutes=30), "agent1"),
            comment("4", u, ago(10) + timedelta(minutes=40), "agent2"),
            comment("5", v, ago(9) + timedelta(minutes=2), "customer1"),
            comment("6", n, ago(8) + timedelta(minutes=2), "agent1"),
        ]

    def test_each_urgent_ticket_keeps_its_first_answer_and_the_entries_are_forgotten(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=self.tickets(), sys_journal_field=self.journal())

        result = service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        assert result.status == RUN_SUCCEEDED
        kept = answers(factory)
        assert set(kept) == {sys_id("a"), sys_id("b")}
        answered = kept[sys_id("a")]
        # Not the caller, not the automation, the earliest of the rest.
        assert (answered.responder, answered.first_response_at) == (
            "agent1",
            ago(10) + timedelta(minutes=30),
        )
        assert answered.source_journal_id == sys_id("3") and answered.checked_at == ANCHOR
        # Nobody has answered this one: looked at, and when.
        unanswered = kept[sys_id("b")]
        assert unanswered.first_response_at is None and unanswered.checked_at == ANCHOR
        assert answered.rule_version and answered.evidence_level

    def test_the_journal_is_asked_for_by_the_creation_clock_with_the_registrys_scope(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=self.tickets(), sys_journal_field=self.journal())

        service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        for request in fake.calls_to("sys_journal_field"):
            query = request.url.params["sysparm_query"]
            for branch in query.split("^NQ"):
                parts = branch.split("^")
                assert "name=incident" in parts and "element=comments" in parts
            assert "sys_updated_on" not in query
            assert request.url.params["sysparm_fields"].split(",") == [
                "sys_id",
                "element_id",
                "sys_created_on",
                "sys_created_by",
            ]
            assert request_rules.violations(str(request.url)) == []

    def test_the_answer_is_the_earliest_one_even_when_it_is_on_a_later_page(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """Pages come in creation order, so the first answer met is the first answer there is."""
        u = sys_id("a")
        entries = [
            comment(str(i), u, ago(10) + timedelta(minutes=i), "customer1") for i in range(1, 6)
        ]
        entries.append(comment("a", u, ago(10) + timedelta(minutes=7), "agent1"))
        entries.append(comment("b", u, ago(10) + timedelta(minutes=8), "agent2"))
        fake = world(
            incident=[
                incident_row("a", ago(10), impact="4", caller=sys_id("c"), user_name="customer1")
            ],
            sys_journal_field=entries,
        )

        service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        assert answers(factory)[u].responder == "agent1"
        assert len(fake.calls_to("sys_journal_field")) > 1

    def test_a_comment_before_the_ticket_opened_is_not_an_answer(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        u = sys_id("a")
        fake = world(
            incident=[
                incident_row("a", ago(10), impact="4", caller=sys_id("c"), user_name="customer1")
            ],
            sys_journal_field=[comment("1", u, ago(10) - timedelta(minutes=5), "agent1")],
        )

        service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        assert answers(factory)[u].first_response_at is None

    def test_a_ticket_the_instance_already_answered_is_not_asked_about(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        row_ = incident_row("a", ago(10), impact="4", caller=sys_id("c"), user_name="customer1")
        row_["u_first_response_at"] = stamp(ago(10) + timedelta(minutes=3))
        fake = world(incident=[row_], sys_journal_field=[])

        result = service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        outcomes = {o.table: o for o in result.tables}
        assert outcomes["sys_journal_field"].status == TABLE_SKIPPED
        assert fake.calls_to("sys_journal_field") == []

    def test_the_hourly_plan_goes_on_from_the_look_the_pass_made(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """Each ticket's own look is its position: the next round reads what was written after
        it."""
        from app.services.sync.first_response_plan import select_cohort

        fake = world(incident=self.tickets(), sys_journal_field=self.journal())
        service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        with factory() as session:
            cohort, _ = select_cohort(
                session,
                now=ANCHOR + timedelta(hours=1),
                lookback_days=90,
                limit=100,
                window_max=timedelta(hours=48),
            )
            session.commit()

        # The answered ticket is no longer owed; the unanswered one is read only for what is new.
        assert [(t.sys_id, t.checked_through) for t in cohort] == [(sys_id("b"), ANCHOR)]
        assert numbers(factory) == {"INC-A", "INC-B", "INC-D"}


# --- the activity's related tables and files ------------------------------------------------------


class TestTheActivityChildren:
    @pytest.fixture
    def kit(self, factory: sessionmaker[Session], sync_schema: Any):  # type: ignore[no-untyped-def]
        fake = children_world(factory, A, B, C)
        children_service(fake, factory).discover(accept=True)
        fake.store[EXECUTION] = [
            row(
                sys_id=sys_id("e", 1),
                u_change=A,
                u_order="1",
                u_subject="Deploy",
                sys_created_on="2026-10-01 08:00:00",
                sys_updated_on="2026-10-02 08:00:00",
            ),
            row(
                sys_id=sys_id("e", 2),
                u_change=B,
                u_order="1",
                u_subject="Verify",
                sys_created_on="2026-10-03 08:00:00",
                sys_updated_on="2026-10-03 08:00:00",
            ),
            # Created before the window: not part of the last twelve months.
            row(
                sys_id=sys_id("e", 3),
                u_change=C,
                u_order="1",
                u_subject="Ancient",
                sys_created_on="2024-01-01 08:00:00",
                sys_updated_on="2024-01-01 08:00:00",
            ),
        ]
        fake.store["sys_attachment"] = [
            row(
                sys_id=sys_id("f", 1),
                table_name=CHANGE,
                table_sys_id=A,
                file_name="plan.txt",
                content_type="text/plain",
                size_bytes="12",
                sys_created_on="2026-10-02 08:15:00",
                sys_created_by="harel",
                sys_updated_on="2026-10-02 08:15:00",
            ),
            row(
                sys_id=sys_id("f", 2),
                table_name="ZZ_YY" + CHANGE,
                table_sys_id=B,
                file_name="notes.txt",
                content_type="text/plain",
                size_bytes="7",
                sys_created_on="2026-10-04 08:15:00",
                sys_created_by="harel",
                sys_updated_on="2026-10-04 08:15:00",
            ),
            # A file of another table is not an activity's.
            row(
                sys_id=sys_id("f", 3),
                table_name="incident",
                table_sys_id=sys_id("i"),
                file_name="other.txt",
                content_type="text/plain",
                size_bytes="3",
                sys_created_on="2026-10-04 09:00:00",
                sys_created_by="harel",
                sys_updated_on="2026-10-04 09:00:00",
            ),
        ]
        return fake

    def run(self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any, **kw: Any):  # type: ignore[no-untyped-def]
        config = settings(**children_settings_for_general())
        chosen = type("Chosen", (Restricted,), {"only_tables": (EXECUTION, "sys_attachment")})
        return chosen(
            kit.client(),
            factory,
            sync_schema,
            config,
            clock=lambda: ANCHOR,
            sleep=lambda _s: None,
        ).run(**kw)

    def test_the_related_rows_and_the_files_of_the_window_are_kept(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        result = self.run(kit, factory, sync_schema)

        assert result.status == RUN_SUCCEEDED
        with factory() as session:
            children = {r.sys_id: r for r in session.execute(select(ActivityChildRow)).scalars()}
            files = {f.sys_id: f for f in session.execute(select(ActivityAttachmentFile)).scalars()}
            session.commit()
        assert set(children) == {sys_id("e", 1), sys_id("e", 2)}
        assert children[sys_id("e", 1)].values["u_subject"]["value"] == "Deploy"
        assert set(files) == {sys_id("f", 1), sys_id("f", 2)}
        assert files[sys_id("f", 1)].activity_sys_id == A and files[sys_id("f", 1)].size_bytes == 12
        assert files[sys_id("f", 1)].content_status == "pending"

    def test_every_request_names_the_window_and_the_files_ask_for_the_activitys_table_only(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.run(kit, factory, sync_schema)

        for table in (EXECUTION, "sys_attachment"):
            for request in kit.calls_to(table):
                query = request.url.params["sysparm_query"]
                assert "sys_updated_on" not in query
                assert "sys_created_on>=2025-11-10 12:00:00" in query
                assert request_rules.violations(str(request.url)) == []
        scope = kit.calls_to("sys_attachment")[0].url.params["sysparm_query"]
        assert f"table_nameIN{CHANGE},ZZ_YY{CHANGE}" in scope

    def test_the_activities_of_the_window_are_published_and_the_streams_are_given_their_place(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        self.run(kit, factory, sync_schema)

        placed = closed_through(ANCHOR, timedelta(seconds=1))
        with factory() as session:
            states = {
                s.activity_sys_id: s for s in session.execute(select(ActivityChildState)).scalars()
            }
            started = delta.streams_started_at(session)
            session.commit()
        assert set(states) == {A, B, C} and all(s.synced_at is not None for s in states.values())
        assert started == placed
        assert position(factory, EXECUTION, source=SOURCE_NAME) == placed
        assert position(factory, STREAM_ATTACHMENTS, source=SOURCE_NAME) == placed

    def test_a_stream_that_is_already_running_keeps_its_place(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        own = ANCHOR - timedelta(hours=5)
        with factory() as session:
            session.add(
                SyncState(
                    source_name=SOURCE_NAME, source_table=EXECUTION, last_successful_watermark=own
                )
            )
            session.commit()

        self.run(kit, factory, sync_schema)

        assert position(factory, EXECUTION, source=SOURCE_NAME) == own
        assert position(factory, STREAM_ATTACHMENTS, source=SOURCE_NAME) is not None

    def test_the_children_wait_for_the_activity_before_they_are_handed_over(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        """An activity is published only when the activity itself is there."""
        kit.store[CHANGE] = [
            {**change_row(seed, ago(35)), "sys_id": activity}
            for seed, activity in (("a", A), ("b", B), ("c", C))
        ]
        kit.failing[CHANGE] = 403
        config = settings(**children_settings_for_general())
        chosen = type(
            "Chosen", (Restricted,), {"only_tables": (CHANGE, EXECUTION, "sys_attachment")}
        )

        def make(now: datetime):  # type: ignore[no-untyped-def]
            return chosen(
                kit.client(), factory, sync_schema, config, clock=lambda: now, sleep=lambda _s: None
            )

        first = make(ANCHOR).run()

        states = {o.table: o.status for o in first.tables}
        assert states[CHANGE] == TABLE_FAILED and states[EXECUTION] == "loaded"
        with factory() as session:
            assert session.execute(select(ActivityChildState)).first() is None
            session.commit()
        assert position(factory, EXECUTION, source=SOURCE_NAME) is None

        kit.failing.clear()
        second = make(ANCHOR + timedelta(hours=1)).run()

        assert second.status == RUN_SUCCEEDED
        with factory() as session:
            published = {
                s.activity_sys_id for s in session.execute(select(ActivityChildState)).scalars()
            }
            session.commit()
        assert published == {A, B, C}
        assert position(factory, EXECUTION, source=SOURCE_NAME) is not None

    def test_without_a_stored_mapping_the_related_tables_are_left_out_and_the_run_says_so(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=[incident_row("a", ago(3))])
        full = GeneralSyncService(
            fake.client(), factory, sync_schema, settings(), clock=lambda: ANCHOR
        )

        loaders, notes = full.loaders()

        assert "sys_attachment" not in [loader.table for loader in loaders]
        assert any("activity_children_sync --discover --accept" in note for note in notes)

    def test_a_related_table_that_fails_keeps_the_activities_unpublished(
        self, kit: FakeServiceNow, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        kit.failing["sys_attachment"] = 403

        result = self.run(kit, factory, sync_schema)

        assert result.status == RUN_PARTIAL or result.status == "failed"
        states = {o.table: o.status for o in result.tables}
        assert states["sys_attachment"] == TABLE_FAILED
        # Nothing is published until everything that hangs on an activity was read.
        assert states[EXECUTION] != TABLE_HANDED_OVER
        with factory() as session:
            assert session.execute(select(ActivityChildState)).first() is None
            session.commit()
        assert position(factory, EXECUTION, source=SOURCE_NAME) is None


class TestTablesThatWaitForOthers:
    """What a table reads from must be all there before the table is read (2026-11-10)."""

    def tickets(self) -> list[dict[str, str]]:
        return [
            incident_row(letter, ago(30 - index), impact="4", caller=sys_id("c"), user_name="cu")
            for index, letter in enumerate("abcdef")
        ]

    def journal(self) -> list[dict[str, str]]:
        return [
            comment(str(index), sys_id(letter), ago(30 - index) + timedelta(minutes=20), "agent1")
            for index, letter in enumerate("abcdef")
        ]

    def test_the_journal_is_not_read_while_the_tickets_are_not_all_there(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        fake = world(incident=self.tickets(), sys_journal_field=self.journal())
        fake.fail_after["incident"] = 1  # a page of two rows comes, then the table is refused
        fake.fail_status = 403

        first = service(fake, factory, sync_schema, ["incident", "sys_journal_field"]).run()

        states = {o.table: o for o in first.tables}
        assert states["incident"].status == TABLE_FAILED
        assert states["sys_journal_field"].status == "pending"
        assert states["sys_journal_field"].detail["reason"] == "waits for incident"
        assert fake.calls_to("sys_journal_field") == []
        assert answers(factory) == {}

        fake.fail_after.clear()
        second = service(
            fake,
            factory,
            sync_schema,
            ["incident", "sys_journal_field"],
            now=ANCHOR + timedelta(hours=1),
        ).run()

        assert second.status == RUN_SUCCEEDED
        # Every ticket - the first page's and the ones that came after - has its answer.
        assert set(answers(factory)) == {sys_id(letter) for letter in "abcdef"}
        # The wait is over, and the table no longer says it is waiting.
        assert second.run is not None
        assert "reason" not in table_rows(factory, second.run.id)["sys_journal_field"].detail

    def test_a_skipped_table_is_looked_at_again_when_the_run_goes_on(
        self, factory: sessionmaker[Session], sync_schema: Any
    ) -> None:
        from app.models.servicenow import Incident

        fake = world(
            incident=[incident_row("d", ago(3), impact="2")],
            change_request=[change_row("e", ago(4))],
            sys_journal_field=[comment("1", sys_id("a"), ago(5) + timedelta(minutes=9), "agent1")],
        )
        fake.failing["change_request"] = 403
        tables = ["incident", "change_request", "sys_journal_field"]

        first = service(fake, factory, sync_schema, tables).run()

        assert {o.table: o.status for o in first.tables}["sys_journal_field"] == TABLE_SKIPPED
        assert fake.calls_to("sys_journal_field") == []
        # An Urgent ticket arrives in the database (the hourly round, say) before the run goes on.
        with factory() as session:
            session.add(
                Incident(
                    sys_id=sys_id("a"),
                    number="INC-URGENT",
                    short_description="urgent",
                    impact=4,
                    opened_at=ago(5),
                    sys_created_on=ago(5),
                    sys_updated_on=ago(5),
                    attributes={"caller_user_name": None},
                )
            )
            session.commit()
        fake.failing.clear()

        second = service(fake, factory, sync_schema, tables, now=ANCHOR + timedelta(hours=1)).run()

        assert second.status == RUN_SUCCEEDED
        assert answers(factory)[sys_id("a")].responder == "agent1"


def children_settings_for_general() -> dict[str, Any]:
    """The settings the children's writer reads (its removal confirmation and fraction)."""
    return {
        "activity_children_removal_confirm_minutes": 360,
        "activity_children_max_removal_fraction": 0.2,
    }


def test_the_tables_of_a_run_are_all_in_the_run_record(
    factory: sessionmaker[Session], sync_schema: Any
) -> None:
    fake = world(
        incident=[incident_row("a", ago(3))],
        kb_category=[],
    )

    result = service(fake, factory, sync_schema, ["incident", "kb_category"]).run()

    assert result.run is not None
    assert set(table_rows(factory, result.run.id)) == {"incident", "kb_category"}
    _ = INSTANCE
