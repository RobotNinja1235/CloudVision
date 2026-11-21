"""What Grafana answered is kept, summarised, and never holds a credential.

No database here: the pure half. A request that failed is kept as faithfully as one that worked (the
403 that says which permission the token lacks is the most useful answer of all), a summary stays
small whatever Grafana sends, and the token - which travels in a header and never in an address - is
scrubbed from every text that is kept.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.services.dci import contract
from app.services.dci.captures import (
    ERROR_NOT_ASKED,
    MAX_FIELDS,
    PURPOSE_DASHBOARD,
    PURPOSE_DATASOURCES,
    PURPOSE_HEALTH,
    PURPOSE_SEARCH,
    SAMPLE_ROWS,
    Exchange,
    panel_purpose,
    row_values,
    scrub,
    summarize,
    trim_output,
)
from app.services.dci.grafana import GrafanaClient, GrafanaSourceError
from tests.services.dci.builders import TOKEN, make_config
from tests.services.dci.fakes import ROWS, FakeGrafana, dashboard, frame

AT = datetime(2026, 11, 21, 9, 0, tzinfo=UTC)


def exchange(purpose: str = PURPOSE_DASHBOARD, body: Any = None, **overrides: Any) -> Exchange:
    text = overrides.pop("body_text", None)
    if text is None and body is not None:
        text = json.dumps(body)
    values: dict[str, Any] = {
        "purpose": purpose,
        "method": "GET",
        "path": "/api/x",
        "request_body": None,
        "started_at": AT,
        "elapsed_ms": 12,
        "attempts": 1,
        "status_code": 200,
        "error_kind": None,
        "error_message": None,
        "body_text": text,
        "response_bytes": len(text.encode()) if text else None,
        "content_type": "application/json",
    }
    values.update(overrides)
    return Exchange(**values)


class TestADashboard:
    BODY = {
        "meta": {"folderTitle": "Network", "url": "/d/abc/dci", "updated": "2026-11-01T00:00:00Z"},
        "dashboard": {
            "uid": "abc",
            "title": "DCI",
            "version": 12,
            "tags": ["dci"],
            "refresh": "1m",
            "time": {"from": "now-6h", "to": "now"},
            "panels": [
                {
                    "id": 1,
                    "type": "row",
                    "title": "Inventory",
                    "panels": [
                        {
                            "id": 7,
                            "type": "table",
                            "title": "Lines",
                            "datasource": {"uid": "ds-1", "type": "postgres"},
                            "targets": [
                                {"refId": "A", "rawSql": "select  dc,\n   peer from lines"},
                                {"refId": "B", "hide": True, "expr": "up"},
                            ],
                        }
                    ],
                },
                {"id": 8, "type": "text", "title": "Notes"},
            ],
            "templating": {
                "list": [
                    {
                        "name": "site",
                        "type": "custom",
                        "query": "a,b",
                        "options": [{"value": "a"}, {"value": "b"}],
                        "current": {"text": "a"},
                    }
                ]
            },
        },
    }

    def test_it_names_the_panels_their_queries_and_the_variables(self) -> None:
        summary = summarize(exchange(PURPOSE_DASHBOARD, self.BODY))

        assert summary["kind"] == "dashboard"
        assert (summary["title"], summary["version"], summary["folder"]) == ("DCI", 12, "Network")
        assert summary["panel_count"] == 3
        by_id = {panel["id"]: panel for panel in summary["panels"]}
        assert by_id[7]["parent"] == 1 and by_id[1]["children"] == 1
        assert by_id[7]["queries"] == 2 and by_id[7]["hidden_queries"] == 1
        assert by_id[7]["datasource"] == "ds-1 (postgres)"
        assert by_id[8]["queries"] == 0
        # The text of a query, on one line.
        assert by_id[7]["query_details"][0]["text"] == "select dc, peer from lines"
        assert summary["variables"][0] == {
            "name": "site",
            "type": "custom",
            "label": None,
            "query": "a,b",
            "options": 2,
            "current": "a",
        }

    def test_a_dashboard_that_is_not_what_was_expected_does_not_raise(self) -> None:
        for body in ([], {"dashboard": "no"}, {"dashboard": {"panels": "no", "templating": 3}}):
            assert summarize(exchange(PURPOSE_DASHBOARD, body))["kind"] == "dashboard"


class TestAQuery:
    def test_a_frame_gives_its_fields_its_row_count_and_a_few_rows(self) -> None:
        many = {name: values * 10 for name, values in ROWS.items()}
        request = {"queries": [{"refId": "A"}, {"refId": "B"}]}
        body = {"results": {"A": {"status": 200, "frames": [frame(many)]}, "B": {"error": "boom"}}}

        summary = summarize(exchange(panel_purpose(7), body, request_body=request, method="POST"))

        assert summary["kind"] == "query" and summary["asked"] == ["A", "B"]
        first, second = summary["results"]
        assert first["ref_id"] == "A" and first["frames_total"] == 1
        shown = first["frames"][0]
        assert [field["name"] for field in shown["fields"]] == [
            "dc",
            "peer",
            "line",
            "type",
            "status",
        ]
        assert shown["rows"] == 20 and len(shown["sample"]) == SAMPLE_ROWS
        assert shown["sample"][0] == {
            "dc": "a",
            "peer": "b",
            "line": "L1",
            "type": "data",
            "status": "up",
        }
        assert second["error"] == "boom" and second["frames_total"] == 0
        assert summary["rows_total"] == 20

    def test_a_frame_with_no_fields_is_an_empty_frame_not_a_failure_of_the_summary(self) -> None:
        body = {"results": {"A": {"frames": [{"schema": {"fields": []}, "data": {"values": []}}]}}}

        shown = summarize(exchange(panel_purpose(2), body))["results"][0]["frames"][0]

        assert shown["fields"] == [] and shown["rows"] == 0 and shown["sample"] == []

    def test_the_old_answer_shape_is_marked(self) -> None:
        body = {"results": {"A": {"series": [{"name": "x"}], "tables": None}}}

        assert summarize(exchange(panel_purpose(2), body))["results"][0]["legacy"] is True

    def test_a_cell_that_is_not_a_scalar_is_shown_as_short_text(self) -> None:
        long = {"nested": ["x" * 400]}
        body = {
            "results": {
                "A": {
                    "frames": [
                        {
                            "schema": {"fields": [{"name": "v", "type": "other"}]},
                            "data": {"values": [[long]]},
                        }
                    ]
                }
            }
        }

        cell = summarize(exchange(panel_purpose(2), body))["results"][0]["frames"][0]["sample"][0][
            "v"
        ]

        assert isinstance(cell, str) and len(cell) <= 160

    def test_a_huge_frame_is_bounded(self) -> None:
        columns = {f"c{index}": [index] for index in range(MAX_FIELDS + 50)}
        body = {"results": {"A": {"frames": [frame(columns)]}}}

        shown = summarize(exchange(panel_purpose(2), body))["results"][0]["frames"][0]

        assert len(shown["fields"]) == MAX_FIELDS


class TestTheOtherReads:
    def test_a_search_lists_dashboards_and_counts_folders(self) -> None:
        body = [
            {"type": "dash-folder", "title": "Network"},
            {
                "type": "dash-db",
                "uid": "u1",
                "title": "DCI",
                "folderTitle": "Network",
                "tags": ["a"],
            },
            {"type": "dash-db", "uid": "u2", "title": "Other"},
        ]

        summary = summarize(exchange(PURPOSE_SEARCH, body))

        assert (summary["dashboards_total"], summary["folders_total"]) == (2, 1)
        assert summary["dashboards"][0]["uid"] == "u1"

    def test_datasources_are_named_by_name_and_type_and_nothing_more(self) -> None:
        body = [
            {"name": "pg", "type": "postgres", "uid": "u", "isDefault": True, "url": "10.0.0.5"}
        ]

        summary = summarize(exchange(PURPOSE_DATASOURCES, body))

        assert summary["items"] == [{"name": "pg", "type": "postgres", "uid": "u", "default": True}]
        assert "10.0.0.5" not in json.dumps(summary)

    def test_health_says_the_version(self) -> None:
        summary = summarize(exchange(PURPOSE_HEALTH, {"version": "11.2.0", "database": "ok"}))

        assert (summary["kind"], summary["version"], summary["database"]) == (
            "health",
            "11.2.0",
            "ok",
        )

    def test_an_answer_of_an_unknown_purpose_is_described_by_its_shape(self) -> None:
        assert summarize(exchange("other", {"a": 1}))["keys"] == ["a"]
        assert summarize(exchange("other", [1, 2]))["length"] == 2


class TestAFailure:
    def test_a_refusal_keeps_grafanas_own_words(self) -> None:
        summary = summarize(
            exchange(
                PURPOSE_DATASOURCES,
                {"message": "Permission denied: datasources:read"},
                status_code=403,
                error_kind=contract.ERROR_AUTHORIZATION,
            )
        )

        assert summary == {
            "kind": "error",
            "status": 403,
            "message": "Permission denied: datasources:read",
            "json": True,
        }

    def test_a_proxys_page_is_kept_as_short_text(self) -> None:
        summary = summarize(
            exchange(PURPOSE_SEARCH, body_text="<html>  Bad   gateway </html>", status_code=502)
        )

        assert summary["message"] == "<html> Bad gateway </html>" and summary["json"] is False

    def test_an_error_message_is_scrubbed_of_the_token(self) -> None:
        summary = summarize(
            exchange(PURPOSE_SEARCH, {"message": f"bad token {TOKEN}"}, status_code=401),
            token=TOKEN,
        )

        assert TOKEN not in json.dumps(summary)

    def test_no_answer_and_a_request_never_sent_are_their_own_kinds(self) -> None:
        assert summarize(exchange(status_code=None, error_kind="timeout"))["kind"] == "no_answer"
        assert (
            summarize(exchange(status_code=None, error_kind=ERROR_NOT_ASKED))["kind"] == "not_asked"
        )
        assert summarize(exchange(body_text="not json"))["kind"] == "not_json"


class TestWhatIsKept:
    def test_the_token_never_reaches_a_kept_text(self) -> None:
        sent = exchange(
            panel_purpose(3),
            {"results": {}},
            request_body={"queries": [{"note": f"x {TOKEN} y glsa_abcdef123"}]},
            error_message=f"failed with {TOKEN}",
            path=f"/api/ds/query?token={TOKEN}",
            body_text=f'{{"echo": "{TOKEN}"}}',
        )

        values = row_values(
            sent, host="grafana.example.test", phase="sync", token=TOKEN, keep_bytes=10_000
        )

        assert TOKEN not in json.dumps(values, default=str)
        assert "glsa_abcdef123" not in json.dumps(values, default=str)

    def test_the_answer_is_kept_whole_when_it_fits_and_cut_when_it_does_not(self) -> None:
        sent = exchange(PURPOSE_DASHBOARD, {"dashboard": {"title": "Ünï"}})
        whole = row_values(sent, host="h", phase="sync", token=None, keep_bytes=10_000)
        cut = row_values(sent, host="h", phase="sync", token=None, keep_bytes=14)

        assert whole["output_text"] == sent.body_text and whole["output_truncated"] is False
        assert cut["output_truncated"] is True and sent.body_text.startswith(cut["output_text"])
        assert cut["output_bytes"] <= 14

    def test_nothing_of_the_answer_is_kept_when_the_setting_is_zero_but_the_summary_is(
        self,
    ) -> None:
        sent = exchange(PURPOSE_DASHBOARD, {"dashboard": {"title": "T"}})

        values = row_values(sent, host="h", phase="sync", token=None, keep_bytes=0)

        assert values["output_text"] is None and values["output_bytes"] is None
        assert json.loads(values["summary_json"])["title"] == "T"

    def test_a_datasources_answer_is_only_ever_summarised(self) -> None:
        sent = exchange(PURPOSE_DATASOURCES, [{"name": "pg", "url": "10.0.0.5"}])

        values = row_values(sent, host="h", phase="inspection", token=None, keep_bytes=10_000)

        assert values["output_text"] is None
        assert "10.0.0.5" not in values["summary_json"]

    def test_a_request_that_was_never_sent_has_a_reason_and_no_answer(self) -> None:
        sent = exchange(
            panel_purpose(4),
            status_code=None,
            error_kind=ERROR_NOT_ASKED,
            error_message="the datasource is named by a variable",
            attempts=0,
        )

        values = row_values(sent, host="h", phase="inspection", token=None, keep_bytes=10_000)

        assert values["status_code"] is None and values["output_text"] is None
        assert values["error_kind"] == ERROR_NOT_ASKED

    def test_the_post_body_is_kept_compact_and_bounded(self) -> None:
        body = {"queries": [{"refId": "A", "rawSql": "x" * 100_000}]}
        values = row_values(
            exchange(panel_purpose(1), request_body=body, method="POST"),
            host="h",
            phase="sync",
            token=None,
            keep_bytes=0,
        )

        assert len(values["request_json"]) <= 32_768

    def test_an_unknown_phase_is_refused(self) -> None:
        with pytest.raises(ValueError):
            row_values(exchange(), host="h", phase="nope", token=None, keep_bytes=0)

    def test_trim_cuts_on_a_character_boundary(self) -> None:
        text, cut = trim_output("שלום עולם", 7)

        assert cut is True and "�" not in text
        assert scrub("a glsa_Zz9 b", None) == "a *** b"


class TestTheClientReportsEveryRequest:
    def client(self, fake: FakeGrafana, seen: list[Exchange], **kwargs: Any) -> GrafanaClient:
        return GrafanaClient(
            make_config(),
            transport=httpx.MockTransport(fake.handler),
            sleep=lambda _: None,
            recorder=seen.append,
            **kwargs,
        )

    def test_the_dashboard_and_a_panels_query_are_reported_with_their_answers(self) -> None:
        seen: list[Exchange] = []
        fake = FakeGrafana(dashboard_body=dashboard())

        with self.client(fake, seen) as client:
            client.get_dashboard("dci-dash")
            client.query([{"refId": "A", "datasource": {"uid": "ds-1"}}], purpose=panel_purpose(7))

        dash, query = seen
        assert (dash.purpose, dash.method, dash.status_code) == (PURPOSE_DASHBOARD, "GET", 200)
        assert dash.path == "/api/dashboards/uid/dci-dash" and "dashboard" in (dash.body_text or "")
        assert (query.purpose, query.method) == ("panel:7", "POST")
        assert query.path == "/api/ds/query" and query.request_body["queries"][0]["refId"] == "A"
        assert query.error_kind is None and query.response_bytes

    def test_a_refusal_is_reported_with_its_status_its_class_and_its_words(self) -> None:
        seen: list[Exchange] = []
        fake = FakeGrafana(dashboard_status=403, dashboard_body={"message": "no way"})

        with self.client(fake, seen) as client, pytest.raises(GrafanaSourceError):
            client.get_dashboard("dci-dash")

        (only,) = seen
        assert only.status_code == 403 and only.error_kind == contract.ERROR_AUTHORIZATION
        assert "no way" in (only.body_text or "")

    def test_a_request_that_never_got_an_answer_is_reported_without_one(self) -> None:
        seen: list[Exchange] = []

        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("slow", request=request)

        client = GrafanaClient(
            make_config(),
            transport=httpx.MockTransport(refuse),
            sleep=lambda _: None,
            recorder=seen.append,
            max_retries=1,
        )
        with client, pytest.raises(GrafanaSourceError):
            client.get_dashboard("dci-dash")

        (only,) = seen
        assert only.status_code is None and only.body_text is None
        assert only.error_kind == contract.ERROR_TIMEOUT and only.attempts == 2

    def test_a_retried_request_is_reported_once_with_its_last_answer(self) -> None:
        seen: list[Exchange] = []
        answers = iter([503, 503, 200])

        def flaky(request: httpx.Request) -> httpx.Response:
            code = next(answers)
            return httpx.Response(code, json={"dashboard": {"panels": []}} if code == 200 else {})

        client = GrafanaClient(
            make_config(),
            transport=httpx.MockTransport(flaky),
            sleep=lambda _: None,
            recorder=seen.append,
        )
        with client:
            client.get_dashboard("dci-dash")

        (only,) = seen
        assert only.status_code == 200 and only.attempts == 3

    def test_a_recorder_that_raises_never_fails_the_request(self) -> None:
        def broken(_: Exchange) -> None:
            raise RuntimeError("the database is gone")

        client = GrafanaClient(
            make_config(),
            transport=httpx.MockTransport(FakeGrafana().handler),
            sleep=lambda _: None,
            recorder=broken,
        )
        with client:
            assert client.get_dashboard("dci-dash")["uid"] == "dci-dash"

    def test_a_request_with_no_purpose_is_not_reported(self) -> None:
        seen: list[Exchange] = []
        fake = FakeGrafana()

        with self.client(fake, seen) as client:
            client._send("GET", "/api/dashboards/uid/dci-dash", not_found="x")

        assert seen == []

    def test_a_get_with_a_query_is_reported_as_it_was_sent(self) -> None:
        seen: list[Exchange] = []

        def search(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[])

        client = GrafanaClient(
            make_config(),
            transport=httpx.MockTransport(search),
            sleep=lambda _: None,
            recorder=seen.append,
        )
        with client:
            client.read_json("/api/search", purpose=PURPOSE_SEARCH, params={"type": "dash-db"})

        assert seen[0].path == "/api/search?type=dash-db"

    def test_a_write_is_still_refused_before_anything_leaves(self) -> None:
        from app.services.dci.grafana import GrafanaWriteRefused

        seen: list[Exchange] = []
        client = self.client(FakeGrafana(), seen)

        with client, pytest.raises(GrafanaWriteRefused):
            client._http.request("DELETE", "/api/dashboards/uid/dci-dash")
