"""The first answer to a ticket, from the first cycle of its Priority SLA: the request and the rule.

The rows below are the owner's own tickets (the screenshots of the company's ``task_sla`` list,
2026-11-19): what the list showed is what the rule is held to. Nothing here contacts anything or
opens a database; the plan against PostgreSQL is in ``tests/schema/test_sla_response_plan.py``.

What is asserted, in the owner's terms:

* the request asks for the four definitions' *completed* rows and nothing else, on both branches of
  the window, and an instance that ignored the condition is noticed;
* the answer is the end of the **first** cycle - a later cycle (the customer answered again) is not
  it, and a priority change (two definitions with one start) ends at the later of the two;
* the answer does not depend on the order the rows arrived in.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.servicenow import registry, request_rules
from app.services.sync import sla_response
from app.services.sync.cursor import SyncCursor, build_single_query
from app.services.sync.sla_response import Cycle, SlaRow, first_cycle, fold, read_row

DATABASE = "postgresql+psycopg://u:p@127.0.0.1:5432/db"

LOW = "a1" * 16
MODERATE = "b2" * 16
HIGH = "c3" * 16
CRITICAL = "d4" * 16
FOUR = (LOW, MODERATE, HIGH, CRITICAL)
OTHER = "e5" * 16

TICKET = "f6" * 16


def settings(**overrides: object) -> Settings:
    return Settings(database_url=DATABASE, **overrides)  # type: ignore[arg-type]


def four() -> Settings:
    return settings(first_response_sla_sys_ids=",".join(FOUR))


def at(text: str) -> datetime:
    """``2026-10-14 16:45:24`` as the instance writes it: UTC, no zone."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def sla(definition: str, started: str, ended: str, *, updated: str | None = None) -> SlaRow:
    return SlaRow(TICKET, definition, at(started), at(ended), at(updated or ended))


def record(
    started: str | None,
    ended: str | None,
    *,
    definition: str = LOW,
    task: Any = TICKET,
    updated: str | None = "2026-11-17 14:30:58",
) -> dict[str, Any]:
    return {
        "sys_id": "1" * 32,
        "sys_updated_on": updated,
        "task": task,
        "sla": definition,
        "start_time": started,
        "end_time": ended,
    }


# --- the owner's tickets ------------------------------------------------------------------------
#
# Each ticket: (the answer the owner's list shows, its rows as (definition, start, stop)). The rows
# of the first cycle are the ones the list showed exactly; where the list was too long to read to
# the last digit, a later cycle's figures are approximate - they only have to start later.

