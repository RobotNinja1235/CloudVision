"""The first answer to a ticket, from ``task_sla``, against real PostgreSQL and a mock instance.

The hourly plan is the window plan of the source round with one difference: the rows it reads are
not staged. Each is judged in memory and one cycle per ticket is kept (``incident_sla_responses``).
What is asserted, in the terms the owner used:

* the request names the four definitions and the completed stage, on the instance's own
  ``sys_updated_on`` window, with no ticket named and no ``sysparm_limit``;
* what is kept is the end of each ticket's **first** cycle - the owner's own tickets give the
  answers the owner's list shows - and nothing of the other rows;
* a row that arrives in a later round, before or after the ticket, changes only what it should;
* an instance that ignored the condition is refused and nothing is written;
* the read waits while no ticket moved (the owner's rule, 2026-11-07) and only ever waits.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.record_facts import IncidentSlaResponse
from app.models.servicenow import Incident
from app.models.servicenow_feed import ServiceNowFeedRow
from app.models.sync import SyncRun
from app.services.servicenow import registry
from app.services.sync import audit, feeds, sla_response
from app.services.sync.quiet import QUIET_DEPENDENT
from app.services.sync.sla_response import SlaResponsePlan
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_servicenow_feeds import NOW, START, later, position, result_of, row, service
from tests.sync.test_sla_response import FOUR, HIGH, LOW, OTHER, TICKETS, at

pytestmark = pytest.mark.integration

TASK_SLA = "task_sla"


def ticket_id(name: str) -> str:
    """A 32-hex ``sys_id`` for a ticket's name."""
    return hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()


