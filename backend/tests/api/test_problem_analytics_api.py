"""The Problem dashboard API surface.

Contract-level, no database: these pin that the nine endpoints exist, that
every one of them only reads, that the range endpoints take the one shared time
contract while the snapshot takes no time input at all, and - the guarantee
this phase is built around - that nothing which produces a *number* can reach
the WhatsApp correlation tables.

That last one is worth stating plainly. A count inflated by correlated messages
renders a perfectly believable bar chart. The only way to know it cannot happen
is to read the SQL each endpoint builds and check which tables appear in it,
which is what the guards below do.
"""

from __future__ import annotations

import ast
import pathlib
import re
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

from app.models.assistant import AiConversation, AiMessage, AiMessageSource
from app.models.correlation import MessageRecordLink
from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.models.whatsapp import WhatsAppMessage, WhatsAppMessageOccurrence
from app.schemas.problem_analytics import (
    LongestOpenResponse,
    LongestResolutionResponse,
    ProblemDetailResponse,
    ProblemRecordsResponse,
    ProblemServiceResponse,
    ProblemStateResponse,
    ProblemSummaryResponse,
    ProblemTeamResponse,
    ProblemTrendResponse,
)
from app.schemas.time_range import TimeRange
from app.services.analytics import problem_activity

PREFIX = "/api/analytics/problems"

RANGE_ENDPOINTS = [
    f"{PREFIX}/summary",
    f"{PREFIX}/trend",
    f"{PREFIX}/by-state",
    f"{PREFIX}/by-team",
    f"{PREFIX}/by-service",
    f"{PREFIX}/resolution/longest",
    f"{PREFIX}/records",
]
SNAPSHOT_ENDPOINTS = [f"{PREFIX}/open/longest"]
DETAIL_ENDPOINTS = [f"{PREFIX}/{{sys_id}}"]
ENDPOINTS = RANGE_ENDPOINTS + SNAPSHOT_ENDPOINTS + DETAIL_ENDPOINTS

VALID = {
    "from": "2026-08-01T00:00:00+03:00",
    "to": "2026-09-01T00:00:00+03:00",
    "timezone": "Asia/Jerusalem",
}

#: The Phase 16 runtime, as files.
PROBLEM_RUNTIME = (
    "app/api/routes/problem_analytics.py",
    "app/services/analytics/problem_activity.py",
)

#: Runtime packages a dashboard must not depend on. Real package names, checked
#: against the tree rather than guessed.
FORBIDDEN_PACKAGES = (
    "app.services.ai",
    "app.services.assistant",
    "app.services.search",
    "app.services.change_classification",
    "app.services.changeforge",
)

#: Persistence owned by Phase 10 (search/RAG) and Phase 11 (assistant).
AI_OWNED_TABLES = frozenset(
    model.__table__.name
    for model in (
        SearchIndexGeneration,
        SearchDocument,
        SearchChunk,
        AiConversation,
        AiMessage,
        AiMessageSource,
    )
)

#: The WhatsApp side of the house. Any of these appearing in a statement that
#: produces a count is the double-counting this phase forbids.
WHATSAPP_TABLES = frozenset(
    model.__table__.name
    for model in (WhatsAppMessage, WhatsAppMessageOccurrence, MessageRecordLink)
)

#: Tables that would mean the dashboard reconstructed history rather than
#: reading the current mirror. CloudVision stores no problem state history.
HISTORY_TABLES = ("change_state_history", "incident_state_history", "problem_state_history")

#: Customer-ticket vocabulary. A Problem dashboard that reached for it would be
#: answering a different question with the same words.
INCIDENT_TABLES = ("incident", "sc_req_item")


class CapturingSession:
    """A Session stand-in that records statements instead of running them."""

    def __init__(self) -> None:
        self.statements: list[object] = []

    def execute(self, statement, *args, **kwargs):  # noqa: ANN001, ANN201
        self.statements.append(statement)
        return _EmptyResult(str(statement))


