"""The request-variables plan: one dot-walked read of ``sc_item_option_mtom``, one local table.

Real PostgreSQL and a mock instance counted at the HTTP transport. What is asserted is what the
owner asked for, in the owner's terms:

* the whole window is **one** GET to **one** table - never a request to ``sc_item_option`` or
  ``item_option_new`` - and a failure is not repeated;
* the query carries its scope and its upper bound on **both** ``^NQ`` branches, because an answer
  changes on either of two clocks and the instance does not apply one branch's conditions to the
  other;
* the two source clocks are kept apart and neither is a cursor: both positions move to the round's
  moment after a *complete* answer, and never to the oldest clock a row rests on;
* an answer that may be cut off, or that lacks a dot-walked key that was asked for, writes nothing
  and moves nothing;
* ``0``, ``false`` and ``"0"`` are answers, a cleared answer clears, and empty placeholders that
  were never stored are not stored.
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

from app.models.servicenow_plans import (
    CLAIM_ATTEMPTING,
    CLAIM_COMPLETED,
    CLAIM_FAILED,
    RequestVariable,
    ServiceNowRequestClaim,
)
from app.models.sync import SyncRun
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.registry import get_registry, use_registry
from app.services.sync import feeds
from app.services.sync.cursor import SyncCursor
from app.services.sync.feeds import FeedRunResult, FeedSyncService
from app.services.sync.plan_support import (
    BASELINE_MISSING,
    CAPABILITY_MISSING,
    DISABLED,
    SLOT_CLAIMED,
)
from app.services.sync.results import BLOCKED_CAPACITY
from app.services.sync.slots import SlotBudget
from app.services.sync.variables_plan import (
    DEFINITION_CURSOR,
    OPTION_CURSOR,
    OWNERSHIP_CURSOR,
    REQUIRED_KEYS,
    RequestVariablesPlan,
    newest_per_ownership,
    parse_rows,
)
from app.services.sync.watermark import require_cursor
from tests.schema.plan_instance import PlanInstance
from tests.schema.test_incremental_sync import sys_id

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("variables_plan_on")]

#: The round's moment, and the plan's baseline well before it.
NOW = datetime(2026, 10, 15, 12, 30, tzinfo=UTC)
START = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
MTOM = "sc_item_option_mtom"
OVERLAP = 300


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM request_variables"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(text("DELETE FROM servicenow_feed_baselines"))
            connection.execute(
                text(
                    "DELETE FROM sync_state "
                    "WHERE source_name IN ('servicenow_feed', 'servicenow_schedule')"
                )
            )
            connection.execute(text("DELETE FROM sync_runs WHERE run_type = 'variables_sync'"))

    empty()
    yield
    empty()


@pytest.fixture
def factory(schema_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(schema_engine, expire_on_commit=False)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def answer(
    seed: str,
    *,
    request: str = "1",
    name: str = "vm_count",
    value: Any = "3",
    updated: datetime = START + timedelta(minutes=5),
    option_updated: datetime | None = None,
    request_created: datetime = START + timedelta(minutes=1),
    definition: str = "d",
    type_code: str | None = None,
    order: int | None = None,
    label: str | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    """One ownership row, as a dot-walked read of ``sc_item_option_mtom`` returns it."""
    option_updated = updated if option_updated is None else option_updated
    record: dict[str, Any] = {
        "sys_id": sys_id(seed),
        "sys_created_on": stamp(updated),
        "sys_updated_on": stamp(updated),
        "request_item": sys_id(request),
        "request_item.sys_created_on": stamp(request_created),
        "request_item.cat_item": sys_id("c"),
        "sc_item_option": sys_id(f"0{seed}"),
        "sc_item_option.sys_created_on": stamp(option_updated),
        "sc_item_option.sys_updated_on": stamp(option_updated),
        "sc_item_option.value": value,
        "sc_item_option.item_option_new": {
            "value": sys_id(definition),
            "display_value": label or name,
        },
        "sc_item_option.item_option_new.name": name,
        # The registry narrows the plan to the budget questions (their text starts so).
        "sc_item_option.item_option_new.question_text": question or f"Additional Amount of {name}",
    }
    if type_code is not None:
        record["sc_item_option.item_option_new.type"] = type_code
    if order is not None:
        record["sc_item_option.item_option_new.order"] = str(order)
    return record


def config(retries: int = 2) -> ServiceNowConfig:
    return ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=retries,
        retry_backoff_seconds=0.0,
    )


def service(
    instance: PlanInstance,
    factory: sessionmaker[Session],
    *,
    limit: int = 100,
    retries: int = 2,
    now: datetime = NOW,
    overlap: int = OVERLAP,
    slots: SlotBudget | None = None,
) -> FeedSyncService:
    client = ServiceNowClient(
        config(retries), transport=httpx.MockTransport(instance), sleep=lambda _s: None
    )
    return FeedSyncService(
        client,
        factory,
        feeds=(),
        plans=[RequestVariablesPlan()],
        limit=limit,
        clock=lambda: now,
        overlap_seconds=overlap,
        slot_budget=slots,
    )


class Unfiltered(PlanInstance):
    """An instance that answers every row whatever the query says (it ignored the conditions)."""

    def _select(self, table: str, query: str) -> list[dict[str, Any]]:
        return list(self.corpus.get(table, []))


def again() -> Any:
    """A second round is a second entered context: the ledger counts one run per context."""
    return access.synchronization(access.CONTEXT_SCHEDULED)


def baseline(factory: sessionmaker[Session], at: datetime = START) -> None:
    feeds.bootstrap(factory, MTOM, since=at)


def stored(factory: sessionmaker[Session]) -> dict[str, RequestVariable]:
    with factory() as session:
        return {
            row.ownership_sys_id: row for row in session.execute(select(RequestVariable)).scalars()
        }


def positions(factory: sessionmaker[Session]) -> tuple[SyncCursor, SyncCursor]:
    with factory() as session:
        return (
            require_cursor(session, source_table=OWNERSHIP_CURSOR, source_name=feeds.FEED_SOURCE),
            require_cursor(session, source_table=OPTION_CURSOR, source_name=feeds.FEED_SOURCE),
        )


def outcome(round_: FeedRunResult) -> Any:
    return next(table for table in round_.tables if table.table == MTOM)


def run_of(factory: sessionmaker[Session]) -> SyncRun:
    with factory() as session:
        return session.execute(
            select(SyncRun)
            .where(SyncRun.run_type == "variables_sync")
            .order_by(SyncRun.id.desc())
            .limit(1)
        ).scalar_one()


class TestOneRequestForTheWholeWindow:
    def test_many_requests_many_variables_one_get_to_one_table(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer(f"a{index}", request=f"{index % 5}", name=f"v{index}", value=str(index))
            for index in range(1, 9)
        ]
        instance = PlanInstance({MTOM: rows})

        round_ = service(instance, factory).run_round()

        assert round_.status == "succeeded"
        assert len(instance.requests) == 1
        assert instance.requests_for(MTOM) == 1
        assert instance.methods == {"GET"}
        assert outcome(round_).requests == 1 and outcome(round_).received == 8
        assert len(stored(factory)) == 8

    def test_the_answer_and_the_question_are_never_requested_from_their_own_tables(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})

        service(instance, factory).run_round()

        paths = {request.url.path.rsplit("/", 1)[-1] for request in instance.requests}
        assert paths == {MTOM}

    def test_it_asks_for_exactly_the_fields_the_registry_plan_names(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})

        service(instance, factory).run_round()

        source = get_registry().source("request_variables")
        asked = instance.fields_asked(MTOM)
        assert asked == {
            *source.plan("request_fields"),
            *source.plan("optional_request_fields"),
        }
        assert set(REQUIRED_KEYS) <= asked

    def test_values_are_asked_with_their_display_text(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})

        service(instance, factory).run_round()

        assert instance.display_values(MTOM) == {"all"}

    def test_a_quiet_window_is_still_one_request_and_moves_the_positions(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: []})

        round_ = service(instance, factory).run_round()

        assert round_.status == "succeeded" and len(instance.requests) == 1
        assert positions(factory) == (SyncCursor(NOW, None), SyncCursor(NOW, None))


class TestTheQuery:
    def branches(self, instance: PlanInstance) -> tuple[list[str], list[str], list[str]]:
        query = instance.queries_for(MTOM)[0]
        first, second, third = query.split("^NQ")
        return first.split("^"), second.split("^"), third.split("^")

    def run_once(self, factory: sessionmaker[Session]) -> PlanInstance:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})
        service(instance, factory).run_round()
        return instance

    def test_the_scope_is_written_on_every_branch(self, factory: sessionmaker[Session]) -> None:
        first, second, third = self.branches(self.run_once(factory))

        for branch in (first, second, third):
            assert "request_item.cat_itemISNOTEMPTY" in branch
            assert "sc_item_option.item_option_new.nameISNOTEMPTY" in branch
            assert "sc_item_option.item_option_new.name!=d_metadata" in branch
            # No floor on the request's own creation date (the owner removed it, 2026-11-06).
            assert not any(part.startswith("request_item.sys_created_on") for part in branch)

    def test_either_clock_moving_selects_a_row_and_each_branch_is_bounded_above(
        self, factory: sessionmaker[Session]
    ) -> None:
        first, second, third = self.branches(self.run_once(factory))
        lower = stamp(START - timedelta(seconds=OVERLAP))
        definition = "sc_item_option.item_option_new.sys_updated_on"

        assert f"sys_updated_on>={lower}" in first
        assert f"sys_updated_on<={stamp(NOW)}" in first
        assert f"sc_item_option.sys_updated_on>={lower}" in second
        assert f"sc_item_option.sys_updated_on<={stamp(NOW)}" in second
        assert f"{definition}>={lower}" in third
        assert f"{definition}<={stamp(NOW)}" in third
        # No branch borrows another's clock.
        assert not any(part.startswith("sc_item_option.sys_updated_on") for part in first)
        assert not any(part.startswith("sys_updated_on") for part in second)
        assert not any(part.startswith("sys_updated_on") for part in third)
        assert not any(part.startswith("sc_item_option.sys_updated_on") for part in third)

    def test_no_state_or_active_filter_narrows_the_read(
        self, factory: sessionmaker[Session]
    ) -> None:
        query = self.run_once(factory).queries_for(MTOM)[0]

        for word in ("active", "state", "u_new_status", "urgent"):
            assert word not in query.lower()

    def test_the_technical_payload_is_excluded_by_the_query_and_again_locally(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        # An instance that ignored the condition would send the payload back.
        rows = [answer("a", name="vm_count"), answer("b", name="d_metadata", value="{...}")]

        service(Unfiltered({MTOM: rows}), factory).run_round()

        assert {row.variable_name for row in stored(factory).values()} == {"vm_count"}

    def test_the_overlap_widens_the_lower_bound_of_the_next_window_not_the_upper(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        service(PlanInstance({MTOM: []}), factory).run_round()
        later = NOW + timedelta(hours=1)
        instance = PlanInstance({MTOM: []})

        with again():
            service(instance, factory, now=later).run_round()

        first, second, third = instance.queries_for(MTOM)[0].split("^NQ")
        assert f"sys_updated_on>={stamp(NOW - timedelta(seconds=OVERLAP))}" in first
        assert f"sc_item_option.sys_updated_on>={stamp(NOW - timedelta(seconds=OVERLAP))}" in second
        assert f"sys_updated_on<={stamp(later)}" in first
        assert f"sc_item_option.sys_updated_on<={stamp(later)}" in second
        assert f"item_option_new.sys_updated_on<={stamp(later)}" in third


class TestWhatIsKept:
    def test_one_row_per_ownership_with_the_question_and_the_answer(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer(
                "a",
                name="is_an_urgent_production_issue",
                value="true",
                type_code="7",
                order=100,
                label="Is this an urgent production issue?",
            ),
            answer("b", name="project", value="Atlas", order=200),
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        held = stored(factory)
        urgent = held[sys_id("a")]
        assert urgent.request_sys_id == sys_id("1")
        assert urgent.variable_name == "is_an_urgent_production_issue"
        assert urgent.variable_label == "Is this an urgent production issue?"
        assert urgent.variable_type == "7" and urgent.variable_order == 100
        assert urgent.value_kind == "boolean" and urgent.value_text == "true"
        assert urgent.option_sys_id == sys_id("0a") and urgent.definition_sys_id == sys_id("d")
        assert held[sys_id("b")].value_kind == "text"
        assert held[sys_id("b")].variable_label is None  # the label equals the name: not a label

    def test_two_requests_can_answer_the_same_question_and_one_request_can_repeat_a_name(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The identity is the ownership row, not the variable name."""
        baseline(factory)
        rows = [
            answer("a", request="1", name="disk", value="10"),
            answer("b", request="1", name="disk", value="20"),
            answer("c", request="2", name="disk", value="30"),
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        assert len(stored(factory)) == 3

    def test_the_same_ownership_twice_in_one_answer_is_one_row_the_newest(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer("a", value="old", updated=START + timedelta(minutes=5)),
            answer("a", value="new", updated=START + timedelta(minutes=9)),
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        assert [row.value_text for row in stored(factory).values()] == ["new"]

    def test_newest_per_ownership_keeps_the_order_of_the_answer(self) -> None:
        older = {"ownership_sys_id": "x", "ownership_updated_on": NOW, "option_updated_on": None}
        newer = {
            "ownership_sys_id": "x",
            "ownership_updated_on": NOW + timedelta(minutes=1),
            "option_updated_on": None,
        }
        other = {"ownership_sys_id": "y", "ownership_updated_on": NOW, "option_updated_on": None}

        assert newest_per_ownership([older, other, newer]) == [newer, other]

    def test_the_answer_of_a_request_created_long_ago_is_read_when_it_moved_in_the_window(
        self, factory: sessionmaker[Session]
    ) -> None:
        """There is no cut-off on the request's creation date any more (2026-11-06): what the
        window selects is what the answers' own clocks say moved in it."""
        baseline(factory)
        rows = [
            answer("a", request="1", request_created=START + timedelta(minutes=1)),
            answer("b", request="2", request_created=START - timedelta(days=3)),
        ]

        round_ = service(PlanInstance({MTOM: rows}), factory).run_round()

        assert outcome(round_).received == 2
        assert set(stored(factory)) == {sys_id("a"), sys_id("b")}

    def test_a_row_the_plan_cannot_place_is_left_out_not_guessed(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        nameless = answer("a")
        nameless["sc_item_option.item_option_new.name"] = ""
        homeless = answer("b")
        homeless["request_item"] = ""
        rows = [nameless, homeless, answer("c")]

        service(Unfiltered({MTOM: rows}), factory).run_round()

        assert set(stored(factory)) == {sys_id("c")}

    def test_parse_rows_reads_the_wrapped_display_form(self) -> None:
        source = get_registry().source("request_variables")
        record = answer("a", value={"value": "7", "display_value": "seven"})
        record["sys_updated_on"] = {"value": stamp(START), "display_value": "x"}

        [row] = parse_rows(source, [record], run_id=None)

        assert row["value_text"] == "7" and row["ownership_updated_on"] == START


class TestEmptyAndZero:
    def test_zero_false_and_the_string_zero_are_answers(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer("a", name="count", value="0"),
            answer("b", name="enabled", value="false"),
            answer("c", name="flag", value=0),
            answer("d", name="padded", value=" 0 "),
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        held = stored(factory)
        assert all(not row.is_empty for row in held.values())
        assert held[sys_id("a")].value_text == "0"
        assert held[sys_id("b")].value_text == "false"
        assert held[sys_id("c")].value_text == "0"

    def test_an_empty_placeholder_that_was_never_stored_is_not_stored(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer("a", value=""),
            answer("b", value="   "),
            answer("c", value="<p>&nbsp;</p>"),
            answer("d", value="real"),
        ]

        round_ = service(PlanInstance({MTOM: rows}), factory).run_round()

        assert set(stored(factory)) == {sys_id("d")}
        assert outcome(round_).detail["ignored_empty_unknown"] == 3
        assert outcome(round_).detail["inserted"] == 1

    def test_a_cleared_answer_that_is_known_is_kept_as_empty_so_the_dialog_stops_showing_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        service(PlanInstance({MTOM: [answer("a", value="3")]}), factory).run_round()
        cleared = answer(
            "a",
            value="",
            updated=START + timedelta(minutes=5),
            option_updated=NOW + timedelta(minutes=10),
        )

        with again():
            round_ = service(
                PlanInstance({MTOM: [cleared]}), factory, now=NOW + timedelta(hours=1)
            ).run_round()

        row = stored(factory)[sys_id("a")]
        assert row.is_empty is True and row.value_text is None
        assert outcome(round_).detail["cleared"] == 1

    def test_a_value_set_again_after_it_was_cleared_returns(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        service(PlanInstance({MTOM: [answer("a", value="3")]}), factory).run_round()
        hour = NOW + timedelta(hours=1)
        cleared = answer("a", value="", option_updated=NOW + timedelta(minutes=10))
        with again():
            service(PlanInstance({MTOM: [cleared]}), factory, now=hour).run_round()
        back = answer("a", value="5", option_updated=hour + timedelta(minutes=10))

        with again():
            service(
                PlanInstance({MTOM: [back]}), factory, now=hour + timedelta(hours=1)
            ).run_round()

        row = stored(factory)[sys_id("a")]
        assert row.is_empty is False and row.value_text == "5"


class TestSecrets:
    def test_a_variable_named_like_a_secret_is_not_kept(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer("a", name="admin_password", value="hunter2"),
            answer("b", name="API_Token", value="abc"),
            answer("c", name="ssh_key_comment", value="visible"),
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        held = stored(factory)
        assert held[sys_id("a")].masked and held[sys_id("a")].value_text is None
        assert held[sys_id("a")].value_kind == "masked" and not held[sys_id("a")].is_empty
        assert held[sys_id("b")].masked and held[sys_id("b")].value_text is None
        assert not held[sys_id("c")].masked and held[sys_id("c")].value_text == "visible"

    def test_the_masked_type_code_is_a_secret_whatever_the_name(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [answer("a", name="innocent_name", value="s3cret", type_code="25")]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        row = stored(factory)[sys_id("a")]
        assert row.masked and row.value_text is None

    def test_no_secret_reaches_the_run_record_or_the_logs(
        self, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
    ) -> None:
        baseline(factory)
        rows = [answer("a", name="admin_password", value="hunter2")]

        with caplog.at_level("DEBUG"):
            service(PlanInstance({MTOM: rows}), factory).run_round()

        assert "hunter2" not in caplog.text
        assert "hunter2" not in str(run_of(factory).extra)


class TestTwoClocks:
    def test_each_clock_is_kept_and_the_oldest_is_only_a_figure(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer(
                "a",
                updated=START + timedelta(minutes=5),
                option_updated=START + timedelta(minutes=20),
            )
        ]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        row = stored(factory)[sys_id("a")]
        assert row.ownership_updated_on == START + timedelta(minutes=5)
        assert row.option_updated_on == START + timedelta(minutes=20)
        assert row.source_oldest_updated_on == START + timedelta(minutes=5)

    def test_an_answer_ticked_without_the_ownership_row_moving_is_found_by_the_second_branch(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The reason for two branches: the box is changed on the answer, not on the ownership."""
        baseline(factory)
        old_ownership = START - timedelta(days=2)
        rows = [
            answer(
                "a",
                updated=old_ownership,
                option_updated=START + timedelta(minutes=10),
                request_created=START + timedelta(minutes=1),
            )
        ]

        round_ = service(PlanInstance({MTOM: rows}), factory).run_round()

        row = stored(factory)[sys_id("a")]
        assert outcome(round_).received == 1
        assert row.ownership_updated_on == old_ownership
        assert row.option_updated_on == START + timedelta(minutes=10)
        assert row.source_oldest_updated_on == old_ownership

    def test_an_ownership_relinked_without_the_answer_moving_is_found_by_the_first_branch(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [
            answer(
                "a",
                updated=START + timedelta(minutes=10),
                option_updated=START - timedelta(days=2),
            )
        ]

        round_ = service(PlanInstance({MTOM: rows}), factory).run_round()

        assert outcome(round_).received == 1
        assert stored(factory)[sys_id("a")].option_updated_on == START - timedelta(days=2)

    def test_a_row_that_arrives_without_the_answers_clock_has_no_oldest_figure(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        record = answer("a")
        record["sc_item_option.sys_updated_on"] = ""

        service(PlanInstance({MTOM: [record]}), factory).run_round()

        row = stored(factory)[sys_id("a")]
        assert row.option_updated_on is None and row.source_oldest_updated_on is None

    def test_neither_clock_nor_their_minimum_is_a_position(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        long_ago = START - timedelta(days=30)
        rows = [answer("a", updated=START + timedelta(minutes=5), option_updated=long_ago)]
        instance = PlanInstance({MTOM: rows})
        # The answer's own clock is far in the past but the ownership row is in the window.
        service(instance, factory).run_round()

        ownership, option = positions(factory)
        row = stored(factory)[sys_id("a")]
        assert row.source_oldest_updated_on == long_ago
        assert ownership == SyncCursor(NOW, None) and option == SyncCursor(NOW, None)

    def test_both_positions_are_the_rounds_moment_not_the_newest_row_and_not_the_end_of_the_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [answer("a", updated=START + timedelta(minutes=5))]

        service(PlanInstance({MTOM: rows}), factory, now=NOW + timedelta(hours=3)).run_round()

        expected = SyncCursor(NOW + timedelta(hours=3), None)
        assert positions(factory) == (expected, expected)


class TestNeverGoBackwards:
    def stored_once(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        newest = answer(
            "a",
            value="newest",
            updated=START + timedelta(minutes=20),
            option_updated=START + timedelta(minutes=25),
        )
        service(PlanInstance({MTOM: [newest]}), factory).run_round()

    def replay(self, factory: sessionmaker[Session], older: dict[str, Any]) -> None:
        # A wide overlap, so the older copy is inside the window the instance answers.
        with again():
            service(
                PlanInstance({MTOM: [older]}),
                factory,
                now=NOW + timedelta(hours=1),
                overlap=3 * 3600,
            ).run_round()

    def test_an_older_answer_does_not_replace_a_newer_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.stored_once(factory)

        self.replay(
            factory,
            answer(
                "a",
                value="stale",
                updated=START + timedelta(minutes=10),
                option_updated=START + timedelta(minutes=12),
            ),
        )

        assert stored(factory)[sys_id("a")].value_text == "newest"

    def test_a_newer_ownership_with_an_older_answer_does_not_replace_it_either(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Both clocks must be at least as new: a mixed-clock copy proves nothing."""
        self.stored_once(factory)

        self.replay(
            factory,
            answer(
                "a",
                value="mixed",
                updated=START + timedelta(minutes=29),
                option_updated=START + timedelta(minutes=12),
            ),
        )

        assert stored(factory)[sys_id("a")].value_text == "newest"

    def test_a_copy_without_the_answers_clock_does_not_replace_one_that_has_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.stored_once(factory)
        clockless = answer("a", value="clockless", updated=START + timedelta(minutes=29))
        clockless["sc_item_option.sys_updated_on"] = ""

        self.replay(factory, clockless)

        assert stored(factory)[sys_id("a")].value_text == "newest"

    def test_a_newer_copy_on_both_clocks_replaces_it(self, factory: sessionmaker[Session]) -> None:
        self.stored_once(factory)

        self.replay(
            factory,
            answer(
                "a",
                value="later",
                updated=START + timedelta(minutes=29),
                option_updated=START + timedelta(minutes=29),
            ),
        )

        assert stored(factory)[sys_id("a")].value_text == "later"

    def test_a_replayed_window_changes_nothing(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        rows = [answer("a"), answer("b", name="other", value="x")]
        service(PlanInstance({MTOM: rows}), factory).run_round()
        before = {key: (v.value_text, v.ownership_updated_on) for key, v in stored(factory).items()}

        with again():
            service(PlanInstance({MTOM: rows}), factory, overlap=3 * 3600).run_round()

        after = {key: (v.value_text, v.ownership_updated_on) for key, v in stored(factory).items()}
        assert before == after and len(after) == 2


class TestWhatItRefuses:
    def test_an_answer_that_fills_the_limit_is_blocked_and_nothing_moves(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [answer(f"a{i}", name=f"v{i}") for i in range(1, 6)]
        instance = PlanInstance({MTOM: rows})

        round_ = service(instance, factory, limit=5).run_round()

        blocked = outcome(round_)
        assert blocked.blockage == BLOCKED_CAPACITY and not blocked.succeeded
        assert stored(factory) == {}
        assert positions(factory) == (SyncCursor(START, None), SyncCursor(START, None))
        assert instance.requests_for(MTOM) == 1  # no second request "for the rest"
        assert round_.status == "failed"

    def test_a_short_answer_the_instance_counts_as_larger_is_blocked_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]}, claim=900)

        round_ = service(instance, factory).run_round()

        assert outcome(round_).blockage == BLOCKED_CAPACITY
        assert stored(factory) == {}

    def test_a_larger_limit_clears_it_from_the_same_positions(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [answer(f"a{i}", name=f"v{i}") for i in range(1, 6)]
        service(PlanInstance({MTOM: rows}), factory, limit=5).run_round()

        with again():
            round_ = service(PlanInstance({MTOM: rows}), factory, limit=50).run_round()

        assert outcome(round_).succeeded and len(stored(factory)) == 5

    def test_an_answer_without_a_dot_walked_key_is_capability_missing_and_writes_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        short = answer("a")
        del short["sc_item_option.value"]
        instance = PlanInstance({MTOM: [short, answer("b")]})

        round_ = service(instance, factory).run_round()

        refused = outcome(round_)
        assert refused.blockage == CAPABILITY_MISSING and not refused.succeeded
        assert "sc_item_option.value" in (refused.error_summary or "")
        assert stored(factory) == {}
        assert positions(factory) == (SyncCursor(START, None), SyncCursor(START, None))
        assert instance.requests_for(MTOM) == 1

    @pytest.mark.parametrize("missing", REQUIRED_KEYS)
    def test_each_required_key_is_checked(
        self, factory: sessionmaker[Session], missing: str
    ) -> None:
        baseline(factory)
        record = answer("a")
        record.pop(missing, None)

        # Unfiltered: an instance that ignored the dot-walked conditions answers the row anyway.
        round_ = service(Unfiltered({MTOM: [record]}), factory).run_round()

        assert outcome(round_).blockage == CAPABILITY_MISSING

    def test_a_server_error_is_not_retried_in_the_round_and_the_positions_stay(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})
        instance.fail_on[(MTOM, 0)] = 503

        round_ = service(instance, factory, retries=3).run_round()

        failed = outcome(round_)
        assert instance.requests_for(MTOM) == 1
        assert failed.status == "failed" and failed.reason == feeds.REASON_UNAVAILABLE
        assert positions(factory) == (SyncCursor(START, None), SyncCursor(START, None))
        assert stored(factory) == {}

    def test_a_forbidden_table_is_reported_as_forbidden(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})
        instance.fail_on[(MTOM, 0)] = 403

        round_ = service(instance, factory).run_round()

        assert outcome(round_).reason == feeds.REASON_FORBIDDEN
        assert round_.status == "failed"

    def test_the_next_round_after_a_failure_takes_the_whole_gap(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        failing = PlanInstance({MTOM: [answer("a")]})
        failing.fail_on[(MTOM, 0)] = 503
        service(failing, factory).run_round()
        instance = PlanInstance({MTOM: [answer("a")]})

        with again():
            round_ = service(instance, factory, now=NOW + timedelta(hours=1)).run_round()

        first, *_others = instance.queries_for(MTOM)[0].split("^NQ")
        assert f"sys_updated_on>={stamp(START - timedelta(seconds=OVERLAP))}" in first
        assert outcome(round_).succeeded and len(stored(factory)) == 1

    def test_a_database_failure_while_writing_leaves_neither_rows_nor_positions(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from sqlalchemy.exc import OperationalError

        from app.services.sync import variables_plan

        baseline(factory)
        original = variables_plan.watermark.set_cursor

        def explode(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("source_table") == OPTION_CURSOR:
                raise OperationalError("write", {}, Exception("connection lost"))
            return original(*args, **kwargs)

        monkeypatch.setattr(variables_plan.watermark, "set_cursor", explode)

        round_ = service(PlanInstance({MTOM: [answer("a")]}), factory).run_round()

        assert outcome(round_).status == "failed"
        assert stored(factory) == {}
        assert positions(factory) == (SyncCursor(START, None), SyncCursor(START, None))


class TestTheQuestionsOwnClock:
    """A question renamed with no answer touched moves neither the ownership nor the answer."""

    def definition_position(self, factory: sessionmaker[Session]) -> SyncCursor:
        with factory() as session:
            return require_cursor(
                session, source_table=DEFINITION_CURSOR, source_name=feeds.FEED_SOURCE
            )

    def test_the_bootstrap_gives_it_a_position_of_its_own(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)

        assert self.definition_position(factory) == SyncCursor(START, None)

    def test_a_round_moves_all_three_positions_to_the_moment(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)

        service(PlanInstance({MTOM: []}), factory).run_round()

        assert self.definition_position(factory) == SyncCursor(NOW, None)
        assert positions(factory) == (SyncCursor(NOW, None), SyncCursor(NOW, None))

    def test_a_row_whose_only_new_clock_is_the_questions_is_selected(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        old = answer("a", updated=START - timedelta(days=3))
        old["sc_item_option.item_option_new.sys_updated_on"] = stamp(START + timedelta(minutes=10))
        instance = PlanInstance({MTOM: [old]})

        round_ = service(instance, factory).run_round()

        assert outcome(round_).received == 1 and set(stored(factory)) == {sys_id("a")}

    def test_a_database_that_predates_the_clock_still_reads_from_what_it_had_vouched_for(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline(factory)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM sync_state WHERE source_name = 'servicenow_feed' "
                    "AND source_table = :t"
                ),
                {"t": DEFINITION_CURSOR},
            )
        instance = PlanInstance({MTOM: [answer("a")]})

        round_ = service(instance, factory).run_round()

        assert round_.status == "succeeded" and len(instance.requests) == 1
        assert (
            f"item_option_new.sys_updated_on>={stamp(START - timedelta(seconds=OVERLAP))}"
            in (instance.queries_for(MTOM)[0].split("^NQ")[2])
        )
        assert self.definition_position(factory) == SyncCursor(NOW, None)


class TestNoBaselineNoRead:
    def test_a_plan_with_no_baseline_is_not_read_at_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        instance = PlanInstance({MTOM: [answer("a")]})

        round_ = service(instance, factory).run_round()

        assert instance.requests == [] and round_.requests == 0
        assert outcome(round_).blockage == BASELINE_MISSING
        assert round_.status == feeds.STATUS_IDLE

    def test_the_bootstrap_sets_both_positions_to_the_same_start_and_asks_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        held = feeds.bootstrap(factory, MTOM, since=START, note="first coverage")

        assert held.mode == feeds.MODE_SINCE and held.baseline_at == START
        assert positions(factory) == (SyncCursor(START, None), SyncCursor(START, None))

    def test_from_now_leaves_history_uncovered(self, factory: sessionmaker[Session]) -> None:
        held = feeds.bootstrap(factory, MTOM, since=None, now=NOW)

        assert held.mode == feeds.MODE_FROM_NOW and held.baseline_at < NOW
        ownership, option = positions(factory)
        assert ownership.updated_at == option.updated_at == held.baseline_at

    def test_a_baseline_is_not_moved_once_rows_were_read_against_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)

        with pytest.raises(ValueError, match="already has a baseline"):
            feeds.bootstrap(factory, MTOM, since=START - timedelta(days=1))

    def test_a_baseline_with_a_missing_position_is_not_read(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        baseline(factory)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM sync_state WHERE source_name = 'servicenow_feed' "
                    "AND source_table = :t"
                ),
                {"t": OPTION_CURSOR},
            )
        instance = PlanInstance({MTOM: [answer("a")]})

        round_ = service(instance, factory).run_round()

        assert instance.requests == []
        assert outcome(round_).blockage == BASELINE_MISSING

    def test_the_baseline_no_longer_puts_a_date_floor_into_the_query(
        self, factory: sessionmaker[Session]
    ) -> None:
        later = START + timedelta(days=2)
        baseline(factory, at=later)
        instance = PlanInstance({MTOM: []})

        service(instance, factory, now=later + timedelta(hours=1)).run_round()

        assert "request_item.sys_created_on" not in instance.queries_for(MTOM)[0]


class TestTheRegistrySwitch:
    def test_a_plan_the_registry_switches_off_is_not_requested(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        instance = PlanInstance({MTOM: [answer("a")]})
        source = dataclasses.replace(get_registry().source("request_variables"), enabled=False)

        with use_registry(request_variables=source):
            round_ = service(instance, factory).run_round()

        assert instance.requests == []
        assert outcome(round_).blockage == DISABLED
        assert round_.status == feeds.STATUS_IDLE


class TestTheRunRecord:
    def test_a_successful_round_is_provable_from_the_run_record(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        rows = [answer("a"), answer("b", name="other", value="x"), answer("c", value="")]

        service(PlanInstance({MTOM: rows}), factory).run_round()

        run = run_of(factory)
        assert run.status == "succeeded" and run.run_type == "variables_sync"
        assert run.extra["http_requests"] == 1 and run.extra["records_received"] == 3
        assert run.extra["inserted"] == 2 and run.extra["ignored_empty_unknown"] == 1
        assert run.extra["blockage"] is None
        assert run.extra["position_after"].startswith(NOW.isoformat())
        assert run.extra["strict_single_request"] is True
        assert run.extra["capability"] == "company_unverified"

    def test_a_blocked_round_says_why_on_its_record(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        rows = [answer(f"a{i}", name=f"v{i}") for i in range(1, 4)]

        service(PlanInstance({MTOM: rows}), factory, limit=3).run_round()

        run = run_of(factory)
        assert run.status == "failed" and run.extra["blockage"] == BLOCKED_CAPACITY
        assert run.extra["http_requests"] == 1

    def test_the_query_is_recorded_by_its_shape_not_its_values(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)

        service(PlanInstance({MTOM: []}), factory).run_round()

        shape = run_of(factory).extra["query_shape"]
        assert "^NQ" in shape and stamp(NOW) not in shape


class TestTheHourlySlot:
    def budget(self, factory: sessionmaker[Session], now: datetime = NOW) -> SlotBudget:
        return SlotBudget(factory, interval_seconds=3600, clock=lambda: now)

    def claims(self, factory: sessionmaker[Session]) -> list[ServiceNowRequestClaim]:
        with factory() as session:
            return list(session.execute(select(ServiceNowRequestClaim)).scalars())

    def test_the_request_is_claimed_before_it_leaves(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        seen: list[str] = []

        class Watching(PlanInstance):
            def __call__(self, request: httpx.Request) -> httpx.Response:
                with factory() as session:
                    seen.extend(
                        session.execute(select(ServiceNowRequestClaim.state)).scalars().all()
                    )
                return super().__call__(request)

        service(Watching({MTOM: []}), factory, slots=self.budget(factory)).run_round()

        assert seen == [CLAIM_ATTEMPTING]
        assert [claim.state for claim in self.claims(factory)] == [CLAIM_COMPLETED]

    def test_a_second_round_in_the_same_slot_asks_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        slots = self.budget(factory)
        first = PlanInstance({MTOM: [answer("a")]})
        service(first, factory, slots=slots).run_round()
        second = PlanInstance({MTOM: [answer("b")]})

        with again():
            round_ = service(
                second, factory, now=NOW + timedelta(minutes=20), slots=slots
            ).run_round()

        assert second.requests == []
        assert outcome(round_).blockage == SLOT_CLAIMED and round_.status == feeds.STATUS_IDLE
        assert len(self.claims(factory)) == 1

    def test_a_fresh_run_does_not_make_a_fresh_slot(self, factory: sessionmaker[Session]) -> None:
        """A start-up, a second worker or a manual run builds its own service - the budget is the
        slot, so none of them gets another request."""
        baseline(factory)
        service(PlanInstance({MTOM: []}), factory, slots=self.budget(factory)).run_round()
        instance = PlanInstance({MTOM: []})

        with again():
            service(instance, factory, slots=self.budget(factory)).run_round()
        with again():
            service(instance, factory, slots=self.budget(factory)).run_round()

        assert instance.requests == []

    def test_the_next_slot_asks_again(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        slots = self.budget(factory)
        service(PlanInstance({MTOM: []}), factory, slots=slots).run_round()
        later = NOW + timedelta(hours=1)
        instance = PlanInstance({MTOM: []})

        with again():
            service(instance, factory, now=later, slots=self.budget(factory, later)).run_round()

        assert instance.requests_for(MTOM) == 1
        assert len(self.claims(factory)) == 2

    def test_a_failed_request_still_spends_the_slot(self, factory: sessionmaker[Session]) -> None:
        baseline(factory)
        slots = self.budget(factory)
        failing = PlanInstance({MTOM: []})
        failing.fail_on[(MTOM, 0)] = 503
        service(failing, factory, slots=slots).run_round()
        retry = PlanInstance({MTOM: []})

        with again():
            round_ = service(retry, factory, slots=slots).run_round()

        assert [claim.state for claim in self.claims(factory)] == [CLAIM_FAILED]
        assert retry.requests == [] and outcome(round_).blockage == SLOT_CLAIMED

    def test_a_process_that_died_after_claiming_is_not_asked_again_until_the_next_slot(
        self, factory: sessionmaker[Session]
    ) -> None:
        baseline(factory)
        slots = self.budget(factory)

        class Dies(PlanInstance):
            def __call__(self, request: httpx.Request) -> httpx.Response:
                raise RuntimeError("the process was killed")

        with pytest.raises(RuntimeError):
            service(Dies({MTOM: []}), factory, slots=slots).run_round()
        assert [claim.state for claim in self.claims(factory)] == [CLAIM_ATTEMPTING]
        same_slot = PlanInstance({MTOM: []})
        next_slot = PlanInstance({MTOM: [answer("a")]})
        later = NOW + timedelta(hours=1)

        with again():
            service(same_slot, factory, slots=slots).run_round()
        with again():
            round_ = service(
                next_slot, factory, now=later, slots=self.budget(factory, later)
            ).run_round()

        assert same_slot.requests == []
        assert next_slot.requests_for(MTOM) == 1
        # The next round takes the whole gap: the position never moved.
        first, *_others = next_slot.queries_for(MTOM)[0].split("^NQ")
        assert f"sys_updated_on>={stamp(START - timedelta(seconds=OVERLAP))}" in first
        assert outcome(round_).succeeded

    def test_the_slot_is_the_grid_and_not_the_moment_of_the_round(
        self, factory: sessionmaker[Session]
    ) -> None:
        slots = self.budget(factory)

        first = slots.current_slot(NOW)
        inside = slots.current_slot(NOW + timedelta(minutes=59, seconds=59))
        after = slots.current_slot(NOW + timedelta(hours=1))

        assert inside == first
        assert after.start == first.end == NOW + timedelta(hours=1)
