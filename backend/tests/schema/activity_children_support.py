"""An in-memory ServiceNow that honours the queries the children synchronisation sends.

The metadata tables (dictionary, table catalogue, related lists) are the existing
:class:`FakeInstance`'s. The *data* tables - the six related tables, ``sys_attachment``
and ``change_request`` - are held here as flat rows and served by evaluating the
encoded query the client really sent: ``<parent>IN a,b``, the cursor's
``sys_updated_on>=T^sys_updated_on<=U`` and ``sys_updated_on=T^sys_id>S`` boundaries,
``ORDERBY`` and the limit/offset. A double that ignored the query would pass for a
synchronisation that asked the wrong question.

Every request is recorded, so a test can say what was asked - and, for the page's own
reads, that nothing was.
"""

from __future__ import annotations

import gzip
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

from tests.services.activity_coordination.fake_instance import FakeInstance, dictionary_entry

__all__ = ["INSTANCE", "Blob", "FakeServiceNow", "dictionary_entry", "row", "sys_id"]

#: The host the fake client reads: what every stored file's source instance is.
INSTANCE = "fake.service-now.test"

_CLAUSE = re.compile(r"^(?P<field>[a-z_0-9]+?)(?P<op>>=|<=|IN|>|=)(?P<value>.*)$")


def sys_id(seed: str, n: int = 0) -> str:
    return (seed * 32)[:28] + f"{n:04x}"


def row(**fields: str) -> dict[str, str]:
    return dict(fields)


@dataclass
class Blob:
    """What the instance answers when one attachment's bytes are asked for.

    The defaults are an honest answer: the whole body, its true ``Content-Length``. The
    other fields are the ways a download goes wrong, each of which a real network produces.
    """

    body: bytes
    content_type: str = "application/octet-stream"
    #: ``"actual"`` - the true length; an int - that claim whatever the body is; ``None`` - no
    #: ``Content-Length`` at all (chunked).
    declared: int | str | None = "actual"
    #: The connection breaks after this many bytes (the transport reports it).
    cut_after: int | None = None
    #: How the transport reports the break.
    cut_with: type[Exception] = httpx.RemoteProtocolError
    #: An HTTP status to answer instead of the body.
    status: int = 200
    #: The body travels gzip-compressed (``Content-Length`` is then the compressed length).
    compressed: bool = False
    #: Runs when the request arrives - to let the source move on *during* the download.
    on_request: Callable[[], None] | None = None
    #: Chunk size of the stream, so a limit can be seen to stop it early.
    chunk: int = 4096
    #: How many bytes the client pulled before it stopped reading.
    pulled: int = 0