class _EmptyResult:
    """Enough of a Result for the service to finish building its answer.

    Each statement is answered in kind: the snapshot clock query wants an aware
    datetime and every other scalar wants a count. Returning one type for both
    would make the service raise before it finished building its SQL, and every
    guard downstream would fail for the wrong reason.
    """

    def __init__(self, sql: str) -> None:
        self._sql = sql.lower()

    def all(self) -> list:
        if "capture" in self._sql:
            # A snapshot statement cross-joins a one-row capture CTE, so
            # PostgreSQL always returns at least one row. An empty list would
            # be an unfaithful stand-in.
            return [
                SimpleNamespace(
                    captured_at=datetime(2026, 8, 1, tzinfo=ZoneInfo("UTC")),
                    missing=0,
                    future=0,
                    sys_id=None,
                    number=None,
                    short_description=None,
                    state=None,
                    assignment_group=None,
                    business_service=None,
                    service_name=None,
                    opened_at=None,
                    age_seconds=None,
                    team_names=None,
                    source_team_name=None,
                )
            ]
        return []

    def one(self):  # noqa: ANN201
        return SimpleNamespace(
            opened=0,
            still_open=0,
            closed=0,
            unknown_active=0,
            disagreeing=0,
            with_endpoints=0,
            duration_avg=None,
            duration_n=0,
        )

    def one_or_none(self):  # noqa: ANN201
        # A found record. Returning None would send `detail` down its 404
        # path and it would never build the correlation query these guards
        # exist to read.
        return SimpleNamespace(
            sys_id="a" * 32,
            number="PRB0000001",
            short_description="outage",
            description=None,
            cause_notes=None,
            state=101,
            active=True,
            opened_at=None,
            resolved_at=None,
            resolution_seconds=None,
            assignment_group=None,
            assigned_to=None,
            business_service=None,
            service_name=None,
            team_names=None,
            source_team_name=None,
        )

    def scalar_one(self):  # noqa: ANN201
        return 0


