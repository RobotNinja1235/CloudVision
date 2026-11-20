"""Nothing a person does in the application may reach ServiceNow - enforced, not agreed.

ServiceNow is read by three kinds of execution: the scheduled synchronisation (start-up and
every ten minutes), the nightly comparison, and an operator's explicit command. Everything
else - the page, a filter, a record, a section, a file, a retry, a health check - is served
from PostgreSQL. The guarantee is in code, and it is *default deny*:

* a request leaves only from code that entered one of the four authorized contexts
  (``startup`` / ``scheduled`` / ``nightly`` / ``manual``); having no context - not merely
  not being an HTTP request - is a refusal;
* the check runs in the client before any I/O and again in its transport, so code that
  reaches past the client's methods meets it too; the refusal is not a ``ServiceNowError``,
  so no fallback can turn it into a quiet "the source is down";
* an HTTP request cannot enter a context, work it starts (a background task, a thread) has
  none, and contexts of concurrent tasks do not mix.

These tests use a client whose transport fails the test if it is ever reached, so a refusal
that came too late - after a request went out - is not mistaken for one that came in time.
"""

from __future__ import annotations

import ast
import contextlib
import contextvars
import logging
import pathlib
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient

from app.core.middleware import RequestContextMiddleware
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import (
    ServiceNowError,
    ServiceNowPolicyViolation,
    ServiceNowReadOnlyViolation,
)

APP = pathlib.Path(__file__).resolve().parents[2] / "app"
ATTACHMENT = "a" * 32
RECORD = "b" * 32


@pytest.fixture(autouse=True)
def _servicenow_manual_context() -> Iterator[None]:
    """Override the suite-wide fixture: these tests run with *no* context, the default."""
    assert access.current() is None
    yield


class Reached(AssertionError):
    """The transport was reached: a request was about to leave."""


def tripwire_client(
    base_url: str = "https://fake.service-now.test",
) -> tuple[ServiceNowClient, list[str]]:
    reached: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        reached.append(f"{request.method} {request.url.path}")
        raise Reached(f"{request.method} {request.url.path}")

    config = ServiceNowConfig(base_url=base_url, username="u", password="p", max_retries=0)
    return ServiceNowClient(config, transport=httpx.MockTransport(handler)), reached


class _Sink:
    def seek(self, *_: object) -> None: ...
    def truncate(self, *_: object) -> None: ...
    def write(self, data: bytes) -> int:
        return len(data)


#: Every public way the client has of making a request, with arguments that would be valid.
NETWORK_CALLS: dict[str, Any] = {
    "get_records": lambda c: c.get_records("change_request", query="active=true", limit=1),
    "get_records_page": lambda c: c.get_records_page("change_request", limit=1),
    "get_records_envelope": lambda c: c.get_records_envelope("change_request", limit=1),
    "get_record": lambda c: c.get_record("change_request", RECORD),
    "get_attachment_file": lambda c: c.get_attachment_file(ATTACHMENT),
    "get_attachment_file_limited": lambda c: c.get_attachment_file(ATTACHMENT, max_bytes=100),
    "download_attachment": lambda c: c.download_attachment(ATTACHMENT, _Sink(), max_bytes=100),
    "table_exists": lambda c: c.table_exists("change_request"),
    "get_table_sample": lambda c: c.get_table_sample("change_request"),
    "get_table_hierarchy": lambda c: c.get_table_hierarchy("change_request"),
    "get_dictionary_entries": lambda c: c.get_dictionary_entries("change_request"),
    "get_choice_entries": lambda c: c.get_choice_entries("change_request", "state"),
    "iter_records": lambda c: list(c.iter_records("change_request", max_records=1)),
}


@pytest.fixture
def serving() -> Iterator[None]:
    tokens = access.enter_http_request()
    try:
        yield
    finally:
        access.leave(tokens)