def row_id(seed: str) -> str:
    return hashlib.md5(f"row-{seed}".encode(), usedforsecurity=False).hexdigest()


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM incident_sla_responses"))
            connection.execute(text("DELETE FROM servicenow_feed_rows"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("DELETE FROM sync_state WHERE source_name = 'servicenow_feed'"))
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'feed_sync'"))
            connection.execute(text("DELETE FROM incident"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


@pytest.fixture
def four(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """The four definitions written, as the company writes them (its registry: no card)."""
    chosen = Settings(
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        first_response_sla_sys_ids=",".join(FOUR),
    )
    monkeypatch.setattr(sla_response, "get_settings", lambda: chosen)
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        yield chosen


CARD = ticket_id("the card's definition")


@pytest.fixture
def demo_four(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """The demonstration: the four written and the False Urgent card on, with its own definition."""
    chosen = Settings(
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        first_response_sla_sys_ids=",".join(FOUR),
        false_urgent_sla_sys_id=CARD,
        resolved_incident_sla_sys_id="ab" * 16,
    )
    monkeypatch.setattr(sla_response, "get_settings", lambda: chosen)
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI)):
        yield chosen


def baseline(factory: sessionmaker[Session]) -> None:
    feeds.bootstrap(factory, TASK_SLA, since=START)


def plan_service(
    instance: PlanInstance, factory: sessionmaker[Session], *, now: datetime = NOW
) -> feeds.FeedSyncService:
    return service(instance, factory, feed_specs=(), plans=(SlaResponsePlan(),), now=now)


def cycle_row(
    seed: str,
    ticket: str,
    definition: str,
    started: str,
    ended: str | None,
    *,
    updated: datetime,
    stage: str = "completed",
) -> dict[str, Any]:
    """One row of ``task_sla`` as the instance holds it."""
    found = row(
        TASK_SLA,
        row_id(seed),
        updated=updated,
        task=ticket_id(ticket),
        sla=definition,
        stage=stage,
        start_time=started,
        end_time=ended or "",
    )
    found["sys_id"] = row_id(seed)
    return found


def owners_corpus(*, updated: datetime) -> list[dict[str, Any]]:
    """Every row of the owner's seven tickets, all completed."""
    found = []
    for name, (_answer, rows) in TICKETS.items():
        for index, (definition, started, ended) in enumerate(rows):
            found.append(
                cycle_row(f"{name}-{index}", name, definition, started, ended, updated=updated)
            )
    return found


def kept(factory: sessionmaker[Session]) -> dict[str, IncidentSlaResponse]:
    with factory() as session:
        found = {
            item.incident_sys_id: item
            for item in session.execute(select(IncidentSlaResponse)).scalars()
        }
        session.expunge_all()
        session.commit()
    return found


def moved_ticket(factory: sessionmaker[Session], seed: str, *, updated: datetime) -> None:
    """A ticket of the incident mirror that was updated at ``updated``."""
    with factory() as session, session.begin():
        session.add(
            Incident(
                sys_id=ticket_id(seed),
                number=f"INC{seed}".ljust(10, "0")[:10],
                short_description="t",
                sys_updated_on=updated,
                opened_at=START,
            )
        )


AT = START + timedelta(minutes=5)
#: The next hour's round, and a ticket that moved between the two: the read is sent only when one
#: did (see ``TestTheReadWaitsForTheTickets``), so a test that reads twice makes one move.
NEXT = NOW + timedelta(hours=1)


def a_ticket_moves(factory: sessionmaker[Session], seed: str = "a1") -> None:
    moved_ticket(factory, seed, updated=NOW + timedelta(minutes=10))


class TestWhatIsAskedFor:
    def test_one_request_for_the_four_definitions_completed_in_the_window(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: owners_corpus(updated=AT)})

        round_ = plan_service(instance, factory).run_round()

        assert round_.status == "succeeded"
        [request] = [r for r in instance.requests if r.url.path.endswith(TASK_SLA)]
        query = request.url.params["sysparm_query"]
        assert f"slaIN{','.join(FOUR)}" in query.split("^")
        assert "stage=completed" in query.split("^")
        assert "sys_updated_on>=" in query
        assert "sysparm_limit" not in str(request.url)
        assert instance.methods == {"GET"}

    def test_the_fields_are_the_rules_and_the_positions_and_no_ticket_is_named(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: owners_corpus(updated=AT)})

        plan_service(instance, factory).run_round()

        assert instance.fields_asked(TASK_SLA) == {
            "sys_id",
            "sys_created_on",
            "sys_updated_on",
            "task",
            "sla",
            "start_time",
            "end_time",
        }
        query = [r for r in instance.requests if r.url.path.endswith(TASK_SLA)][0].url.params[
            "sysparm_query"
        ]
        for name in TICKETS:
            assert ticket_id(name) not in query

    def test_a_running_a_cancelled_and_another_definitions_row_are_not_returned(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        corpus = [
            cycle_row(
                "a", "INC0084455", LOW, "2026-11-17 14:04:57", "2026-11-17 14:15:32", updated=AT
            ),
            cycle_row(
                "b",
                "INC0084455",
                HIGH,
                "2026-11-17 14:04:57",
                None,
                updated=AT,
                stage="in_progress",
            ),
            cycle_row(
                "c",
                "INC0084455",
                HIGH,
                "2026-11-17 14:04:57",
                "2026-11-17 14:09:00",
                updated=AT,
                stage="cancelled",
            ),
            cycle_row(
                "d", "INC0084455", OTHER, "2026-11-17 14:00:00", "2026-11-17 14:01:00", updated=AT
            ),
        ]
        instance = PlanInstance({TASK_SLA: corpus})

        round_ = plan_service(instance, factory).run_round()

        assert result_of(round_, TASK_SLA).received == 1
        assert {k: v.first_response_at for k, v in kept(factory).items()} == {
            ticket_id("INC0084455"): at("2026-11-17 14:15:32")
        }


class TestTheDemonstrationReadsBothAtOnce:
    """2026-11-19: the False Urgent card needs the rows of its definition whatever their stage,
    and a table is asked once a round: the demonstration's request is one, and each row is used
    for what it is. The company's request (every class above) is untouched."""

    @staticmethod
    def corpus() -> list[dict[str, Any]]:
        return [
            cycle_row(
                "a", "INC0084455", LOW, "2026-11-17 14:04:57", "2026-11-17 14:15:32", updated=AT
            ),
            # running: no stop yet, so no answer - and a row of the four that is not the card's
            cycle_row(
                "b",
                "INC0084455",
                HIGH,
                "2026-11-17 14:04:57",
                None,
                updated=AT,
                stage="in_progress",
            ),
            # cancelled: it has a stop too, and it is not an answer
            cycle_row(
                "c",
                "INC0084300",
                LOW,
                "2026-11-15 12:22:04",
                "2026-11-15 12:30:00",
                updated=AT,
                stage="cancelled",
            ),
            # the card's definition, still running: its ticket carries it
            cycle_row(
                "d",
                "INC0084565",
                CARD,
                "2026-11-18 21:20:00",
                None,
                updated=AT,
                stage="in_progress",
            ),
        ]

    def test_one_request_names_both_and_asks_no_stage_and_is_sent_though_no_ticket_moved(
        self, factory: sessionmaker[Session], demo_four: Settings
    ) -> None:
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        instance = PlanInstance({TASK_SLA: self.corpus()})

        # No ticket of the mirror moved since: the company's read would wait. A new SLA row does
        # not move its ticket, so this one asks.
        with later():
            round_ = plan_service(instance, factory, now=NEXT).run_round()

        assert round_.status == "succeeded"
        [request] = [r for r in instance.requests if r.url.path.endswith(TASK_SLA)]
        query = request.url.params["sysparm_query"]
        assert f"slaIN{','.join((*FOUR, CARD, 'ab' * 16))}" in query.split("^")
        assert not any(part.startswith("stage") for part in query.split("^"))
        assert "stage" in instance.fields_asked(TASK_SLA)
        assert instance.methods == {"GET"}

    def test_the_answers_are_the_completed_rows_and_the_card_gets_its_rows(
        self, factory: sessionmaker[Session], demo_four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: self.corpus()})

        plan_service(instance, factory).run_round()

        # One answer: the completed row. The running row of a definition of the four, and the
        # cancelled one, are none.
        assert {k: v.first_response_at for k, v in kept(factory).items()} == {
            ticket_id("INC0084455"): at("2026-11-17 14:15:32")
        }
        with factory() as session:
            staged = session.execute(select(ServiceNowFeedRow)).scalars().all()
            payloads = {row.payload["sla"]: row.payload["task"] for row in staged}
            session.commit()
        # The card's definition is staged, whatever its stage; the four's rows are not.
        assert payloads == {CARD: ticket_id("INC0084565")}

    def test_a_row_of_a_definition_nobody_asked_for_refuses_the_whole_answer(
        self,
        factory: sessionmaker[Session],
        demo_four: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        baseline(factory)
        monkeypatch.setattr(sla_response, "scope", lambda *_: "")
        stray = [
            cycle_row(
                "x", "INC0084455", OTHER, "2026-11-17 14:00:00", "2026-11-17 14:01:00", updated=AT
            )
        ]
        instance = PlanInstance({TASK_SLA: stray})

        round_ = plan_service(instance, factory).run_round()

        assert result_of(round_, TASK_SLA).status == "failed"
        assert kept(factory) == {}


class TestWhatIsKept:
    def test_the_owners_tickets_give_the_answers_the_owners_list_shows(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: owners_corpus(updated=AT)})

        result = result_of(plan_service(instance, factory).run_round(), TASK_SLA)

        found = kept(factory)
        assert {name: found[ticket_id(name)].first_response_at for name in TICKETS} == {
            name: at(answer) for name, (answer, _rows) in TICKETS.items()
        }
        assert len(found) == len(TICKETS)
        rows_read = sum(len(rows) for _answer, rows in TICKETS.values())
        assert result.received == rows_read and result.written == len(TICKETS)
        # Nothing of the rows is kept: no staged row, and one small row per ticket.
        with factory() as session:
            assert (
                session.execute(text("SELECT count(*) FROM servicenow_feed_rows")).scalar_one() == 0
            )
            session.commit()

    def test_what_the_run_counted_is_in_its_record(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: owners_corpus(updated=AT)})

        plan_service(instance, factory).run_round()

        with factory() as session:
            run = (
                session.execute(
                    select(SyncRun)
                    .where(SyncRun.run_type == "feed_sync")
                    .order_by(SyncRun.id.desc())
                )
                .scalars()
                .first()
            )
            session.commit()
        assert run is not None
        extra = run.extra
        assert extra["incidents"] == len(TICKETS) and extra["stored"] == len(TICKETS)
        assert extra["opened"] == len(TICKETS)
        # INC0084455 and INC0084565 carry two definitions in their first cycle.
        assert extra["multi_definition_cycles"] == 2
        assert extra["extended"] == 2
        # The later cycles are read and not kept: 5 + 8 + 0 + 1 + 5 + 1 + 4 of the 33 rows.
        assert extra["rows"] == 33 and extra["later_cycle"] == 24
        assert extra["skipped_invalid"] == 0

    def test_a_replayed_round_changes_nothing(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        # Rows the next round's overlap reaches back to: it reads them again.
        corpus = owners_corpus(updated=NOW - timedelta(minutes=3))
        plan_service(PlanInstance({TASK_SLA: corpus}), factory).run_round()
        before = {k: (v.cycle_started_at, v.first_response_at) for k, v in kept(factory).items()}
        a_ticket_moves(factory)
        instance = PlanInstance({TASK_SLA: corpus})

        with later():
            again = plan_service(instance, factory, now=NEXT).run_round()

        after = {k: (v.cycle_started_at, v.first_response_at) for k, v in kept(factory).items()}
        assert instance.requests_for(TASK_SLA) == 1
        assert result_of(again, TASK_SLA).received == len(corpus)
        assert after == before
        assert result_of(again, TASK_SLA).written == 0

    def test_a_later_cycle_never_replaces_the_answer(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        first = cycle_row(
            "a", "INC0084457", LOW, "2026-11-17 14:26:53", "2026-11-17 14:30:58", updated=AT
        )
        plan_service(PlanInstance({TASK_SLA: [first]}), factory).run_round()
        second = cycle_row(
            "b",
            "INC0084457",
            LOW,
            "2026-11-17 14:54:31",
            "2026-11-17 14:54:33",
            updated=NOW + timedelta(minutes=20),
        )
        a_ticket_moves(factory)

        with later():
            plan_service(PlanInstance({TASK_SLA: [first, second]}), factory, now=NEXT).run_round()

        assert kept(factory)[ticket_id("INC0084457")].first_response_at == at("2026-11-17 14:30:58")

    def test_a_row_of_the_first_cycle_that_completes_later_extends_the_answer(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        """High stopped at 14:10:09 (the priority changed); Low runs on to the move to Pending."""
        baseline(factory)
        high = cycle_row(
            "h", "INC0084455", HIGH, "2026-11-17 14:04:57", "2026-11-17 14:10:09", updated=AT
        )
        plan_service(PlanInstance({TASK_SLA: [high]}), factory).run_round()
        assert kept(factory)[ticket_id("INC0084455")].first_response_at == at("2026-11-17 14:10:09")
        low = cycle_row(
            "l",
            "INC0084455",
            LOW,
            "2026-11-17 14:04:57",
            "2026-11-17 14:15:32",
            updated=NOW + timedelta(minutes=20),
        )
        a_ticket_moves(factory)

        with later():
            plan_service(PlanInstance({TASK_SLA: [high, low]}), factory, now=NEXT).run_round()

        assert kept(factory)[ticket_id("INC0084455")].first_response_at == at("2026-11-17 14:15:32")

    def test_an_answer_is_kept_for_a_ticket_that_is_not_in_the_mirror_yet(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        """The two reads are separate jobs: the answer waits for its ticket, it is not dropped."""
        baseline(factory)
        row_ = cycle_row(
            "a", "INC0084300", HIGH, "2026-11-15 12:22:04", "2026-11-15 13:14:49", updated=AT
        )

        plan_service(PlanInstance({TASK_SLA: [row_]}), factory).run_round()

        assert ticket_id("INC0084300") in kept(factory)

    def test_a_row_without_a_stop_is_counted_and_not_kept(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        """An instance that let a running row in (it did not apply the stage) must not make an
        answer of it."""
        baseline(factory)
        running = cycle_row("a", "INC0084300", HIGH, "2026-11-15 12:22:04", None, updated=AT)
        # The mock applies ``stage=completed``; a row that says complete without a stop is the case.
        instance = PlanInstance({TASK_SLA: [running]})

        result = result_of(plan_service(instance, factory).run_round(), TASK_SLA)

        assert kept(factory) == {}
        assert result.received == 1 and result.written == 0

    def test_the_position_is_where_the_read_reached(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: owners_corpus(updated=AT)})

        plan_service(instance, factory).run_round()

        assert position(factory, TASK_SLA).updated_at >= AT


class TestAnInstanceThatIgnoredTheCondition:
    def test_it_is_refused_and_nothing_is_kept(
        self, factory: sessionmaker[Session], four: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It answers with every SLA: the rows are not the ones asked for."""
        baseline(factory)
        monkeypatch.setattr(sla_response, "scope", lambda *_: "")
        corpus = [
            cycle_row(
                "a", "INC0084455", LOW, "2026-11-17 14:04:57", "2026-11-17 14:15:32", updated=AT
            ),
            cycle_row(
                "b", "INC0084455", OTHER, "2026-11-17 14:00:00", "2026-11-17 14:01:00", updated=AT
            ),
        ]
        before = position(factory, TASK_SLA)

        round_ = plan_service(PlanInstance({TASK_SLA: corpus}), factory).run_round()

        outcome = result_of(round_, TASK_SLA)
        assert not outcome.succeeded
        assert "did not apply the condition" in (outcome.error_summary or "")
        assert kept(factory) == {}
        assert position(factory, TASK_SLA) == before


class TestTheReadWaitsForTheTickets:
    def test_the_first_read_is_always_sent(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        instance = PlanInstance({TASK_SLA: []})

        plan_service(instance, factory).run_round()

        assert instance.requests_for(TASK_SLA) == 1

    def test_no_ticket_moved_no_request(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        instance = PlanInstance({TASK_SLA: []})

        with later():
            round_ = plan_service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        outcome = result_of(round_, TASK_SLA)
        assert outcome.blockage == QUIET_DEPENDENT and outcome.waiting
        assert instance.requests_for(TASK_SLA) == 0
        assert round_.status == "idle"

    def test_a_ticket_that_moved_brings_the_read_back_and_it_asks_for_the_whole_gap(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        before = position(factory, TASK_SLA)
        gap = [
            cycle_row(
                "a",
                "INC0084300",
                HIGH,
                "2026-11-15 12:22:04",
                "2026-11-15 13:14:49",
                updated=START + timedelta(minutes=40),
            ),
        ]
        # An hour in which nothing moved: the read waits.
        with later():
            waiting = plan_service(
                PlanInstance({TASK_SLA: gap}), factory, now=NOW + timedelta(hours=1)
            )
            assert result_of(waiting.run_round(), TASK_SLA).blockage == QUIET_DEPENDENT
        assert position(factory, TASK_SLA) == before
        # The next hour a ticket moved: one request, and it holds the row of the quiet hour too.
        moved_ticket(factory, "x1", updated=NOW + timedelta(hours=1, minutes=30))
        instance = PlanInstance({TASK_SLA: gap})

        with later():
            plan_service(instance, factory, now=NOW + timedelta(hours=2)).run_round()

        assert instance.requests_for(TASK_SLA) == 1
        assert kept(factory)[ticket_id("INC0084300")].first_response_at == at("2026-11-15 13:14:49")

    def test_a_read_that_failed_is_tried_again_whatever_the_tickets_say(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        with factory() as session:
            run = audit.start_run(
                session,
                run_type="feed_sync",
                source_table=TASK_SLA,
                watermark_from=None,
                watermark_to=None,
                metadata={},
            )
            audit.finish_run(run, "failed", error_summary="the instance was down")
            session.commit()
        instance = PlanInstance({TASK_SLA: []})

        with later():
            plan_service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert instance.requests_for(TASK_SLA) == 1

    def test_a_persons_own_run_reads_whenever_it_is_run(
        self, factory: sessionmaker[Session], four: Settings
    ) -> None:
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        instance = PlanInstance({TASK_SLA: []})

        with later():
            plan_service(instance, factory, now=NOW + timedelta(hours=1)).run_round(
                trigger="manual"
            )

        assert instance.requests_for(TASK_SLA) == 1

    def test_the_rule_can_be_switched_off(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chosen = Settings(
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            first_response_sla_sys_ids=",".join(FOUR),
            dependent_quiet_enabled=False,
        )
        monkeypatch.setattr(sla_response, "get_settings", lambda: chosen)
        baseline(factory)
        plan_service(PlanInstance({TASK_SLA: []}), factory).run_round()
        instance = PlanInstance({TASK_SLA: []})

        with later():
            plan_service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert instance.requests_for(TASK_SLA) == 1


class TestTheStoredRow:
    def test_a_row_cannot_end_before_it_began(self, schema_engine: Engine) -> None:
        with (
            pytest.raises(IntegrityError, match="cycle_ends_after_it_starts"),
            schema_engine.begin() as connection,
        ):
            connection.execute(
                text("INSERT INTO incident_sla_responses VALUES (:id, :started, :ended, :updated)"),
                {
                    "id": ticket_id("x"),
                    "started": datetime(2026, 11, 17, 14, 0, tzinfo=UTC),
                    "ended": datetime(2026, 11, 17, 13, 0, tzinfo=UTC),
                    "updated": datetime(2026, 11, 17, 13, 0, tzinfo=UTC),
                },
            )

    def test_a_ticket_has_one_row_however_many_times_it_is_written(
        self, factory: sessionmaker[Session]
    ) -> None:
        cycle = sla_response.Cycle(
            at("2026-11-17 14:00:00"), at("2026-11-17 14:10:00"), at("2026-11-17 14:10:00")
        )
        later_ = sla_response.Cycle(
            at("2026-11-17 14:00:00"), at("2026-11-17 14:12:00"), at("2026-11-17 14:12:00")
        )

        with factory() as session, session.begin():
            sla_response.write_cycles(session, {ticket_id("x"): cycle})
        with factory() as session, session.begin():
            sla_response.write_cycles(session, {ticket_id("x"): later_})

        found = kept(factory)
        assert list(found) == [ticket_id("x")]
        assert found[ticket_id("x")].first_response_at == at("2026-11-17 14:12:00")
