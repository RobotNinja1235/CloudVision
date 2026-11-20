"""The address of a request, as sent and as a person reads it.

The readable form is what an operator copies into a browser to see whether the instance answers
``{"result": []}``, so it has to be the *same request*: nothing lost, nothing added, and no
character that changes what the address means.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, unquote, urlsplit

import httpx
import pytest

from app.services.servicenow.request_url import exact_url, readable_url

HOST = "https://dev285329.service-now.com"
WINDOW = "sys_updated_on>=2026-10-28 01:05:09^sys_updated_on<=2026-10-28 02:06:11"
QUERY = f"{WINDOW}^ORDERBYsys_updated_on^ORDERBYsys_id"
FIELDS = "priority,urgency,impact,opened_at,caller_id.name,u_custom_variable_2"


def sent(params: dict[str, object], table: str = "incident") -> httpx.URL:
    """The URL the client would put on the wire for these parameters."""
    request = httpx.Client(base_url=HOST).build_request(
        "GET", f"/api/now/table/{table}", params=params
    )
    return request.url


class TestAsTheInstanceLogsIt:
    def test_the_owners_example_reads_exactly_as_the_transaction_log_writes_it(self) -> None:
        url = sent(
            {
                "sysparm_query": QUERY,
                "sysparm_fields": FIELDS,
                "sysparm_display_value": "all",
                "sysparm_limit": 2000,
            }
        )
        readable = readable_url(exact_url(url))
        assert readable == (
            f"{HOST}/api/now/table/incident"
            f"?sysparm_query={QUERY}"
            f"&sysparm_fields={FIELDS}"
            "&sysparm_display_value=all&sysparm_limit=2000"
        )
        # The characters the wire form hides are the ones a person looks for.
        assert ">=" in readable and "<=" in readable and "^ORDERBYsys_id" in readable
        assert "%" not in readable and "+" not in readable

    def test_the_wire_form_is_what_the_client_sent_and_stays_encoded(self) -> None:
        exact = exact_url(sent({"sysparm_query": QUERY}))
        assert "%3E%3D" in exact and "%5E" in exact
        assert exact.startswith(f"{HOST}/api/now/table/incident?sysparm_query=")

    def test_a_request_with_no_query_has_no_question_mark(self) -> None:
        assert readable_url(exact_url(sent({}))) == f"{HOST}/api/now/table/incident"


class TestItIsTheSameRequest:
    """Whatever the readable form drops, it must not change what the parameters say."""

    @pytest.mark.parametrize(
        "value",
        [
            QUERY,
            "nameINincident,problem^ORDERBYelement",
            "short_descriptionLIKEa&b",
            "short_descriptionLIKE100%",
            "short_descriptionLIKEa+b",
            "short_descriptionLIKEa#b",
            "short_descriptionLIKEa=b",
            "short_descriptionLIKEשלום עולם",
        ],
    )
    def test_the_parameters_survive_a_round_trip(self, value: str) -> None:
        exact = exact_url(sent({"sysparm_query": value, "sysparm_limit": 5}))
        readable = readable_url(exact)
        sent_parameters = {"sysparm_query": value, "sysparm_limit": "5"}
        assert dict(parse_qsl(urlsplit(exact).query)) == sent_parameters

        # Read the readable form back the way a server does: split on the separators that are
        # still there, then decode what is left. It must give the parameters that were sent.
        read_back: dict[str, str] = {}
        for pair in urlsplit(readable).query.split("&"):
            name, _, text = pair.partition("=")
            read_back[unquote(name)] = unquote(text)
        assert read_back == sent_parameters

    @pytest.mark.parametrize("character", ["&", "#", "%", "+"])
    def test_a_character_that_would_change_the_meaning_stays_escaped(self, character: str) -> None:
        readable = readable_url(exact_url(sent({"sysparm_query": f"a{character}b"})))
        assert f"a{character}b" not in readable
        assert readable.count("&") == 0 and readable.count("#") == 0

    def test_the_escape_keeps_its_case_so_it_reads_the_same_everywhere(self) -> None:
        readable = readable_url(f"{HOST}/api/now/table/x?sysparm_query=a%2bb")
        assert readable.endswith("sysparm_query=a%2Bb")


class TestNothingThatAuthenticates:
    def test_a_credential_in_the_address_is_dropped(self) -> None:
        url = "https://reader:hunter2@dev285329.service-now.com:8443/api/now/table/incident?a=1"
        exact = exact_url(url)
        assert "reader" not in exact and "hunter2" not in exact and "@" not in exact
        assert exact == "https://dev285329.service-now.com:8443/api/now/table/incident?a=1"

    def test_a_fragment_is_dropped(self) -> None:
        assert exact_url(f"{HOST}/api/now/table/x?a=1#top").endswith("?a=1")

    def test_an_address_with_no_host_is_returned_as_given(self) -> None:
        assert exact_url("/api/now/table/x?a=1") == "/api/now/table/x?a=1"
