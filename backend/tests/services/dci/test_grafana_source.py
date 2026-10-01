"""The Grafana adapter and source reader, against an in-memory Grafana.

What is pinned: which calls leave the process (and that nothing else can), how
each failure is classified, that an incomplete answer is never mistaken for an
empty inventory, and that the token appears in no error and no log line.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.services.dci import contract
from app.services.dci.grafana import (
    GrafanaClient,
    GrafanaSourceError,
    GrafanaWriteRefused,
    redact,
)
from tests.services.dci.builders import TOKEN, make_config
from tests.services.dci.fakes import (
    DASHBOARD_UID,
    ROWS,
    FakeGrafana,
    answering,
    dashboard,
    frame,
    read,
)


class TestTheTwoReads:
    def test_it_reads_the_dashboard_then_executes_the_configured_panel(self) -> None:
        fake = FakeGrafana()
        result = read(fake)

        assert [(r.method, r.url.path) for r in fake.requests] == [
            ("GET", f"/api/dashboards/uid/{DASHBOARD_UID}"),
            ("POST", "/api/ds/query"),
        ]
        body = json.loads(fake.requests[1].content)
        assert body["queries"][0]["datasource"] == {"type": "some-plugin", "uid": "ds-1"}
        # The panel's own refId: expressions refer to queries by it.
        assert body["queries"][0]["refId"] == "A"
        assert len(result.rows) == 2
        assert result.field_names == frozenset(ROWS)
        assert result.dashboard_version == 9

    def test_the_token_is_a_bearer_header_and_never_in_the_url(self) -> None:
        fake = FakeGrafana()
        read(fake)

        for request in fake.requests:
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
            assert TOKEN not in str(request.url)

    def test_panels_inside_collapsed_rows_are_found(self) -> None:
        nested = [
            {
                "id": 1,
                "type": "row",
                "panels": [
                    {
                        "id": 7,
                        "datasource": {"uid": "ds-1"},
                        "targets": [{"refId": "A"}],
                    }
                ],
            }
        ]
        assert len(read(FakeGrafana(dashboard_body=dashboard(panels=nested))).rows) == 2

    def test_a_hidden_query_is_sent_but_is_not_inventory(self) -> None:
        """An expression may depend on a hidden query, so Grafana gets it; the
        panel does not draw it, so its result is not read as circuits."""
        panels = [
            {
                "id": 7,
                "datasource": {"uid": "ds-1"},
                "targets": [{"refId": "A"}, {"refId": "B", "hide": True}],
            }
        ]
        fake = FakeGrafana(
            dashboard_body=dashboard(panels=panels),
            query=lambda body: httpx.Response(
                200,
                json={
                    "results": {
                        "A": {"frames": [frame(ROWS)]},
                        # Would be rejected if it were read.
                        "B": {"frames": [{"schema": {"fields": []}, "data": {"values": []}}]},
                    }
                },
            ),
        )
        result = read(fake)

        body = json.loads(fake.requests[1].content)
        assert [query["refId"] for query in body["queries"]] == ["A", "B"]
        assert len(result.rows) == 2

    def test_each_panel_is_its_own_request_with_its_own_refids(self) -> None:
        """Two panels both using refId "A" must not be merged into one answer."""
        panels = [
            {"id": 7, "datasource": {"uid": "ds-1"}, "targets": [{"refId": "A"}]},
            {"id": 8, "datasource": {"uid": "ds-2"}, "targets": [{"refId": "A"}]},
        ]
        fake = FakeGrafana(dashboard_body=dashboard(panels=panels))
        result = read(fake, panel_ids=(7, 8))

        posts = [r for r in fake.requests if r.method == "POST"]
        assert [json.loads(r.content)["queries"][0]["datasource"]["uid"] for r in posts] == [
            "ds-1",
            "ds-2",
        ]
        assert len(result.rows) == 4


class TestNothingElseCanLeave:
    def test_a_put_never_reaches_the_network(self) -> None:
        fake = FakeGrafana()
        with fake.client() as client, pytest.raises(GrafanaWriteRefused):
            client._http.put("/api/dashboards/db", json={})  # noqa: SLF001
        assert fake.requests == []

    def test_a_post_anywhere_but_the_query_api_is_refused(self) -> None:
        fake = FakeGrafana()
        with fake.client() as client, pytest.raises(GrafanaWriteRefused):
            client._http.post("/api/dashboards/db", json={})  # noqa: SLF001
        assert fake.requests == []

    @pytest.mark.parametrize("method", ["DELETE", "PATCH"])
    def test_other_verbs_are_refused(self, method: str) -> None:
        fake = FakeGrafana()
        with fake.client() as client, pytest.raises(GrafanaWriteRefused):
            client._http.request(method, "/api/ds/query")  # noqa: SLF001


def failure_kind(fake: FakeGrafana, **config: Any) -> str:
    with pytest.raises(GrafanaSourceError) as caught:
        read(fake, **config)
    return caught.value.kind


class TestIncompleteIsNotEmpty:
    def test_a_frame_with_no_fields_is_a_browser_parsed_panel(self) -> None:
        fake = FakeGrafana(query=answering({"schema": {"fields": []}, "data": {"values": []}}))
        assert failure_kind(fake) == contract.ERROR_QUERY_INVALID

    def test_a_query_that_returns_no_table_is_malformed(self) -> None:
        assert failure_kind(FakeGrafana(query=answering())) == contract.ERROR_RESPONSE_MALFORMED

    def test_a_table_with_fields_and_no_rows_is_a_real_empty_answer(self) -> None:
        empty = {name: [] for name in ROWS}
        assert read(FakeGrafana(query=answering(frame(empty)))).rows == ()

    def test_ragged_columns_are_malformed(self) -> None:
        ragged = {**ROWS, "status": ["up"]}
        fake = FakeGrafana(query=answering(frame(ragged)))
        assert failure_kind(fake) == contract.ERROR_RESPONSE_MALFORMED

    def test_one_failed_query_is_a_partial_failure_not_fewer_rows(self) -> None:
        fake = FakeGrafana(
            query=lambda body: httpx.Response(
                200, json={"results": {"A": {"error": "datasource timeout", "status": 500}}}
            )
        )
        assert failure_kind(fake) == contract.ERROR_PARTIAL_SOURCE_FAILURE

    def test_a_visible_query_with_no_result_is_a_partial_failure(self) -> None:
        """CV-19-008: a missing answer is never an empty answer."""
        panels = [
            {
                "id": 7,
                "datasource": {"uid": "ds-1"},
                "targets": [{"refId": "A"}, {"refId": "B"}],
            }
        ]
        fake = FakeGrafana(dashboard_body=dashboard(panels=panels), query=answering(frame(ROWS)))
        assert failure_kind(fake) == contract.ERROR_PARTIAL_SOURCE_FAILURE

    def test_a_missing_panel_is_a_query_error(self) -> None:
        with pytest.raises(GrafanaSourceError) as caught:
            read(FakeGrafana(), panel_ids=(99,))
        assert caught.value.kind == contract.ERROR_QUERY_INVALID

    def test_a_datasource_named_by_a_variable_cannot_be_resolved_server_side(self) -> None:
        panels = [{"id": 7, "datasource": {"uid": "${DS}"}, "targets": [{"refId": "A"}]}]
        with pytest.raises(GrafanaSourceError) as caught:
            read(FakeGrafana(dashboard_body=dashboard(panels=panels)))
        assert caught.value.kind == contract.ERROR_QUERY_INVALID


class TestAmbiguousTablesAreRejected:
    """CV-19-003: a table is an inventory only if it is one, on its own."""

    def test_a_field_named_twice_is_rejected_not_overwritten(self) -> None:
        duplicated = {
            "schema": {
                "fields": [{"name": n} for n in ("dc", "peer", "line", "type", "status", "status")]
            },
            "data": {"values": [["a"], ["b"], ["L1"], ["data"], ["down"], ["up"]]},
        }
        fake = FakeGrafana(query=answering(duplicated))
        assert failure_kind(fake) == contract.ERROR_RESPONSE_MALFORMED

    def test_required_fields_split_across_two_tables_are_not_an_inventory(self) -> None:
        """Between them they name every field; neither is an inventory."""
        left = frame({"dc": [], "peer": [], "line": []})
        right = frame({"type": [], "status": []})
        fake = FakeGrafana(query=answering(left, right))
        assert failure_kind(fake) == contract.ERROR_RESPONSE_MALFORMED

    def test_a_table_without_a_required_field_is_rejected(self) -> None:
        partial = {name: values for name, values in ROWS.items() if name != "status"}
        fake = FakeGrafana(query=answering(frame(partial)))
        assert failure_kind(fake) == contract.ERROR_RESPONSE_MALFORMED

    def test_one_good_table_and_one_bad_one_is_rejected(self) -> None:
        fake = FakeGrafana(query=answering(frame(ROWS), frame({"dc": ["a"]})))
        assert failure_kind(fake) == contract.ERROR_RESPONSE_MALFORMED

    def test_the_time_field_is_required_when_configured(self) -> None:
        fields = {
            "site": "dc",
            "peer": "peer",
            "line": "line",
            "type": "type",
            "status": "status",
            "time": "ts",
        }
        assert failure_kind(FakeGrafana(), fields=fields) == contract.ERROR_RESPONSE_MALFORMED

    @pytest.mark.parametrize(
        "broken",
        [
            # A field that is a bare string rather than an object.
            {
                "schema": {"fields": ["dc", "peer", "line", "type", "status"]},
                "data": {"values": []},
            },
            # A field without a name, and one with an empty name.
            {"schema": {"fields": [{"type": "string"}]}, "data": {"values": [[]]}},
            {"schema": {"fields": [{"name": " "}]}, "data": {"values": [[]]}},
            # A null column, and values that are not a list at all.
            {"schema": {"fields": [{"name": n} for n in ROWS]}, "data": {"values": [None] * 5}},
            {"schema": {"fields": [{"name": n} for n in ROWS]}, "data": {"values": "nope"}},
            # A cell that is not a scalar.
            {
                "schema": {"fields": [{"name": n} for n in ROWS]},
                "data": {"values": [["a"], ["b"], ["L1"], ["data"], [{"up": True}]]},
            },
            # No schema, and a frame that is not an object.
            {"data": {"values": []}},
            "frame",
        ],
    )
    def test_a_malformed_table_is_classified_not_crashed_on(self, broken: Any) -> None:
        """CV-19-007: an unclassified exception here left runs marked running."""
        assert failure_kind(FakeGrafana(query=answering(broken))) == (
            contract.ERROR_RESPONSE_MALFORMED
        )


class TestQueryIdentity:
    """CV-19-008: every visible query must have its own, checkable result."""

    def test_two_queries_with_one_refid_are_rejected_before_anything_is_sent(self) -> None:
        panels = [
            {
                "id": 7,
                "datasource": {"uid": "ds-1"},
                "targets": [{"refId": "A", "expr": "one"}, {"refId": "A", "expr": "two"}],
            }
        ]
        fake = FakeGrafana(dashboard_body=dashboard(panels=panels))
        assert failure_kind(fake) == contract.ERROR_QUERY_INVALID
        assert all(request.method == "GET" for request in fake.requests)

    def test_a_query_without_a_refid_is_rejected(self) -> None:
        panels = [{"id": 7, "datasource": {"uid": "ds-1"}, "targets": [{"expr": "one"}]}]
        fake = FakeGrafana(dashboard_body=dashboard(panels=panels))
        assert failure_kind(fake) == contract.ERROR_QUERY_INVALID

    def test_a_panel_with_only_hidden_queries_has_no_inventory(self) -> None:
        panels = [
            {"id": 7, "datasource": {"uid": "ds-1"}, "targets": [{"refId": "A", "hide": True}]}
        ]
        fake = FakeGrafana(dashboard_body=dashboard(panels=panels))
        assert failure_kind(fake) == contract.ERROR_QUERY_INVALID

    def test_a_dashboard_with_two_panels_of_one_id_is_rejected(self) -> None:
        panel = {"id": 7, "datasource": {"uid": "ds-1"}, "targets": [{"refId": "A"}]}
        fake = FakeGrafana(dashboard_body=dashboard(panels=[panel, dict(panel)]))
        assert failure_kind(fake) == contract.ERROR_QUERY_INVALID


class TestSiteVariable:
    def test_custom_variable_options_name_the_sites(self) -> None:
        variable = {
            "name": "dc",
            "type": "custom",
            "options": [
                {"text": "All", "value": "$__all"},
                {"text": "a", "value": "a"},
                {"text": "b", "value": "b"},
            ],
        }
        fake = FakeGrafana(dashboard_body=dashboard(templating=[variable]))
        assert read(fake, site_variable="dc").site_values == ("a", "b")

    def test_the_custom_query_is_read_when_options_are_not_saved(self) -> None:
        variable = {"name": "dc", "type": "custom", "query": "a,b , North : c"}
        fake = FakeGrafana(dashboard_body=dashboard(templating=[variable]))
        assert read(fake, site_variable="dc").site_values == ("a", "b", "c")

    def test_a_query_variable_is_not_a_stated_inventory(self) -> None:
        variable = {"name": "dc", "type": "query", "options": [{"value": "a"}]}
        with pytest.raises(GrafanaSourceError) as caught:
            read(FakeGrafana(dashboard_body=dashboard(templating=[variable])), site_variable="dc")
        assert caught.value.kind == contract.ERROR_QUERY_INVALID

    def test_a_missing_variable_is_an_error(self) -> None:
        with pytest.raises(GrafanaSourceError):
            read(FakeGrafana(), site_variable="dc")


class TestFailureClassification:
    @pytest.mark.parametrize(
        ("status", "kind"),
        [
            (401, contract.ERROR_AUTHENTICATION),
            (403, contract.ERROR_AUTHORIZATION),
            (404, contract.ERROR_DASHBOARD_NOT_FOUND),
            (500, contract.ERROR_SOURCE_HTTP),
        ],
    )
    def test_dashboard_status_codes(self, status: int, kind: str) -> None:
        with pytest.raises(GrafanaSourceError) as caught:
            read(FakeGrafana(dashboard_status=status))
        assert caught.value.kind == kind

    def test_a_bad_query_is_query_invalid(self) -> None:
        fake = FakeGrafana(query=lambda body: httpx.Response(400, json={"message": "bad query"}))
        with pytest.raises(GrafanaSourceError) as caught:
            read(fake)
        assert caught.value.kind == contract.ERROR_QUERY_INVALID

    def test_an_unknown_datasource_is_named_as_such(self) -> None:
        fake = FakeGrafana(query=lambda body: httpx.Response(404, json={"message": "not found"}))
        with pytest.raises(GrafanaSourceError) as caught:
            read(fake)
        assert caught.value.kind == contract.ERROR_DATASOURCE_NOT_FOUND

    def test_a_transient_failure_is_retried_then_succeeds(self) -> None:
        calls = {"n": 0}

        def flaky(body: dict[str, Any]) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(503)
            return httpx.Response(200, json={"results": {"A": {"frames": [frame(ROWS)]}}})

        assert len(read(FakeGrafana(query=flaky)).rows) == 2
        assert calls["n"] == 2

    def test_rate_limiting_that_persists_is_reported(self) -> None:
        fake = FakeGrafana(query=lambda body: httpx.Response(429))
        with pytest.raises(GrafanaSourceError) as caught:
            read(fake)
        assert caught.value.kind == contract.ERROR_RATE_LIMITED

    def test_a_timeout_is_a_timeout(self) -> None:
        def slow(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        client = GrafanaClient(
            make_config(), transport=httpx.MockTransport(slow), sleep=lambda _: None
        )
        with client, pytest.raises(GrafanaSourceError) as caught:
            client.get_dashboard(DASHBOARD_UID)
        assert caught.value.kind == contract.ERROR_TIMEOUT

    def test_non_json_is_malformed(self) -> None:
        def html(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html>login</html>")

        client = GrafanaClient(
            make_config(), transport=httpx.MockTransport(html), sleep=lambda _: None
        )
        with client, pytest.raises(GrafanaSourceError) as caught:
            client.get_dashboard(DASHBOARD_UID)
        assert caught.value.kind == contract.ERROR_RESPONSE_MALFORMED


class TestTheTokenNeverLeaks:
    def test_not_in_an_error_even_when_the_source_echoes_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        echo = {"message": f"invalid API key Bearer {TOKEN} ({TOKEN})"}
        fake = FakeGrafana(dashboard_status=401, dashboard_body=echo)
        with pytest.raises(GrafanaSourceError) as caught:
            read(fake)

        assert TOKEN not in str(caught.value)
        assert TOKEN not in caplog.text

    def test_not_in_the_config_repr(self) -> None:
        assert TOKEN not in repr(make_config())

    def test_any_service_account_token_shape_is_redacted(self) -> None:
        # Assembled at runtime so no token-shaped literal sits in the repository.
        shaped = "glsa" + "_" + "Abc123Def456"
        assert shaped not in redact(f"upstream said: key {shaped} rejected")
