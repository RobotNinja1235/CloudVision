"""The Urgent tickets' first answer: one journal read, processed in memory, only the result kept.

Real PostgreSQL and a mock instance counted at the HTTP transport. What is asserted:

* the journal is read **once** per round, in one request that names the Urgent tickets still
  waiting for an answer - and not at all when none is waiting;
* an answer is the earliest ``comments`` entry written after the ticket opened by a person who is
  neither the caller nor automation; a ticket nobody has answered is recorded as *looked at*, never
  as answered, and a recorded answer is never replaced by "nobody answered";
* the entries themselves are forgotten: nothing but the result is stored;
* an answer that may be cut off, or that lacks a key that was asked for, writes nothing.

The company profile is in force for these tests (Urgent is Impact 4 there; the development instance
defines no Urgent, which is asserted separately).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.record_facts import IncidentFirstResponse
from app.models.servicenow import Incident
from app.models.servicenow_plans import CLAIM_COMPLETED, ServiceNowRequestClaim
from app.models.sync import SyncRun
from app.services.record_facts import first_response_evidence
from app.services.servicenow import registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.sync import feeds
from app.services.sync.feeds import FeedRunResult, FeedSyncService, RoundContext
from app.services.sync.first_response_plan import (
    COHORT,
    CohortTicket,
    UrgentJournalPlan,
    build_cohort_query,
    build_query,
    first_answers,
    select_cohort,
)
from app.services.sync.plan_support import (
    CAPABILITY_MISSING,
    DISABLED,
    SLOT_CLAIMED,
    PlanTableResult,
    open_run,
)
from app.services.sync.quiet import QUIET_DEPENDENT
from app.services.sync.results import BLOCKED_CAPACITY
from app.services.sync.slots import SlotBudget
from tests.schema.plan_instance import REAL_COLUMNS, PlanInstance, matches
from tests.schema.test_incremental_sync import sys_id

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 15, 12, 30, tzinfo=UTC)
OPENED = NOW - timedelta(days=2)
JOURNAL = "sys_journal_field"
URGENT = 4
HIGH = 1


@pytest.fixture(autouse=True)
def _company_profile() -> Iterator[None]:
    """Urgent is Impact 4 in the company; the plan reads the live profile.

    The journal read is the demonstration's since 2026-11-19 (the company reads the first answer
    from its SLAs), so it is switched on here: these tests are about the plan, and the plan is
    exercised against the company's field mapping, where Urgent is 4 like the demonstration's.
    """
    company = registry.load_registry(profile=registry.PROFILE_COMPANY)
    on = dataclasses.replace(company.source("first_response"), enabled=True)
    with registry.use_registry(company, first_response=on):
        yield


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM incident_first_responses"))
            connection.execute(text("DELETE FROM incident"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text(
                    "DELETE FROM sync_state "
                    "WHERE source_name IN ('servicenow_feed', 'servicenow_schedule')"
                )
            )
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'first_response_sync'"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


class JournalInstance(PlanInstance):
    """The instance with only the journal on it (rows given), as the plan asks for it."""

    def __init__(self, rows: list[dict[str, Any]], **kwargs: Any) -> None:
        super().__init__({JOURNAL: rows}, **kwargs)


def ticket(
    factory: sessionmaker[Session],
    seed: str,
    *,
    impact: int | None = URGENT,
    opened: datetime = OPENED,
    caller: str | None = "Beth.Caller",
    caller_id: str | None = "5" * 32,
    answered_by_instance: datetime | None = None,
    updated: datetime = NOW,
) -> str:
    identity = sys_id(seed)
    attributes = {"caller_user_name": caller} if caller else {}
    with factory() as session, session.begin():
        session.add(
            Incident(
                sys_id=identity,
                number=f"INC{seed}".ljust(10, "0"),
                short_description="t",
                sys_updated_on=updated,
                opened_at=opened,
                impact=impact,
                caller_id=caller_id,
                u_first_response_at=answered_by_instance,
                attributes=attributes,
            )
        )
    return identity


def entry(
    seed: str,
    *,
    on: str,
    who: str | None,
    when: datetime,
    element: str = "comments",
    name: str = "incident",
) -> dict[str, Any]:
    return {
        "sys_id": sys_id(seed),
        "element_id": on,
        "element": element,
        "name": name,
        # The journal has one clock: its entries are written once, so there is no sys_updated_on
        # (and a condition on it is ignored by the instance - see tests/schema/plan_instance.py).
        "sys_created_on": stamp(when),
        "sys_created_by": who or "",
    }


def service(
    instance: PlanInstance,
    factory: sessionmaker[Session],
    *,
    limit: int = 100,
    retries: int = 2,
    now: datetime = NOW,
    slots: SlotBudget | None = None,
) -> FeedSyncService:
    client = ServiceNowClient(
        ServiceNowConfig(
            base_url="https://cloudvision-demo.invalid",
            username="u",
            password="p",
            max_retries=retries,
            retry_backoff_seconds=0.0,
        ),
        transport=httpx.MockTransport(instance),
        sleep=lambda _s: None,
    )
    return FeedSyncService(
        client,
        factory,
        feeds=(),
        plans=[UrgentJournalPlan()],
        limit=limit,
        clock=lambda: now,
        slot_budget=slots,
    )


def again() -> Any:
    from app.services.servicenow import access

    return access.synchronization(access.CONTEXT_SCHEDULED)


def answers(factory: sessionmaker[Session]) -> dict[str, IncidentFirstResponse]:
    with factory() as session:
        return {
            row.incident_sys_id: row
            for row in session.execute(select(IncidentFirstResponse)).scalars()
        }


def outcome(round_: FeedRunResult) -> Any:
    return next(table for table in round_.tables if table.table == JOURNAL)


def run_of(factory: sessionmaker[Session]) -> SyncRun:
    with factory() as session:
        return session.execute(
            select(SyncRun)
            .where(SyncRun.run_type == "first_response_sync")
            .order_by(SyncRun.id.desc())
            .limit(1)
        ).scalar_one()


class TestTheCohort:
    def test_only_urgent_tickets_still_waiting_for_an_answer_are_named(
        self, factory: sessionmaker[Session]
    ) -> None:
        waiting = ticket(factory, "a1")
        ticket(factory, "a2", impact=HIGH)
        ticket(factory, "a3", impact=None)
        ticket(factory, "a4", answered_by_instance=OPENED + timedelta(hours=1))
        ticket(factory, "a5", opened=NOW - timedelta(days=400))
        decided = ticket(factory, "a6")
        with factory() as session, session.begin():
            session.add(
                IncidentFirstResponse(
                    incident_sys_id=decided,
                    first_response_at=OPENED + timedelta(hours=2),
                    checked_at=NOW,
                    **first_response_evidence.verified_columns(),
                )
            )
        instance = PlanInstance({JOURNAL: []})

        round_ = service(instance, factory).run_round()

        assert outcome(round_).detail["cohort_size"] == 1
        [query] = instance.queries_for(JOURNAL)
        assert f"element_idIN{waiting}" in query
        for other in ("a2", "a3", "a4", "a5", "a6"):
            assert sys_id(other) not in query

    def test_a_ticket_looked_at_and_unanswered_is_asked_about_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        waiting = ticket(factory, "a1")
        with factory() as session, session.begin():
            session.add(IncidentFirstResponse(incident_sys_id=waiting, checked_at=OPENED))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1

    def test_no_waiting_ticket_means_no_request_at_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        ticket(factory, "a1", impact=HIGH)
        instance = PlanInstance({JOURNAL: []})

        round_ = service(instance, factory).run_round()

        assert instance.requests == [] and round_.requests == 0
        assert outcome(round_).succeeded and round_.status == "succeeded"

    def test_where_urgent_is_not_defined_nothing_is_asked(
        self, factory: sessionmaker[Session]
    ) -> None:
        """An instance whose Impact list has no Urgent: an Impact of 4 means nothing there."""
        ticket(factory, "a1", impact=URGENT)
        instance = PlanInstance({JOURNAL: []})
        base = registry.load_registry(profile=registry.PROFILE_PDI)
        impact = registry.ChoiceSet(
            name="incident_impact",
            values={"1": registry.ChoiceValue("1", "High", key="high", rank=2)},
        )
        without = registry.dataclasses.replace(
            base, choices={**base.choices, "incident_impact": impact}
        )

        with registry.use_registry(without):
            round_ = service(instance, factory).run_round()

        assert instance.requests == [] and outcome(round_).detail["cohort_size"] == 0

    def test_a_caller_whose_user_name_has_not_arrived_is_left_out_not_guessed(
        self, factory: sessionmaker[Session]
    ) -> None:
        ticket(factory, "a1", caller=None)
        no_caller = ticket(factory, "a2", caller=None, caller_id=None)
        instance = PlanInstance({JOURNAL: []})

        round_ = service(instance, factory).run_round()

        assert outcome(round_).detail["pending_caller"] == 1
        assert outcome(round_).detail["cohort_size"] == 1
        assert f"element_idIN{no_caller}" in instance.queries_for(JOURNAL)[0]

    def test_more_tickets_than_one_request_may_name_wait_for_the_next_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        for index in range(5):
            ticket(
                factory,
                f"b{index}",
                opened=OPENED + timedelta(minutes=index),
            )
        source = registry.get_registry().source("first_response")
        capped = dataclasses.replace(source, extra={**source.extra, "cohort_max_ids": 2})
        instance = PlanInstance({JOURNAL: []})

        with registry.use_registry(first_response=capped):
            round_ = service(instance, factory).run_round()

        assert outcome(round_).detail["cohort_size"] == 2
        assert outcome(round_).detail["deferred"] == 3
        assert instance.requests_for(JOURNAL) == 1  # never split into a second request
        newest_first = [sys_id("b4"), sys_id("b3")]
        assert f"element_idIN{','.join(newest_first)}" in instance.queries_for(JOURNAL)[0]

    def test_select_cohort_is_newest_first(self, factory: sessionmaker[Session]) -> None:
        older = ticket(factory, "a1", opened=OPENED)
        newer = ticket(factory, "a2", opened=OPENED + timedelta(hours=3))

        with factory() as session:
            cohort, counts = select_cohort(session, now=NOW, lookback_days=90, limit=10)

        assert [item.sys_id for item in cohort] == [newer, older]
        assert counts == {"pending_caller": 0, "deferred": 0}
        assert cohort[0].caller == "beth.caller"

    def test_every_waiting_ticket_gets_a_turn_when_more_wait_than_one_request_names(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Newest-first alone would name the same two tickets every hour, for ever."""
        waiting = [
            ticket(factory, f"b{index}", opened=OPENED + timedelta(minutes=index))
            for index in range(5)
        ]
        source = registry.get_registry().source("first_response")
        capped = dataclasses.replace(source, extra={**source.extra, "cohort_max_ids": 2})
        named: list[set[str]] = []

        for hour in range(3):
            instance = PlanInstance({JOURNAL: []})
            with registry.use_registry(first_response=capped), again():
                service(instance, factory, now=NOW + timedelta(hours=hour)).run_round()
            query = instance.queries_for(JOURNAL)[0]
            named.append({identity for identity in waiting if identity in query})

        # Only the tickets that need their journal read WHOLE are named: a ticket looked at in an
        # earlier round is covered by the window and costs no place in the address.
        assert [len(round_) for round_ in named] == [2, 2, 1]
        assert set().union(*named) == set(waiting)  # all five were named within three rounds
        assert named[0] == {waiting[4], waiting[3]}  # the first round still starts with the newest

    def test_a_ticket_never_looked_at_goes_before_one_looked_at_longest_ago(
        self, factory: sessionmaker[Session]
    ) -> None:
        looked_at = ticket(factory, "a1", opened=OPENED + timedelta(hours=9))
        never = ticket(factory, "a2", opened=OPENED)
        with factory() as session, session.begin():
            session.add(IncidentFirstResponse(incident_sys_id=looked_at, checked_at=OPENED))

        with factory() as session:
            cohort, _ = select_cohort(session, now=NOW, lookback_days=90, limit=10)

        assert [item.sys_id for item in cohort] == [never, looked_at]

    def test_a_stored_answer_that_cannot_be_counted_puts_the_ticket_back_in_the_cohort(
        self, factory: sessionmaker[Session]
    ) -> None:
        """No evidence, or another rule: nothing says it is right, so it is read again."""
        legacy = ticket(factory, "a1")
        other_rule = ticket(factory, "a2")
        counted = ticket(factory, "a3")
        with factory() as session, session.begin():
            session.add(
                IncidentFirstResponse(
                    incident_sys_id=legacy,
                    first_response_at=OPENED + timedelta(hours=1),
                    checked_at=NOW,
                )
            )
            session.add(
                IncidentFirstResponse(
                    incident_sys_id=other_rule,
                    first_response_at=OPENED + timedelta(hours=1),
                    checked_at=NOW,
                    **{**first_response_evidence.verified_columns(), "rule_version": "old-rule"},
                )
            )
            session.add(
                IncidentFirstResponse(
                    incident_sys_id=counted,
                    first_response_at=OPENED + timedelta(hours=1),
                    checked_at=NOW,
                    **first_response_evidence.verified_columns(),
                )
            )

        with factory() as session:
            cohort, _ = select_cohort(session, now=NOW, lookback_days=90, limit=10)

        assert {item.sys_id for item in cohort} == {legacy, other_rule}


