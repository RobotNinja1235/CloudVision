"""The last request that left for each table is kept - exactly - and can be read back.

Real PostgreSQL for the gate and its evidence; the HTTP side is an in-memory transport that
remembers the very URL it was handed, so "the address that is stored is the address that left" is
measured against the wire, not against what the code meant to build. Pinned:

* the stored address is the one the transport received, and it is shown as the instance's own
  transaction log writes it;
* one row per table, replaced by the next request - the table never grows;
* only the regular pull is kept: a tool's read, a request with no purpose, a file's bytes and a
  request the budget refused never take a table's place;
* how the request ended is on the row: the status, the class of an error, the rows in the answer
  (0 is ``{"result": []}``);
* evidence is never the reason a request does not leave: with the table missing, the GET still goes;
* the window lists a table that was asked lately even before its address has been stored, and
  never a tool's table, an old one, or another instance's.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.record_facts import RecordFactStep
from app.models.servicenow_plans import ServiceNowDispatch, ServiceNowLastRequest
from app.models.sync import SyncRun
from app.services.servicenow import access
from app.services.servicenow import answers as answers_module
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowConnectionError,
    ServiceNowDispatchRefused,
    ServiceNowUnavailableError,
)
from app.services.sync import servicenow_queries
from app.services.sync.dispatch_gate import MODE_ENFORCE, MODE_RECORD, SlotDispatchGate
from app.services.sync.slots import SlotBudget, ensure_anchor

pytestmark = pytest.mark.integration

HOST = "last.service-now.test"
NOW = datetime(2026, 10, 28, 2, 6, 11, tzinfo=UTC)
HOUR = timedelta(hours=1)
QUERY = (
    "sys_updated_on>=2026-10-28 01:05:09^sys_updated_on<=2026-10-28 02:06:11"
    "^ORDERBYsys_updated_on^ORDERBYsys_id"
)
FIELDS = ["sys_id", "number", "short_description", "caller_id.name"]


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM servicenow_general_syncs"))
            connection.execute(text("DELETE FROM servicenow_last_requests"))
            connection.execute(text("DELETE FROM servicenow_dispatches"))
            connection.execute(text("DELETE FROM servicenow_request_claims"))
            connection.execute(
                text("DELETE FROM sync_state WHERE source_name = 'servicenow_schedule'")
            )

    empty()
    yield sessionmaker(schema_engine, expire_on_commit=False)
    empty()


class Instance:
    """The far side: remembers the exact URL of every request that reached it."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.bodies: list[str] = []
        self.rows: list[dict[str, str]] = []
        self.status = 200
        self.failing = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if self.failing:
            raise httpx.ConnectError("refused", request=request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "no"}})
        response = httpx.Response(
            200, json={"result": self.rows}, headers={"X-Total-Count": str(len(self.rows))}
        )
        self.bodies.append(response.text)
        return response

    def client(self, last_answer_bytes: int = 200_000) -> ServiceNowClient:
        config = ServiceNowConfig(
            base_url=f"https://{HOST}",
            username="reader",
            password="secret",
            max_retries=0,
            last_answer_bytes=last_answer_bytes,
        )
        return ServiceNowClient(config, transport=httpx.MockTransport(self.handle))


def budget(factory: sessionmaker[Session], now: datetime = NOW) -> SlotBudget:
    return SlotBudget(factory, interval_seconds=3600, source_instance=HOST, clock=lambda: now)


def gate(
    factory: sessionmaker[Session], now: datetime = NOW, *, mode: str = MODE_ENFORCE
) -> SlotDispatchGate:
    return SlotDispatchGate(factory, budget(factory, now), mode=mode, clock=lambda: now)


def run(
    the_gate: SlotDispatchGate,
    work: Callable[[], Any],
    *,
    purpose: str | None = access.PURPOSE_DELTA_SCAN,
    context: str = "scheduled",
) -> Any:
    with access.synchronization(context, gate=the_gate):
        if purpose is None:
            return work()
        with access.purpose(purpose):
            return work()


def delta_scan(client: ServiceNowClient, table: str = "incident") -> list[dict[str, Any]]:
    """The request the hourly mirror sends: the window, the fields, the page size."""
    return client.get_records(table, query=QUERY, fields=FIELDS, limit=2000, display_value="all")


def last_requests(factory: sessionmaker[Session]) -> dict[str, ServiceNowLastRequest]:
    with factory() as session:
        rows = session.execute(select(ServiceNowLastRequest)).scalars()
        return {row.source_table: row for row in rows}


class TestTheAddressIsKept:
    def test_the_address_that_left_is_the_address_that_is_stored(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()

        run(gate(factory), lambda: delta_scan(far.client()))

        [sent] = far.urls
        kept = last_requests(factory)["incident"]
        assert kept.request_url == sent
        assert (kept.source_instance, kept.requested_at) == (HOST, NOW)
        assert (kept.context, kept.purpose) == ("scheduled", access.PURPOSE_DELTA_SCAN)

    def test_it_reads_back_as_the_transaction_log_writes_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client()))

        with factory() as session:
            [item] = pulled(session, instance=HOST)

        assert item.url is not None
        assert item.url.startswith(f"https://{HOST}/api/now/table/incident?")
        assert f"sysparm_query={QUERY}" in item.url
        assert "sysparm_fields=sys_id,number,short_description,caller_id.name" in item.url
        assert item.url.endswith("sysparm_display_value=all&sysparm_exclude_reference_link=true")
        assert "%" not in item.url

    def test_an_empty_answer_is_recorded_as_zero_rows(self, factory: sessionmaker[Session]) -> None:
        budget(factory).claim("incident")

        run(gate(factory), lambda: delta_scan(Instance().client()))

        kept = last_requests(factory)["incident"]
        assert (kept.status_code, kept.result_rows, kept.error) == (200, 0, None)
        assert kept.finished_at == NOW

    def test_an_answer_with_rows_is_counted(self, factory: sessionmaker[Session]) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = [{"sys_id": "a" * 32}, {"sys_id": "b" * 32}, {"sys_id": "c" * 32}]

        run(gate(factory), lambda: delta_scan(far.client()))

        assert last_requests(factory)["incident"].result_rows == 3

    def test_the_strict_cycles_own_call_is_counted_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("problem")
        far = Instance()
        far.rows = [{"sys_id": "a" * 32}]

        run(
            gate(factory),
            lambda: far.client().get_records_envelope("problem", query=QUERY, limit=2000),
        )

        assert last_requests(factory)["problem"].result_rows == 1