@dataclass
class FakeServiceNow(FakeInstance):
    #: data table -> flat rows (field -> raw string).
    store: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    #: table -> HTTP status to answer instead of rows (a table that is down).
    failing: dict[str, int] = field(default_factory=dict)
    #: table -> how many requests it answers before it starts failing with 500.
    fail_after: dict[str, int] = field(default_factory=dict)
    #: The status ``fail_after`` answers with: 500 (unavailable) unless a test needs another.
    fail_status: int = 500
    #: attachment sys_id -> what its download answers.
    blobs: dict[str, Blob] = field(default_factory=dict)
    #: How many rows an answer holds when the request names no ``sysparm_limit`` - the instance's
    #: own default page. The hourly pull sends none (the owner's rule, 2026-11-06), so a test makes
    #: an answer "cut off by the instance" by lowering this.
    default_limit: int = 10_000

    def downloads(self) -> list[str]:
        """The attachment sys_ids whose bytes were requested, in order."""
        return [
            r.url.path.split("/")[4]
            for r in self.requests
            if r.url.path.startswith("/api/now/attachment/")
        ]

    def _serve_blob(self, request: httpx.Request, blob: Blob) -> httpx.Response:
        self.requests.append(request)
        # What the source holds at the moment the request arrives is what it sends; an edit
        # made by ``on_request`` happens *during* the download, after this.
        wire = gzip.compress(blob.body) if blob.compressed else blob.body
        if blob.on_request is not None:
            blob.on_request()
        if blob.status != 200:
            return httpx.Response(blob.status, json={"error": {"message": "refused"}})
        headers = {"Content-Type": blob.content_type}
        if blob.compressed:
            headers["Content-Encoding"] = "gzip"
        if blob.declared == "actual":
            headers["Content-Length"] = str(len(wire))
        elif isinstance(blob.declared, int):
            headers["Content-Length"] = str(blob.declared)

        def stream() -> Iterator[bytes]:
            sent = 0
            while sent < len(wire):
                if blob.cut_after is not None and sent >= blob.cut_after:
                    raise blob.cut_with("the connection ended before the whole body arrived")
                size = min(blob.chunk, len(wire) - sent)
                if blob.cut_after is not None:
                    size = min(size, blob.cut_after - sent)
                piece = wire[sent : sent + size]
                sent += size
                blob.pulled += len(piece)
                yield piece

        return httpx.Response(200, headers=headers, content=stream())

    def data_requests(self) -> list[httpx.Request]:
        return [
            r for r in self.requests if r.url.path.removeprefix("/api/now/table/") in self.store
        ]

    def data_requests_for(self, table: str) -> list[httpx.Request]:
        return self.calls_to(table)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/now/attachment/"):
            blob = self.blobs.get(request.url.path.split("/")[4])
            if blob is not None:
                return self._serve_blob(request, blob)
        table = request.url.path.removeprefix("/api/now/table/").split("/")[0]
        if request.url.path.startswith("/api/now/table/") and table in self.failing:
            self.requests.append(request)
            return httpx.Response(self.failing[table], json={"error": {"message": "down"}})
        if table in self.store and request.url.path.startswith("/api/now/table/"):
            self.requests.append(request)
            if table in self.fail_after and len(self.calls_to(table)) > self.fail_after[table]:
                return httpx.Response(self.fail_status, json={"error": {"message": "down"}})
            return self._serve(table, request)
        return super().handle(request)

    # -- the query ----------------------------------------------------------------

    def _serve(self, table: str, request: httpx.Request) -> httpx.Response:
        params = parse_qs(request.url.query.decode())
        query = params.get("sysparm_query", [""])[0]
        limit = int(params.get("sysparm_limit", [str(self.default_limit)])[0])
        offset = int(params.get("sysparm_offset", ["0"])[0])
        shape = params.get("sysparm_display_value", ["false"])[0]
        wanted = [f for f in params.get("sysparm_fields", [""])[0].split(",") if f]

        # ``^NQ`` starts a new query: the answer is the union of the branches, each an ordinary
        # conjunction (nothing written on one branch applies to the other).
        branches = query.split("^NQ")
        rows = [r for r in self.store[table] if any(_matches(r, branch) for branch in branches)]
        order = [c.removeprefix("ORDERBY") for c in query.split("^") if c.startswith("ORDERBY")]
        if order:
            rows.sort(key=lambda r: tuple(r.get(name, "") for name in order))
        total = len(rows)
        page = rows[offset : offset + limit]

        def render(source: dict[str, str]) -> dict[str, Any]:
            names = wanted or list(source)
            out: dict[str, Any] = {}
            for name in names:
                value = source.get(name, "")
                out[name] = {"value": value, "display_value": value} if shape == "all" else value
            return out

        return httpx.Response(
            200,
            json={"result": [render(r) for r in page]},
            headers={"X-Total-Count": str(total)},
        )

    # -- editing the world --------------------------------------------------------

    def put(self, table: str, record: dict[str, str]) -> None:
        rows = self.store.setdefault(table, [])
        rows[:] = [r for r in rows if r.get("sys_id") != record["sys_id"]]
        rows.append(record)

    def remove(self, table: str, record_id: str) -> None:
        self.store[table] = [r for r in self.store[table] if r.get("sys_id") != record_id]


def _matches(record: dict[str, str], query: str) -> bool:
    for clause in query.split("^"):
        if not clause or clause.startswith("ORDERBY"):
            continue
        parsed = _CLAUSE.match(clause)
        if parsed is None:
            raise AssertionError(f"the fake instance does not understand {clause!r}")
        name, op, value = parsed["field"], parsed["op"], parsed["value"]
        actual = record.get(name, "")
        passes = {
            "IN": actual in value.split(","),
            "=": actual == value,
            ">": actual > value,
            ">=": actual >= value,
            "<=": actual <= value,
        }[op]
        if not passes:
            return False
    return True
