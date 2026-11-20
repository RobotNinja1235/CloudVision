"""The narrow ``sys_user`` plan: the people the records name, one request, a clock of their own.

Real PostgreSQL and a mock instance counted at the HTTP transport. What is asserted is what the
owner asked for (spec chapter 16):

* a user the records name is asked for **by identity**, in the round's one request, and nobody is
  asked for who is not named; with nobody named there is **no request at all**;
* a user new to the database is resolved even when their own edit is years old; a known one is
  refreshed since their last check, and a user who did not change is still confirmed;
* a name and a phone are kept as the source sent them (a string, a leading zero or ``+`` intact);
  a phone cleared at the source clears it; a phone the answer did not carry leaves the stored one;
* an identity the instance did not return is kept as ``not_found`` and is not asked for every hour;
* more users than one request names: the ones checked longest ago go first, never a second request;
* a cut-off answer, or one that lacks a key that was asked for, writes nothing.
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

from app.models.servicenow import Incident, RequestItem
from app.models.servicenow_plans import (
    PHONE_EMPTY,
    PHONE_KNOWN,
    PHONE_UNKNOWN,
    USER_NOT_FOUND,
    USER_RESOLVED,
    ServiceNowUser,
)
from app.models.sync import SyncRun
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.registry import get_registry, use_registry
from app.services.sync import user_contacts_plan as plan_module
from app.services.sync.feeds import FeedRunResult, FeedSyncService
from app.services.sync.plan_support import BLOCKED_CAPACITY, CAPABILITY_MISSING
from app.services.sync.user_contacts_plan import NOTHING_TO_RESOLVE, UserContactsPlan
from tests.schema.plan_instance import PlanInstance

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 15, 12, 30, tzinfo=UTC)
TABLE = "sys_user"
OVERLAP = 300


def uid(seed: str) -> str:
    return (seed * 32)[:32]


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def person(
    seed: str,
    *,
    name: str | None = None,
    phone: str | None = "0501234567",
    updated: datetime = NOW - timedelta(days=400),
    omit_phone: bool = False,
) -> dict[str, Any]:
    """One ``sys_user`` row, as the narrow read returns it."""
    row: dict[str, Any] = {
        "sys_id": uid(seed),
        "name": name or f"User {seed}",
        "sys_updated_on": stamp(updated),
    }
    if not omit_phone:
        row["mobile_phone"] = phone if phone is not None else ""
    return row


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_users"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("TRUNCATE incident, sc_req_item RESTART IDENTITY CASCADE"))
            connection.execute(
                text(
                    "DELETE FROM activity_child_rows "
                    "WHERE source_table = 'u_list_activity_promotions'"
                )
            )
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'user_contacts_sync'"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'")
            )

    empty()
    yield
    empty()


@pytest.fixture(autouse=True)
def _the_people_plan_is_on() -> Iterator[None]:
    """The registry has switched the people plan off (2026-11-06); what is pinned here is the plan
    itself, so it is switched on for these tests."""
    source = dataclasses.replace(get_registry().source("sys_user"), enabled=True)
    with use_registry(sys_user=source):
        yield


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def config() -> ServiceNowConfig:
    return ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=0,
        retry_backoff_seconds=0.0,
    )


def service(
    instance: PlanInstance,
    factory: sessionmaker[Session],
    *,
    now: datetime = NOW,
    limit: int = 100,
) -> FeedSyncService:
    client = ServiceNowClient(
        config(), transport=httpx.MockTransport(instance), sleep=lambda _s: None
    )
    return FeedSyncService(
        client,
        factory,
        feeds=(),
        plans=[UserContactsPlan()],
        limit=limit,
        clock=lambda: now,
        overlap_seconds=OVERLAP,
    )


def outcome(round_: FeedRunResult) -> Any:
    return next(table for table in round_.tables if table.table == TABLE)


def names(factory: sessionmaker[Session], *ids: str) -> None:
    """The local records name these users (an incident's callers)."""
    with factory() as session, session.begin():
        for index, user in enumerate(ids):
            session.add(
                Incident(
                    sys_id=f"{index:032x}",
                    number=f"INC{index:07d}",
                    caller_id=user,
                    sys_updated_on=NOW,
                    opened_at=NOW,
                )
            )


def stored(factory: sessionmaker[Session]) -> dict[str, ServiceNowUser]:
    with factory() as session:
        return {row.sys_id: row for row in session.execute(select(ServiceNowUser)).scalars()}


def known(
    factory: sessionmaker[Session],
    seed: str,
    *,
    checked: datetime,
    phone: str | None = "0500000000",
    phone_state: str = PHONE_KNOWN,
    updated: datetime | None = None,
    resolution: str = USER_RESOLVED,
) -> None:
    with factory() as session, session.begin():
        session.add(
            ServiceNowUser(
                sys_id=uid(seed),
                name=f"Held {seed}",
                mobile_phone=phone,
                resolution=resolution,
                phone_state=phone_state,
                source_updated_at=updated or checked - timedelta(days=30),
                checked_through=checked,
            )
        )


class TestWhoIsAskedFor:
    def test_nobody_named_means_no_request_and_no_slot_spent(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance = PlanInstance({TABLE: [person("a")]})

        round_ = service(instance, factory).run_round()

        assert len(instance.requests) == 0
        assert outcome(round_).blockage == NOTHING_TO_RESOLVE
        with factory() as session:
            claims = session.execute(text("SELECT count(*) FROM servicenow_request_claims"))
            assert claims.scalar_one() == 0

    def test_the_named_user_is_asked_for_by_identity_and_nobody_else(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"))
        instance = PlanInstance({TABLE: [person("a"), person("b")]})

        service(instance, factory).run_round()

        query = instance.queries_for(TABLE)[0]
        assert query.startswith(f"sys_idIN{uid('a')}") and uid("b") not in query
        assert set(stored(factory)) == {uid("a")}

    def test_it_is_one_get_to_one_table_with_exactly_the_four_fields(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"), uid("b"), uid("c"))
        instance = PlanInstance({TABLE: [person("a"), person("b"), person("c")]})

        round_ = service(instance, factory).run_round()

        assert round_.status == "succeeded"
        assert len(instance.requests) == 1 and instance.methods == {"GET"}
        assert instance.fields_asked(TABLE) == {"sys_id", "name", "mobile_phone", "sys_updated_on"}

    def test_every_place_a_person_is_named_counts(self, factory: sessionmaker[Session]) -> None:
        with factory() as session, session.begin():
            session.add(
                Incident(sys_id="1" * 32, number="INC1", caller_id=uid("a"), sys_updated_on=NOW)
            )
            session.add(
                RequestItem(
                    sys_id="2" * 32, number="RITM1", requested_for=uid("b"), sys_updated_on=NOW
                )
            )
            session.add(
                RequestItem(
                    sys_id="3" * 32,
                    number="RITM2",
                    sys_updated_on=NOW,
                    attributes={"requester_id": {"value": uid("c"), "label": "C"}},
                )
            )
            # A participant is named by text, not by a user (the table has no `u_user` since
            # 2026-11-07): a row stored before that is no place a person is named.
            session.execute(
                text(
                    "INSERT INTO activity_child_rows (source_table, sys_id, section_key, "
                    "activity_sys_id, \"values\") VALUES ('u_list_activity_promotions', :s, "
                    "'participants', :a, CAST(:v AS jsonb))"
                ),
                {"s": "4" * 32, "a": "5" * 32, "v": f'{{"u_user": {{"value": "{uid("d")}"}}}}'},
            )
            # Malformed identities are not asked for.
            session.add(
                Incident(sys_id="6" * 32, number="INC2", caller_id="not-an-id", sys_updated_on=NOW)
            )

        with factory() as session:
            found = plan_module.relevant_ids(session)

        assert found == {uid("a"), uid("b"), uid("c")}


class TestResolveAndRefresh:
    def test_a_new_user_is_resolved_even_when_their_own_edit_is_years_old(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"))
        old = NOW - timedelta(days=2000)
        instance = PlanInstance({TABLE: [person("a", updated=old)]})

        service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert (held.name, held.mobile_phone) == ("User a", "0501234567")
        assert held.resolution == USER_RESOLVED and held.phone_state == PHONE_KNOWN
        assert held.checked_through == NOW

    def test_a_phone_is_a_string_with_its_leading_zero_or_plus(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"), uid("b"))
        instance = PlanInstance(
            {TABLE: [person("a", phone="0501234567"), person("b", phone="+972-50-1234567 x12")]}
        )

        service(instance, factory).run_round()

        held = stored(factory)
        assert held[uid("a")].mobile_phone == "0501234567"
        assert held[uid("b")].mobile_phone == "+972-50-1234567 x12"

    def test_a_known_user_who_changed_is_refreshed_and_the_window_starts_at_their_check(
        self, factory: sessionmaker[Session]
    ) -> None:
        checked = NOW - timedelta(hours=3)
        known(factory, "a", checked=checked, phone="0500000000")
        names(factory, uid("a"))
        changed = person("a", phone="0529999999", updated=NOW - timedelta(hours=1))
        instance = PlanInstance({TABLE: [changed]})

        service(instance, factory).run_round()

        query = instance.queries_for(TABLE)[0]
        assert f"sys_updated_on>={stamp(checked - timedelta(seconds=OVERLAP))}" in query
        assert f"sys_updated_on<={stamp(NOW)}" in query
        held = stored(factory)[uid("a")]
        assert held.mobile_phone == "0529999999" and held.checked_through == NOW

    def test_a_known_user_who_did_not_change_is_still_confirmed_through_the_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        known(factory, "a", checked=NOW - timedelta(hours=3), phone="0500000000")
        names(factory, uid("a"))
        instance = PlanInstance({TABLE: [person("a", updated=NOW - timedelta(days=9))]})

        round_ = service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert held.mobile_phone == "0500000000" and held.checked_through == NOW
        assert outcome(round_).detail["confirmed_unchanged"] == 1

    def test_an_older_copy_never_replaces_a_newer_one(self, factory: sessionmaker[Session]) -> None:
        newer = NOW - timedelta(hours=1)
        known(factory, "a", checked=NOW - timedelta(hours=3), phone="0522222222", updated=newer)
        names(factory, uid("a"))
        stale = person("a", phone="0511111111", updated=newer - timedelta(days=5))
        instance = PlanInstance({TABLE: [stale]})

        service(instance, factory).run_round()

        assert stored(factory)[uid("a")].mobile_phone == "0522222222"


class TestThePhone:
    def test_a_phone_cleared_at_the_source_clears_it(self, factory: sessionmaker[Session]) -> None:
        known(factory, "a", checked=NOW - timedelta(hours=2), phone="0500000000")
        names(factory, uid("a"))
        instance = PlanInstance(
            {TABLE: [person("a", phone=None, updated=NOW - timedelta(hours=1))]}
        )

        service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert held.mobile_phone is None and held.phone_state == PHONE_EMPTY

    def test_a_phone_the_answer_did_not_carry_leaves_the_stored_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        known(factory, "a", checked=NOW - timedelta(hours=2), phone="0500000000")
        names(factory, uid("a"))
        omitted = person("a", omit_phone=True, updated=NOW - timedelta(hours=1))
        instance = PlanInstance({TABLE: [omitted]})

        service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert held.mobile_phone == "0500000000" and held.phone_state == PHONE_KNOWN

    def test_a_new_user_without_a_phone_key_has_an_unknown_phone(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"))
        instance = PlanInstance({TABLE: [person("a", omit_phone=True)]})

        service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert held.mobile_phone is None and held.phone_state == PHONE_UNKNOWN


class TestAUserTheInstanceDidNotReturn:
    def test_the_identity_is_kept_as_not_found(self, factory: sessionmaker[Session]) -> None:
        names(factory, uid("a"))
        instance = PlanInstance({TABLE: []})

        round_ = service(instance, factory).run_round()

        held = stored(factory)[uid("a")]
        assert held.resolution == USER_NOT_FOUND and held.name is None
        assert outcome(round_).detail["not_found"] == 1

    def test_it_is_not_asked_for_again_the_next_hour(self, factory: sessionmaker[Session]) -> None:
        names(factory, uid("a"))
        service(PlanInstance({TABLE: []}), factory).run_round()
        second = PlanInstance({TABLE: []})

        later = service(second, factory, now=NOW + timedelta(hours=1)).run_round()

        assert len(second.requests) == 0 and outcome(later).blockage == NOTHING_TO_RESOLVE

    def test_it_is_asked_again_after_the_retry_period(self, factory: sessionmaker[Session]) -> None:
        names(factory, uid("a"))
        service(PlanInstance({TABLE: []}), factory).run_round()
        days = get_registry().source("sys_user").plan("retry_not_found_days")
        found = PlanInstance({TABLE: [person("a")]})

        with access.synchronization(access.CONTEXT_SCHEDULED):
            service(found, factory, now=NOW + timedelta(days=days, minutes=1)).run_round()

        assert len(found.requests) == 1
        assert stored(factory)[uid("a")].resolution == USER_RESOLVED


class TestTheRequestNamesNoKnownUser:
    """The owner's rule (2026-11-06): no list of every user there is in the address."""

    def test_the_known_users_are_covered_by_one_window_that_names_nobody(
        self, factory: sessionmaker[Session]
    ) -> None:
        for seed, hours in (("a", 1), ("b", 5), ("c", 9)):
            known(factory, seed, checked=NOW - timedelta(hours=hours))
        names(factory, uid("a"), uid("b"), uid("c"))
        instance = PlanInstance({TABLE: []})

        round_ = service(instance, factory).run_round()

        query = instance.queries_for(TABLE)[0]
        assert all(uid(seed) not in query for seed in "abc")
        assert "sys_idIN" not in query
        assert len(instance.requests) == 1 and outcome(round_).detail["deferred"] == 0
        # The window starts at the oldest check among them (c, nine hours ago).
        assert f"sys_updated_on>={stamp(NOW - timedelta(hours=9, seconds=OVERLAP))}" in query
        assert f"sys_updated_on<={stamp(NOW)}" in query
        # Nobody was returned, so every one of them is confirmed unchanged through the round.
        assert {row.checked_through for row in stored(factory).values()} == {NOW}
        assert outcome(round_).detail["confirmed_unchanged"] == 3

    def test_a_user_nobody_points_at_is_never_stored_even_when_the_window_returns_them(
        self, factory: sessionmaker[Session]
    ) -> None:
        known(factory, "a", checked=NOW - timedelta(hours=2), phone="0500000000")
        names(factory, uid("a"))
        recent = NOW - timedelta(minutes=30)
        instance = PlanInstance(
            {TABLE: [person("a", phone="0529999999", updated=recent), person("z", updated=recent)]}
        )

        service(instance, factory).run_round()

        held = stored(factory)
        assert set(held) == {uid("a")}
        assert held[uid("a")].mobile_phone == "0529999999"

    def test_a_new_user_is_the_only_one_named_and_the_window_covers_the_rest(
        self, factory: sessionmaker[Session]
    ) -> None:
        known(factory, "b", checked=NOW - timedelta(hours=2))
        names(factory, uid("a"), uid("b"))
        instance = PlanInstance({TABLE: [person("a", updated=NOW - timedelta(days=900))]})

        service(instance, factory).run_round()

        query = instance.queries_for(TABLE)[0]
        window, resolve = query.split("^NQ")
        assert window.startswith("sys_updated_on>=") and uid("b") not in query
        assert resolve.startswith(f"sys_idIN{uid('a')}")
        assert stored(factory)[uid("a")].resolution == USER_RESOLVED

    def test_a_known_user_checked_longer_ago_than_the_window_reaches_is_resolved_by_id(
        self, factory: sessionmaker[Session]
    ) -> None:
        reach = float(get_registry().source("sys_user").plan("window_max_hours", 72))
        known(factory, "a", checked=NOW - timedelta(hours=reach + 5), phone="0500000000")
        names(factory, uid("a"))
        instance = PlanInstance(
            {TABLE: [person("a", phone="0527777777", updated=NOW - timedelta(days=2))]}
        )

        service(instance, factory).run_round()

        query = instance.queries_for(TABLE)[0]
        # No window at all: a window that reached back that far would be everybody's.
        assert query.startswith(f"sys_idIN{uid('a')}") and "sys_updated_on>=" not in query
        held = stored(factory)[uid("a")]
        assert held.mobile_phone == "0527777777" and held.checked_through == NOW

    def test_more_new_users_than_one_request_names_wait_for_the_next_round(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = get_registry().source("sys_user")
        monkeypatch.setitem(source.extra, "max_pending", 2)
        names(factory, uid("a"), uid("b"), uid("c"))
        instance = PlanInstance({TABLE: [person("a"), person("b"), person("c")]})

        round_ = service(instance, factory).run_round()

        assert len(instance.requests) == 1 and outcome(round_).detail["deferred"] == 1
        assert len(stored(factory)) == 2


class TestAnAnswerThatIsNotTrusted:
    def test_a_cut_off_answer_writes_nothing(self, factory: sessionmaker[Session]) -> None:
        names(factory, uid("a"), uid("b"), uid("c"))
        instance = PlanInstance({TABLE: [person("a"), person("b"), person("c")]})

        round_ = service(instance, factory, limit=3).run_round()

        assert outcome(round_).blockage == BLOCKED_CAPACITY
        assert stored(factory) == {}

    def test_an_answer_without_a_key_that_was_asked_for_writes_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        names(factory, uid("a"))
        nameless = person("a")
        del nameless["name"]
        instance = PlanInstance({TABLE: [nameless]})

        round_ = service(instance, factory).run_round()

        assert outcome(round_).blockage == CAPABILITY_MISSING
        assert stored(factory) == {}
        with factory() as session:
            run = session.execute(
                select(SyncRun).where(SyncRun.run_type == "user_contacts_sync")
            ).scalar_one()
            assert run.status == "failed"

    def test_two_users_with_one_name_are_two_people(self, factory: sessionmaker[Session]) -> None:
        names(factory, uid("a"), uid("b"))
        instance = PlanInstance(
            {TABLE: [person("a", name="Dana Levi"), person("b", name="Dana Levi", phone="0521")]}
        )

        service(instance, factory).run_round()

        held = stored(factory)
        assert held[uid("a")].mobile_phone != held[uid("b")].mobile_phone
        assert len(held) == 2


class TestTheBudget:
    def test_a_second_round_in_the_slot_asks_for_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        from app.services.sync.slots import SlotBudget

        names(factory, uid("a"))
        budget = SlotBudget(
            factory, interval_seconds=3600, source_instance="demo.invalid", clock=lambda: NOW
        )
        first = PlanInstance({TABLE: [person("a")]})
        client = ServiceNowClient(
            config(), transport=httpx.MockTransport(first), sleep=lambda _s: None
        )

        def round_once() -> FeedRunResult:
            with access.synchronization(access.CONTEXT_SCHEDULED):
                return FeedSyncService(
                    client,
                    factory,
                    feeds=(),
                    plans=[UserContactsPlan()],
                    limit=100,
                    clock=lambda: NOW,
                    overlap_seconds=OVERLAP,
                    slot_budget=budget,
                ).run_round()

        round_once()
        round_once()

        assert len(first.requests) == 1