def _window() -> TimeRange:
    return TimeRange(
        start=datetime(2026, 8, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        end=datetime(2026, 9, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        timezone="Asia/Jerusalem",
    )


#: Every endpoint, as the call its route actually makes.
SERVICE_CALLS = {
    "summary": lambda s: problem_activity.summary(s, _window()),
    "trend": lambda s: problem_activity.opened_trend(s, _window()),
    "by-state": lambda s: problem_activity.opened_by_state(s, _window()),
    "by-team": lambda s: problem_activity.opened_by_team(s, _window()),
    "by-service": lambda s: problem_activity.opened_by_service(s, _window()),
    "resolution/longest": lambda s: problem_activity.longest_resolution(s, _window(), limit=10),
    "records": lambda s: problem_activity.records(s, _window(), limit=10),
    "open/longest": lambda s: problem_activity.longest_open(s, limit=10),
    "detail": lambda s: problem_activity.detail(s, "a" * 32),
}

#: The endpoints that produce a number a reader compares against another number.
#: The detail endpoint is deliberately absent: it is the one place correlated
#: messages belong.
COUNTING_ENDPOINTS = [
    "summary",
    "trend",
    "by-state",
    "by-team",
    "by-service",
    "resolution/longest",
    "records",
    "open/longest",
]


def built_statements_for(endpoint: str) -> list[Select]:
    """The statement objects one endpoint builds, before compilation."""
    session = CapturingSession()
    SERVICE_CALLS[endpoint](session)
    return list(session.statements)


def statements_for(endpoint: str) -> list[str]:
    """The SQL one endpoint issues, compiled against PostgreSQL."""
    return [
        str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for statement in built_statements_for(endpoint)
    ]


def imported_modules(path: str) -> set[str]:
    """Every module this file imports, from the parse tree.

    A substring scan cannot tell an import from a docstring, and these modules
    discuss correlation and classification in prose precisely to explain why
    they are not used for counting.
    """
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def mentions_table(sql: str, table: str) -> bool:
    """Whether a compiled statement references one table, as a word."""
    return re.search(rf"\b{re.escape(table)}\b", sql.lower()) is not None


class TestSurface:
    def test_every_endpoint_is_registered(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        for endpoint in ENDPOINTS:
            assert endpoint in paths

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_each_is_read_only(self, app: FastAPI, endpoint: str) -> None:
        """A dashboard reads. There is no Phase 16 write endpoint."""
        assert set(app.openapi()["paths"][endpoint]) == {"get"}

    def test_the_problem_surface_is_exactly_these_routes(self, app: FastAPI) -> None:
        found = {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/problems")
        }
        assert found == set(ENDPOINTS)

    def test_the_earlier_dashboards_are_untouched(self, app: FastAPI) -> None:
        """Phases 13-15 are accepted; Phase 16 adds routes beside them."""
        paths = set(app.openapi()["paths"])
        assert {
            "/api/analytics/changes/summary",
            "/api/analytics/incidents/summary",
            "/api/analytics/incidents/open",
            "/api/analytics/requests/summary",
        } <= paths

    def test_the_detail_route_does_not_shadow_a_named_one(self, app: FastAPI) -> None:
        """`/summary` must be a summary, not a problem whose sys_id is "summary".

        FastAPI matches in declaration order, so the wildcard has to come last.
        A regression here answers 404 for every panel on the page.
        """
        declared = list(app.openapi()["paths"])
        problem_routes = [path for path in declared if path.startswith("/api/analytics/problems")]
        assert problem_routes[-1] == f"{PREFIX}/{{sys_id}}"


class TestTimeContract:
    """One contract, reused - and deliberately absent from the snapshot."""

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_each_range_endpoint_takes_from_to_and_timezone(
        self, app: FastAPI, endpoint: str
    ) -> None:
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][endpoint]["get"].get("parameters", [])
        }
        assert {"from", "to", "timezone"} <= names

    @pytest.mark.parametrize("endpoint", SNAPSHOT_ENDPOINTS)
    def test_the_snapshot_accepts_no_time_parameters(
        self, app: FastAPI, healthy_client: TestClient, endpoint: str
    ) -> None:
        """Not merely undeclared - refused.

        FastAPI ignores undeclared query parameters, so without the guard
        `?from=...` would answer 200 with unfiltered data and a caller could
        reasonably believe the range had been applied.
        """
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][endpoint]["get"].get("parameters", [])
        }
        assert not ({"from", "to", "timezone"} & names)
        assert healthy_client.get(endpoint, params=VALID).status_code == 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_a_reversed_range_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        reversed_ = dict(VALID) | {"from": VALID["to"], "to": VALID["from"]}
        assert healthy_client.get(endpoint, params=reversed_).status_code == 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_a_naive_timestamp_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        naive = dict(VALID) | {"from": "2026-08-01T00:00:00"}
        assert healthy_client.get(endpoint, params=naive).status_code == 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_an_unknown_timezone_is_rejected(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        unknown = dict(VALID) | {"timezone": "Mars/Olympus"}
        assert healthy_client.get(endpoint, params=unknown).status_code == 422

    def test_the_range_endpoints_use_the_shared_dependency(self) -> None:
        """Not a local re-parse of the same three parameters.

        A second implementation would drift, and the first symptom would be two
        dashboards disagreeing about what "last week" means.
        """
        source = pathlib.Path("app/api/routes/problem_analytics.py").read_text(encoding="utf-8")
        # The parameter as it appears in a handler signature, not every mention
        # of the name - the import and the module docstring both carry one.
        assert source.count("window: TimeRangeDep") == len(RANGE_ENDPOINTS)


class TestOneAxisForThePage:
    """Every range response counts the same population, and says so."""

    @pytest.mark.parametrize(
        "model",
        [
            ProblemSummaryResponse,
            ProblemTrendResponse,
            ProblemStateResponse,
            ProblemTeamResponse,
            ProblemServiceResponse,
            ProblemRecordsResponse,
            LongestResolutionResponse,
        ],
    )
    def test_each_range_response_declares_the_opened_axis(self, model: type) -> None:
        assert "axis" in model.model_fields
        assert model.model_fields["axis"].default.axis_field == "opened_at"

    def test_the_snapshot_carries_no_applied_range(self) -> None:
        """It is not filtered by one. Echoing a range would invite the reading
        the two-section split exists to prevent."""
        assert "applied_range" not in LongestOpenResponse.model_fields
        assert "captured_at" in LongestOpenResponse.model_fields

    def test_the_summary_reports_what_is_neither_open_nor_closed(self) -> None:
        """Two buckets would leave a reader to assume the total splits between
        them. It does not: `active` can be NULL."""
        fields = ProblemSummaryResponse.model_fields
        assert {"still_open_count", "closed_count", "unknown_active_count"} <= set(fields)

    def test_the_summary_reports_source_disagreement(self) -> None:
        """`active` and `state` contradict each other in real data. The count
        is on the response rather than resolved away in the service."""
        assert "state_disagreement_count" in ProblemSummaryResponse.model_fields

    def test_the_duration_average_is_nullable(self) -> None:
        """A missing measurement is not a measurement of zero."""
        from app.schemas.problem_analytics import ResolutionDurationMetric

        field = ResolutionDurationMetric.model_fields["average_seconds"]
        assert field.default is None
        assert "None" in str(field.annotation) or "Optional" in str(field.annotation)

    def test_the_duration_metric_exposes_both_counts(self) -> None:
        """They differ exactly when the source holds an impossible interval."""
        from app.schemas.problem_analytics import ResolutionDurationMetric

        assert {"qualifying_count", "contributing_count"} <= set(
            ResolutionDurationMetric.model_fields
        )


class TestWhatsAppCannotCount:
    """The double-counting guarantee, read off the SQL."""

    @pytest.mark.parametrize("endpoint", COUNTING_ENDPOINTS)
    @pytest.mark.parametrize("table", sorted(WHATSAPP_TABLES))
    def test_no_counting_endpoint_touches_a_whatsapp_table(self, endpoint: str, table: str) -> None:
        for sql in statements_for(endpoint):
            assert not mentions_table(sql, table), f"{endpoint} reached {table}"

    def test_the_detail_endpoint_is_the_only_one_that_does(self) -> None:
        """Enrichment has exactly one home, and it returns no aggregate."""
        joined = " ".join(statements_for("detail"))
        assert mentions_table(joined, "message_record_links")
        assert mentions_table(joined, "whatsapp_messages")

    def test_correlation_runs_through_the_established_identity_index(self) -> None:
        """`message_record_links` points at `source_records`, not at `problem`.

        A second correlation path invented for this page would be a second
        source of truth about what relates to what.
        """
        joined = " ".join(statements_for("detail"))
        assert mentions_table(joined, "source_records")

    def test_import_occurrences_are_never_joined(self) -> None:
        """Canonical message identity, not occurrence identity.

        The same message can arrive through several exports; joining
        occurrences would show one human sentence once per export.
        """
        for endpoint in SERVICE_CALLS:
            for sql in statements_for(endpoint):
                assert not mentions_table(sql, "whatsapp_message_occurrences")

    def test_no_counting_endpoint_imports_the_correlation_models(self) -> None:
        """The service imports them for the detail path alone.

        Stated as a structural fact rather than a promise: the route module -
        which is what every endpoint goes through - has no correlation import
        of its own.
        """
        modules = imported_modules("app/api/routes/problem_analytics.py")
        assert not any("correlation" in module or "whatsapp" in module for module in modules)


class TestDomainsDoNotMix:
    """A Problem is an internal fault. An Incident is a customer's ticket."""

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    @pytest.mark.parametrize("table", INCIDENT_TABLES)
    def test_no_endpoint_reads_a_ticket_table(self, endpoint: str, table: str) -> None:
        for sql in statements_for(endpoint):
            assert not mentions_table(sql, table), f"{endpoint} reached {table}"

    def test_no_endpoint_consults_a_state_history_table(self) -> None:
        """CloudVision stores one synchronised row per problem and no history."""
        for endpoint in SERVICE_CALLS:
            for sql in statements_for(endpoint):
                for table in HISTORY_TABLES:
                    assert not mentions_table(sql, table)

    def test_the_service_uses_the_problem_state_vocabulary(self) -> None:
        """101-107, not the Incident table's 1-8.

        The two enumerations live under the same column name in different
        tables. Reaching for the wrong one produces a distribution that renders
        beautifully and means nothing.
        """
        from app.models.servicenow import PROBLEM_STATE_LABELS

        assert set(PROBLEM_STATE_LABELS) == {101, 102, 103, 104, 106, 107}
        assert problem_activity.state_label(101)[1] == "New"
        # The Incident value 1 is not a Problem state and is not claimed to be.
        assert problem_activity.state_label(1) == ("מצב 1", None)

    def test_the_service_does_not_import_incident_analytics(self) -> None:
        for path in PROBLEM_RUNTIME:
            assert "app.services.analytics.incident_activity" not in imported_modules(path)


class TestNoAiOnThisPage:
    """Analytics answer from the mirror. No model is consulted to draw a chart."""

    @pytest.mark.parametrize("path", PROBLEM_RUNTIME)
    def test_no_ai_module_is_imported(self, path: str) -> None:
        modules = imported_modules(path)
        for package in FORBIDDEN_PACKAGES:
            assert not any(
                module == package or module.startswith(f"{package}.") for module in modules
            )

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_queries_an_ai_owned_table(self, endpoint: str) -> None:
        for sql in statements_for(endpoint):
            for table in AI_OWNED_TABLES:
                assert not mentions_table(sql, table)


class TestReadOnly:
    """Every statement this page builds is a SELECT."""

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_every_statement_is_a_select(self, endpoint: str) -> None:
        for statement in built_statements_for(endpoint):
            assert isinstance(statement, Select), f"{endpoint} built a non-SELECT"

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_statement_emits_a_write_verb(self, endpoint: str) -> None:
        forbidden = re.compile(
            r"\b(insert|update|delete|truncate|drop|alter|create|grant)\b", re.IGNORECASE
        )
        for sql in statements_for(endpoint):
            assert not forbidden.search(sql), f"{endpoint} emitted a write verb"

    def test_the_snapshot_clock_comes_from_the_database(self) -> None:
        """An application clock would time a database state it never saw."""
        joined = " ".join(statements_for("open/longest"))
        assert "statement_timestamp()" in joined

    def test_nothing_reaches_servicenow(self) -> None:
        """The mirror answers. This page never opens an HTTP client."""
        for path in PROBLEM_RUNTIME:
            modules = imported_modules(path)
            assert not any("servicenow.client" in module or module == "httpx" for module in modules)


class TestRecordsAreBounded:
    """Lists exist to explain a chart, not to export the mirror."""

    @pytest.mark.parametrize(
        "endpoint", [f"{PREFIX}/records", f"{PREFIX}/resolution/longest", f"{PREFIX}/open/longest"]
    )
    def test_the_limit_is_declared_and_capped(self, app: FastAPI, endpoint: str) -> None:
        parameters = app.openapi()["paths"][endpoint]["get"]["parameters"]
        limit = next(parameter for parameter in parameters if parameter["name"] == "limit")
        assert limit["schema"]["maximum"] == problem_activity.MAX_RECORD_LIMIT

    def test_an_over_limit_request_is_rejected(self, healthy_client: TestClient) -> None:
        response = healthy_client.get(f"{PREFIX}/open/longest", params={"limit": 10_000})
        assert response.status_code == 422

    @pytest.mark.parametrize(
        "model", [ProblemSummaryResponse, ProblemTrendResponse, ProblemStateResponse]
    )
    def test_no_aggregate_response_carries_records(self, model: type) -> None:
        assert "problems" not in model.model_fields


class TestDrillDownContract:
    """A chart value has a list behind it, filtered by identity."""

    def test_the_records_endpoint_filters_by_the_charted_dimensions(self, app: FastAPI) -> None:
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][f"{PREFIX}/records"]["get"]["parameters"]
        }
        assert {"state", "team_id", "service_id"} <= names

    def test_every_nullable_dimension_can_ask_for_its_null_bucket(self, app: FastAPI) -> None:
        """CV-16-001, as a property of the wire contract.

        Each dimension needs three expressible states, and one optional value
        can only carry two. Without the `_null` flag the drill-down behind a
        "no team" bar has no way to say so, and omitting the filter asks for
        the whole population instead - which is how a bar reading 7 opened a
        list of 33.
        """
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][f"{PREFIX}/records"]["get"]["parameters"]
        }
        assert {"state_null", "team_null", "service_null"} <= names

    @pytest.mark.parametrize(
        ("value", "flag"),
        [
            ("state=101", "state_null"),
            ("team_id=abc", "team_null"),
            ("service_id=abc", "service_null"),
        ],
    )
    def test_a_value_and_its_null_flag_together_are_refused(
        self, healthy_client: TestClient, value: str, flag: str
    ) -> None:
        """A contradiction with no correct answer is refused, not resolved.

        Preferring one silently would answer a question the caller did not ask
        and give no sign of it.
        """
        query = "&".join([f"{key}={val}" for key, val in VALID.items()] + [value, f"{flag}=true"])
        response = healthy_client.get(f"{PREFIX}/records?{query}")
        assert response.status_code == 422

    def test_the_narrowing_contract_has_three_states(self) -> None:
        """Read off the service, so the API and the SQL cannot drift apart."""
        assert problem_activity.ANY_VALUE.kind == "any"
        assert problem_activity.NULL_BUCKET.kind == "null"
        assert problem_activity.only("x").kind == "value"
        assert problem_activity.ANY_VALUE != problem_activity.NULL_BUCKET

    def test_the_detail_response_carries_the_evidence_fields(self) -> None:
        """What an operator needs to understand one fault."""
        fields = set(ProblemDetailResponse.model_fields)
        assert {
            "number",
            "short_description",
            "description",
            "cause_notes",
            "state",
            "active",
            "opened_at",
            "resolved_at",
            "team_id",
            "service_id",
            "assigned_to_id",
            "messages",
        } <= fields

    def test_an_unknown_problem_is_a_404(self, healthy_client: TestClient) -> None:
        """Not an empty record, which is indistinguishable from a real one
        nobody filled in."""
        response = healthy_client.get(f"{PREFIX}/{'f' * 32}")
        # 404 from the handler, or 503 when this client has no database at all.
        assert response.status_code in {404, 503}

    def test_an_oversized_identity_is_refused_at_the_boundary(
        self, healthy_client: TestClient
    ) -> None:
        assert healthy_client.get(f"{PREFIX}/{'f' * 200}").status_code == 422