def answer_of(
    factory: sessionmaker[Session], table: str = "incident"
) -> tuple[str | None, int | None, int | None]:
    """What was kept of the answer: the text, its size, how many records are not in it."""
    with factory() as session:
        row = session.execute(
            select(
                ServiceNowLastRequest.output_json,
                ServiceNowLastRequest.output_bytes,
                ServiceNowLastRequest.output_omitted,
            ).where(ServiceNowLastRequest.source_table == table)
        ).one()
        return row[0], row[1], row[2]


def full_rows(count: int) -> list[dict[str, str]]:
    return [{"sys_id": f"{index:032x}", "short_description": "x" * 60} for index in range(count)]


class TestTheAnswerIsKept:
    def test_an_empty_answer_is_kept_exactly_as_the_instance_sent_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()

        run(gate(factory), lambda: delta_scan(far.client()))

        text, size, omitted = answer_of(factory)
        assert text == far.bodies[0]
        assert json.loads(text or "") == {"result": []}
        assert (size, omitted) == (len(far.bodies[0].encode()), 0)

    def test_an_answer_with_rows_is_kept_whole_and_byte_for_byte(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = [{"sys_id": "a" * 32, "short_description": "שלום עולם"}, {"sys_id": "b" * 32}]

        run(gate(factory), lambda: delta_scan(far.client()))

        text, _, omitted = answer_of(factory)
        assert text == far.bodies[0] and omitted == 0
        assert json.loads(text or "")["result"] == far.rows

    def test_an_answer_over_the_limit_is_kept_as_its_first_records(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(20)

        run(gate(factory), lambda: delta_scan(far.client(last_answer_bytes=600)))

        text, size, omitted = answer_of(factory)
        shown = json.loads(text or "")["result"]
        assert 0 < len(shown) < 20
        assert shown == far.rows[: len(shown)]
        assert omitted == 20 - len(shown)
        assert size is not None and size <= 600
        # What was kept is shorter; what is said of the answer is not: it still held twenty rows.
        assert last_requests(factory)["incident"].result_rows == 20

    def test_a_limit_of_zero_keeps_no_answer_but_still_counts_the_rows(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(3)

        run(gate(factory), lambda: delta_scan(far.client(last_answer_bytes=0)))

        assert answer_of(factory) == (None, None, None)
        assert last_requests(factory)["incident"].result_rows == 3

    def test_a_request_that_failed_has_no_answer(self, factory: sessionmaker[Session]) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.status = 503

        with pytest.raises(ServiceNowUnavailableError):
            run(gate(factory), lambda: delta_scan(far.client()))

        assert answer_of(factory) == (None, None, None)

    def test_a_new_request_does_not_inherit_the_last_answer(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        far.rows = full_rows(3)
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        assert answer_of(factory)[0] is not None
        later = NOW + HOUR
        budget(factory, later).claim("incident")
        far.status = 503

        with pytest.raises(ServiceNowUnavailableError):
            run(gate(factory, later), lambda: delta_scan(far.client()))

        assert answer_of(factory) == (None, None, None)

    def test_a_tools_read_does_not_even_build_the_answer(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        built: list[object] = []
        monkeypatch.setattr(
            answers_module, "keep_answer", lambda *args, **kwargs: built.append(args)
        )

        run(
            gate(factory, mode=MODE_RECORD),
            lambda: Instance().client().get_records("incident", fields=["sys_id"], limit=1),
            purpose=access.PURPOSE_SCHEMA,
            context="manual",
        )

        assert built == []

    def test_a_request_of_the_pull_does_build_it(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        built: list[object] = []
        original = answers_module.keep_answer

        def spy(*args: object, **kwargs: object) -> object:
            built.append(args)
            return original(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(answers_module, "keep_answer", spy)
        budget(factory).claim("incident")

        run(gate(factory), lambda: delta_scan(Instance().client()))

        assert len(built) == 1


class TestAnAnswerBelongsToItsOwnRequest:
    """A writer that does not know about answers replaces the row and leaves the old one behind.

    That is the scheduler of the version before the answers existed, still running while a command
    of the new one is run by hand (or the reverse): it moves the row to its request and says nothing
    of the answer. An answer beside the address of another request would be read as that request's.
    """

    def an_older_writer_replaces_the_row(self, factory: sessionmaker[Session]) -> None:
        with factory() as session, session.begin():
            newer = ServiceNowDispatch(
                source_instance=HOST,
                resource="table",
                source_table="incident",
                dispatched_at=NOW + HOUR,
                context="scheduled",
                purpose=access.PURPOSE_DELTA_SCAN,
                budgeted=True,
                admitted=True,
            )
            session.add(newer)
            session.flush()
            session.execute(
                update(ServiceNowLastRequest)
                .where(ServiceNowLastRequest.source_table == "incident")
                .values(  # what the older gate's upsert sets - and nothing of the answer
                    dispatch_id=newer.id,
                    requested_at=NOW + HOUR,
                    request_url="https://newer.example/api/now/table/incident?sysparm_limit=1",
                    status_code=200,
                    result_rows=0,
                )
            )

    def test_the_answer_is_the_answer_of_the_request_that_wrote_it(
        self, factory: sessionmaker[Session]
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(2)

        run(gate(factory), lambda: delta_scan(far.client()))

        kept = last_requests(factory)["incident"]
        with factory() as session:
            owner = session.execute(
                select(ServiceNowLastRequest.output_dispatch_id).where(
                    ServiceNowLastRequest.source_table == "incident"
                )
            ).scalar_one()
        assert owner == kept.dispatch_id is not None

    def test_the_list_does_not_offer_the_answer_of_another_request(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(2)
        run(gate(factory), lambda: delta_scan(far.client()))
        assert client.get(PATH).json()["tables"][0]["has_output"] is True

        self.an_older_writer_replaces_the_row(factory)

        assert client.get(PATH).json()["tables"][0]["has_output"] is False

    def test_the_output_is_not_returned_for_another_request(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(2)
        run(gate(factory), lambda: delta_scan(far.client()))
        self.an_older_writer_replaces_the_row(factory)

        response = client.get(f"{PATH}/incident/output")

        assert response.status_code == 200
        body = response.json()
        assert body["output"] is None and body["output_bytes"] is None and body["omitted"] == 0
        assert body["requested_at"].startswith((NOW + HOUR).strftime("%Y-%m-%dT%H:%M"))


class TestOneRowPerTable:
    def test_the_next_request_replaces_it(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        later = NOW + HOUR
        budget(factory, later).claim("incident")

        run(gate(factory, later), lambda: delta_scan(far.client()))

        kept = last_requests(factory)
        assert list(kept) == ["incident"]
        assert kept["incident"].requested_at == later
        assert kept["incident"].dispatch_id is not None

    def test_every_table_has_its_own(self, factory: sessionmaker[Session]) -> None:
        far = Instance()
        for table in ("incident", "problem", "sc_req_item"):
            budget(factory).claim(table)
            run(gate(factory), lambda table=table: delta_scan(far.client(), table))

        kept = last_requests(factory)
        assert sorted(kept) == ["incident", "problem", "sc_req_item"]
        assert all(f"/api/now/table/{table}?" in kept[table].request_url for table in kept)


class TestTheTwoPhases:
    """The hourly pull and the general sync (the first sync) keep a row each (2026-11-10)."""

    def general(self, factory: sessionmaker[Session], far: Instance, when: datetime = NOW) -> None:
        # The first sync is an operator's unbudgeted act: its requests are recorded, not claimed.
        run(
            gate(factory, when, mode=MODE_RECORD),
            lambda: delta_scan(far.client()),
            purpose=access.PURPOSE_GENERAL_SYNC,
            context="manual",
        )

    def rows(self, factory: sessionmaker[Session]) -> dict[tuple[str, str], ServiceNowLastRequest]:
        with factory() as session:
            return {
                (row.source_table, row.phase): row
                for row in session.execute(select(ServiceNowLastRequest)).scalars()
            }

    def test_a_table_has_its_hourly_request_and_its_general_one_side_by_side(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))

        self.general(factory, far, NOW + HOUR)

        kept = self.rows(factory)
        assert sorted(kept) == [("incident", "general"), ("incident", "hourly")]
        assert kept[("incident", "hourly")].purpose == access.PURPOSE_DELTA_SCAN
        assert kept[("incident", "general")].purpose == access.PURPOSE_GENERAL_SYNC
        assert kept[("incident", "general")].context == "manual"

    def test_each_is_replaced_by_the_next_of_its_own_kind_only(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        self.general(factory, far, NOW + HOUR)
        later = NOW + 2 * HOUR

        self.general(factory, far, later)

        kept = self.rows(factory)
        assert kept[("incident", "general")].requested_at == later
        assert kept[("incident", "hourly")].requested_at == NOW

    def test_how_a_general_request_ended_is_on_its_own_row(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        far.rows = [{"sys_id": "a" * 32}, {"sys_id": "b" * 32}]

        self.general(factory, far)

        kept = self.rows(factory)[("incident", "general")]
        assert (kept.status_code, kept.result_rows, kept.error) == (200, 2, None)
        assert kept.output_dispatch_id == kept.dispatch_id and kept.output_bytes

    def test_the_hourly_listing_shows_the_hourly_request_only(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        self.general(factory, far, NOW + HOUR)

        with factory() as session:
            [item] = pulled(session, instance=HOST)
            output = servicenow_queries.output_of(session, instance=HOST, table="incident")
            general = servicenow_queries.output_of(
                session, instance=HOST, table="incident", phase="general"
            )

        assert item.requested_at == NOW and item.purpose == access.PURPOSE_DELTA_SCAN
        assert output is not None and output.requested_at == NOW
        assert general is not None and general.requested_at == NOW + HOUR

    def test_a_table_only_the_general_sync_asked_is_not_listed_as_an_hourly_one(
        self, factory: sessionmaker[Session]
    ) -> None:
        self.general(factory, Instance())

        with factory() as session:
            assert pulled(session, instance=HOST) == []
            assert servicenow_queries.kept_answers(session, instance=HOST) == []


class TestOnlyTheRegularPull:
    def test_a_tools_read_does_not_take_the_schedules_place(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        scheduled = last_requests(factory)["incident"].request_url

        run(
            gate(factory, mode=MODE_RECORD),
            lambda: far.client().get_records("incident", fields=["sys_id"], limit=1),
            purpose=access.PURPOSE_SCHEMA,
            context="manual",
        )

        assert len(far.urls) == 2  # the tool did read
        assert last_requests(factory)["incident"].request_url == scheduled

    def test_a_request_with_no_purpose_is_not_kept(self, factory: sessionmaker[Session]) -> None:
        run(
            gate(factory, mode=MODE_RECORD),
            lambda: delta_scan(Instance().client()),
            purpose=None,
            context="manual",
        )

        assert last_requests(factory) == {}

    def test_a_refused_request_leaves_the_last_one_alone(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(far.client()))
        before = last_requests(factory)["incident"].request_url

        with pytest.raises(ServiceNowDispatchRefused):
            run(gate(factory), lambda: far.client().get_records("incident", limit=1))

        assert len(far.urls) == 1
        assert last_requests(factory)["incident"].request_url == before

    def test_a_files_bytes_are_not_a_table_read(self, factory: sessionmaker[Session]) -> None:
        far = Instance()

        def handle(request: httpx.Request) -> httpx.Response:
            far.urls.append(str(request.url))
            return httpx.Response(200, content=b"bytes", headers={"Content-Length": "5"})

        config = ServiceNowConfig(
            base_url=f"https://{HOST}", username="reader", password="secret", max_retries=0
        )
        client = ServiceNowClient(config, transport=httpx.MockTransport(handle))

        run(
            gate(factory),
            lambda: client.get_attachment_file("f" * 32, max_bytes=1000),
            purpose=access.PURPOSE_ATTACHMENT_DOWNLOAD,
        )

        assert len(far.urls) == 1
        assert last_requests(factory) == {}


class TestHowItEnded:
    def test_a_request_that_never_got_an_answer_keeps_the_class_of_the_error(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        far.failing = True
        budget(factory).claim("incident")

        with pytest.raises(ServiceNowConnectionError):
            run(gate(factory), lambda: delta_scan(far.client()))

        kept = last_requests(factory)["incident"]
        assert (kept.status_code, kept.error, kept.result_rows) == (None, "ConnectError", None)
        assert kept.finished_at == NOW
        assert kept.request_url == far.urls[0]  # what was tried is what is shown

    def test_a_server_error_keeps_its_status_and_no_rows(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        far.status = 503
        budget(factory).claim("incident")

        with pytest.raises(ServiceNowUnavailableError):
            run(gate(factory), lambda: delta_scan(far.client()))

        kept = last_requests(factory)["incident"]
        assert (kept.status_code, kept.result_rows) == (503, None)


class TestEvidenceIsNeverTheReasonARequestStops:
    def test_with_the_table_gone_the_request_still_leaves(
        self, factory: sessionmaker[Session], schema_engine: Engine
    ) -> None:
        far = Instance()
        budget(factory).claim("incident")
        with schema_engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE servicenow_last_requests RENAME TO servicenow_last_requests_away")
            )
        try:
            run(gate(factory), lambda: delta_scan(far.client()))
        finally:
            with schema_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE servicenow_last_requests_away "
                        "RENAME TO servicenow_last_requests"
                    )
                )

        assert len(far.urls) == 1
        with factory() as session:
            [row] = session.execute(select(ServiceNowDispatch)).scalars().all()
        assert (row.admitted, row.status_code) == (True, 200)
        assert last_requests(factory) == {}


def pulled(session: Session, **kwargs: Any) -> list[servicenow_queries.TableQuery]:
    """The tables of the pull that are asked for. The window also lists a table that is filled from
    the records of others (``sys_user_group``): no request, no address - see ``TestDerived``."""
    return [
        item
        for item in servicenow_queries.read(session, **kwargs)
        if item.cadence != servicenow_queries.CADENCE_DERIVED
    ]


def asked(
    factory: sessionmaker[Session],
    table: str,
    *,
    purpose: str | None = access.PURPOSE_DELTA_SCAN,
    when: datetime = NOW - HOUR,
    instance: str = HOST,
    admitted: bool = True,
    context: str = "scheduled",
    status_code: int | None = None,
) -> None:
    """A past request, as the evidence table recorded it, before any address was stored."""
    with factory() as session, session.begin():
        session.add(
            ServiceNowDispatch(
                source_instance=instance,
                resource="table",
                source_table=table,
                dispatched_at=when,
                context=context,
                purpose=purpose,
                budgeted=True,
                admitted=admitted,
                status_code=status_code,
            )
        )


class TestTheWindowIsComplete:
    def test_a_table_asked_lately_is_listed_before_its_address_is_stored(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "incident", status_code=200, context="manual")

        with factory() as session:
            [item] = pulled(session, instance=HOST, now=NOW)

        assert item.table == "incident"
        # No address and no count - those were never kept - but what the evidence knows is shown.
        assert (item.url, item.result_rows) == (None, None)
        assert (item.requested_at, item.status_code) == (NOW - HOUR, 200)
        assert (item.purpose, item.context) == (access.PURPOSE_DELTA_SCAN, "manual")

    def test_the_newest_request_of_the_table_is_the_one_described(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "problem", when=NOW - 3 * HOUR, status_code=503)
        asked(factory, "problem", when=NOW - HOUR, status_code=200)

        with factory() as session:
            [item] = pulled(session, instance=HOST, now=NOW)

        assert (item.requested_at, item.status_code) == (NOW - HOUR, 200)

    def test_a_table_the_pull_has_dropped_is_not_listed(
        self, factory: sessionmaker[Session]
    ) -> None:
        """contract_sla was switched off: it was asked every hour until then, and then never."""
        asked(factory, "contract_sla", when=NOW - timedelta(days=5), purpose=access.PURPOSE_FEEDS)

        with factory() as session:
            assert pulled(session, instance=HOST, now=NOW) == []

    def test_a_table_the_registry_switched_off_is_not_listed_with_its_last_address(
        self, factory: sessionmaker[Session]
    ) -> None:
        """sys_user was pulled every hour until 2026-11-06: its stored address must not stay in the
        window for ever, as if the table were still part of the pull."""
        import dataclasses

        from app.services.servicenow.registry import get_registry, use_registry

        far = Instance()
        budget(factory).claim("sys_user")
        run(gate(factory), lambda: delta_scan(far.client(), "sys_user"))
        asked(factory, "sys_user", purpose=access.PURPOSE_FEEDS)

        with factory() as session:
            assert pulled(session, instance=HOST, now=NOW) == []

        on = dataclasses.replace(get_registry().source("sys_user"), enabled=True)
        with use_registry(sys_user=on), factory() as session:
            [item] = pulled(session, instance=HOST, now=NOW)
            assert item.table == "sys_user" and item.url is not None

    def test_the_variables_table_the_registry_switched_off_is_not_listed_either(
        self, factory: sessionmaker[Session]
    ) -> None:
        """sc_item_option_mtom was asked every hour until 2026-11-07 (the variables are asked for by
        name in the request's own read now): its stored address must not stay in the window."""
        import dataclasses

        from app.services.servicenow.registry import get_registry, use_registry

        asked(factory, "sc_item_option_mtom", purpose=access.PURPOSE_REQUEST_VARIABLES)

        with factory() as session:
            assert pulled(session, instance=HOST, now=NOW) == []

        on = dataclasses.replace(get_registry().source("request_variables"), enabled=True)
        with use_registry(request_variables=on), factory() as session:
            [item] = pulled(session, instance=HOST, now=NOW)
            assert item.table == "sc_item_option_mtom"

    def test_a_tool_an_old_request_another_instance_and_a_refusal_are_not_listed(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "sys_dictionary", purpose=access.PURPOSE_SCHEMA)
        asked(factory, "sys_choice", purpose=None)
        asked(
            factory,
            "cmdb_ci_service",
            when=NOW - timedelta(days=servicenow_queries.RECENT_DAYS + 1),
        )
        asked(factory, "problem", instance="elsewhere.service-now.test")
        asked(factory, "change_request", admitted=False)

        with factory() as session:
            assert pulled(session, instance=HOST, now=NOW) == []

    def test_an_unconfigured_deployment_lists_nothing(self, factory: sessionmaker[Session]) -> None:
        asked(factory, "incident")

        with factory() as session:
            assert pulled(session, instance="", now=NOW) == []

    @pytest.mark.usefixtures("variables_plan_on")
    def test_the_stored_address_wins_over_the_history_and_the_order_is_stable(
        self, factory: sessionmaker[Session]
    ) -> None:
        far = Instance()
        budget(factory).claim("problem")
        run(gate(factory), lambda: delta_scan(far.client(), "problem"))
        asked(factory, "incident")
        asked(factory, "sys_journal_field", purpose=access.PURPOSE_FEEDS)
        asked(factory, "sc_item_option_mtom", purpose=access.PURPOSE_REQUEST_VARIABLES)

        with factory() as session:
            items = pulled(session, instance=HOST, now=NOW)

        assert [item.table for item in items] == [
            "incident",  # a family at a time: the table, and under it what hangs on it
            "sys_journal_field",
            "problem",
            "sc_item_option_mtom",
        ]
        by_table = {item.table: item for item in items}
        assert by_table["problem"].url is not None
        assert by_table["incident"].url is None

    def test_a_table_is_listed_under_the_table_its_read_hangs_on(
        self, factory: sessionmaker[Session]
    ) -> None:
        """2026-11-07: which table depends on which is part of the answer, not a page's guess."""
        asked(factory, "problem")
        asked(factory, "sys_attachment", purpose=access.PURPOSE_FILES_WINDOW)
        asked(factory, "u_risk_management")
        asked(factory, "incident")
        asked(factory, "sys_journal_field", purpose=access.PURPOSE_FEEDS)
        asked(factory, "change_request")

        with factory() as session:
            items = servicenow_queries.read(session, instance=HOST, now=NOW)

        assert [item.table for item in items] == [
            "change_request",  # a family: the parent, then what hangs on it
            "u_risk_management",
            "sys_attachment",
            "incident",
            "sys_journal_field",
            "problem",  # alone
            "cmdb_ci_service",  # the name dictionaries last - never asked, listed from the registry
            "sys_user_group",
        ]
        by_table = {item.table: item for item in items}
        assert (by_table["change_request"].role, by_table["change_request"].depth) == ("parent", 0)
        related = by_table["u_risk_management"]
        assert (related.role, related.depth, related.family) == ("dependent", 1, "change_request")
        assert (related.depends_on, related.link) == ("change_request", "related_rows")
        assert (by_table["sys_attachment"].depends_on, by_table["sys_attachment"].link) == (
            "change_request",
            "files",
        )
        assert by_table["sys_journal_field"].family == "incident"
        assert by_table["problem"].role == "independent" and by_table["problem"].depends_on is None
        assert (by_table["sys_user_group"].role, by_table["sys_user_group"].family) == (
            "reference",
            "reference",
        )

    def test_what_the_last_cycle_decided_about_a_read_is_part_of_its_row(
        self, factory: sessionmaker[Session]
    ) -> None:
        """A read that was skipped says so, and why - the page need not guess from a time."""
        asked(factory, "u_risk_management")
        asked(factory, "u_roll_back")
        asked(factory, "sys_attachment", purpose=access.PURPOSE_FILES_WINDOW)
        with factory() as session, session.begin():
            session.add(
                SyncRun(
                    source_name="servicenow_activity_children",
                    run_type="activity_children_sync",
                    status="succeeded",
                    started_at=NOW,
                    extra={
                        "streams": [
                            {
                                "stream": "u_risk_management",
                                "status": "skipped",
                                "decision": "quiet",
                            },
                            {"stream": "u_roll_back", "status": "succeeded", "decision": "active"},
                        ],
                        "files_decision": "parent_moved",
                    },
                )
            )

        with factory() as session:
            items = {item.table: item for item in pulled(session, instance=HOST, now=NOW)}

        assert (
            items["u_risk_management"].decision,
            items["u_risk_management"].decision_reason,
        ) == (
            "skipped",
            "quiet",
        )
        assert (items["u_roll_back"].decision, items["u_roll_back"].decision_reason) == (
            "sent",
            "active",
        )
        assert (items["sys_attachment"].decision, items["sys_attachment"].decision_reason) == (
            "sent",
            "parent_moved",
        )

    def test_a_table_no_cycle_decides_about_has_no_decision(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "incident")
        with factory() as session, session.begin():
            session.add(
                SyncRun(
                    source_name="servicenow_activity_children",
                    run_type="activity_children_sync",
                    status="succeeded",
                    started_at=NOW,
                    extra={"streams": [], "files_decision": None},
                )
            )

        with factory() as session:
            [item] = pulled(session, instance=HOST, now=NOW)

        assert (item.decision, item.decision_reason) == (None, None)

    def test_a_dependent_of_a_dependent_is_one_level_deeper(self) -> None:
        present = {"incident", "task_sla", "contract_sla"}

        assert servicenow_queries.lineage_of("contract_sla", present).depth == 2
        assert servicenow_queries.lineage_of("contract_sla", present).family == "incident"
        assert servicenow_queries.lineage_of("task_sla", present).depends_on == "incident"

    def test_a_table_nobody_knows_stands_alone_in_a_family_of_its_own(self) -> None:
        lineage = servicenow_queries.lineage_of("u_something_new_that_is_not_a_u", {"x"})

        assert lineage.role == "dependent"  # every u_ table is an activity's related table
        assert servicenow_queries.lineage_of("cmdb_ci_whatever", {"cmdb_ci_whatever"}).role == (
            "independent"
        )


@pytest.fixture
def team_names_step(schema_engine: Engine) -> Iterator[None]:
    """No trace of the record-facts step that fills the group names, before and after."""

    def forget() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to delete from {database!r}")
            connection.execute(text("DELETE FROM record_fact_steps WHERE step = 'team_names'"))

    forget()
    yield
    forget()


class TestHowEachTableIsRead:
    """2026-11-07: the window says how each table is read - in every round, now and then, or not by
    a request at all (its content comes with the records of other tables)."""

    @pytest.mark.usefixtures("team_names_step")
    def test_the_group_names_are_listed_with_no_request_of_their_own(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            items = {i.table: i for i in servicenow_queries.read(session, instance=HOST, now=NOW)}

        item = items["sys_user_group"]
        assert set(items) == {"sys_user_group", "cmdb_ci_service"}  # both are built, not asked
        assert item.cadence == servicenow_queries.CADENCE_DERIVED
        assert item.derived_from == ("incident", "problem", "sc_req_item")
        assert item.derived_at is None  # the step has not run yet
        assert (item.url, item.requested_at, item.status_code) == (None, None, None)
        assert (item.role, item.family) == ("reference", "reference")

    @pytest.mark.usefixtures("team_names_step")
    def test_the_address_the_group_table_was_last_asked_at_is_not_shown(
        self, factory: sessionmaker[Session]
    ) -> None:
        """It was asked every hour until 2026-11-07: that address belongs to the old pull."""
        budget(factory).claim("sys_user_group")
        run(gate(factory), lambda: delta_scan(Instance().client(), "sys_user_group"))
        asked(factory, "sys_user_group", status_code=200)

        with factory() as session:
            item = {i.table: i for i in servicenow_queries.read(session, instance=HOST, now=NOW)}[
                "sys_user_group"
            ]

        assert item.cadence == servicenow_queries.CADENCE_DERIVED
        assert (item.url, item.requested_at, item.status_code, item.has_output) == (
            None,
            None,
            None,
            False,
        )

    def test_it_says_when_the_step_that_fills_the_names_last_finished(
        self, factory: sessionmaker[Session], team_names_step: None
    ) -> None:
        finished = NOW - timedelta(minutes=7)
        with factory() as session, session.begin():
            session.add(
                RecordFactStep(step="team_names", status="ok", reason=None, finished_at=finished)
            )

        with factory() as session:
            items = {i.table: i for i in servicenow_queries.read(session, instance=HOST, now=NOW)}

        assert items["sys_user_group"].derived_at == finished
        assert items["cmdb_ci_service"].derived_at is None  # another step fills it

    def test_a_table_read_in_every_round_and_a_table_read_weekly_say_so(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "problem")
        asked(factory, "kb_category", purpose=access.PURPOSE_FEEDS)

        with factory() as session:
            items = {item.table: item for item in pulled(session, instance=HOST, now=NOW)}

        assert (items["problem"].cadence, items["problem"].every_hours) == (
            servicenow_queries.CADENCE_HOURLY,
            None,
        )
        assert (items["kb_category"].cadence, items["kb_category"].every_hours) == (
            servicenow_queries.CADENCE_PERIODIC,
            168.0,
        )

    def test_the_derived_row_is_not_listed_for_a_deployment_that_reads_nothing(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            assert servicenow_queries.read(session, instance="", now=NOW) == []


class TestTheNextRound:
    def test_it_is_the_next_point_of_the_schedules_grid(
        self, factory: sessionmaker[Session]
    ) -> None:
        anchor = datetime(2026, 10, 16, 15, 6, 11, tzinfo=UTC)
        ensure_anchor(factory, anchor)

        with factory() as session:
            ahead = servicenow_queries.next_round_at(
                session, interval_minutes=60, now=datetime(2026, 10, 28, 13, 28, tzinfo=UTC)
            )
            on_the_grid = servicenow_queries.next_round_at(
                session, interval_minutes=60, now=datetime(2026, 10, 28, 14, 6, 11, tzinfo=UTC)
            )

        assert ahead == datetime(2026, 10, 28, 14, 6, 11, tzinfo=UTC)
        assert on_the_grid == datetime(2026, 10, 28, 15, 6, 11, tzinfo=UTC)  # strictly after

    def test_it_is_not_known_before_a_scheduler_has_run(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            assert servicenow_queries.next_round_at(session, interval_minutes=60) is None


def build_settings(*, configured: bool = True, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
        "frontend_origin": "http://localhost:5173",
        **overrides,
    }
    if configured:
        values |= {
            "servicenow_url": f"https://{HOST}",
            "servicenow_username": "cv-secret-integration-user",
            "servicenow_password": "cv-secret-password-must-never-appear",
        }
    return Settings(**values)  # type: ignore[arg-type]


def settings(*, configured: bool = True) -> Settings:
    """What the app is given. No ``**overrides``: FastAPI would read them as query parameters."""
    return build_settings(configured=configured)


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_settings] = settings

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


PATH = "/api/servicenow/queries"


def asked_tables(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The response's tables that are asked for (a table filled from the records has no address)."""
    return [item for item in body["tables"] if item["cadence"] != "derived"]


class TestTheEndpoint:
    def test_it_answers_with_the_address_as_the_transaction_log_writes_it(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client()))

        response = client.get(PATH)

        assert response.status_code == 200
        body = response.json()
        assert body["interval_minutes"] == 60
        assert body["next_round_at"] is not None  # the gate's claim wrote the schedule's anchor
        [table] = asked_tables(body)
        assert table["table"] == "incident"
        assert table["url"].startswith(f"https://{HOST}/api/now/table/incident?sysparm_query=")
        assert QUERY in table["url"]
        assert (table["status_code"], table["result_rows"]) == (200, 0)
        assert (table["purpose"], table["context"]) == ("delta_scan", "scheduled")

    def test_the_list_says_there_is_an_output_but_does_not_carry_it(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(3)
        run(gate(factory), lambda: delta_scan(far.client()))

        response = client.get(PATH)

        [table] = asked_tables(response.json())
        assert table["has_output"] is True
        assert "output" not in table
        assert far.rows[0]["sys_id"] not in response.text  # the answer is not in the list

    def test_the_output_is_asked_for_one_table_at_a_time(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(2)
        run(gate(factory), lambda: delta_scan(far.client()))

        response = client.get(f"{PATH}/incident/output")

        assert response.status_code == 200
        body = response.json()
        assert body["table"] == "incident"
        assert body["output"] == far.bodies[0]
        assert (body["result_rows"], body["omitted"]) == (2, 0)
        assert body["output_bytes"] == len(far.bodies[0].encode())

    def test_a_shortened_output_says_how_much_is_missing(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        far = Instance()
        far.rows = full_rows(20)
        run(gate(factory), lambda: delta_scan(far.client(last_answer_bytes=600)))

        body = client.get(f"{PATH}/incident/output").json()

        shown = json.loads(body["output"])["result"]
        assert body["result_rows"] == 20 and body["omitted"] == 20 - len(shown) > 0

    def test_an_answer_that_was_not_kept_is_null_and_not_an_error(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client(last_answer_bytes=0)))

        listed = client.get(PATH).json()["tables"][0]
        response = client.get(f"{PATH}/incident/output")

        assert listed["has_output"] is False
        assert response.status_code == 200
        assert response.json()["output"] is None

    def test_the_list_says_whether_answers_are_kept_at_all(
        self, factory: sessionmaker[Session]
    ) -> None:
        def listed(**overrides: Any) -> dict[str, Any]:
            app = create_app()
            app.dependency_overrides[get_settings] = lambda: build_settings(**overrides)

            def _session() -> Iterator[Session]:
                with factory() as session:
                    yield session

            app.dependency_overrides[get_db] = _session
            return TestClient(app).get(PATH).json()

        assert listed()["keeps_answers"] is True
        assert listed(servicenow_last_answer_bytes=0)["keeps_answers"] is False

    def test_the_list_says_which_clock_the_time_in_an_address_is_on(
        self, factory: sessionmaker[Session]
    ) -> None:
        def literal_zone(**overrides: Any) -> str:
            app = create_app()
            app.dependency_overrides[get_settings] = lambda: build_settings(**overrides)

            def _session() -> Iterator[Session]:
                with factory() as session:
                    yield session

            app.dependency_overrides[get_db] = _session
            return str(TestClient(app).get(PATH).json()["query_literal_zone"])

        assert literal_zone(servicenow_query_literal_zone="UTC") == "UTC"
        assert literal_zone(servicenow_query_literal_zone="Asia/Jerusalem") == "Asia/Jerusalem"

    def test_a_table_with_no_stored_request_is_not_found(self, client: TestClient) -> None:
        assert client.get(f"{PATH}/incident/output").status_code == 404

    def test_a_name_that_cannot_be_a_table_is_not_found(self, client: TestClient) -> None:
        for name in ("bad-name", "1abc", "x" * 81, "a.b"):
            assert client.get(f"{PATH}/{name}/output").status_code == 404, name

    def test_a_secret_never_appears_in_the_body(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client()))

        body = client.get(PATH).text

        for secret in ("cv-secret-integration-user", "cv-secret-password-must-never-appear"):
            assert secret not in body
        assert "authorization" not in body.lower()

    def test_an_unconfigured_deployment_answers_an_empty_list(
        self, factory: sessionmaker[Session]
    ) -> None:
        asked(factory, "incident")
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings(configured=False)

        def _session() -> Iterator[Session]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _session

        response = TestClient(app).get(PATH)

        assert response.status_code == 200
        assert response.json()["tables"] == []

    @pytest.mark.usefixtures("team_names_step")
    def test_the_derived_table_and_the_weekly_one_say_how_they_are_read(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("kb_category")
        run(gate(factory), lambda: delta_scan(Instance().client(), "kb_category"))

        tables = {item["table"]: item for item in client.get(PATH).json()["tables"]}

        names = tables["sys_user_group"]
        assert names["cadence"] == "derived"
        assert names["derived_from"] == ["incident", "problem", "sc_req_item"]
        assert (names["url"], names["requested_at"], names["derived_at"]) == (None, None, None)
        assert tables["cmdb_ci_service"]["cadence"] == "derived"
        assert tables["cmdb_ci_service"]["derived_from"][0] == "kb_category"
        categories = tables["kb_category"]
        assert (categories["cadence"], categories["every_hours"]) == ("periodic", 168.0)
        assert categories["family"] == "reference"

    def test_it_says_that_a_table_waits_for_its_parent(self, client: TestClient) -> None:
        assert client.get(PATH).json()["rules"] == {"quiet_enabled": True}

    def test_switching_the_waiting_off_is_part_of_the_rules(
        self, factory: sessionmaker[Session]
    ) -> None:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: build_settings(
            dependent_quiet_enabled=False
        )

        def _session() -> Iterator[Session]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _session

        rules = TestClient(app).get(PATH).json()["rules"]

        assert rules == {"quiet_enabled": False}

    def test_it_reaches_nothing(
        self,
        factory: sessionmaker[Session],
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Opening the window is an HTTP request, and an HTTP request may never ask the instance."""

        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the window reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
        asked(factory, "incident")

        assert client.get(PATH).status_code == 200


class TestTheGeneralCategory:
    """The window's second category: the first sync, beside the hourly pull (2026-11-10)."""

    def seed_run(self, factory: sessionmaker[Session], *, status: str = "succeeded") -> int:
        from app.models.servicenow_general_sync import (
            ServiceNowGeneralSync,
            ServiceNowGeneralSyncTable,
        )

        with factory() as session, session.begin():
            run = ServiceNowGeneralSync(
                source_instance=HOST,
                status=status,
                months=12,
                window_from=NOW - timedelta(days=365),
                anchor_at=NOW,
                handover_at=NOW - timedelta(seconds=2),
                finished_at=NOW + timedelta(minutes=40),
            )
            session.add(run)
            session.flush()
            for table, family, state, expected, written, extra in (
                ("incident", "mirror", "handed_over", 17000, 17000, {}),
                ("change_request", "mirror", "failed", 500, 120, {}),
                (
                    "sys_journal_field",
                    "journal",
                    "skipped",
                    None,
                    0,
                    {"reason": "no Urgent ticket of the window is owed a first response"},
                ),
            ):
                session.add(
                    ServiceNowGeneralSyncTable(
                        run_id=run.id,
                        source_table=table,
                        family=family,
                        status=state,
                        date_field="sys_created_on",
                        expected_rows=expected,
                        requests=3,
                        rows_received=written,
                        rows_written=written,
                        detail=extra,
                        error="boom" if state == "failed" else None,
                    )
                )
            return int(run.id)

    def general_request(self, factory: sessionmaker[Session], table: str = "incident") -> None:
        far = Instance()
        far.rows = [{"sys_id": "a" * 32}, {"sys_id": "b" * 32}]
        run(
            gate(factory, NOW + timedelta(minutes=30), mode=MODE_RECORD),
            lambda: delta_scan(far.client(), table),
            purpose=access.PURPOSE_GENERAL_SYNC,
            context="manual",
        )

    def test_before_any_pass_it_says_so_and_lists_nothing(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        with factory() as session, session.begin():
            session.execute(
                text(
                    "DELETE FROM sync_state WHERE source_name = 'servicenow' "
                    "AND source_table IN ('incident', 'problem', 'sc_req_item', 'change_request')"
                )
            )

        general = client.get(PATH).json()["general"]

        assert general["state"] == "not_run" and general["tables"] == []
        assert general["anchor_at"] is None and general["handover_at"] is None
        # An empty database whose first sync has not begun: the hourly rounds wait for it.
        assert general["waiting"] == "general_sync_not_begun"

    def test_a_pass_is_listed_with_its_window_the_hand_over_and_each_table(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        run_id = self.seed_run(factory)
        self.general_request(factory)

        general = client.get(PATH).json()["general"]

        assert general["state"] == "succeeded" and general["run_id"] == run_id
        assert general["months"] == 12
        assert general["anchor_at"].startswith("2026-10-28T02:06:11")
        assert general["handover_at"].startswith("2026-10-28T02:06:09")
        assert general["finished_at"].startswith("2026-10-28T02:46:11")
        assert general["waiting"] is None
        by_table = {item["table"]: item for item in general["tables"]}
        assert set(by_table) == {"incident", "change_request", "sys_journal_field"}
        incident = by_table["incident"]
        assert (incident["status"], incident["expected_rows"], incident["rows_written"]) == (
            "handed_over",
            17000,
            17000,
        )
        # The last request the pass sent for the table, as the hourly category shows its own.
        assert incident["url"].startswith(f"https://{HOST}/api/now/table/incident?")
        assert incident["purpose"] == "general_sync" and incident["context"] == "manual"
        assert (incident["status_code"], incident["result_rows"]) == (200, 2)
        assert incident["has_output"] is True and incident["cadence"] == "general"
        assert by_table["change_request"]["failure"] == "boom"
        assert by_table["change_request"]["url"] is None
        assert by_table["sys_journal_field"]["reason"].startswith("no Urgent ticket")
        # The journal hangs on the incident table, as in the hourly category.
        assert by_table["sys_journal_field"]["depends_on"] == "incident"

    def test_the_hourly_category_does_not_contain_the_general_request(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        self.seed_run(factory)
        self.general_request(factory)

        body = client.get(PATH).json()

        assert asked_tables(body) == []
        assert [item["table"] for item in body["general"]["tables"]][0] == "change_request"

    def test_a_pass_that_is_running_says_the_hourly_rounds_wait(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        from sqlalchemy import update

        from app.models.servicenow_general_sync import ServiceNowGeneralSync

        self.seed_run(factory, status="running")
        with factory() as session, session.begin():
            session.execute(update(ServiceNowGeneralSync).values(updated_at=datetime.now(tz=UTC)))

        general = client.get(PATH).json()["general"]

        assert general["state"] == "running" and general["waiting"] == "general_sync_running"

    def test_its_answer_is_asked_for_by_phase(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client()))
        self.general_request(factory)

        hourly = client.get(f"{PATH}/incident/output").json()
        general = client.get(f"{PATH}/incident/output?phase=general").json()

        assert hourly["requested_at"].startswith("2026-10-28T02:06:11")
        assert general["requested_at"].startswith("2026-10-28T02:36:11")
        assert general["result_rows"] == 2

    def test_another_phase_is_refused_and_a_table_never_asked_is_not_found(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        assert client.get(f"{PATH}/incident/output?phase=nightly").status_code == 422
        assert client.get(f"{PATH}/incident/output?phase=general").status_code == 404


class TestTheDatabaseTables:
    URL = "/api/servicenow/database-tables"

    def test_every_table_is_listed_with_how_many_rows_it_holds(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        budget(factory).claim("incident")
        run(gate(factory), lambda: delta_scan(Instance().client()))

        body = client.get(self.URL).json()

        names = [item["name"] for item in body["tables"]]
        assert names == sorted(names)
        assert {"alembic_version", "incident", "servicenow_last_requests"} <= set(names)
        counts = {item["name"]: item for item in body["tables"]}
        assert counts["servicenow_last_requests"]["rows"] == 1
        assert counts["servicenow_last_requests"]["approximate"] is False
        assert counts["alembic_version"]["rows"] == 1
        assert body["total_tables"] == len(names)
        assert body["total_rows"] == sum(item["rows"] or 0 for item in body["tables"])
        assert body["database"].endswith("test")

    def test_only_names_and_counts_leave_the_api(
        self, factory: sessionmaker[Session], client: TestClient
    ) -> None:
        body = client.get(self.URL).json()

        assert set(body) == {"generated_at", "database", "total_tables", "total_rows", "tables"}
        assert all(set(item) == {"name", "rows", "approximate"} for item in body["tables"])

    def test_a_table_too_large_to_count_in_time_reports_the_planners_estimate(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.sync import database_tables

        # Each row of the version table costs a tenth of a second to count.
        real = database_tables._quote
        monkeypatch.setattr(
            database_tables,
            "_quote",
            lambda name: (
                real(name) + " CROSS JOIN LATERAL (SELECT pg_sleep(0.3)) AS slow"
                if name == "alembic_version"
                else real(name)
            ),
        )

        with factory() as session:
            found = database_tables.read(session, timeout_ms=50)
            session.rollback()

        by_name = {item.name: item for item in found.tables}
        assert by_name["alembic_version"].approximate is True
        assert by_name["alembic_version"].rows is not None
        # The timeout did not outlive the savepoint: the next table was counted exactly.
        assert by_name["servicenow_last_requests"].approximate is False

    def test_a_table_that_cannot_be_counted_is_listed_without_a_count(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.sync import database_tables

        real = database_tables._quote
        monkeypatch.setattr(
            database_tables,
            "_quote",
            lambda name: '"no_such_table"' if name == "alembic_version" else real(name),
        )

        with factory() as session:
            found = database_tables.read(session)
            session.rollback()

        by_name = {item.name: item for item in found.tables}
        assert by_name["alembic_version"].rows is None
        assert by_name["alembic_version"].approximate is False
        assert by_name["incident"].rows is not None

    def test_it_reaches_nothing(
        self,
        factory: sessionmaker[Session],
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def forbidden(*_: object, **__: object) -> httpx.Response:
            raise AssertionError("the list reached for the network")

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)

        assert client.get(self.URL).status_code == 200
