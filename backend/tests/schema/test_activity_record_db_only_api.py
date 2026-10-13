"""A person using the application never causes a request to ServiceNow.

The application is the real one - its middleware, its routes, a real session on the test
database - and the instance is *configured*: a URL and credentials are set, so a handler
that wanted ServiceNow could build a client and try. What stops it is checked three ways:

* the network transport itself is rigged to fail the test on first use (and so is any
  other socket that is not the local database);
* the ServiceNow client's own entry points record any attempt, so a call that was swallowed
  by an ``except`` still shows;
* the in-code boundary - the client refuses while a request is being served - is exercised
  by the handlers' own paths.

The data is what the real synchronisation wrote: a fake instance served through the real
client into real tables, and then *left behind*. Everything below is the application
answering from PostgreSQL alone: the board, the batch the page loads in the background, a
record opened and reopened, a section, a file previewed and downloaded, a file that is not
there, one that was removed, a failing database, a retry, the freshness a record carries,
and the health checks.
"""

from __future__ import annotations

import hashlib
import io
import re
import socket
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.main import create_app
from app.services.activity_children import content
from app.services.servicenow import client as client_module

from .attachment_world import (
    INSTANCE,
    NOW,
    V2,
    A,
    B,
    C,
    change_file,
    put_file,
    remove_file,
    service,
    wipe,
    world,
)

pytestmark = pytest.mark.integration

