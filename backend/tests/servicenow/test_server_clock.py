"""The instance's own clock, read from the ``Date`` header of an answer, beside ours.

The header is always GMT, so it says what time the instance thinks it is whatever zone the instance
or the account shows people. ``clocks_of`` puts it next to our clock with the error it cannot beat:
whole-second resolution plus half the round trip.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.jobs.servicenow_time_canary import clocks_of
from app.services.servicenow import ServiceNowClient
from app.services.servicenow.client import server_date
from app.services.servicenow.exceptions import ServiceNowNotFoundError

from .conftest import json_response, result_response

ClientFactory = Callable[..., ServiceNowClient]


def answered_with(date: str | None) -> httpx.Response:
    response = result_response([])
    if date is not None:
        response.headers["Date"] = date
    return response


class TestTheDateHeader:
    def test_it_is_read_as_utc_whatever_the_instance_shows_people(self) -> None:
        response = answered_with("Mon, 02 Nov 2026 11:05:10 GMT")

        assert server_date(response) == datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC)

    @pytest.mark.parametrize("header", [None, "", "yesterday", "Mon, 32 Nov 2026 11:05:10 GMT"])
    def test_a_missing_or_malformed_header_is_no_clock_not_an_error(
        self, header: str | None
    ) -> None:
        assert server_date(answered_with(header)) is None

    def test_the_client_keeps_the_clock_of_the_last_answer(
        self, make_client: ClientFactory
    ) -> None:
        client = make_client(lambda _request: answered_with("Mon, 02 Nov 2026 11:05:10 GMT"))
        assert client.server_date is None

        client.get_records("incident")

        assert client.server_date == datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC)

    def test_an_answer_without_the_header_keeps_the_earlier_clock(
        self, make_client: ClientFactory
    ) -> None:
        dates = iter(["Mon, 02 Nov 2026 11:05:10 GMT", None])
        client = make_client(lambda _request: answered_with(next(dates)))

        client.get_records("incident")
        client.get_records("incident")

        assert client.server_date == datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC)

    def test_an_error_answer_carries_the_clock_too(self, make_client: ClientFactory) -> None:
        def refuse(_request: httpx.Request) -> httpx.Response:
            response = json_response({"error": {"message": "no"}}, 404)
            response.headers["Date"] = "Mon, 02 Nov 2026 11:05:10 GMT"
            return response

        client = make_client(refuse)

        with pytest.raises(ServiceNowNotFoundError):
            client.get_records("incident")

        assert client.server_date == datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC)


class TestTheTwoClocksSideBySide:
    ASKED = datetime(2026, 11, 2, 11, 5, 9, 400_000, tzinfo=UTC)
    ANSWERED = datetime(2026, 11, 2, 11, 5, 10, 200_000, tzinfo=UTC)

    def test_an_instance_clock_inside_the_error_agrees_and_reads_as_israel_time(self) -> None:
        clocks = clocks_of(datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC), self.ASKED, self.ANSWERED)

        assert clocks["within_tolerance"] is True
        assert clocks["instance_clock_in_viewer_zone"] == "2026-11-02T13:05:10+02:00"
        assert clocks["our_clock_in_viewer_zone"] == "2026-11-02T13:05:09+02:00"
        assert clocks["instance_minus_ours_seconds"] == pytest.approx(0.2)
        assert clocks["tolerance_seconds"] == pytest.approx(1.4)

    def test_an_instance_two_minutes_off_does_not_agree(self) -> None:
        late = datetime(2026, 11, 2, 11, 5, 10, tzinfo=UTC) + timedelta(minutes=2)

        clocks = clocks_of(late, self.ASKED, self.ANSWERED)

        assert clocks["within_tolerance"] is False
        assert clocks["instance_minus_ours_seconds"] == pytest.approx(120.2)

    def test_an_answer_without_a_clock_says_so(self) -> None:
        clocks = clocks_of(None, self.ASKED, self.ANSWERED)

        assert clocks["instance_clock_utc"] is None and "Date" in str(clocks["note"])