class TestTheQuery:
    def test_one_get_names_the_tickets_and_carries_the_registry_scope(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        b = ticket(factory, "a2", opened=OPENED + timedelta(hours=1))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        assert instance.methods == {"GET"} and len(instance.requests) == 1
        query = instance.queries_for(JOURNAL)[0]
        parts = query.split("^")
        assert "name=incident" in parts and "element=comments" in parts
        assert f"element_idIN{b},{a}" in parts
        assert parts[-2:] == ["ORDERBYsys_created_on", "ORDERBYsys_id"]
        assert "^NQ" not in query  # one branch: the journal has no second clock

    def test_it_asks_only_for_the_columns_the_rule_needs(
        self, factory: sessionmaker[Session]
    ) -> None:
        ticket(factory, "a1")
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        assert instance.fields_asked(JOURNAL) == {
            "sys_id",
            "element_id",
            "sys_created_on",
            "sys_created_by",
        }
        # The text of the entry is never requested, so it cannot be stored or logged.
        assert "value" not in instance.fields_asked(JOURNAL)

    def test_the_wire_form_is_raw_not_display(self, factory: sessionmaker[Session]) -> None:
        ticket(factory, "a1")
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        assert instance.display_values(JOURNAL) == {"false"}

    def test_build_query_refuses_something_that_is_not_an_identity(self) -> None:
        source = registry.get_registry().source("first_response")

        with pytest.raises(ValueError):
            build_query(source, ["abc^name=other"])


def looked_at(factory: sessionmaker[Session], identity: str, when: datetime) -> None:
    """The journal of ``identity`` was read whole and trusted at ``when``; nobody had answered."""
    with factory() as session, session.begin():
        session.add(
            IncidentFirstResponse(
                incident_sys_id=identity,
                first_response_at=None,
                checked_at=when,
                **first_response_evidence.verified_columns(),
            )
        )


class TestOnlyWhatIsNewIsAskedFor:
    """The owner's rule, 2026-11-03: every table is read for what changed in the last hour and the
    overlap - the journal included. A ticket whose whole journal was read before is asked only for
    what was written since; a ticket never read is read whole, once."""

    OVERLAP = timedelta(seconds=300)

    def test_a_ticket_read_whole_before_is_asked_only_for_the_entries_since_its_look(
        self, factory: sessionmaker[Session]
    ) -> None:
        known = ticket(factory, "a1")
        looked_at(factory, known, NOW - timedelta(hours=1))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        lower = stamp(NOW - timedelta(hours=1) - self.OVERLAP)
        assert f"sys_created_on>={lower}" in query
        assert f"sys_created_on<={stamp(NOW)}" in query
        assert "sys_updated_on" not in query  # the journal has no such column
        assert "^NQ" not in query  # every ticket is of one kind: one branch
        assert query.split("^")[-2:] == ["ORDERBYsys_created_on", "ORDERBYsys_id"]

    def test_the_window_is_the_hour_and_the_overlap_when_the_last_look_was_an_hour_ago(
        self, factory: sessionmaker[Session]
    ) -> None:
        known = ticket(factory, "a1")
        looked_at(factory, known, NOW - timedelta(hours=1))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        bounds = [
            part.split("=", 1)[1].lstrip("=")
            for part in query.split("^")
            if part.startswith("sys_created_on")
        ]
        low = datetime.strptime(bounds[0], "%Y-%m-%d %H:%M:%S")
        high = datetime.strptime(bounds[1], "%Y-%m-%d %H:%M:%S")
        assert high - low == timedelta(hours=1) + self.OVERLAP

    def test_an_entry_from_before_the_look_is_not_sent_and_one_after_it_is_an_answer(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        looked_at(factory, a, NOW - timedelta(hours=1))
        rows = [
            # Before the look: seen then, and it was not an answer. The window leaves it out.
            entry("e1", on=a, who="agent.one", when=OPENED + timedelta(hours=1)),
            # After it: new.
            entry("e2", on=a, who="agent.two", when=NOW - timedelta(minutes=20)),
        ]
        instance = PlanInstance({JOURNAL: rows})

        round_ = service(instance, factory).run_round()

        found = answers(factory)[a]
        assert found.first_response_at == NOW - timedelta(minutes=20)
        assert found.responder == "agent.two"
        assert outcome(round_).received == 1  # only the entry of the window came back

    def test_a_ticket_never_read_is_read_whole_beside_the_ones_read_before(
        self, factory: sessionmaker[Session]
    ) -> None:
        known = ticket(factory, "a1")
        looked_at(factory, known, NOW - timedelta(hours=1))
        new = ticket(factory, "a2")
        rows = [
            entry("e1", on=known, who="agent.one", when=OPENED + timedelta(hours=1)),
            entry("e2", on=new, who="agent.one", when=OPENED + timedelta(hours=2)),
        ]
        instance = PlanInstance({JOURNAL: rows})

        round_ = service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        first, second = query.split("^NQ")
        # The known ticket is covered by the journal's own window, which names nobody; the new one
        # is
        # named (the only id in the address); both carry the registry scope.
        assert "sys_created_on>=" in first and "element_idIN" not in first and known not in first
        assert f"element_idIN{new}" in second and "sys_created_on>=" not in second
        for branch in (first, second):
            assert "name=incident" in branch and "element=comments" in branch
        # The new ticket's old entry is its answer; the known ticket's old entry stayed home.
        assert new in answers(factory) and answers(factory)[new].first_response_at is not None
        assert answers(factory)[known].first_response_at is None
        assert outcome(round_).detail["read_whole"] == 1
        assert outcome(round_).detail["read_since"] == 1
        assert instance.requests_for(JOURNAL) == 1

    def test_tickets_read_before_are_named_nowhere_and_are_not_limited_by_the_cohort_cap(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The owner's rule, 2026-11-06: no list of every ticket there is in the address."""
        kept = [ticket(factory, f"c{index}") for index in range(5)]
        for identity in kept:
            looked_at(factory, identity, NOW - timedelta(hours=1))
        source = registry.get_registry().source("first_response")
        capped = dataclasses.replace(source, extra={**source.extra, "cohort_max_ids": 1})
        instance = PlanInstance({JOURNAL: []})

        with registry.use_registry(first_response=capped):
            round_ = service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        assert all(identity not in query for identity in kept) and "element_idIN" not in query
        assert outcome(round_).detail["cohort_size"] == 5
        assert outcome(round_).detail["deferred"] == 0
        assert set(answers(factory)) == set(kept)  # every one of them was looked at

    def test_a_comment_on_a_ticket_read_before_is_found_by_the_window_alone(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        looked_at(factory, a, NOW - timedelta(hours=1))
        other = sys_id("zz")  # a ticket of the journal that is not in the cohort
        rows = [
            entry("e1", on=a, who="agent.two", when=NOW - timedelta(minutes=10)),
            entry("e2", on=other, who="agent.nine", when=NOW - timedelta(minutes=5)),
        ]
        instance = PlanInstance({JOURNAL: rows})

        service(instance, factory).run_round()

        assert answers(factory)[a].first_response_at == NOW - timedelta(minutes=10)
        assert other not in answers(factory)  # the journal's other tickets are not stored

    def test_a_look_older_than_the_window_may_reach_is_read_whole_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        stale = ticket(factory, "a1")
        looked_at(factory, stale, NOW - timedelta(hours=100))
        fresh = ticket(factory, "a2")
        looked_at(factory, fresh, NOW - timedelta(hours=1))
        instance = PlanInstance({JOURNAL: []})

        round_ = service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        window, whole = query.split("^NQ")
        # The window reaches back only as far as the fresh look - not a hundred hours for everybody.
        assert f"sys_created_on>={stamp(NOW - timedelta(hours=1) - self.OVERLAP)}" in window
        assert f"element_idIN{stale}" in whole and fresh not in query
        assert outcome(round_).detail["read_whole"] == 1

    def test_the_floor_is_the_oldest_look_of_the_tickets_read_before(
        self, factory: sessionmaker[Session]
    ) -> None:
        recent = ticket(factory, "a1")
        looked_at(factory, recent, NOW - timedelta(minutes=70))
        oldest = ticket(factory, "a2")
        looked_at(factory, oldest, NOW - timedelta(hours=5))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        assert f"sys_created_on>={stamp(NOW - timedelta(hours=5) - self.OVERLAP)}" in query
        assert instance.requests_for(JOURNAL) == 1

    def test_a_look_that_cannot_be_vouched_for_is_a_ticket_read_whole(
        self, factory: sessionmaker[Session]
    ) -> None:
        old_rule = ticket(factory, "a1")
        with factory() as session, session.begin():
            session.add(IncidentFirstResponse(incident_sys_id=old_rule, checked_at=NOW))
        instance = PlanInstance({JOURNAL: []})

        service(instance, factory).run_round()

        [query] = instance.queries_for(JOURNAL)
        assert "sys_created_on>=" not in query and "sys_created_on<=" not in query

    def test_the_run_records_the_window_it_asked_for(self, factory: sessionmaker[Session]) -> None:
        known = ticket(factory, "a1")
        looked_at(factory, known, NOW - timedelta(hours=1))

        service(PlanInstance({JOURNAL: []}), factory).run_round()

        run = run_of(factory)
        assert run.watermark_from == NOW - timedelta(hours=1) - self.OVERLAP
        assert run.watermark_to == NOW

    def test_a_look_dated_after_the_round_is_not_a_floor_above_the_ceiling(self) -> None:
        source = registry.get_registry().source("first_response")
        future = CohortTicket(
            sys_id=sys_id("a1"),
            opened_at=OPENED,
            caller=None,
            checked_through=NOW + timedelta(hours=2),
        )

        query, floor = build_cohort_query(source, [future], overlap=self.OVERLAP, window_to=NOW)

        assert floor == NOW  # never after the upper bound: the wire rules would refuse the request
        assert f"sys_created_on>={stamp(NOW)}^sys_created_on<={stamp(NOW)}" in query


class TestTheJournalWaitsWhenNothingMoved:
    """2026-11-07: a customer-visible comment is a field of its ticket, so writing one moves the
    ticket's own ``sys_updated_on`` - which the incident mirror has already read. When no ticket
    of the cohort moved since its look, there is nothing the journal could hold, and the request
    is not sent. Waiting only: the position (the ticket's look) stays, and the next request
    asks for everything since the oldest look."""

    OVERLAP = timedelta(seconds=300)

    def quiet_ticket(self, factory: sessionmaker[Session], seed: str = "a1") -> str:
        """A ticket looked at an hour ago whose mirror row has not moved since."""
        identity = ticket(factory, seed, updated=NOW - timedelta(hours=3))
        looked_at(factory, identity, NOW - timedelta(hours=1))
        return identity

    def test_no_ticket_touched_means_no_request_and_no_run(
        self, factory: sessionmaker[Session]
    ) -> None:
        identity = self.quiet_ticket(factory)
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 0
        result = outcome(round_)
        assert (result.status, result.blockage) == ("skipped", QUIET_DEPENDENT)
        assert result.run_id is None and result.requests == 0
        assert result.detail["decision"] == "quiet"
        # The look did not move: the next request asks from it.
        assert answers(factory)[identity].checked_at == NOW - timedelta(hours=1)

    def test_a_skipped_hour_is_not_a_failure_of_the_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.quiet_ticket(factory)

        round_ = service(JournalInstance([]), factory).run_round()

        assert outcome(round_) in round_.waiting  # like a slot already claimed: nothing to ask
        assert outcome(round_) not in round_.blocked
        assert round_.resolve_status() not in ("failed", "partial")

    def test_a_ticket_touched_since_its_look_sends_the_request(
        self, factory: sessionmaker[Session]
    ) -> None:
        identity = ticket(factory, "a1", updated=NOW - timedelta(minutes=10))
        looked_at(factory, identity, NOW - timedelta(hours=1))
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert outcome(round_).detail["decision"] == "parent_moved"

    def test_one_touched_ticket_among_quiet_ones_sends_one_request_for_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.quiet_ticket(factory, "a1")
        self.quiet_ticket(factory, "a2")
        moved = ticket(factory, "a3", updated=NOW - timedelta(minutes=5))
        looked_at(factory, moved, NOW - timedelta(hours=1))
        instance = JournalInstance([])

        service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert set(answers(factory)) == {sys_id("a1"), sys_id("a2"), moved}  # all looked at

    def test_a_ticket_owed_its_whole_journal_sends_the_request(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.quiet_ticket(factory)
        new = ticket(factory, "a9", updated=NOW - timedelta(hours=3))  # never read
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert outcome(round_).detail["decision"] == "never_read"
        assert new in answers(factory)

    def test_no_age_of_the_look_sends_the_request_while_no_ticket_moved(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The owner's rule has no longest age: a quiet parent holds the journal back (within the
        journal's own window of 48 hours, past which a ticket is read whole again)."""
        identity = ticket(factory, "a1", updated=NOW - timedelta(days=40))
        looked_at(factory, identity, NOW - timedelta(hours=40))
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 0
        assert outcome(round_).detail["decision"] == "quiet"

    def test_a_request_that_failed_last_time_is_sent_again_whatever_the_tickets_say(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.quiet_ticket(factory)
        with factory() as session, session.begin():
            session.add(
                SyncRun(
                    source_name="servicenow",
                    source_table=JOURNAL,
                    run_type="first_response_sync",
                    status="failed",
                    started_at=NOW - timedelta(hours=1),
                )
            )
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert outcome(round_).detail["decision"] == "retry"

    def test_a_request_that_succeeded_last_time_does_not_ask_for_a_retry(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.quiet_ticket(factory)
        with factory() as session, session.begin():
            session.add(
                SyncRun(
                    source_name="servicenow",
                    source_table=JOURNAL,
                    run_type="first_response_sync",
                    status="succeeded",
                    started_at=NOW - timedelta(hours=1),
                )
            )
        instance = JournalInstance([])

        service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 0

    def test_the_switch_off_asks_every_hour_as_before(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import Settings
        from app.services.sync import first_response_plan

        self.quiet_ticket(factory)
        monkeypatch.setattr(
            first_response_plan, "get_settings", lambda: Settings(dependent_quiet_enabled=False)
        )
        instance = JournalInstance([])

        round_ = service(instance, factory).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert outcome(round_).detail["decision"] == "off"

    def test_after_a_skipped_hour_the_next_request_takes_everything_since_the_oldest_look(
        self, factory: sessionmaker[Session]
    ) -> None:
        identity = self.quiet_ticket(factory)
        first = JournalInstance([])
        service(first, factory).run_round()
        assert first.requests_for(JOURNAL) == 0

        # During that hour a supporter answers; the ticket moves with the comment.
        answered_at = NOW + timedelta(minutes=20)
        with factory() as session, session.begin():
            session.get(Incident, identity).sys_updated_on = answered_at  # type: ignore[union-attr]
        later = NOW + timedelta(hours=1)
        second = JournalInstance([entry("e1", on=identity, who="Dana.Agent", when=answered_at)])

        service(second, factory, now=later).run_round()

        [query] = second.queries_for(JOURNAL)
        # The window reaches back to the look of the hour before - the position that stayed.
        assert f"sys_created_on>={stamp(NOW - timedelta(hours=1) - self.OVERLAP)}" in query
        assert answers(factory)[identity].first_response_at == answered_at
        assert answers(factory)[identity].responder == "Dana.Agent"

    def test_a_comment_that_moves_its_ticket_is_never_missed_by_waiting(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Hour after hour of quiet, then one comment: the ticket moves and the request is sent."""
        identity = self.quiet_ticket(factory)
        for hours in (0, 1, 2):
            instance = JournalInstance([])
            service(instance, factory, now=NOW + timedelta(hours=hours)).run_round()
            assert instance.requests_for(JOURNAL) == 0 if hours < 2 else True
        with factory() as session, session.begin():
            session.get(Incident, identity).sys_updated_on = NOW + timedelta(hours=2, minutes=5)  # type: ignore[union-attr]
        written = NOW + timedelta(hours=2, minutes=4)
        instance = JournalInstance([entry("e2", on=identity, who="Eli.Agent", when=written)])

        service(instance, factory, now=NOW + timedelta(hours=3)).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert answers(factory)[identity].first_response_at == written


class TestTheJournalHasOneClock:
    """2026-11-07: ``sys_journal_field`` has no ``sys_updated_on``. The instance does not refuse a
    condition on a column the table lacks - it ignores it - so a window written on that column
    returned the whole journal of every incident, every hour (58 of 58 entries on the demonstration
    instance with ``sys_updated_on>=2099-01-01``). The window is on ``sys_created_on``."""

    OVERLAP = timedelta(seconds=300)

    def test_the_mock_ignores_a_condition_on_a_column_the_journal_lacks(self) -> None:
        row = entry("e1", on=sys_id("a1"), who="agent.one", when=OPENED)
        columns = REAL_COLUMNS[JOURNAL]

        assert "sys_updated_on" not in row and "sys_updated_on" not in columns
        # What the instance does with the wrong clock: the row comes back whatever the bound says.
        assert matches(row, f"sys_updated_on>={stamp(NOW)}", columns) is True
        # And with the right one: the bound applies.
        assert matches(row, f"sys_created_on>={stamp(NOW)}", columns) is False

    def test_no_branch_of_the_query_is_written_on_sys_updated_on(self) -> None:
        source = registry.get_registry().source("first_response")
        known = CohortTicket(
            sys_id=sys_id("a1"),
            opened_at=OPENED,
            caller=None,
            checked_through=NOW - timedelta(hours=1),
        )
        new = CohortTicket(sys_id=sys_id("a2"), opened_at=OPENED, caller=None)

        for cohort in ([known], [new], [known, new]):
            query, _ = build_cohort_query(source, cohort, overlap=self.OVERLAP, window_to=NOW)
            assert "sys_updated_on" not in query

    def test_the_instance_sends_back_the_entries_of_the_window_and_not_the_whole_journal(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        looked_at(factory, a, NOW - timedelta(hours=1))
        history = [
            entry(f"o{n}", on=sys_id(f"t{n}"), who="agent.one", when=OPENED + timedelta(minutes=n))
            for n in range(40)
        ]
        written_now = entry("n1", on=a, who="agent.two", when=NOW - timedelta(minutes=10))
        instance = PlanInstance({JOURNAL: [*history, written_now]})

        round_ = service(instance, factory).run_round()

        assert outcome(round_).received == 1  # one entry, not forty-one
        assert answers(factory)[a].first_response_at == NOW - timedelta(minutes=10)


class TestWhatCountsAsAnAnswer:
    def run(
        self,
        factory: sessionmaker[Session],
        rows: list[dict[str, Any]],
        **kwargs: Any,
    ) -> FeedRunResult:
        return service(PlanInstance({JOURNAL: rows}), factory, **kwargs).run_round()

    def test_the_first_entry_by_someone_other_than_the_caller(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        rows = [
            entry("e1", on=a, who="Beth.Caller", when=OPENED + timedelta(minutes=5)),
            entry("e2", on=a, who="Dana.Agent", when=OPENED + timedelta(minutes=30)),
            entry("e3", on=a, who="Eli.Agent", when=OPENED + timedelta(minutes=40)),
        ]

        round_ = self.run(factory, rows)

        row = answers(factory)[a]
        assert row.first_response_at == OPENED + timedelta(minutes=30)
        assert row.responder == "Dana.Agent"
        assert row.source_journal_id == sys_id("e2")
        assert outcome(round_).detail["answered"] == 1

    def test_the_caller_is_compared_without_regard_to_case_or_spaces(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1", caller="  BETH.caller ")
        rows = [entry("e1", on=a, who="beth.CALLER", when=OPENED + timedelta(minutes=5))]

        self.run(factory, rows)

        assert answers(factory)[a].first_response_at is None

    def test_automation_is_not_a_person_answering(self, factory: sessionmaker[Session]) -> None:
        a = ticket(factory, "a1")
        rows = [
            entry("e1", on=a, who="system", when=OPENED + timedelta(minutes=1)),
            entry("e2", on=a, who="Guest", when=OPENED + timedelta(minutes=2)),
            entry("e3", on=a, who="Dana.Agent", when=OPENED + timedelta(minutes=9)),
        ]

        self.run(factory, rows)

        assert answers(factory)[a].first_response_at == OPENED + timedelta(minutes=9)

    def test_an_entry_with_no_author_cannot_be_told_from_the_callers_and_is_skipped(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        rows = [
            entry("e1", on=a, who=None, when=OPENED + timedelta(minutes=1)),
            entry("e2", on=a, who="Dana.Agent", when=OPENED + timedelta(minutes=9)),
        ]

        self.run(factory, rows)

        assert answers(factory)[a].first_response_at == OPENED + timedelta(minutes=9)

    def test_an_entry_before_the_ticket_opened_is_not_an_answer_to_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        rows = [entry("e1", on=a, who="Dana.Agent", when=OPENED - timedelta(minutes=5))]

        self.run(factory, rows)

        assert answers(factory)[a].first_response_at is None

    def test_a_ticket_nobody_answered_is_recorded_as_looked_at_not_as_answered(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")

        round_ = self.run(factory, [])

        row = answers(factory)[a]
        assert row.first_response_at is None and row.responder is None
        assert row.checked_at == NOW and row.coverage == "covered" and row.cohort == COHORT
        assert row.rule_version == "first-response-urgent-v1"
        assert row.evidence_level == "journal_comments_by_other_than_caller"
        assert outcome(round_).detail["unanswered"] == 1

    def test_the_creation_time_is_never_a_response(self, factory: sessionmaker[Session]) -> None:
        a = ticket(factory, "a1")

        self.run(factory, [])

        assert answers(factory)[a].first_response_at != OPENED

    def test_another_tickets_entries_are_not_this_ones(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        b = ticket(factory, "a2")
        rows = [entry("e1", on=b, who="Dana.Agent", when=OPENED + timedelta(minutes=5))]

        self.run(factory, rows)

        held = answers(factory)
        assert held[a].first_response_at is None and held[b].first_response_at is not None

    def test_an_entry_of_a_ticket_that_was_not_asked_about_is_ignored(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        stranger = sys_id("9")

        class Chatty(PlanInstance):
            def _select(self, table: str, query: str) -> list[dict[str, Any]]:
                return list(self.corpus.get(table, []))

        rows = [entry("e1", on=stranger, who="Dana.Agent", when=OPENED + timedelta(minutes=5))]
        service(Chatty({JOURNAL: rows}), factory).run_round()

        assert set(answers(factory)) == {a}

    def test_a_ticket_with_no_caller_has_nobody_to_exclude(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1", caller=None, caller_id=None)
        rows = [entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(minutes=5))]

        self.run(factory, rows)

        assert answers(factory)[a].responder == "Dana.Agent"

    def test_first_answers_is_a_pure_function_of_the_cohort_and_the_entries(self) -> None:
        ticket_id = sys_id("a")
        cohort = [CohortTicket(sys_id=ticket_id, opened_at=OPENED, caller="beth")]
        rows = [
            entry("e2", on=ticket_id, who="Dana", when=OPENED + timedelta(minutes=9)),
            entry("e1", on=ticket_id, who="Beth", when=OPENED + timedelta(minutes=1)),
        ]

        found = first_answers(cohort, rows, excluded_authors=frozenset({"system"}))

        assert found[ticket_id].author == "Dana" and found[ticket_id].entry_id == sys_id("e2")

    def test_two_entries_in_one_second_are_told_apart_by_identity_not_by_chance(self) -> None:
        ticket_id = sys_id("a")
        cohort = [CohortTicket(sys_id=ticket_id, opened_at=OPENED, caller=None)]
        same = OPENED + timedelta(minutes=9)
        rows = [
            entry("f2", on=ticket_id, who="Eli", when=same),
            entry("f1", on=ticket_id, who="Dana", when=same),
        ]

        found = first_answers(cohort, rows, excluded_authors=frozenset())

        assert found[ticket_id].entry_id == sys_id("f1")


class TestWhatIsKept:
    def test_a_recorded_answer_is_never_replaced_by_nobody_answered(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        answer = OPENED + timedelta(minutes=9)
        service(
            PlanInstance({JOURNAL: [entry("e1", on=a, who="Dana.Agent", when=answer)]}), factory
        ).run_round()
        # A ticket with a recorded answer is not in the cohort any more. Commit a read that says
        # "nobody answered" for it anyway: the write itself must refuse to take the answer back.
        context = RoundContext(
            client=None,  # type: ignore[arg-type]
            session_factory=factory,
            limit=10,
            window_to=NOW,
            skew=timedelta(seconds=1),
            overlap=timedelta(seconds=0),
            clock=lambda: NOW + timedelta(hours=1),
        )
        result = PlanTableResult(JOURNAL)
        result.run_id = open_run(
            factory,
            run_type="first_response_sync",
            table=JOURNAL,
            window_from=None,
            window_to=NOW,
            metadata={},
        )
        cohort = [CohortTicket(sys_id=a, opened_at=OPENED, caller="beth.caller")]

        UrgentJournalPlan()._commit(
            context, result, registry.get_registry().source("first_response"), cohort, {}
        )

        held = answers(factory)[a]
        assert held.first_response_at == answer and held.responder == "Dana.Agent"

    def test_a_result_read_now_replaces_one_made_without_evidence_whatever_it_found(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The old one was never counted: what the current rule finds, even nothing, replaces it."""
        a = ticket(factory, "a1")
        with factory() as session, session.begin():
            session.add(
                IncidentFirstResponse(
                    incident_sys_id=a,
                    first_response_at=OPENED + timedelta(hours=1),
                    responder="Somebody",
                    checked_at=OPENED,
                )
            )

        service(PlanInstance({JOURNAL: []}), factory).run_round()

        held = answers(factory)[a]
        assert held.first_response_at is None  # the current rule found nobody
        assert held.evidence_level == first_response_evidence.verified_columns()["evidence_level"]
        assert held.coverage == "covered"

    def test_a_result_read_now_carries_what_it_rests_on(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        row = [entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(hours=1))]

        service(PlanInstance({JOURNAL: row}), factory).run_round()

        held = answers(factory)[a]
        wanted = first_response_evidence.verified_columns()
        assert (held.evidence_level, held.rule_version, held.coverage) == (
            wanted["evidence_level"],
            wanted["rule_version"],
            wanted["coverage"],
        )

    def test_an_answer_found_later_completes_a_ticket_recorded_as_unanswered(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        service(PlanInstance({JOURNAL: []}), factory).run_round()
        assert answers(factory)[a].first_response_at is None
        # Written after the first look: that is what the second round's window is for.
        later = [entry("e1", on=a, who="Dana.Agent", when=NOW + timedelta(minutes=30))]

        with again():
            service(
                PlanInstance({JOURNAL: later}), factory, now=NOW + timedelta(hours=1)
            ).run_round()

        assert answers(factory)[a].first_response_at == NOW + timedelta(minutes=30)

    def test_an_entry_committed_late_inside_the_overlap_is_still_found(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        service(PlanInstance({JOURNAL: []}), factory).run_round()
        # Stamped two minutes before the first look but only visible after it: the overlap exists
        # for exactly this, and five minutes of it cover it.
        late = [entry("e1", on=a, who="Dana.Agent", when=NOW - timedelta(minutes=2))]

        with again():
            service(
                PlanInstance({JOURNAL: late}), factory, now=NOW + timedelta(hours=1)
            ).run_round()

        assert answers(factory)[a].first_response_at == NOW - timedelta(minutes=2)

    def test_an_answered_ticket_leaves_the_cohort_and_is_not_asked_about_again(
        self, factory: sessionmaker[Session]
    ) -> None:
        a = ticket(factory, "a1")
        rows = [entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(hours=1))]
        service(PlanInstance({JOURNAL: rows}), factory).run_round()
        instance = PlanInstance({JOURNAL: rows})

        with again():
            round_ = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        assert instance.requests == [] and round_.requests == 0

    def test_the_journal_text_is_not_kept_anywhere(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        a = ticket(factory, "a1")
        row = entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(hours=1))
        row["value"] = "TOP-SECRET customer words"

        service(PlanInstance({JOURNAL: [row]}), factory).run_round()

        with schema_engine.connect() as connection:
            dump = connection.execute(
                text(
                    "SELECT coalesce((SELECT string_agg(t::text, ' ') "
                    "FROM incident_first_responses t), '') || ' ' || "
                    "coalesce((SELECT string_agg(r.metadata::text, ' ') FROM sync_runs r "
                    "WHERE r.run_type = 'first_response_sync'), '')"
                )
            ).scalar_one()
        assert "Dana.Agent" in dump  # the dump does hold the result ...
        assert "TOP-SECRET" not in dump  # ... and not the words of the entry

    def test_no_table_holds_the_journal(self, schema_engine: Engine) -> None:
        with schema_engine.connect() as connection:
            tables = connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            ).scalars()
            names = set(tables)
        assert "sys_journal_field" not in names and "journal_entries" not in names
        assert not [name for name in names if "journal" in name]


class TestWhatItRefuses:
    def waiting(self, factory: sessionmaker[Session], count: int = 3) -> list[str]:
        return [
            ticket(factory, f"c{index}", opened=OPENED + timedelta(minutes=index))
            for index in range(count)
        ]

    def test_an_answer_that_fills_the_limit_is_blocked_and_nothing_is_written(
        self, factory: sessionmaker[Session]
    ) -> None:
        tickets = self.waiting(factory)
        rows = [
            entry(f"e{index}", on=tickets[0], who="Dana.Agent", when=OPENED + timedelta(hours=1))
            for index in range(4)
        ]
        instance = PlanInstance({JOURNAL: rows})

        round_ = service(instance, factory, limit=4).run_round()

        assert outcome(round_).blockage == BLOCKED_CAPACITY
        assert answers(factory) == {}
        assert instance.requests_for(JOURNAL) == 1

    def test_a_short_answer_the_instance_counts_as_larger_is_blocked_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.waiting(factory)
        instance = PlanInstance({JOURNAL: []}, claim=900)

        round_ = service(instance, factory).run_round()

        assert outcome(round_).blockage == BLOCKED_CAPACITY and answers(factory) == {}

    @pytest.mark.parametrize(
        "missing", ["sys_id", "element_id", "sys_created_on", "sys_created_by"]
    )
    def test_an_answer_without_a_key_that_was_asked_for_writes_nothing(
        self, factory: sessionmaker[Session], missing: str
    ) -> None:
        a = self.waiting(factory, 1)[0]
        row = entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(hours=1))
        row.pop(missing)

        class Unfiltered(PlanInstance):
            def _select(self, table: str, query: str) -> list[dict[str, Any]]:
                return list(self.corpus.get(table, []))

        round_ = service(Unfiltered({JOURNAL: [row]}), factory).run_round()

        assert outcome(round_).blockage == CAPABILITY_MISSING
        assert answers(factory) == {}

    def test_a_server_error_is_not_retried_and_nothing_is_written(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.waiting(factory)
        instance = PlanInstance({JOURNAL: []})
        instance.fail_on[(JOURNAL, 0)] = 503

        round_ = service(instance, factory, retries=3).run_round()

        assert instance.requests_for(JOURNAL) == 1
        assert outcome(round_).reason == feeds.REASON_UNAVAILABLE and answers(factory) == {}

    def test_a_database_failure_while_writing_leaves_nothing(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from sqlalchemy.exc import OperationalError

        from app.services.sync import first_response_plan

        self.waiting(factory)

        def explode(*args: Any, **kwargs: Any) -> Any:
            raise OperationalError("write", {}, Exception("connection lost"))

        monkeypatch.setattr(first_response_plan, "finish_in_session", explode)

        round_ = service(PlanInstance({JOURNAL: []}), factory).run_round()

        assert outcome(round_).status == "failed"
        assert answers(factory) == {}

    def test_a_plan_the_registry_switches_off_asks_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.waiting(factory)
        instance = PlanInstance({JOURNAL: []})
        off = dataclasses.replace(registry.get_registry().source("first_response"), enabled=False)

        with registry.use_registry(first_response=off):
            round_ = service(instance, factory).run_round()

        assert instance.requests == [] and outcome(round_).blockage == DISABLED


class TestTheRunRecordAndTheSlot:
    def test_a_round_is_provable_from_its_record(self, factory: sessionmaker[Session]) -> None:
        a = ticket(factory, "a1")
        ticket(factory, "a2")
        rows = [entry("e1", on=a, who="Dana.Agent", when=OPENED + timedelta(minutes=5))]

        service(PlanInstance({JOURNAL: rows}), factory).run_round()

        run = run_of(factory)
        assert run.status == "succeeded" and run.run_type == "first_response_sync"
        assert run.extra["http_requests"] == 1 and run.extra["records_received"] == 1
        assert run.extra["answered"] == 1 and run.extra["unanswered"] == 1
        assert run.extra["cohort"] == COHORT and run.extra["cohort_size"] == 2
        assert run.extra["rule_version"] == "first-response-urgent-v1"
        assert a not in str(run.extra)  # identities are masked in the recorded shape

    def test_the_request_is_claimed_once_per_slot(self, factory: sessionmaker[Session]) -> None:
        ticket(factory, "a1")
        slots = SlotBudget(factory, interval_seconds=3600, clock=lambda: NOW)
        first = PlanInstance({JOURNAL: []})
        service(first, factory, slots=slots).run_round()
        second = PlanInstance({JOURNAL: []})

        with again():
            round_ = service(
                second, factory, now=NOW + timedelta(minutes=15), slots=slots
            ).run_round()

        assert first.requests_for(JOURNAL) == 1 and second.requests == []
        assert outcome(round_).blockage == SLOT_CLAIMED
        with factory() as session:
            [claim] = session.execute(select(ServiceNowRequestClaim)).scalars()
        assert claim.source_table == JOURNAL and claim.state == CLAIM_COMPLETED

    def test_a_round_with_nothing_owed_does_not_spend_the_slot(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = SlotBudget(factory, interval_seconds=3600, clock=lambda: NOW)
        service(PlanInstance({JOURNAL: []}), factory, slots=slots).run_round()

        with factory() as session:
            assert session.execute(select(ServiceNowRequestClaim)).first() is None