PREFIX = "/api/activity-coordination"
SHORT = timedelta(minutes=10)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(200))
NETWORK_ERROR = "an outbound request was attempted while serving a user"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def when(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


@pytest.fixture
def session_factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    yield sessionmaker(bind=schema_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    wipe(schema_engine)
    yield
    wipe(schema_engine)


@pytest.fixture
def outbound(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every attempt to reach ServiceNow, or anything else off this machine - which fails."""
    attempts: list[str] = []

    def refuse_transport(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        attempts.append(f"transport {request.method} {request.url.path}")
        raise AssertionError(NETWORK_ERROR)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse_transport)

    real_connect = socket.socket.connect

    def refuse_socket(self: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
            attempts.append(f"socket {host}")
            raise AssertionError(NETWORK_ERROR)
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", refuse_socket)

    # Every entry point of the client records an attempt even if the caller swallows the error.
    for name in ("_get", "download_attachment"):
        original = getattr(client_module.ServiceNowClient, name)

        def spy(self: Any, *args: Any, _original: Any = original, _name: str = name, **kw: Any):  # noqa: ANN202
            attempts.append(f"client {_name}")
            return _original(self, *args, **kw)

        monkeypatch.setattr(client_module.ServiceNowClient, name, spy)
    return attempts


def configured_settings(**overrides: object) -> Settings:
    """An instance that *is* configured: a handler could reach it if it were allowed to."""
    return Settings(
        servicenow_url="https://fake.service-now.test",
        servicenow_username="reader",  # type: ignore[arg-type]
        servicenow_password="not-a-real-password",  # type: ignore[arg-type]
        activity_coordination_excluded_states="4, -2",
        **overrides,  # type: ignore[arg-type]
    )


def build_app(session_factory: sessionmaker[Session], **overrides: object) -> TestClient:
    settings = configured_settings(**overrides)
    app = create_app(settings)

    def database() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = database
    return TestClient(app, raise_server_exceptions=False)


class Synced:
    """What the real synchronisation left in PostgreSQL, with the source switched off."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory
        self.fake = world(session_factory)
        self.png = put_file(
            self.fake,
            1,
            A,
            "diagram.png",
            PNG,
            content_type="image/png",
            version="2026-10-02 08:15:00",
        )
        self.text = put_file(self.fake, 2, A, "notes.txt", "תחקיר סופי\n".encode() * 50)
        self.pending = put_file(self.fake, 3, B, "later.bin", b"x" * 100, status=500)
        self.html = put_file(
            self.fake, 4, B, "page.html", b"<script>alert(1)</script>", content_type="text/html"
        )
        self.svg = put_file(
            self.fake, 5, B, "logo.svg", b"<svg onload='alert(1)'/>", content_type="image/svg+xml"
        )
        self.run(0)

    def run(self, minutes: int) -> None:
        service(self.fake, self.session_factory, now=NOW + timedelta(minutes=minutes)).run_cycle()


@pytest.fixture
def synced(session_factory: sessionmaker[Session]) -> Synced:
    return Synced(session_factory)


@pytest.fixture
def api(session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]) -> TestClient:
    return build_app(session_factory)


def board(api: TestClient, **extra: str) -> Any:
    params = {
        "start_date": "2026-10-06",
        "end_date_exclusive": "2026-10-13",
        "timezone": "Asia/Jerusalem",
    }
    return api.get(f"{PREFIX}/activities", params={**params, **extra})


def files_of(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["file_name"]: f for g in record["attachments"]["groups"] for f in g["files"]}


class TestNormalUseNeverReachesServiceNow:
    def test_the_calendar_loads_and_its_filters_change(
        self, api: TestClient, outbound: list[str]
    ) -> None:
        week = board(api)
        narrower = api.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-07",
                "end_date_exclusive": "2026-10-08",
                "timezone": "Asia/Jerusalem",
            },
        )
        month = api.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-01",
                "end_date_exclusive": "2026-11-01",
                "timezone": "Asia/Jerusalem",
            },
        )

        assert (week.status_code, narrower.status_code, month.status_code) == (200, 200, 200)
        assert {item["sys_id"] for item in week.json()["items"]} == {A, B, C}
        assert [item["sys_id"] for item in narrower.json()["items"]] == [A]
        assert outbound == []

    def test_the_batch_the_page_loads_in_the_background_has_no_file_bytes_and_no_source_link(
        self, api: TestClient, outbound: list[str], session_factory: sessionmaker[Session]
    ) -> None:
        response = api.get(f"{PREFIX}/records", params={"ids": f"{A},{B},{C},{'f' * 32}"})

        assert response.status_code == 200
        body = response.json()
        assert [r["summary"]["sys_id"] for r in body["records"]] == [A, B, C]
        assert body["unknown"] == ["f" * 32]
        # Metadata only: not the bytes, not their base64, not any address of the source.
        raw = response.text
        assert "iVBORw0KGgo" not in raw  # base64 of a PNG's first bytes
        assert len(raw) < 60_000
        for needle in ("service-now", "sys_attachment", "/api/now/", "password", "Authorization"):
            assert needle not in raw
        listed = files_of(body["records"][0])
        assert set(listed) == {"diagram.png", "notes.txt"}
        assert set(listed["diagram.png"]) >= {
            "content_state",
            "version",
            "source_updated_at",
            "stored_updated_at",
        }
        assert outbound == []

    def test_the_blobs_are_never_selected_by_a_record_read(
        self, api: TestClient, schema_engine: Engine, outbound: list[str]
    ) -> None:
        statements: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
            statements.append(statement)

        event.listen(schema_engine, "before_cursor_execute", capture)
        try:
            api.get(f"{PREFIX}/records", params={"ids": f"{A},{B},{C}"})
            api.get(f"{PREFIX}/activities/{A}")
        finally:
            event.remove(schema_engine, "before_cursor_execute", capture)

        blob_reads = [
            s for s in statements if re.search(r"activity_attachment_content\.content(?![_a-z])", s)
        ]
        assert blob_reads == []
        assert outbound == []

    def test_the_number_of_statements_does_not_grow_with_the_records(
        self, api: TestClient, schema_engine: Engine, outbound: list[str]
    ) -> None:
        def count(ids: str) -> int:
            statements: list[str] = []

            def capture(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
                statements.append(statement)

            event.listen(schema_engine, "before_cursor_execute", capture)
            try:
                assert api.get(f"{PREFIX}/records", params={"ids": ids}).status_code == 200
            finally:
                event.remove(schema_engine, "before_cursor_execute", capture)
            return len(statements)

        assert count(A) == count(f"{A},{B},{C}")  # no query per record, no query per file

    def test_a_record_opens_and_reopens_the_same_and_says_how_current_it_is(
        self, api: TestClient, outbound: list[str]
    ) -> None:
        first = api.get(f"{PREFIX}/activities/{A}")
        second = api.get(f"{PREFIX}/activities/{A}")

        assert (first.status_code, second.status_code) == (200, 200)
        record = first.json()
        assert second.json()["attachments"] == record["attachments"]
        fresh = record["freshness"]
        assert fresh["source"] == "db"
        assert fresh["published_at"] is not None and fresh["children_checked_at"] is not None
        assert fresh["waiting"] is False and fresh["refresh_failed"] is False
        shown = files_of(record)
        assert shown["diagram.png"]["content_state"] == "available"
        assert shown["diagram.png"]["is_image"] is True
        assert shown["notes.txt"]["content_state"] == "available"
        assert outbound == []

    def test_a_related_section_pages_from_the_copy(
        self, api: TestClient, outbound: list[str]
    ) -> None:
        response = api.get(
            f"{PREFIX}/activities/{A}/related/execution", params={"offset": 0, "limit": 5}
        )

        assert response.status_code == 200
        assert response.json()["state"] in {"loaded", "not_synced"}
        assert outbound == []

    def test_health_and_the_status_endpoint_are_answered_locally(
        self, api: TestClient, outbound: list[str]
    ) -> None:
        assert api.get("/api/health").status_code == 200
        assert api.get("/api/sync/servicenow/status").status_code in (200, 503)
        assert outbound == []


class TestAFileIsServedFromPostgreSQL:
    def url(self, file_id: str) -> str:
        return f"{PREFIX}/attachments/{file_id}/file"

    def test_a_download_is_the_stored_bytes_as_opaque_bytes_with_a_version_aware_etag(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        response = api.get(self.url(synced.text))

        body = "תחקיר סופי\n".encode() * 50
        assert response.status_code == 200
        assert response.content == body and sha(response.content) == sha(body)
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.headers["content-disposition"].startswith("attachment;")
        assert "filename*=UTF-8''" in response.headers["content-disposition"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "private, no-cache"
        etag = response.headers["etag"]
        assert etag.startswith(f'"{synced.text}-') and sha(body)[:12] in etag
        assert int(response.headers["content-length"]) == len(body)
        assert outbound == []

    def test_only_a_picture_is_shown_in_place_and_nothing_that_can_run_code(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        picture = api.get(self.url(synced.png), params={"inline": "true"})
        page = api.get(self.url(synced.html), params={"inline": "true"})
        vector = api.get(self.url(synced.svg), params={"inline": "true"})

        assert picture.content == PNG
        assert picture.headers["content-type"] == "image/png"
        assert picture.headers["content-disposition"].startswith("inline;")
        for risky in (page, vector):
            assert risky.status_code == 200
            assert risky.headers["content-type"] == "application/octet-stream"
            assert risky.headers["content-disposition"].startswith("attachment;")
        assert outbound == []

    def test_a_browser_that_holds_the_version_gets_a_304_and_a_new_version_a_new_etag(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        first = api.get(self.url(synced.text))
        etag = first.headers["etag"]
        assert api.get(self.url(synced.text), headers={"If-None-Match": etag}).status_code == 304

        # The source edits the file; the next synchronisation stores the new bytes.
        change_file(synced.fake, synced.text, body=b"a new version of the notes", version=V2)
        synced.run(10)
        outbound.clear()  # the synchronisation read the source; the person's requests below do not
        replaced = api.get(self.url(synced.text), headers={"If-None-Match": etag})

        assert replaced.status_code == 200
        assert replaced.content == b"a new version of the notes"
        assert replaced.headers["etag"] != etag
        # The record names the new version too, so the page's URL changes with it.
        record = api.get(f"{PREFIX}/activities/{A}").json()
        assert files_of(record)["notes.txt"]["version"] in replaced.headers["etag"]
        assert outbound == []

    def test_a_cache_buster_in_the_url_changes_nothing_but_the_url(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        plain = api.get(self.url(synced.text))
        busted = api.get(self.url(synced.text), params={"v": "1700000000-abcdef012345"})

        assert busted.content == plain.content and busted.headers["etag"] == plain.headers["etag"]
        assert outbound == []

    def test_a_file_whose_bytes_are_not_stored_is_a_deliberate_local_answer(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        response = api.get(self.url(synced.pending))

        # Known, but its bytes could not be fetched: 409 - not fetched now, not redirected.
        assert response.status_code == 409
        assert response.headers.get("location") is None
        assert "service-now" not in response.text
        record = api.get(f"{PREFIX}/activities/{B}").json()
        assert files_of(record)["later.bin"]["content_state"] == "failed"
        assert outbound == []

    def test_an_unknown_or_malformed_identity_is_the_same_404(
        self, api: TestClient, outbound: list[str]
    ) -> None:
        for attachment in ("e" * 32, "short", "Z" * 32, "../etc/passwd", "a" * 33):
            assert api.get(self.url(attachment)).status_code == 404
        assert outbound == []

    def test_a_removed_file_stops_being_served_even_to_a_browser_that_holds_its_etag(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        etag = api.get(self.url(synced.text)).headers["etag"]
        # Notes was one of two files of A: removing one is applied at once.
        remove_file(synced.fake, synced.text)
        service(synced.fake, synced.session_factory, now=NOW + timedelta(hours=12)).run_reconcile(
            force=True
        )
        outbound.clear()  # the comparison is a synchronisation, which may read the source

        gone = api.get(self.url(synced.text))
        revalidated = api.get(self.url(synced.text), headers={"If-None-Match": etag})

        assert gone.status_code == 404
        assert revalidated.status_code == 404  # availability is checked before any 304
        with synced.session_factory() as session:
            rows = session.execute(
                text("SELECT count(*) FROM activity_attachment_content WHERE sys_id = :i"),
                {"i": synced.text},
            ).scalar_one()
        assert rows == 0
        record = api.get(f"{PREFIX}/activities/{A}").json()
        assert "notes.txt" not in files_of(record)
        assert outbound == []

    def test_a_file_of_an_activity_the_mirror_does_not_hold_is_not_served(
        self, api: TestClient, synced: Synced, schema_engine: Engine, outbound: list[str]
    ) -> None:
        with schema_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM change_classifications WHERE change_sys_id = :a"), {"a": A}
            )
            connection.execute(text("DELETE FROM change_request WHERE sys_id = :a"), {"a": A})

        assert api.get(self.url(synced.text)).status_code == 404
        assert outbound == []

    def test_a_file_of_another_instance_is_not_this_instances_file(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        # The same identities, read through an application configured for another instance.
        other = TestClient(
            _app_for(session_factory, "https://another-company.service-now.test"),
            raise_server_exceptions=False,
        )

        assert other.get(self.url(synced.text)).status_code == 404
        record = other.get(f"{PREFIX}/activities/{A}").json()
        assert files_of(record) == {}
        assert outbound == []

    def test_only_a_get_is_accepted(self, api: TestClient, synced: Synced) -> None:
        for method in ("post", "put", "patch", "delete"):
            assert getattr(api, method)(self.url(synced.text)).status_code == 405


def _app_for(session_factory: sessionmaker[Session], url: str) -> Any:
    settings = Settings(
        servicenow_url=url,
        servicenow_username="reader",  # type: ignore[arg-type]
        servicenow_password="not-a-real-password",  # type: ignore[arg-type]
    )
    app = create_app(settings)

    def database() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = database
    return app


class TestAReplacementBetweenTheRoutesReads:
    def test_the_headers_and_the_bytes_are_of_one_version_even_if_one_commits_in_between(
        self, schema_engine: Engine, synced: Synced, outbound: list[str]
    ) -> None:
        replaced = {"done": False}
        body = b"the replacement, committed between the two reads"

        def replace_now() -> None:
            work = content.Work(
                synced.text, A, when(V2), V2, len(body), "notes.txt", "text/plain", 0
            )
            staged = content.Staged(work, io.BytesIO(body), len(body), sha(body), "text/plain")
            fresh = {"file_name": "renamed.txt", "content_type": "text/plain"}
            outcome = content.publish(synced.session_factory, INSTANCE, staged, fresh, now=NOW)
            assert outcome == content.STORED_UPDATED

        class Racing(Session):
            """A session in which another version is published right after the first read."""

            def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
                result = super().execute(statement, *args, **kwargs)
                if not replaced["done"]:
                    replaced["done"] = True
                    replace_now()
                return result

        settings = configured_settings()
        app = create_app(settings)

        def racing() -> Iterator[Session]:
            session = Racing(bind=schema_engine, expire_on_commit=False)
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_db] = racing
        client = TestClient(app, raise_server_exceptions=False)
        with synced.session_factory() as session:
            original_etag = stored_etag(session, synced.text)

        response = client.get(f"{PREFIX}/attachments/{synced.text}/file")

        assert replaced["done"] and response.status_code == 200
        # The bytes are the replacement's, and so is everything said about them.
        assert response.content == body
        assert response.headers["etag"] != original_etag
        assert response.headers["etag"].startswith(f'"{synced.text}-')
        assert sha(body)[:12] in response.headers["etag"]
        assert "renamed.txt" in response.headers["content-disposition"]
        assert outbound == []


def stored_etag(session: Session, file_id: str) -> str:
    row = session.execute(
        text("SELECT source_updated_at, sha256 FROM activity_attachment_content WHERE sys_id = :i"),
        {"i": file_id},
    ).one()
    return f'"{file_id}-{int(row.source_updated_at.timestamp())}-{row.sha256[:12]}"'


class TestARemovalThatWaitsForConfirmation:
    def url(self, file_id: str) -> str:
        return f"{PREFIX}/attachments/{file_id}/file"

    def test_the_file_is_still_served_and_the_record_says_the_removal_is_waiting(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        # Every file of A vanishes at the source at once: that looks like a read problem as
        # much as a deletion, so it is held back, not applied.
        remove_file(synced.fake, synced.png)
        remove_file(synced.fake, synced.text)
        service(synced.fake, synced.session_factory, now=NOW + timedelta(hours=12)).run_reconcile(
            force=True
        )
        outbound.clear()

        record = api.get(f"{PREFIX}/activities/{A}").json()

        assert record["freshness"]["removal_pending"] is True
        assert set(files_of(record)) == {"diagram.png", "notes.txt"}  # still listed
        assert api.get(self.url(synced.text)).status_code == 200  # and still served
        assert outbound == []

        # A later complete read, past the confirmation time, still reports them gone.
        service(
            synced.fake, synced.session_factory, now=NOW + timedelta(hours=12, minutes=361)
        ).run_cycle()
        outbound.clear()

        record = api.get(f"{PREFIX}/activities/{A}").json()
        assert record["freshness"]["removal_pending"] is False
        assert files_of(record) == {}
        assert api.get(self.url(synced.text)).status_code == 404
        assert api.get(self.url(synced.png)).status_code == 404
        assert outbound == []


class TestWhenTheDatabaseFails:
    def test_a_failure_is_an_error_not_a_trip_to_servicenow_and_a_retry_works(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        settings = configured_settings()
        app = create_app(settings)

        def broken() -> Iterator[Session]:
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))
            yield  # pragma: no cover

        def working() -> Iterator[Session]:
            session = session_factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_db] = broken
        client = TestClient(app, raise_server_exceptions=False)
        url = f"{PREFIX}/attachments/{synced.text}/file"

        down = [
            client.get(f"{PREFIX}/activities/{A}"),
            client.get(f"{PREFIX}/records", params={"ids": A}),
            client.get(url),
        ]

        assert all(response.status_code >= 500 for response in down)
        assert outbound == []  # and ServiceNow was not asked instead

        app.dependency_overrides[get_db] = working  # the person retries
        assert client.get(url).status_code == 200
        assert client.get(f"{PREFIX}/activities/{A}").status_code == 200
        assert outbound == []


class TestAnOutageOfServiceNowChangesNothingForThePerson:
    def test_everything_synchronised_opens_while_the_source_is_down(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        # The source is down for the next synchronisation...
        synced.fake.failing["sys_attachment"] = 503
        synced.fake.failing["u_perform_change"] = 503
        result = service(synced.fake, session_factory, now=NOW + SHORT).run_cycle()
        assert result.status != "succeeded"
        outbound.clear()

        # ...and the page neither notices nor needs to: the record opens and says so.
        api = build_app(session_factory)
        record = api.get(f"{PREFIX}/activities/{A}")
        assert record.status_code == 200
        fresh = record.json()["freshness"]
        assert fresh["last_error"] is not None or fresh["failed_streams"] != []
        assert files_of(record.json())["notes.txt"]["content_state"] == "available"
        assert api.get(f"{PREFIX}/attachments/{synced.text}/file").status_code == 200
        assert outbound == []


def _unconfigured_app(session_factory: sessionmaker[Session]) -> TestClient:
    """An application that only *reads* the copy: no ServiceNow URL, no credentials."""
    settings = Settings(
        servicenow_url=None,
        servicenow_username=None,  # type: ignore[arg-type]
        servicenow_password=None,  # type: ignore[arg-type]
        activity_coordination_excluded_states="4, -2",
    )
    app = create_app(settings)

    def database() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = database
    return TestClient(app, raise_server_exceptions=False)


class TestTheCopyIsServedWithoutAServiceNowUrl:
    """Serving is local; it must not depend on the connectivity setting, nor mix instances."""

    def url(self, file_id: str) -> str:
        return f"{PREFIX}/attachments/{file_id}/file"

    def test_the_files_are_still_served_when_no_url_is_configured(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        reader = _unconfigured_app(session_factory)

        response = reader.get(self.url(synced.text))
        record = reader.get(f"{PREFIX}/activities/{A}").json()

        assert response.status_code == 200
        assert response.content == "תחקיר סופי\n".encode() * 50
        assert {"notes.txt", "diagram.png"} <= set(files_of(record))
        assert outbound == []

    def test_it_answers_the_same_as_the_configured_application(
        self, api: TestClient, session_factory: sessionmaker[Session], synced: Synced
    ) -> None:
        reader = _unconfigured_app(session_factory)

        configured = api.get(self.url(synced.png))
        unconfigured = reader.get(self.url(synced.png))

        assert (unconfigured.status_code, unconfigured.content, unconfigured.headers["etag"]) == (
            configured.status_code,
            configured.content,
            configured.headers["etag"],
        )

    def test_a_copy_that_names_two_instances_is_not_guessed_between(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        with session_factory() as session:
            session.execute(
                text(
                    "UPDATE activity_child_sources "
                    "SET instance_host = 'another-company.service-now.test' "
                    "WHERE section_key = (SELECT min(section_key) FROM activity_child_sources "
                    "WHERE instance_host IS NOT NULL)"
                )
            )
            session.commit()
        reader = _unconfigured_app(session_factory)

        assert reader.get(self.url(synced.text)).status_code == 404
        assert files_of(reader.get(f"{PREFIX}/activities/{A}").json()) == {}
        assert outbound == []

    def test_a_configured_url_still_pins_the_instance_whatever_is_stored(
        self, session_factory: sessionmaker[Session], synced: Synced
    ) -> None:
        other = TestClient(
            _app_for(session_factory, "https://another-company.service-now.test"),
            raise_server_exceptions=False,
        )

        assert other.get(self.url(synced.text)).status_code == 404


class TestSearchIsAnotherReadOfTheCopy:
    def search(self, api: TestClient, q: str) -> Any:
        return api.get(f"{PREFIX}/search", params={"q": q})

    def test_it_finds_a_file_by_name_and_says_where_without_reaching_servicenow(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        response = self.search(api, "notes.txt")

        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1 and body["truncated"] is False
        hit = body["items"][0]
        assert hit["sys_id"] == A
        assert [m["field"] for m in hit["matches"]] == ["file"]
        assert hit["matches"][0]["snippet"] == "notes.txt"
        assert outbound == []

    def test_it_finds_text_in_the_change_and_returns_the_board_shape(
        self, api: TestClient, synced: Synced, outbound: list[str]
    ) -> None:
        body = self.search(api, "workloads").json()

        assert body["total"] == 3
        hit = body["items"][0]
        assert set(hit) == {
            "sys_id",
            "number",
            "title",
            "team",
            "planned_start",
            "planned_end",
            "state_label",
            "type_label",
            "matches",
        }
        assert hit["state_label"] and hit["planned_start"].endswith(("Z", "+00:00"))
        assert outbound == []

    def test_a_query_with_nothing_to_look_for_is_a_422_not_an_error(
        self, api: TestClient, synced: Synced
    ) -> None:
        assert self.search(api, "a").status_code == 422
        assert self.search(api, " ").status_code == 422
        assert self.search(api, "x" * 121).status_code == 422
        assert api.get(f"{PREFIX}/search").status_code == 422
        assert self.search(api, " ".join(f"w{i}x" for i in range(7))).status_code == 422

    def test_nothing_found_is_an_answer(self, api: TestClient, synced: Synced) -> None:
        body = self.search(api, "no-such-word-anywhere").json()

        assert (body["total"], body["items"], body["truncated"]) == (0, [], False)

    def test_it_answers_while_the_source_is_down_and_without_a_url(
        self, session_factory: sessionmaker[Session], synced: Synced, outbound: list[str]
    ) -> None:
        reader = _unconfigured_app(session_factory)

        body = reader.get(f"{PREFIX}/search", params={"q": "notes.txt"}).json()

        assert body["total"] == 1
        assert outbound == []

    def test_only_a_get_is_accepted(self, api: TestClient, synced: Synced) -> None:
        for method in ("post", "put", "patch", "delete"):
            assert (
                getattr(api, method)(f"{PREFIX}/search", params={"q": "notes"}).status_code == 405
            )