TICKETS: dict[str, tuple[str, list[tuple[str, str, str]]]] = {
    # One definition, six cycles: the first ends when the supporter moved it on, 79 seconds in.
    "INC0082899": (
        "2026-10-14 16:46:43",
        [
            (CRITICAL, "2026-10-14 16:45:24", "2026-10-14 16:46:43"),
            (CRITICAL, "2026-10-14 16:47:04", "2026-10-14 16:51:38"),
            (CRITICAL, "2026-10-14 16:51:59", "2026-10-14 16:56:37"),
            (CRITICAL, "2026-10-14 16:57:36", "2026-10-14 17:00:31"),
            (CRITICAL, "2026-10-14 17:02:34", "2026-10-14 17:05:04"),
            (CRITICAL, "2026-10-14 17:07:39", "2026-10-14 17:07:53"),
        ],
    ),
    # Nine Low cycles over three weeks; the first one ran overnight.
    "INC0083386": (
        "2026-10-27 12:04:15",
        [
            (LOW, "2026-10-26 13:08:07", "2026-10-27 12:04:15"),
            (LOW, "2026-10-29 12:04:16", "2026-10-29 12:04:35"),
            (LOW, "2026-11-02 12:04:36", "2026-11-02 12:07:17"),
            (LOW, "2026-11-04 12:07:17", "2026-11-04 12:10:57"),
            (LOW, "2026-11-08 12:10:57", "2026-11-08 12:29:39"),
            (LOW, "2026-11-10 12:29:39", "2026-11-10 16:11:54"),
            (LOW, "2026-11-12 16:11:54", "2026-11-12 16:20:49"),
            (LOW, "2026-11-16 16:20:49", "2026-11-16 16:46:28"),
            (LOW, "2026-11-18 16:46:28", "2026-11-18 17:01:33"),
        ],
    ),
    # A priority change: High stopped at 14:10:09 (not an answer) and Low, started from the opening,
    # ran to the move to Pending at 14:15:32.
    "INC0084455": (
        "2026-11-17 14:15:32",
        [
            (LOW, "2026-11-17 14:04:57", "2026-11-17 14:15:32"),
            (HIGH, "2026-11-17 14:04:57", "2026-11-17 14:10:09"),
        ],
    ),
    "INC0084457": (
        "2026-11-17 14:30:58",
        [
            (LOW, "2026-11-17 14:26:53", "2026-11-17 14:30:58"),
            (LOW, "2026-11-17 14:54:31", "2026-11-17 14:54:33"),
        ],
    ),
    "INC0084062": (
        "2026-11-09 17:02:14",
        [
            (MODERATE, "2026-11-09 15:34:04", "2026-11-09 17:02:14"),
            (MODERATE, "2026-11-09 17:02:53", "2026-11-09 17:05:00"),
            (MODERATE, "2026-11-11 10:11:57", "2026-11-11 10:50:35"),
            (MODERATE, "2026-11-12 15:42:50", "2026-11-12 16:14:16"),
            (MODERATE, "2026-11-15 11:36:53", "2026-11-15 12:09:01"),
            (MODERATE, "2026-11-15 14:45:54", "2026-11-15 15:34:55"),
        ],
    ),
    "INC0084300": (
        "2026-11-15 13:14:49",
        [
            (HIGH, "2026-11-15 12:22:04", "2026-11-15 13:14:49"),
            (HIGH, "2026-11-15 13:38:46", "2026-11-15 13:55:20"),
        ],
    ),
    # Opened High, raised to Critical: High stopped at 20:55:41, Critical (from the opening) ran to
    # 21:32:28, and then four more Critical cycles.
    "INC0084565": (
        "2026-11-18 21:32:28",
        [
            (HIGH, "2026-11-18 18:59:47", "2026-11-18 20:55:41"),
            (CRITICAL, "2026-11-18 18:59:47", "2026-11-18 21:32:28"),
            (CRITICAL, "2026-11-18 21:32:55", "2026-11-18 21:44:31"),
            (CRITICAL, "2026-11-18 21:47:14", "2026-11-18 22:40:32"),
            (CRITICAL, "2026-11-18 22:49:26", "2026-11-18 22:55:45"),
            (CRITICAL, "2026-11-18 23:35:17", "2026-11-19 00:13:33"),
        ],
    ),
}


def rows_of(name: str) -> list[SlaRow]:
    return [sla(definition, started, ended) for definition, started, ended in TICKETS[name][1]]


def arrangements(rows: list[SlaRow], *, limit: int = 300) -> list[list[SlaRow]]:
    """Every order of the rows when there are few, else a fixed set of shuffles."""
    if len(rows) <= 6:
        return [list(order) for order in itertools.permutations(rows)]
    shuffler = random.Random(20261119)
    found = []
    for _ in range(limit):
        copy = list(rows)
        shuffler.shuffle(copy)
        found.append(copy)
    return found


def one_by_one(rows: list[SlaRow]) -> Cycle | None:
    """The rows one at a time, each folded into what the previous ones left (each its own page)."""
    cycle: Cycle | None = None
    for row in rows:
        cycle, _ = fold(cycle, row)
    return cycle


# --- the request --------------------------------------------------------------------------------


