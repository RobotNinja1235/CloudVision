"""The time written in the address of a request, in Israel's clock (owner, 2026-11-06).

Israel's clock is the only one the product knows, so the address of every request says the hour on
the wall. The instance reads plain text such as ``2026-11-06 15:03:42`` as UTC whatever zone the
account shows, and a ``javascript:gs.dateGenerate('2026-11-06','17:03:42')`` in the account's zone
(both measured on the demonstration instance on 2026-11-06). So the zone ``Asia/Jerusalem`` is
written with the second form, and these tests pin everything that depends on that: what is written,
what the wire rules let through, how the window is read back from an address, that every builder of
a query follows the one switch, and that an account in another zone is caught from its answer
instead of silently reading every window hours away.

The suite itself runs on the zone UTC (``conftest.py``), the plain form the older tests assert.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import pytest

from app.core.config import get_settings
from app.services.servicenow import request_rules, request_url, time_evidence, timebase, zone_guard
from app.services.servicenow.client import ServiceNowClient, query_shape
from app.services.servicenow.conversion import format_servicenow_timestamp
from app.services.servicenow.exceptions import ServiceNowZoneMismatchError
from app.services.sync.cursor import (
    SyncCursor,
    build_boundary_query,
    build_forward_query,
    build_single_query,
)

from .conftest import result_response

ClientFactory = Callable[..., ServiceNowClient]

#: 17:03:42 in Israel (winter time, UTC+2).
WINTER = datetime(2026, 11, 6, 15, 3, 42, tzinfo=UTC)
#: 12:00:00 in Israel (summer time, UTC+3).
SUMMER = datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC)


def zoned(day: str, clock: str) -> str:
    return f"javascript:gs.dateGenerate('{day}','{clock}')"


def address(query: str) -> str:
    """A request address as the HTTP client puts it on the wire (percent-encoded)."""
    return "https://x.invalid/api/now/table/incident?" + urlencode({"sysparm_query": query})


def window(low: str, high: str) -> str:
    return f"sys_updated_on>={low}^sys_updated_on<={high}^ORDERBYsys_updated_on^ORDERBYsys_id"


def row(value: str, shown: str) -> dict[str, Any]:
    return {
        "sys_id": {"value": "a" * 32, "display_value": "a" * 32},
        "sys_updated_on": {"value": value, "display_value": shown},
    }


def use_zone(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("SERVICENOW_QUERY_LITERAL_ZONE", name)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _settings_are_read_afresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def israel(monkeypatch: pytest.MonkeyPatch) -> None:
    use_zone(monkeypatch, "Asia/Jerusalem")


ISRAEL_QUERY = window(zoned("2026-11-06", "17:01:09"), zoned("2026-11-06", "18:06:11"))


class TestWhatIsWritten:
    def test_israel_is_written_as_the_hour_on_the_wall(self, israel: None) -> None:
        assert format_servicenow_timestamp(WINTER) == zoned("2026-11-06", "17:03:42")
        assert format_servicenow_timestamp(SUMMER) == zoned("2026-07-01", "12:00:00")

    def test_the_zone_utc_still_writes_plain_text(self) -> None:
        assert format_servicenow_timestamp(WINTER) == "2026-11-06 15:03:42"

    def test_plain_text_is_utc_whatever_zone_is_configured(self, israel: None) -> None:
        assert timebase.read_literal("2026-11-06 15:03:42") == WINTER

    def test_every_instant_around_both_clock_changes_reads_back_as_itself(
        self, israel: None
    ) -> None:
        compared = 0
        for start in (datetime(2026, 10, 23, tzinfo=UTC), datetime(2027, 3, 24, tzinfo=UTC)):
            moment = start
            while moment < start + timedelta(days=4):
                assert timebase.read_literal(timebase.render_literal(moment)) == moment, moment
                compared += 1
                moment += timedelta(minutes=29, seconds=17)
        assert compared > 300

    def test_the_hour_a_clock_repeats_is_written_as_utc_text_not_as_a_wall_clock(
        self, israel: None
    ) -> None:
        # 01:30 on 2026-10-25 happens twice in Israel: at 22:30 UTC (summer time) and 23:30 UTC.
        first = datetime(2026, 10, 24, 22, 30, tzinfo=UTC)
        second = datetime(2026, 10, 24, 23, 30, tzinfo=UTC)

        assert format_servicenow_timestamp(first) == "2026-10-24 22:30:00"
        assert format_servicenow_timestamp(second) == "2026-10-24 23:30:00"
        # ... and the next instant is unambiguous again: 02:00, winter time.
        after = datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
        assert format_servicenow_timestamp(after) == zoned("2026-10-25", "02:00:00")

    def test_an_expression_built_from_digits_only(self, israel: None) -> None:
        text = format_servicenow_timestamp(WINTER)

        assert timebase.ZONED_LITERAL.fullmatch(text) is not None

    def test_the_readable_form_of_an_address_keeps_the_expression_as_it_is(self) -> None:
        sent = address(ISRAEL_QUERY)

        assert request_url.readable_url(sent).endswith("sysparm_query=" + ISRAEL_QUERY)
        assert time_evidence.query_of(sent) == ISRAEL_QUERY


class TestTheWireRules:
    def test_a_window_of_two_gs_date_generates_is_accepted(self, israel: None) -> None:
        assert request_rules.violations(address(ISRAEL_QUERY)) == []

    def test_a_plain_bound_beside_a_zoned_one_is_accepted(self, israel: None) -> None:
        query = window("2026-11-06 15:01:09", zoned("2026-11-06", "18:06:11"))

        assert request_rules.violations(address(query)) == []

    @pytest.mark.parametrize(
        "value",
        [
            "javascript:gs.daysAgo(1)",
            "javascript:gs.dateGenerate('2026-11-06','17:03:42');gs.log('x')",
            "javascript:gs.dateGenerate('2026-11-06')",
            'javascript:gs.dateGenerate("2026-11-06","17:03:42")',
            "javascript:gs.dateGenerate('2026-11-06','17:03')",
            "javascript:gs.dateGenerate('06-11-2026','17:03:42')",
        ],
    )
    def test_any_other_javascript_is_never_sent(self, israel: None, value: str) -> None:
        query = window(value, zoned("2026-11-06", "18:06:11"))

        found = request_rules.violations(address(query))

        assert any("javascript" in item for item in found), found

    def test_the_expression_is_only_for_a_comparison_of_a_time(self, israel: None) -> None:
        query = f"short_descriptionLIKE{zoned('2026-11-06', '17:03:42')}"

        assert any("javascript" in item for item in request_rules.violations(address(query)))

    def test_a_bare_javascript_condition_is_still_refused(self, israel: None) -> None:
        query = f"{zoned('2026-11-06', '17:03:42')}^ORDERBYsys_id"

        assert any("javascript" in item for item in request_rules.violations(address(query)))

    def test_a_wall_clock_in_the_hour_that_repeats_names_no_instant_and_is_refused(
        self, israel: None
    ) -> None:
        query = window(zoned("2026-10-25", "01:30:00"), zoned("2026-10-25", "03:00:00"))

        found = request_rules.violations(address(query))

        assert any("single instant" in item for item in found), found

    def test_a_window_is_judged_by_its_instants_not_by_its_text(self, israel: None) -> None:
        # 15:30 UTC (plain) as the lower bound, 17:00 in Israel = 15:00 UTC as the upper: empty.
        backwards = window("2026-11-06 15:30:00", zoned("2026-11-06", "17:00:00"))
        # 15:00 UTC as the lower bound, 18:00 in Israel = 16:00 UTC as the upper: fine.
        forwards = window("2026-11-06 15:00:00", zoned("2026-11-06", "18:00:00"))

        found = request_rules.violations(address(backwards))
        assert any("after the upper" in item for item in found), found
        assert request_rules.violations(address(forwards)) == []

    def test_a_zoned_lower_bound_still_needs_its_upper_one(self, israel: None) -> None:
        query = f"sys_updated_on>={zoned('2026-11-06', '17:01:09')}^ORDERBYsys_id"

        found = request_rules.violations(address(query))

        assert any("no upper one" in item for item in found), found


class TestReadingAnAddressBack:
    def test_the_log_shape_masks_an_expression_like_any_other_time(self) -> None:
        query = ISRAEL_QUERY + "^sys_id=0123456789abcdef0123456789abcdef"

        assert query_shape(query) == (
            "sys_updated_on>=<T>^sys_updated_on<=<T>^ORDERBYsys_updated_on^ORDERBYsys_id"
            "^sys_id=<id>"
        )

    def test_the_trace_names_the_instant_and_the_wall_clock_of_each_bound(
        self, israel: None
    ) -> None:
        trace = timebase.trace_of(ISRAEL_QUERY)

        assert trace is not None and len(trace) == 2
        assert [item["utc"] for item in trace] == [
            "2026-11-06T15:01:09+00:00",
            "2026-11-06T16:06:11+00:00",
        ]
        assert trace[0]["viewer"] == "2026-11-06T17:01:09+02:00"
        assert trace[0]["literal"] == zoned("2026-11-06", "17:01:09")

    def test_the_window_of_a_query_is_the_same_instants_in_either_form(self, israel: None) -> None:
        plain = window("2026-11-06 15:01:09", "2026-11-06 16:06:11")

        expected = (
            datetime(2026, 11, 6, 15, 1, 9, tzinfo=UTC),
            datetime(2026, 11, 6, 16, 6, 11, tzinfo=UTC),
        )
        assert time_evidence.window_of(ISRAEL_QUERY) == expected
        assert time_evidence.window_of(plain) == expected

    def test_a_row_inside_a_zoned_window_proves_the_text_is_read_as_configured(
        self, israel: None
    ) -> None:
        rows = [{"sys_updated_on": "2026-11-06 15:34:28"}]

        (found,) = time_evidence.check_window(ISRAEL_QUERY, rows)

        assert (found.inside, found.outside) == (1, 0)

    def test_a_row_after_the_window_shows_the_account_reads_the_text_in_an_earlier_zone(
        self, israel: None
    ) -> None:
        """An account in UTC reads 17:01-18:06 as UTC: the window it applied sits two hours late."""
        rows = [{"sys_updated_on": "2026-11-06 17:34:28"}]

        (found,) = time_evidence.check_window(ISRAEL_QUERY, rows)

        assert (found.inside, found.after) == (0, 1)


_AT = datetime(2026, 11, 6, 14, 59, 30, tzinfo=UTC)
_EXACT = SyncCursor(updated_at=_AT, sys_id="a" * 32)
_INEXACT = SyncCursor(updated_at=_AT)
_TO = datetime(2026, 11, 6, 16, 6, 11, tzinfo=UTC)

BUILDERS: dict[str, Callable[[], str]] = {
    "an exact cursor": lambda: build_single_query("sys_updated_on", _EXACT, _TO),
    "an inexact cursor": lambda: build_single_query("sys_updated_on", _INEXACT, _TO),
    "the boundary of a second": lambda: build_boundary_query("sys_updated_on", _EXACT),
    "the forward query": lambda: build_forward_query("sys_updated_on", _EXACT, _TO, inclusive=True),
}


class TestEveryBuilderFollowsTheSwitch:
    @pytest.mark.parametrize("name", list(BUILDERS))
    def test_the_israel_query_names_the_same_instants_as_the_utc_one(
        self, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        build = BUILDERS[name]
        in_utc = build()
        use_zone(monkeypatch, "Asia/Jerusalem")
        in_israel = build()

        def instants(query: str) -> list[datetime]:
            return [
                timebase.read_literal(found)
                for found in re.findall(timebase.LITERAL_PATTERN, query)
            ]

        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", in_israel) is None
        assert "gs.dateGenerate" in in_israel
        assert instants(in_israel) == instants(in_utc) != []
        assert request_rules.violations(address(in_israel)) == [], in_israel


class TestTheAccountsZoneIsCheckedOnItsAnswer:
    def test_an_account_in_the_configured_zone_passes(self, israel: None) -> None:
        rows = [
            row("2026-11-06 15:34:28", "2026-11-06 17:34:28"),
            row("2026-07-01 09:00:00", "2026-07-01 12:00:00"),  # summer time: each its own offset
        ]

        zone_guard.check(ISRAEL_QUERY, "all", rows)

    def test_an_account_in_another_zone_is_caught(self, israel: None) -> None:
        rows = [row("2026-11-06 15:34:28", "2026-11-06 07:34:28")]  # Los Angeles

        with pytest.raises(ServiceNowZoneMismatchError) as caught:
            zone_guard.check(ISRAEL_QUERY, "all", rows)

        message = str(caught.value)
        assert "Asia/Jerusalem" in message and "2026-11-06 15:34:28" in message
        assert "SERVICENOW_QUERY_LITERAL_ZONE=UTC" in message

    @pytest.mark.parametrize("display", ["false", "true", False, True])
    def test_a_one_sided_answer_cannot_say_and_is_not_judged(
        self, israel: None, display: object
    ) -> None:
        zone_guard.check(ISRAEL_QUERY, display, [{"sys_updated_on": "2026-11-06 15:34:28"}])

    def test_a_request_in_plain_text_does_not_depend_on_the_account_zone(
        self, israel: None
    ) -> None:
        plain = window("2026-11-06 15:01:09", "2026-11-06 16:06:11")

        zone_guard.check(plain, "all", [row("2026-11-06 15:34:28", "2026-11-06 07:34:28")])

    def test_the_zone_utc_does_not_depend_on_it_either(self) -> None:
        zone_guard.check(ISRAEL_QUERY, "all", [row("2026-11-06 15:34:28", "2026-11-06 07:34:28")])

    def test_rows_without_the_window_field_say_nothing(self, israel: None) -> None:
        zone_guard.check(ISRAEL_QUERY, "all", [{"number": {"value": "INC1"}}])

    def test_the_client_refuses_the_answer_before_any_row_is_used(
        self, israel: None, make_client: ClientFactory
    ) -> None:
        shown_in_los_angeles = [row("2026-11-06 15:34:28", "2026-11-06 07:34:28")]
        client = make_client(lambda _request: result_response(shown_in_los_angeles))

        with pytest.raises(ServiceNowZoneMismatchError):
            client.get_records("incident", query=ISRAEL_QUERY, display_value="all")
        with pytest.raises(ServiceNowZoneMismatchError):
            client.get_records_envelope("incident", query=ISRAEL_QUERY, display_value="all")

    def test_the_client_returns_the_rows_when_the_zones_agree(
        self, israel: None, make_client: ClientFactory
    ) -> None:
        rows = [row("2026-11-06 15:34:28", "2026-11-06 17:34:28")]
        client = make_client(lambda _request: result_response(rows))

        assert client.get_records("incident", query=ISRAEL_QUERY, display_value="all") == rows