class TestDefaultDeny:
    def test_every_network_entry_point_is_in_the_list_above(self) -> None:
        public = {
            name
            for name in dir(ServiceNowClient)
            if not name.startswith("_") and callable(getattr(ServiceNowClient, name))
        }
        # `close` makes no request. Anything else new must be added to NETWORK_CALLS - and
        # so to this test - before it can be merged.
        covered = {name.removesuffix("_limited") for name in NETWORK_CALLS}
        assert public - {"close"} == covered

    @pytest.mark.parametrize("name", sorted(NETWORK_CALLS))
    def test_with_no_context_a_request_is_refused_before_any_io(self, name: str) -> None:
        client, reached = tripwire_client()

        with pytest.raises(ServiceNowPolicyViolation):
            NETWORK_CALLS[name](client)

        assert reached == []  # the absence of an HTTP marker grants nothing

    @pytest.mark.parametrize("name", sorted(NETWORK_CALLS))
    def test_while_serving_a_request_it_is_refused_too(self, name: str, serving: None) -> None:
        client, reached = tripwire_client()

        with pytest.raises(ServiceNowPolicyViolation):
            NETWORK_CALLS[name](client)

        assert reached == []

    @pytest.mark.parametrize("context", sorted(access.AUTHORIZED_CONTEXTS))
    @pytest.mark.parametrize("name", sorted(NETWORK_CALLS))
    def test_each_authorized_context_reaches_the_transport(self, context: str, name: str) -> None:
        client, reached = tripwire_client()

        with access.synchronization(context), pytest.raises((Reached, ServiceNowError)):
            NETWORK_CALLS[name](client)

        assert reached or name in {"get_table_hierarchy", "get_dictionary_entries", "table_exists"}

    def test_the_four_contexts_are_exactly_the_three_authorized_executions(self) -> None:
        assert {"startup", "scheduled", "nightly", "manual"} == access.AUTHORIZED_CONTEXTS

    def test_an_unknown_context_cannot_be_entered(self) -> None:
        with pytest.raises(ServiceNowPolicyViolation), access.synchronization("browser"):
            pass  # pragma: no cover

    def test_the_transport_refuses_too_so_a_caller_that_skips_the_clients_methods_is_stopped(
        self,
    ) -> None:
        client, reached = tripwire_client()

        # Straight at the underlying HTTP client - not one of the methods above.
        with pytest.raises(ServiceNowPolicyViolation):
            client._http.get("/api/now/table/change_request")  # noqa: SLF001

        assert reached == []

    def test_another_http_client_built_on_the_same_transport_is_refused(self) -> None:
        client, reached = tripwire_client()
        transport = client._http._transport  # noqa: SLF001

        with (
            httpx.Client(transport=transport, base_url="https://fake.service-now.test") as raw,
            pytest.raises(ServiceNowPolicyViolation),
        ):
            raw.get("/api/now/table/sys_attachment")

        assert reached == []

    def test_only_a_get_leaves_even_inside_a_context(self) -> None:
        client, reached = tripwire_client()

        with access.synchronization("manual"), pytest.raises(ServiceNowReadOnlyViolation):
            client._http.post("/api/now/table/change_request", json={})  # noqa: SLF001

        assert reached == []

    def test_only_the_configured_instance_is_reached(self) -> None:
        client, reached = tripwire_client()

        with access.synchronization("manual"), pytest.raises(ServiceNowPolicyViolation):
            client._http.get("https://another-instance.service-now.test/api/now/table/x")  # noqa: SLF001

        assert reached == []

    def test_the_refusal_is_not_a_servicenow_error(self) -> None:
        assert not issubclass(ServiceNowPolicyViolation, ServiceNowError)

    def test_no_except_servicenow_error_turns_the_refusal_into_an_ordinary_outage(self) -> None:
        client, _ = tripwire_client()

        # The shape every fallback, lazy lookup and error handler in the code base has.
        with pytest.raises(ServiceNowPolicyViolation):
            try:
                client.get_table_hierarchy("change_request")  # swallows ServiceNowError inside
            except ServiceNowError:  # pragma: no cover - must not be reached
                pytest.fail("the refusal was caught as a ServiceNowError")

    def test_table_exists_does_not_answer_false_for_a_refused_request(self) -> None:
        client, _ = tripwire_client()

        # `table_exists` turns a 403/404 into False; a refusal must not look like "no".
        with pytest.raises(ServiceNowPolicyViolation):
            client.table_exists("change_request")

    def test_a_refusal_is_logged_as_a_violation_not_as_a_source_failure(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, _ = tripwire_client()

        with caplog.at_level(logging.ERROR), pytest.raises(ServiceNowPolicyViolation):
            client.get_records("change_request", limit=1)

        messages = [record.getMessage() for record in caplog.records]
        assert "servicenow_policy_violation" in messages
        assert not any("servicenow_request_failed" in message for message in messages)

    def test_a_retry_cannot_leave_the_context_it_started_in(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            return httpx.Response(503)

        config = ServiceNowConfig(
            base_url="https://fake.service-now.test",
            username="u",
            password="p",
            max_retries=2,
            retry_backoff_seconds=0,
        )
        client = ServiceNowClient(config, transport=httpx.MockTransport(handler))

        with access.synchronization("scheduled"), pytest.raises(ServiceNowError):
            client.get_records("change_request", limit=1)
        assert len(calls) == 3  # retried inside the context

        calls.clear()
        with pytest.raises(ServiceNowPolicyViolation):
            client.get_records("change_request", limit=1)
        assert calls == []


class TestTheSourceCanTellWhoAsked:
    """The request says, in the source's own transaction log, which execution made it."""

    def agent_of_one_request(self, enter: Any) -> str:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers["user-agent"])
            return httpx.Response(200, json={"result": []})

        config = ServiceNowConfig(
            base_url="https://fake.service-now.test", username="u", password="p", max_retries=0
        )
        client = ServiceNowClient(config, transport=httpx.MockTransport(handler))
        with enter():
            client.get_records("change_request", limit=1)
        return seen[0]

    def test_the_context_the_run_and_the_purpose_are_in_the_user_agent(self) -> None:
        @contextlib.contextmanager
        def enter() -> Iterator[None]:
            with access.synchronization("nightly"):
                bound = access.bind_run(77)
                try:
                    with access.purpose(access.PURPOSE_RECONCILIATION):
                        yield
                finally:
                    access.unbind_run(bound)

        agent = self.agent_of_one_request(enter)

        assert agent == (
            "CloudVision-sync/1 (context=nightly; run=77; purpose=reconciliation_inventory)"
        )

    def test_a_manual_request_with_no_run_says_only_what_it_knows(self) -> None:
        agent = self.agent_of_one_request(lambda: access.synchronization("manual"))

        assert agent == "CloudVision-sync/1 (context=manual)"

    def test_it_is_never_the_library_default_that_any_other_script_would_send(self) -> None:
        agent = self.agent_of_one_request(lambda: access.synchronization("scheduled"))

        assert "python-httpx" not in agent and agent.startswith(access.USER_AGENT_PRODUCT)


class TestTheContextIsScoped:
    def test_it_is_off_by_default_and_resets(self) -> None:
        assert access.current() is None
        with access.synchronization("manual") as entered:
            assert access.current() is entered
        assert access.current() is None

    def test_it_follows_a_task_submitted_to_a_pool_the_supported_way(self) -> None:
        client, reached = tripwire_client()

        with access.synchronization("scheduled"), ThreadPoolExecutor(max_workers=2) as pool:
            future = access.submit(pool, client.get_records, "change_request", limit=1)
            with pytest.raises(Reached):
                future.result()

        assert reached == ["GET /api/now/table/change_request"]

    def test_a_plain_pool_gets_no_context_and_is_refused(self) -> None:
        client, reached = tripwire_client()

        with (
            access.synchronization("scheduled"),
            ThreadPoolExecutor(max_workers=1) as pool,
            pytest.raises(ServiceNowPolicyViolation),
        ):
            pool.submit(client.get_records, "change_request", limit=1).result()

        assert reached == []

    def test_a_bare_thread_gets_no_context_and_is_refused(self) -> None:
        client, reached = tripwire_client()
        outcome: list[BaseException | None] = []

        def work() -> None:
            try:
                client.get_records("change_request", limit=1)
                outcome.append(None)
            except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
                outcome.append(exc)

        with access.synchronization("manual"):
            thread = threading.Thread(target=work)
            thread.start()
            thread.join()

        assert isinstance(outcome[0], ServiceNowPolicyViolation)
        assert reached == []

    def test_concurrent_tasks_do_not_share_a_context(self) -> None:
        names: dict[str, str | None] = {}
        gate = threading.Barrier(2)

        def run(name: str) -> None:
            with access.synchronization(name):
                gate.wait(timeout=5)  # both are inside their own context at the same time
                current = access.current()
                names[name] = current.name if current else None
                gate.wait(timeout=5)

        threads = [threading.Thread(target=run, args=(n,)) for n in ("scheduled", "nightly")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert names == {"scheduled": "scheduled", "nightly": "nightly"}
        assert access.current() is None

    def test_a_run_and_a_purpose_are_attribution_and_do_not_outlive_their_block(self) -> None:
        with access.synchronization("nightly") as entered:
            bound = access.bind_run(41)
            with access.purpose(access.PURPOSE_RECONCILIATION):
                current = access.current()
                assert current is not None
                assert (current.name, current.run_id, current.purpose) == (
                    "nightly",
                    41,
                    "reconciliation_inventory",
                )
            current = access.current()
            assert current is not None and current.purpose is None
            access.unbind_run(bound)
            assert access.current() is entered

    def test_attribution_alone_authorizes_nothing(self) -> None:
        client, reached = tripwire_client()

        assert access.bind_run(7) is None  # no context: nothing to bind to
        with access.purpose(access.PURPOSE_DELTA_SCAN), pytest.raises(ServiceNowPolicyViolation):
            client.get_records("change_request", limit=1)

        assert reached == []

    def test_every_pool_the_synchronisation_uses_goes_through_the_supported_submit(self) -> None:
        offenders: list[str] = []
        for path in sorted(APP.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            pools = any(
                isinstance(node, ast.Name) and node.id == "ThreadPoolExecutor"
                for node in ast.walk(tree)
            )
            if not pools:
                continue
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "submit"
                    and not (
                        isinstance(node.func.value, ast.Name) and node.func.value.id == "access"
                    )
                ):
                    offenders.append(f"{path.relative_to(APP).as_posix()}:{node.lineno}")
        assert offenders == []

    def test_a_copied_context_carries_it(self) -> None:
        with access.synchronization("manual"):
            copied = contextvars.copy_context()
        current = copied.run(access.current)
        assert current is not None and current.name == "manual"


class TestAnHttpRequestCannotGrantItself:
    def test_it_cannot_enter_a_context(self, serving: None) -> None:
        for name in sorted(access.AUTHORIZED_CONTEXTS):
            with pytest.raises(ServiceNowPolicyViolation), access.synchronization(name):
                pass  # pragma: no cover

    def test_serving_a_request_drops_a_context_it_inherited(self) -> None:
        with access.synchronization("scheduled"):
            tokens = access.enter_http_request()
            try:
                assert access.current() is None
            finally:
                access.leave(tokens)
            assert access.current() is not None  # and gives it back to whoever had it

    def test_the_mark_is_off_by_default_and_resets(self) -> None:
        assert access.serving_http_request() is False
        tokens = access.enter_http_request()
        assert access.serving_http_request() is True
        access.leave(tokens)
        assert access.serving_http_request() is False


class TestTheHttpLayerServesFromTheDatabaseOnly:
    def _app(self) -> tuple[FastAPI, list[str], list[str]]:
        app = FastAPI()
        app.add_middleware(RequestContextMiddleware)
        client, reached = tripwire_client()
        background: list[str] = []

        @app.get("/sync-handler")
        def sync_handler() -> dict[str, Any]:  # runs in the thread pool
            client.get_records("change_request", limit=1)
            return {}

        @app.get("/async-handler")
        async def async_handler() -> dict[str, Any]:
            client.get_records("change_request", limit=1)
            return {}

        @app.get("/swallowing-handler")
        def swallowing_handler() -> dict[str, Any]:
            try:
                client.get_table_hierarchy("change_request")
            except ServiceNowError:
                return {"fallback": "served an empty answer"}
            return {"fallback": None}

        @app.get("/self-authorizing-handler")
        def self_authorizing() -> dict[str, Any]:
            with access.synchronization("manual"):  # tries to make itself a sync
                client.get_records("change_request", limit=1)
            return {}

        @app.get("/thread-handler")
        def thread_handler() -> dict[str, Any]:
            def work() -> None:
                try:
                    client.get_records("change_request", limit=1)
                    background.append("reached")
                except ServiceNowPolicyViolation:
                    background.append("thread refused")

            thread = threading.Thread(target=work)
            thread.start()
            thread.join()
            return {}

        def later() -> None:
            try:
                client.get_records("change_request", limit=1)
            except ServiceNowPolicyViolation:
                background.append("refused")

        @app.get("/background")
        def with_background(tasks: BackgroundTasks) -> dict[str, str]:
            tasks.add_task(later)
            return {"ok": "yes"}

        @app.get("/state")
        def state() -> dict[str, Any]:
            return {"serving": access.serving_http_request(), "context": access.current()}

        return app, reached, background

    def test_a_handler_that_tries_to_read_servicenow_fails_at_once_and_nothing_goes_out(
        self,
    ) -> None:
        app, reached, _ = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        statuses = (http.get("/sync-handler").status_code, http.get("/async-handler").status_code)

        assert statuses == (500, 500)
        assert reached == []

    def test_a_fallback_that_catches_servicenow_errors_does_not_catch_the_refusal(self) -> None:
        app, reached, _ = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        response = http.get("/swallowing-handler")

        assert response.status_code == 500  # not a 200 with a quiet fallback
        assert reached == []

    def test_a_handler_cannot_make_itself_a_synchronisation(self) -> None:
        app, reached, _ = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        assert http.get("/self-authorizing-handler").status_code == 500
        assert reached == []

    def test_a_request_inside_an_authorized_context_still_cannot_reach_the_source(self) -> None:
        app, reached, _ = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        with access.synchronization("manual"):  # e.g. a test, or a tool, that serves a page
            assert http.get("/sync-handler").status_code == 500
            assert http.get("/async-handler").status_code == 500

        assert reached == []

    def test_a_thread_a_handler_starts_is_refused(self) -> None:
        app, reached, background = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        assert http.get("/thread-handler").status_code == 200

        assert background == ["thread refused"]
        assert reached == []

    def test_a_background_task_of_a_request_is_refused(self) -> None:
        app, reached, background = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        assert http.get("/background").status_code == 200

        assert background == ["refused"]
        assert reached == []

    def test_a_request_has_no_context_and_does_not_leak_one_to_the_next(self) -> None:
        app, _, _ = self._app()
        http = TestClient(app, raise_server_exceptions=False)

        with access.synchronization("manual"):
            assert http.get("/state").json() == {"serving": True, "context": None}
        assert http.get("/state").json() == {"serving": True, "context": None}
        assert access.serving_http_request() is False


class TestWhoMayBuildAClient:
    """The audit of every call site, kept as a test so a new one has to be looked at."""

    #: Where a ServiceNow client is constructed: command-line jobs and the scheduler process,
    #: and the one service-level factory used by the manual source comparison.
    ALLOWED_CONSTRUCTORS = {
        "jobs/activity_children_sync.py",
        "jobs/changeforge_cutover.py",
        "jobs/cloudvision_scheduler.py",
        "jobs/initial_servicenow_import.py",
        "jobs/servicenow_bootstrap.py",
        "jobs/servicenow_discover.py",
        "jobs/servicenow_feed.py",
        "jobs/servicenow_general_sync.py",
        "jobs/servicenow_sync.py",
        "jobs/servicenow_time_canary.py",
        "services/activity_coordination/detail.py",
    }

    #: Who may call that factory: the comparison's live readers (``--compare``), nobody else.
    ALLOWED_FACTORY_CALLERS = {
        "services/activity_coordination/record.py",
        "services/activity_coordination/related.py",
    }

    #: Every module that enters a context, i.e. may make ServiceNow reads happen: the
    #: scheduler (startup / interval / nightly) and the one door the command-line tools use
    #: (manual: ``jobs/manual_context.py``), which gives the context its dispatch gate.
    ALLOWED_CONTEXT_ENTRIES = {
        "jobs/cloudvision_scheduler.py",
        "jobs/manual_context.py",
    }

    #: The command-line tools that read ServiceNow. `refresh_record_facts` runs the scheduler's own
    #: record-facts job once, by hand: it builds no client of its own - the scheduler's builder
    #: does, and is listed above - but it enters a context, so it is listed here.
    MANUAL_TOOLS = {
        "jobs/activity_children_sync.py",
        "jobs/changeforge_cutover.py",
        "jobs/initial_servicenow_import.py",
        "jobs/refresh_record_facts.py",
        "jobs/servicenow_bootstrap.py",
        "jobs/servicenow_discover.py",
        "jobs/servicenow_feed.py",
        "jobs/servicenow_general_sync.py",
        "jobs/servicenow_sync.py",
        "jobs/servicenow_time_canary.py",
    }

    def _calls(self, name: str) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        for path in APP.rglob("*.py"):
            relative = path.relative_to(APP).as_posix()
            if relative == "services/servicenow/client.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call):
                    target = node.func
                    called = (
                        target.id
                        if isinstance(target, ast.Name)
                        else target.attr
                        if isinstance(target, ast.Attribute)
                        else None
                    )
                    if called == name:
                        found.setdefault(relative, []).append(node.lineno)
        return found

    def test_a_client_is_constructed_only_where_the_audit_found_it(self) -> None:
        assert set(self._calls("ServiceNowClient")) == self.ALLOWED_CONSTRUCTORS

    def test_a_context_is_entered_only_by_the_scheduler_and_the_manual_door(self) -> None:
        entered = {
            path
            for path in self._calls("synchronization")
            if path != "services/servicenow/access.py"
        }
        assert entered == self.ALLOWED_CONTEXT_ENTRIES

    def test_every_manual_tool_reads_through_the_door_that_gives_it_a_gate(self) -> None:
        """A tool with a context of its own would read past the hourly budget, unrecorded."""
        assert {path for path in self.ALLOWED_CONSTRUCTORS if path.startswith("jobs/")} - {
            "jobs/cloudvision_scheduler.py"
        } <= self.MANUAL_TOOLS
        for relative in sorted(self.MANUAL_TOOLS):
            source = (APP / relative).read_text(encoding="utf-8")
            assert "manual_context(" in source, relative

    def test_the_scheduler_gives_every_servicenow_context_a_gate(self) -> None:
        source = (APP / "jobs/cloudvision_scheduler.py").read_text(encoding="utf-8")
        assert "gate=gate" in source and "gate_for(" in source

    def test_the_service_level_factory_is_called_only_by_the_manual_comparison(self) -> None:
        assert set(self._calls("open_client")) <= self.ALLOWED_FACTORY_CALLERS

    def test_nothing_a_person_does_on_the_page_has_a_context_of_its_own(self) -> None:
        # There used to be a narrow context an HTTP request could enter, to refresh the files of
        # the page it showed. There is none: the files are kept up to date by the scheduled
        # synchronisation, and the HTTP layer is refused like any other caller.
        assert not hasattr(access, "page_files_refresh")
        assert not hasattr(access, "PageGrant")
        assert not hasattr(access, "CONTEXT_PAGE_FILES")
        assert set(access.AUTHORIZED_CONTEXTS) == {"startup", "scheduled", "nightly", "manual"}

    def test_the_http_layer_builds_no_client_and_reads_no_source(self) -> None:
        forbidden = {
            "ServiceNowClient",
            "open_client",
            "read_records",
            "read_related",
            "synchronization",
        }
        offenders = {
            f"{name} in {path}"
            for name in forbidden
            for path in self._calls(name)
            if path.startswith("api/")
        }
        assert offenders == set()

    def test_the_http_layer_does_not_import_the_client_or_the_jobs(self) -> None:
        offenders: list[str] = []
        for path in sorted((APP / "api").rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                modules: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                for module in modules:
                    if module in {
                        "app.services.servicenow.client",
                        "app.services.activity_children.service",
                        "app.services.activity_children.content",
                        "app.services.sync.servicenow_sync",
                    } or module.startswith("app.jobs"):
                        offenders.append(
                            f"{path.relative_to(APP).as_posix()}:{node.lineno} {module}"
                        )
        assert offenders == []