class TestTheCondition:
    """The company's request: the completed rows of the four, and nothing else."""

    @pytest.fixture(autouse=True)
    def the_company(self) -> Iterator[None]:
        with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
            yield

    def test_it_asks_for_the_completed_rows_of_the_four_definitions_and_no_other(self) -> None:
        assert sla_response.scope(four()) == f"slaIN{','.join(FOUR)}^stage=completed"

    def test_with_no_definition_named_it_refuses_to_write_one(self) -> None:
        """A request with no definition would ask for every SLA of the instance."""
        assert not sla_response.ids_given(settings())
        with pytest.raises(ValueError, match="FIRST_RESPONSE_SLA_SYS_IDS"):
            sla_response.scope(settings())

    @pytest.mark.parametrize("exact", [True, False])
    def test_the_request_the_transport_judges_is_well_formed_on_every_branch(
        self, exact: bool
    ) -> None:
        scope = sla_response.scope(four())
        cursor = SyncCursor(
            updated_at=datetime(2026, 11, 19, 9, 0, tzinfo=UTC), sys_id="a" * 32 if exact else None
        )
        query = build_single_query(
            "sys_updated_on", cursor, datetime(2026, 11, 19, 10, 0, tzinfo=UTC), scope=scope
        )
        url = (
            "https://example.invalid/api/now/table/task_sla?sysparm_query="
            f"{query.replace(' ', '%20')}"
            "&sysparm_fields=sys_id,sys_created_on,sys_updated_on,task,sla,start_time,end_time"
            "&sysparm_display_value=false"
        )

        assert request_rules.violations(url) == []
        branches = request_rules.parse_qs_query(url).split("^NQ")
        assert len(branches) == (2 if exact else 1)
        for branch in branches:
            assert scope in branch

    def test_what_it_asks_for_is_the_fields_the_rule_needs_and_nothing_more(self) -> None:
        spec = sla_response.response_spec()

        assert spec.table == "task_sla"
        assert spec.requested == [
            "sys_id",
            "sys_created_on",
            "sys_updated_on",
            "task",
            "sla",
            "start_time",
            "end_time",
        ]

    def test_an_answer_with_another_definition_is_noticed(self) -> None:
        records = [
            record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=LOW),
            record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=OTHER),
            {"sla": {"link": "x", "value": OTHER}},
            {"sla": ""},
            {},
        ]

        assert sla_response.unexpected(records, four()) == [OTHER]

    def test_an_answer_of_the_four_is_fine(self) -> None:
        records = [record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=d) for d in FOUR]

        assert sla_response.unexpected(records, four()) == []


CARD = "c9" * 16
RESOLVED = "ab" * 16


def card_settings(**overrides: object) -> Settings:
    """The four named, and the False Urgent card's definition given by its id."""
    return settings(
        first_response_sla_sys_ids=",".join(FOUR), false_urgent_sla_sys_id=CARD, **overrides
    )


