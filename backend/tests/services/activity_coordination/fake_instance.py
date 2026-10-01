"""A small in-memory ServiceNow that answers the Table API reads Phase 18 makes.

Deliberately behind CloudVision's real client: the transport below is wrapped
in ``ReadOnlyTransport`` exactly as production wraps the network one, so a test
that somehow issued a write would fail on the same guard production has.

Only GET exists here. The fake records every request so a test can assert what
was asked - the parent column, the ordering, the field list - rather than only
what came back.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig

Rows = list[dict[str, Any]]


def dictionary_entry(
    table: str, element: str, internal_type: str, label: str, reference: str = ""
) -> dict[str, Any]:
    return {
        "name": {"value": table, "display_value": table},
        "element": {"value": element, "display_value": element},
        "column_label": {"value": label, "display_value": label},
        "internal_type": {"value": internal_type, "display_value": internal_type},
        "reference": {"value": reference, "display_value": reference},
        "max_length": {"value": "40", "display_value": "40"},
        "active": {"value": "true", "display_value": "true"},
    }


@dataclass
class FakeInstance:
    tables: set[str] = field(default_factory=set)
    dictionary: dict[str, Rows] = field(default_factory=dict)
    #: related-list entries on the change_request Default form, ``table.field``.
    form_related_lists: list[str] = field(default_factory=list)
    #: table -> ordered list-layout column names.
    list_layouts: dict[str, list[str]] = field(default_factory=dict)
    #: ``(caption, [(element, type)])`` in form order.
    form_sections: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    #: data table -> handler(query) -> (rows, total) or an int HTTP status.
    data: dict[str, Callable[[str], tuple[Rows, int] | int]] = field(default_factory=dict)
    #: change_request sys_id -> record (display_value=all shape), or an int status.
    records: dict[str, dict[str, Any] | int] = field(default_factory=dict)
    #: attachment sys_id -> (bytes, content type), or an int status.
    files: dict[str, tuple[bytes, str] | int] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    # -- plumbing ---------------------------------------------------------------

    def client(self) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url="https://fake.service-now.test",
            username="reader",
            password="secret",
            max_retries=0,
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def calls_to(self, table: str) -> list[httpx.Request]:
        """Every request that read this table through the Table API."""
        return [r for r in self.requests if r.url.path == f"/api/now/table/{table}"]

    @staticmethod
    def param(request: httpx.Request, name: str) -> str:
        return parse_qs(request.url.query.decode()).get(name, [""])[0]

    def queries_for(self, table: str) -> list[str]:
        return [
            parse_qs(r.url.query.decode()).get("sysparm_query", [""])[0]
            for r in self.requests
            if r.url.path == f"/api/now/table/{table}"
        ]

    @staticmethod
    def _ok(rows: Rows, total: int | None = None) -> httpx.Response:
        headers = {} if total is None else {"X-Total-Count": str(total)}
        return httpx.Response(200, json={"result": rows}, headers=headers)

    # -- routing ----------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET", "the fake instance is read-only too"
        self.requests.append(request)
        if request.url.path.startswith("/api/now/attachment/"):
            attachment = request.url.path.split("/")[4]
            stored = self.files.get(attachment)
            if stored is None:
                return httpx.Response(404, json={"error": {"message": "No Record found"}})
            if isinstance(stored, int):
                return httpx.Response(stored, json={"error": {"message": "denied"}})
            body, content_type = stored
            return httpx.Response(200, content=body, headers={"Content-Type": content_type})
        parts = request.url.path.removeprefix("/api/now/table/").split("/")
        table = parts[0]
        query = parse_qs(request.url.query.decode()).get("sysparm_query", [""])[0]

        if len(parts) == 2:
            record = self.records.get(parts[1])
            if record is None:
                return httpx.Response(404, json={"error": {"message": "No Record found"}})
            if isinstance(record, int):
                return httpx.Response(record, json={"error": {"message": "denied"}})
            return httpx.Response(200, json={"result": record})

        if table == "sys_db_object":
            name = query.removeprefix("name=")
            if "sys_id=" in query:
                return self._ok([])
            return self._ok([{"name": name, "super_class": ""}] if name in self.tables else [])
        if table == "sys_dictionary":
            names = query.split("nameIN", 1)[1].split("^", 1)[0].split(",")
            rows = [entry for name in names for entry in self.dictionary.get(name, [])]
            # The narrowing a caller asks for is applied, so a test can tell a
            # narrow dictionary read from a read of the whole table.
            for clause in query.split("^"):
                if clause.startswith("elementIN"):
                    wanted = set(clause.removeprefix("elementIN").split(","))
                    rows = [r for r in rows if r["element"]["value"] in wanted]
                if clause.startswith("internal_typeIN"):
                    wanted = set(clause.removeprefix("internal_typeIN").split(","))
                    rows = [r for r in rows if r["internal_type"]["value"] in wanted]
            return self._ok(rows)
        if table == "sys_ui_related_list":
            return self._ok([{"sys_id": "rl1"}] if self.form_related_lists else [])
        if table == "sys_ui_related_list_entry":
            return self._ok([{"related_list": entry} for entry in self.form_related_lists])
        if table == "sys_ui_list":
            name = query.split("^", 1)[0].removeprefix("name=")
            return self._ok([{"sys_id": f"list-{name}"}] if name in self.list_layouts else [])
        if table == "sys_ui_list_element":
            name = query.split("^", 1)[0].removeprefix("list_id=list-")
            return self._ok([{"element": e} for e in self.list_layouts.get(name, [])])
        if table == "sys_ui_form":
            return self._ok([{"sys_id": "form1"}] if self.form_sections else [])
        if table == "sys_ui_form_section":
            return self._ok(
                [
                    {"sys_ui_section": f"s{i}", "position": str(i)}
                    for i in range(len(self.form_sections))
                ]
            )
        if table == "sys_ui_section":
            return self._ok(
                [
                    {"sys_id": f"s{i}", "caption": caption}
                    for i, (caption, _) in enumerate(self.form_sections)
                ]
            )
        if table == "sys_ui_element":
            index = int(query.split("^", 1)[0].removeprefix("sys_ui_section=s"))
            return self._ok(
                [
                    {"element": element, "type": kind}
                    for element, kind in self.form_sections[index][1]
                ]
            )
        if table in self.data:
            answer = self.data[table](query)
            if isinstance(answer, int):
                return httpx.Response(answer, json={"error": {"message": "denied"}})
            rows, total = answer
            return self._ok(rows, total)
        return httpx.Response(400, json={"error": {"message": f"Invalid table {table}"}})
