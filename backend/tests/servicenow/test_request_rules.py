"""The wire rules for a request to ServiceNow (A01-A18, brief #2 section 31).

The rules read the final URL and nothing else - not the registry, not a plan - so a plan that is
wrong in the same way as the registry it was built from is still caught here. The last group sends
every query the code can build through them.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.services.activity_children.window_files import build_query as files_query
from app.services.servicenow import request_rules as rules
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.registry import get_registry
from app.services.sync.cursor import SyncCursor, build_single_query
from app.services.sync.first_response_plan import CohortTicket
from app.services.sync.first_response_plan import build_cohort_query as journal_query
from app.services.sync.user_contacts_plan import Selection
from app.services.sync.user_contacts_plan import build_query as users_query
from app.services.sync.variables_plan import build_query as variables_query

ID_A = "a" * 32
ID_B = "b" * 32
LOW = "2026-10-18 01:30:09"
HIGH = "2026-10-19 15:06:11"
WINDOW = f"sys_updated_on>={LOW}^sys_updated_on<={HIGH}"
NOW = datetime(2026, 10, 19, 15, 6, 11, tzinfo=UTC)


def url(query: str | None = None, **params: str) -> str:
    sent: dict[str, str] = dict(params)
    if query is not None:
        sent["sysparm_query"] = query
    return str(httpx.URL("https://x.invalid/api/now/table/incident", params=sent))


def problems(query: str | None = None, **params: str) -> list[str]:
    return rules.violations(url(query, **params))


class TestParameters:
    def test_the_reference_link_switch_is_known_and_only_true_or_false(self) -> None:
        assert problems(WINDOW, sysparm_exclude_reference_link="true") == []
        assert problems(WINDOW, sysparm_exclude_reference_link="false") == []
        assert any(
            "sysparm_exclude_reference_link" in item
            for item in problems(WINDOW, sysparm_exclude_reference_link="yes")
        )

    def test_a01_a_parameter_the_system_does_not_send_is_refused(self) -> None:
        assert any("sysparm_fieldz" in item for item in problems(sysparm_fieldz="number"))

    def test_a02_a_parameter_sent_twice_is_refused(self) -> None:
        twice = "https://x.invalid/api/now/table/incident?sysparm_fields=a&sysparm_fields=b"

        assert any("sent 2 times" in item for item in rules.violations(twice))

    def test_a03_fields_must_be_clean_dotted_names_once_each(self) -> None:
        assert problems(sysparm_fields="number,caller_id.name,requested_for.mobile_phone") == []
        assert problems(sysparm_fields="number, state")
        assert problems(sysparm_fields="number,,state")
        assert problems(sysparm_fields="number,number")
        assert problems(sysparm_fields="Number")
        assert problems(sysparm_fields="u_cpu;drop")

    def test_a04_limit_offset_and_display_value_are_checked(self) -> None:
        assert problems(sysparm_limit="2000", sysparm_offset="0", sysparm_display_value="all") == []
        assert problems(sysparm_limit="0")
        assert problems(sysparm_limit="100000")
        assert problems(sysparm_limit="ten")
        assert problems(sysparm_offset="-1")
        assert problems(sysparm_display_value="yes")

    def test_a05_only_the_table_and_attachment_endpoints_are_read(self) -> None:
        assert rules.violations("https://x.invalid/api/now/table/incident") == []
        assert rules.violations(f"https://x.invalid/api/now/attachment/{ID_A}/file") == []
        assert rules.violations("https://x.invalid/api/now/stats/incident")
        assert rules.violations("https://x.invalid/api/now/table/Incident")
        assert rules.violations("https://x.invalid/xmlstats.do")


class TestQueryGrammar:
    def test_a06_an_empty_condition_is_refused_wherever_it_is(self) -> None:
        assert problems(f"state=1^^{WINDOW}")
        assert problems(f"^{WINDOW}")
        assert problems(f"{WINDOW}^")

    def test_a07_every_branch_of_a_union_needs_a_condition(self) -> None:
        assert problems(f"{WINDOW}^NQ")
        assert problems(f"NQ{WINDOW}")  # a union that starts with an empty branch

    def test_a08_a_token_that_is_not_a_condition_is_refused(self) -> None:
        assert problems(f"{WINDOW}^state")
        assert problems(f"{WINDOW}^State=1")
        assert problems(f"{WINDOW}^ORDERBY")
        assert problems("javascript:gs.nowDateTime()")

    def test_a09_a_time_literal_must_be_complete(self) -> None:
        assert problems("sys_updated_on>=2026-10-18")
        assert problems("sys_updated_on>=2026-10-18 01:30")
        assert problems("sys_updated_on>=")

    def test_a10_a_window_the_wrong_way_round_is_refused(self) -> None:
        assert problems(f"sys_updated_on>={HIGH}^sys_updated_on<={LOW}")

    def test_a11_the_cursor_clock_needs_both_bounds_but_a_baseline_floor_does_not(self) -> None:
        assert problems(f"sys_updated_on>={LOW}")
        assert problems(f"{WINDOW}^request_item.sys_created_on>=2026-10-15 00:00:00") == []

    def test_a12_a_scope_on_some_branches_and_not_all_is_refused(self) -> None:
        scoped = f"active=true^{WINDOW}"
        leaked = f"{WINDOW}"

        assert problems(f"{scoped}^NQ{scoped}") == []
        assert any("some NQ branches" in item for item in problems(f"{scoped}^NQ{leaked}"))

    def test_a12b_the_journal_window_is_on_sys_created_on_and_needs_both_ends(self) -> None:
        """The journal has no ``sys_updated_on``; its window is on ``sys_created_on`` and is a
        position, like the other clock: one branch of a union may carry it, one may name tickets."""
        scope = "name=incident^element=comments"
        window = f"sys_created_on>={LOW}^sys_created_on<={HIGH}"
        whole = f"element_idIN{ID_A},{ID_B}"

        assert problems(f"{scope}^{window}") == []
        assert problems(f"{scope}^{window}^NQ{scope}^{whole}") == []
        assert problems(f"{scope}^sys_created_on>={LOW}")  # a lower bound alone is not a window
        assert problems(f"{scope}^sys_created_on>={HIGH}^sys_created_on<={LOW}")  # wrong way round
        # The scope itself still has to be on every branch.
        assert any("some NQ branches" in item for item in problems(f"{window}^NQ{scope}^{whole}"))

    def test_a13_identity_lists_are_checked(self) -> None:
        assert problems(f"sys_idIN{ID_A},{ID_B}") == []
        assert problems(f"sys_idIN{ID_A},{ID_A}")
        assert problems(f"sys_idIN{ID_A},")
        assert problems("sys_idINnot-an-id")
        crowd = ",".join(f"{n:032x}" for n in range(rules.MAX_IN_IDS + 1))
        assert problems(f"sys_idIN{crowd}")

    def test_a14_orderby_and_ordinary_conditions_are_accepted(self) -> None:
        query = (
            f"{WINDOW}^state!=4^short_descriptionSTARTSWITHAdditional Amount of"
            "^ORDERBYsys_updated_on^ORDERBYsys_id"
        )

        assert problems(query) == []


class TestTheTransportRefusesBeforeItSpendsAnything:
    def test_a15_a_malformed_request_never_leaves_and_is_never_counted(
        self, make_client: Callable[..., ServiceNowClient]
    ) -> None:
        sent: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, json={"result": []})

        client = make_client(handler)

        with pytest.raises(ServiceNowError, match="malformed"):
            client.get_records("incident", query="state=1^^state=2")

        assert sent == []


class TestEveryQueryTheCodeBuildsPasses:
    def test_a16_the_keyset_query_in_each_of_its_shapes(self) -> None:
        exact = SyncCursor(updated_at=NOW, sys_id=ID_A)
        inexact = SyncCursor(updated_at=NOW)
        to = NOW + timedelta(hours=1)

        for cursor in (exact, inexact):
            for scope in ("", "active=true", "state!=4^active=true"):
                query = build_single_query("sys_updated_on", cursor, to, scope=scope)
                assert problems(query) == [], query

    def test_a17_the_variables_query_with_two_and_with_three_clocks(self) -> None:
        source = get_registry().source("request_variables")
        common = {
            "ownership_from": NOW - timedelta(days=1),
            "option_from": NOW - timedelta(days=1),
            "window_to": NOW,
        }

        two = variables_query(source, **common)
        three = variables_query(source, **common, definition_from=NOW - timedelta(days=1))

        assert two.count("^NQ") == 1 and three.count("^NQ") == 2
        assert problems(two) == [] and problems(three) == []

    def test_a18_the_people_query_for_new_and_for_known_users(self) -> None:
        ids = tuple(f"{n:032x}" for n in range(1, 31))
        both = Selection(
            pending=ids[:10], known=ids[10:], oldest_check=NOW - timedelta(days=1), deferred=0
        )
        only_new = Selection(pending=ids[:10], known=(), oldest_check=None, deferred=0)

        for selection in (both, only_new):
            query = users_query(selection, overlap=timedelta(seconds=300), window_to=NOW)
            assert problems(query) == [], query

    def test_a19_the_people_query_names_only_the_new_users(self) -> None:
        ids = tuple(f"{n:032x}" for n in range(1, 31))
        selection = Selection(
            pending=ids[:3], known=ids[3:], oldest_check=NOW - timedelta(days=1), deferred=0
        )

        query = users_query(selection, overlap=timedelta(seconds=300), window_to=NOW)

        assert all(known not in query for known in ids[3:])
        assert all(new in query for new in ids[:3])

    def test_a20_the_files_query_with_and_without_pulled_activities(self) -> None:
        low = NOW - timedelta(hours=1)
        pulled = tuple(f"{n:032x}" for n in range(1, 21))

        with_activities = files_query(pulled, files_from=low, window_to=NOW)
        alone = files_query((), files_from=low, window_to=NOW)

        assert with_activities.count("^NQ") == 1 and alone.count("^NQ") == 0
        for query in (with_activities, alone):
            assert problems(query) == [], query

    def test_a21_the_journal_query_for_known_and_for_new_tickets(self) -> None:
        source = get_registry().source("first_response")
        overlap = timedelta(seconds=300)
        known = [
            CohortTicket(f"{n:032x}", NOW, "caller", checked_through=NOW - timedelta(hours=1))
            for n in range(1, 40)
        ]
        new = [CohortTicket(f"{n:032x}", NOW, "caller") for n in range(100, 110)]

        for cohort in (known, new, [*known, *new]):
            query, _ = journal_query(source, cohort, overlap=overlap, window_to=NOW)
            assert problems(query) == [], query
        window_only, _ = journal_query(source, known, overlap=overlap, window_to=NOW)
        assert "element_idIN" not in window_only  # no ticket read before is named