class TestTheDemonstrationsCombinedRead:
    """2026-11-19: the demonstration has the False Urgent card on and the four definitions named.
    A table is asked once a round, so it is one request: the definitions of both, every stage;
    each row is then used for what it is."""

    @staticmethod
    def demo() -> Any:
        return registry.use_registry(registry.load_registry(profile=registry.PROFILE_PDI))

    @staticmethod
    def company() -> Any:
        return registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY))

    def test_it_is_on_only_where_the_card_has_its_own_source_and_the_ids_are_named(self) -> None:
        with self.demo():
            assert sla_response.combined(settings=four())
            assert not sla_response.combined(settings=settings())
        with self.company():
            assert not sla_response.combined(settings=four())

    def test_the_request_names_both_sets_of_definitions_and_no_stage(self) -> None:
        with self.demo():
            both = sla_response.scope(card_settings(resolved_incident_sla_sys_id=RESOLVED))
            by_name = sla_response.scope(card_settings())

        assert both == f"slaIN{','.join((*FOUR, CARD, RESOLVED))}"
        # A definition whose id is not written is asked for by its name, as the card always did.
        assert by_name == f"slaIN{','.join((*FOUR, CARD))}^ORsla.name=Resolved Incident"
        assert "stage" not in both and "stage" not in by_name

    def test_the_card_definition_that_is_also_one_of_the_four_is_named_once(self) -> None:
        chosen = settings(first_response_sla_sys_ids=",".join(FOUR), false_urgent_sla_sys_id=HIGH)
        with self.demo():
            scope = sla_response.scope(chosen)

        assert scope.count(HIGH) == 1

    def test_the_stage_is_asked_for_because_the_rows_are_sorted_by_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sla_response, "get_settings", four)
        with self.demo():
            assert "stage" in sla_response.response_spec().fields
        with self.company():
            assert "stage" not in sla_response.response_spec().fields

    def test_a_completed_row_of_the_four_is_an_answer_and_a_row_of_the_card_is_the_cards(
        self,
    ) -> None:
        done = {
            **record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=LOW),
            "stage": "completed",
        }
        running = {**record("2026-11-17 14:00:00", None, definition=LOW), "stage": "in_progress"}
        cancelled = {
            **record("2026-11-17 14:00:00", "2026-11-17 14:20:00", definition=LOW),
            "stage": "cancelled",
        }
        card_running = {
            **record("2026-11-17 14:00:00", None, definition=CARD),
            "stage": "in_progress",
        }

        answers, staged = sla_response.routes(
            [done, running, cancelled, card_running], card_settings()
        )

        # A cancelled row has a stop too and is not an answer; a running one has none yet.
        assert answers == [done]
        # Rows of the four that are not the card's are not staged for it.
        assert staged == [card_running]

    def test_a_row_of_a_definition_that_is_both_goes_to_both(self) -> None:
        chosen = settings(
            first_response_sla_sys_ids=",".join(FOUR), false_urgent_sla_sys_id=CRITICAL
        )
        done = {
            **record("2026-11-17 14:00:00", "2026-11-17 14:03:00", definition=CRITICAL),
            "stage": "completed",
        }
        running = {
            **record("2026-11-17 15:00:00", None, definition=CRITICAL),
            "stage": "in_progress",
        }

        answers, staged = sla_response.routes([done, running], chosen)

        assert answers == [done] and staged == [done, running]

    def test_the_cards_definitions_are_not_strays_but_any_other_is(self) -> None:
        records = [
            record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=d)
            for d in (LOW, CARD, RESOLVED)
        ]
        with self.demo():
            chosen = card_settings(resolved_incident_sla_sys_id=RESOLVED)
            assert sla_response.unexpected(records, chosen) == []
            stray = [
                *records,
                record("2026-11-17 14:00:00", "2026-11-17 14:10:00", definition=OTHER),
            ]
            assert sla_response.unexpected(stray, chosen) == [OTHER]
            # With one definition asked for by name its id cannot be known: no judgement.
            assert sla_response.unexpected(stray, card_settings()) == []


class TestTheSetting:
    def test_the_ids_are_written_as_the_instance_writes_them(self) -> None:
        chosen = settings(first_response_sla_sys_ids=f" {LOW.upper()} , {MODERATE},,")

        assert chosen.first_response_sla_ids == (LOW, MODERATE)

    def test_the_ids_come_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FIRST_RESPONSE_SLA_SYS_IDS", ",".join(FOUR))

        assert Settings(database_url=DATABASE).first_response_sla_ids == FOUR

    @pytest.mark.parametrize("blank", ["", "  ", " , "])
    def test_nothing_written_is_no_definition(self, blank: str) -> None:
        assert settings(first_response_sla_sys_ids=blank).first_response_sla_ids == ()

    @pytest.mark.parametrize("wrong", ["abc", "z" * 32, LOW + "0", LOW[:-1]])
    def test_an_id_that_cannot_be_a_sys_id_stops_the_start(self, wrong: str) -> None:
        """A typo would not fail anywhere else: the request would come back empty every hour."""
        with pytest.raises(ValidationError, match="not an SLA definition's sys_id"):
            settings(first_response_sla_sys_ids=f"{LOW},{wrong}")

    def test_a_definition_is_written_once(self) -> None:
        with pytest.raises(ValidationError, match="written once"):
            settings(first_response_sla_sys_ids=f"{LOW},{LOW.upper()}")

    def test_there_are_at_most_ten(self) -> None:
        many = ",".join(f"{index:032x}" for index in range(11))
        with pytest.raises(ValidationError, match="at most ten"):
            settings(first_response_sla_sys_ids=many)


# --- one row of an answer -----------------------------------------------------------------------


class TestARowOfAnAnswer:
    def test_a_completed_row_is_read(self) -> None:
        found, skipped = read_row(
            record("2026-11-17 14:04:57", "2026-11-17 14:15:32", updated="2026-11-17 14:15:40")
        )

        assert skipped is None
        assert found == SlaRow(
            TICKET,
            LOW,
            at("2026-11-17 14:04:57"),
            at("2026-11-17 14:15:32"),
            at("2026-11-17 14:15:40"),
        )

    def test_a_reference_arrives_as_its_id_or_as_an_object(self) -> None:
        plain, _ = read_row(record("2026-11-17 14:04:57", "2026-11-17 14:15:32"))
        wrapped, _ = read_row(
            record(
                "2026-11-17 14:04:57", "2026-11-17 14:15:32", task={"link": "x", "value": TICKET}
            )
        )

        assert plain is not None and wrapped == plain

    def test_a_row_without_a_stop_is_a_running_one_the_condition_let_in(self) -> None:
        for ended in (None, ""):
            found, skipped = read_row(record("2026-11-17 14:04:57", ended))

            assert found is None and skipped == sla_response.SKIP_NO_TIME

    def test_a_row_that_stops_before_it_starts_is_not_used(self) -> None:
        found, skipped = read_row(record("2026-11-17 14:15:32", "2026-11-17 14:04:57"))

        assert found is None and skipped == sla_response.SKIP_REVERSED

    @pytest.mark.parametrize("task", [None, "", "INC0084455", "g" * 32, "a" * 31])
    def test_a_row_that_names_no_ticket_is_not_used(self, task: str | None) -> None:
        found, skipped = read_row(record("2026-11-17 14:04:57", "2026-11-17 14:15:32", task=task))

        assert found is None and skipped == sla_response.SKIP_NO_TICKET

    def test_a_time_the_instance_did_not_write_in_its_own_form_is_not_used(self) -> None:
        found, skipped = read_row(record("17/11/2026 14:04", "2026-11-17 14:15:32"))

        assert found is None and skipped == sla_response.SKIP_NO_TIME

    def test_a_row_without_its_own_clock_takes_its_stop_for_it(self) -> None:
        found, _ = read_row(record("2026-11-17 14:04:57", "2026-11-17 14:15:32", updated=None))

        assert found is not None and found.updated == at("2026-11-17 14:15:32")


# --- the rule -----------------------------------------------------------------------------------


class TestTheOwnersTickets:
    @pytest.mark.parametrize("name", sorted(TICKETS))
    def test_the_answer_is_the_end_of_the_first_cycle(self, name: str) -> None:
        cycle, _ = first_cycle(rows_of(name))

        assert cycle is not None
        assert cycle.ended == at(TICKETS[name][0])

    @pytest.mark.parametrize("name", sorted(TICKETS))
    def test_whatever_order_the_rows_arrive_in_in_one_read(self, name: str) -> None:
        expected = at(TICKETS[name][0])

        for order in arrangements(rows_of(name)):
            cycle, _ = first_cycle(order)

            assert cycle is not None and cycle.ended == expected

    @pytest.mark.parametrize("name", sorted(TICKETS))
    def test_whatever_order_the_rows_arrive_in_one_page_at_a_time(self, name: str) -> None:
        """Each row a page of its own, folded into what the pages before left stored."""
        expected = at(TICKETS[name][0])

        for order in arrangements(rows_of(name)):
            cycle = one_by_one(order)

            assert cycle is not None and cycle.ended == expected

    def test_a_priority_change_ends_at_the_later_of_the_two_definitions(self) -> None:
        cycle, steps = first_cycle(rows_of("INC0084455"))

        assert cycle == Cycle(
            at("2026-11-17 14:04:57"), at("2026-11-17 14:15:32"), at("2026-11-17 14:15:32")
        )
        assert [outcome for _row, outcome in steps] == [sla_response.OPENED, sla_response.EXTENDED]

    def test_the_cycles_after_the_first_are_ignored(self) -> None:
        _cycle, steps = first_cycle(rows_of("INC0083386"))

        assert [outcome for _row, outcome in steps] == [sla_response.OPENED] + [
            sla_response.LATER_CYCLE
        ] * 8

    def test_a_ticket_raised_to_critical_keeps_the_end_of_its_first_cycle(self) -> None:
        cycle, steps = first_cycle(rows_of("INC0084565"))

        assert cycle is not None and cycle.started == at("2026-11-18 18:59:47")
        assert [outcome for _row, outcome in steps].count(sla_response.LATER_CYCLE) == 4


class TestEdges:
    def test_nothing_stored_the_earliest_row_opens_the_cycle(self) -> None:
        cycle, outcome = fold(None, sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00"))

        assert outcome == sla_response.OPENED
        assert cycle.started == at("2026-11-17 14:00:00")

    def test_the_same_row_twice_changes_nothing(self) -> None:
        row = sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00")
        cycle, _ = fold(None, row)

        again, outcome = fold(cycle, row)

        assert (again, outcome) == (cycle, sla_response.REPEATED)

    def test_a_row_that_started_with_the_cycle_joins_it_whichever_came_first(self) -> None:
        """Two definitions with one start - even when one is zero seconds long."""
        zero = sla(HIGH, "2026-11-17 14:00:00", "2026-11-17 14:00:00")
        long = sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00")

        for order in ([zero, long], [long, zero]):
            assert one_by_one(order) == Cycle(
                at("2026-11-17 14:00:00"), at("2026-11-17 14:10:00"), at("2026-11-17 14:10:00")
            )

    def test_a_row_that_starts_where_the_cycle_ended_is_the_next_cycle(self) -> None:
        first = sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00")
        next_ = sla(LOW, "2026-11-17 14:10:00", "2026-11-17 14:20:00")

        cycle, outcome = fold(fold(None, first)[0], next_)

        assert outcome == sla_response.LATER_CYCLE and cycle.ended == at("2026-11-17 14:10:00")

    def test_a_row_that_ended_before_the_stored_cycle_began_replaces_it(self) -> None:
        """The stored one was a later cycle: it was read first, the real first one comes now."""
        later = sla(LOW, "2026-11-17 15:00:00", "2026-11-17 15:10:00")
        earlier = sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00")

        cycle, outcome = fold(fold(None, later)[0], earlier)

        assert outcome == sla_response.REPLACED_EARLIER
        assert cycle == Cycle(at("2026-11-17 14:00:00"), at("2026-11-17 14:10:00"), earlier.updated)

    def test_a_row_that_overlaps_the_start_of_the_cycle_extends_it_backwards(self) -> None:
        stored, _ = fold(None, sla(LOW, "2026-11-17 14:05:00", "2026-11-17 14:10:00"))

        cycle, outcome = fold(stored, sla(HIGH, "2026-11-17 14:00:00", "2026-11-17 14:07:00"))

        assert outcome == sla_response.EXTENDED
        assert (cycle.started, cycle.ended) == (
            at("2026-11-17 14:00:00"),
            at("2026-11-17 14:10:00"),
        )

    def test_the_newest_clock_of_the_rows_is_kept(self) -> None:
        stored, _ = fold(
            None,
            sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00", updated="2026-11-17 14:10:30"),
        )

        cycle, outcome = fold(
            stored,
            sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00", updated="2026-11-17 16:00:00"),
        )

        assert outcome == sla_response.REPEATED
        assert cycle.updated == at("2026-11-17 16:00:00")

    def test_no_rows_no_cycle(self) -> None:
        assert first_cycle([]) == (None, [])

    def test_the_stored_cycle_is_the_start_of_the_next_read(self) -> None:
        stored, _ = first_cycle([sla(LOW, "2026-11-17 14:00:00", "2026-11-17 14:10:00")])

        cycle, steps = first_cycle(
            [
                sla(LOW, "2026-11-17 14:30:00", "2026-11-17 14:40:00"),
                sla(HIGH, "2026-11-17 14:00:00", "2026-11-17 14:12:00"),
            ],
            stored,
        )

        assert cycle is not None and cycle.ended == at("2026-11-17 14:12:00")
        assert [outcome for _row, outcome in steps] == [
            sla_response.EXTENDED,
            sla_response.LATER_CYCLE,
        ]
