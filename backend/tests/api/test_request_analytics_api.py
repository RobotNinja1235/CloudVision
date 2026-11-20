"""The Request dashboard API surface.

Contract-level, no database: these pin that the nine endpoints exist, are
read-only, that the range endpoints take the one shared time contract while the
snapshot endpoints take no time input at all, that a team narrows every
measurement by identity and by binding, and that every range response carries
the single axis this source actually offers.

Two rules here are worth stating. The snapshot parameter guard is asserted on
the **wire**, because FastAPI ignores undeclared query parameters and a
signature-only contract answers 200 while silently dropping the filter. And the
S2 ordering guard reads the **top-level `Select` object**, because the compiled
SQL contains two `ORDER BY` clauses and a regex matches the inner CTE's first.
"""

from __future__ import annotations

import ast
import pathlib
import re
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import operators

from app.models.assistant import AiConversation, AiMessage, AiMessageSource
from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.models.servicenow import RequestItem
from app.schemas.analytics import TeamOptionsResponse
from app.schemas.request_analytics import (
    OldestOpenRequestsResponse,
    OpenRequestsResponse,
    RequestLifecycleResponse,
    RequestPriorityResponse,
    RequestSummaryResponse,
    RequestTeamResponse,
    RequestTrendResponse,
    RequestUrgencyResponse,
)
from app.schemas.time_range import TimeRange
from app.services.analytics import request_activity
from app.services.analytics.common import team_options

PREFIX = "/api/analytics/requests"

RANGE_ENDPOINTS = [
    f"{PREFIX}/summary",
    f"{PREFIX}/by-team",
    f"{PREFIX}/by-urgency",
    f"{PREFIX}/by-priority",
    f"{PREFIX}/trend",
    f"{PREFIX}/lifecycle",
]
SNAPSHOT_ENDPOINTS = [
    f"{PREFIX}/open",
    f"{PREFIX}/open/oldest",
]
#: The selector's own list. Not a measurement: no range, and nothing to narrow.
OPTION_ENDPOINTS = [f"{PREFIX}/teams"]
#: Every endpoint a team can narrow.
NARROWABLE_ENDPOINTS = RANGE_ENDPOINTS + SNAPSHOT_ENDPOINTS
ENDPOINTS = NARROWABLE_ENDPOINTS + OPTION_ENDPOINTS

#: An identity no fixture uses, and one that would be an injection if it were
#: ever pasted into SQL instead of bound.
TEAM = "f" * 32
HOSTILE_TEAM = "x' OR 1=1 --"

VALID = {
    "from": "2026-08-01T00:00:00+03:00",
    "to": "2026-09-01T00:00:00+03:00",
    "timezone": "Asia/Jerusalem",
}

#: Runtime packages Phase 15 analytics must not depend on.
FORBIDDEN_PACKAGES = (
    "app.services.ai",
    "app.services.assistant",
    "app.services.search",
    "app.services.change_classification",
)

#: Path segments that mark model machinery wherever it is moved to. Matched
#: against dotted module *segments*, never as raw substrings.
FORBIDDEN_SEGMENTS = ("llm", "gateway", "embedding", "embeddings", "retrieval", "rag")

#: The Phase 15 runtime, as files.
REQUEST_RUNTIME = (
    "app/api/routes/request_analytics.py",
    "app/services/analytics/request_activity.py",
)

#: Persistence owned by Phase 10 (search/RAG) and Phase 11 (assistant), derived
#: from the model classes so the set cannot fall behind them.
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

#: Tables that would mean the dashboard reconstructed history rather than
#: reading the current mirror. No request history exists anywhere.
HISTORY_TABLES = ("change_state_history", "incident_state_history", "sc_req_item_state_history")

#: The sampled display strings. Present so the guards can prove they never
#: reach a response - not so they can be used.
SAMPLED_LABELS = ("Pending", "Open", "Work in Progress")


class CapturingSession:
    """A Session stand-in that records statements instead of running them."""

    def __init__(self) -> None:
        self.statements: list[object] = []

    def execute(self, statement, *args, **kwargs):  # noqa: ANN001, ANN201
        self.statements.append(statement)
        return _EmptyResult(str(statement))


class _EmptyResult:
    """Enough of a Result for the service to finish building its answer."""

    def __init__(self, sql: str) -> None:
        self._sql = sql.lower()

    def all(self) -> list:
        # A snapshot statement cross-joins a one-row capture CTE, so PostgreSQL
        # always returns at least one row. An empty list would be an unfaithful
        # stand-in and would make the service raise before it finished building
        # the SQL these guards exist to inspect.
        if "capture" in self._sql:
            return [
                SimpleNamespace(
                    captured_at=datetime(2026, 8, 1, tzinfo=ZoneInfo("UTC")),
                    total_open=0,
                    unknown_active=0,
                    state=None,
                    count=None,
                    missing=0,
                    future=0,
                    sys_id=None,
                    number=None,
                    short_description=None,
                    assignment_group=None,
                    opened_at=None,
                    age_seconds=None,
                    team_names=None,
                    source_team_name=None,
                )
            ]
        return []

    def scalar_one(self):  # noqa: ANN201
        if "statement_timestamp" in self._sql:
            return datetime(2026, 8, 1, tzinfo=ZoneInfo("UTC"))
        return 0


def _window() -> TimeRange:
    return TimeRange(
        start=datetime(2026, 8, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        end=datetime(2026, 9, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        timezone="Asia/Jerusalem",
    )


#: Every endpoint, as the call its route actually makes.
SERVICE_CALLS = {
    "summary": lambda s: request_activity.summary(s, _window()),
    "by-team": lambda s: request_activity.opened_by_team(s, _window()),
    "by-urgency": lambda s: request_activity.opened_by_urgency(s, _window()),
    "by-priority": lambda s: request_activity.opened_by_priority(s, _window()),
    "trend": lambda s: request_activity.opened_trend(s, _window()),
    "lifecycle": lambda s: request_activity.lifecycle(s, _window()),
    "open": lambda s: request_activity.open_by_state(s),
    "open/oldest": lambda s: request_activity.oldest_open(s, limit=10),
}
NARROWABLE_CALLS = SERVICE_CALLS


def narrowed_calls(team: str) -> dict[str, Any]:
    """The same calls with a team, so a guard can compare the two."""
    return {
        "summary": lambda s: request_activity.summary(s, _window(), team=team),
        "by-team": lambda s: request_activity.opened_by_team(s, _window(), team=team),
        "by-urgency": lambda s: request_activity.opened_by_urgency(s, _window(), team=team),
        "by-priority": lambda s: request_activity.opened_by_priority(s, _window(), team=team),
        "trend": lambda s: request_activity.opened_trend(s, _window(), team=team),
        "lifecycle": lambda s: request_activity.lifecycle(s, _window(), team=team),
        "open": lambda s: request_activity.open_by_state(s, team=team),
        "open/oldest": lambda s: request_activity.oldest_open(s, limit=10, team=team),
    }


def built_statements_for(endpoint: str, *, team: str | None = None) -> list[Select]:
    """The statement *objects* one endpoint builds, before compilation.

    Compiled SQL is a string, and a string cannot say which of several
    `ORDER BY` clauses belongs to the outermost SELECT.
    """
    session = CapturingSession()
    calls = SERVICE_CALLS if team is None else narrowed_calls(team)
    calls[endpoint](session)
    return list(session.statements)


def bound_statements_for(endpoint: str, *, team: str | None = None) -> list[tuple[str, dict]]:
    """Each statement as PostgreSQL receives it: text and parameters, separately.

    The literal-binds rendering below is right for reading what a query says and
    wrong for asking whether a value was *bound*, because it pastes every value
    into the text.
    """
    out: list[tuple[str, dict]] = []
    for statement in built_statements_for(endpoint, team=team):
        compiled = statement.compile(dialect=postgresql.dialect())
        out.append((str(compiled), dict(compiled.params)))
    return out


def statements_for(endpoint: str) -> list[str]:
    """The SQL one endpoint issues, compiled against PostgreSQL."""
    return [
        str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for statement in built_statements_for(endpoint)
    ]


def outer_order_by(statement: Select) -> list[tuple[str | None, str, str]]:
    """The outermost SELECT's own ORDER BY, as (relation, column, direction).

    A clause written inside a CTE belongs to that CTE's `Select` and never
    appears here. That is precisely the distinction a regex over the compiled
    text cannot make, and the reason this reads the tree.

    `_order_by_clauses` is private because SQLAlchemy exposes no public
    accessor for a constructed statement's ordering. This is a test-only read
    of a structure the production code never touches.
    """
    ordering: list[tuple[str | None, str, str]] = []
    for clause in statement._order_by_clauses:
        modifier = getattr(clause, "modifier", None)
        # A bare column is ascending by SQL default.
        direction = {operators.asc_op: "asc", operators.desc_op: "desc"}.get(modifier, "asc")
        element = getattr(clause, "element", clause)
        relation = getattr(getattr(element, "table", None), "name", None)
        ordering.append((relation, getattr(element, "name", str(element)), direction))
    return ordering


def imported_modules(path: str) -> set[str]:
    """Every module this file imports, from the parse tree."""
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


class TestSurface:
    def test_every_endpoint_is_registered(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        for endpoint in ENDPOINTS:
            assert endpoint in paths

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_each_is_read_only(self, app: FastAPI, endpoint: str) -> None:
        """A dashboard reads. There is no Phase 15 write endpoint."""
        assert set(app.openapi()["paths"][endpoint]) == {"get"}

    def test_the_request_surface_is_exactly_these_nine_routes(self, app: FastAPI) -> None:
        """Six range metrics, two snapshots and the selector's list. No endpoint
        for a deferred metric; a tenth route has to be added here on purpose."""
        found = {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/requests")
        }
        # The redesigned dashboard's routes (the board and one per resource, spelled out in the
        # schema as {resource}, and the cluster filter's list) sit beside these nine;
        # tests/schema/test_dashboards.py owns them.
        dashboard = {
            f"{PREFIX}/board",
            f"{PREFIX}/clusters",
            f"{PREFIX}/status-records",
            f"{PREFIX}/bar-records",
            f"{PREFIX}/search-records",
            f"{PREFIX}/search-fields",
            f"{PREFIX}/record/{{sys_id}}",
            f"{PREFIX}/resources/{{resource}}",
        }
        assert found - dashboard == set(ENDPOINTS)
        assert dashboard <= found
        assert len(ENDPOINTS) == 9

    def test_no_endpoint_exists_for_a_deferred_metric(self, app: FastAPI) -> None:
        """Completion, duration and catalogue metrics were deferred with
        reasons; an endpoint for one would be the first sign that changed."""
        paths = app.openapi()["paths"]
        for absent in ("resolved", "duration", "closed", "by-catalog", "by-customer", "misuse"):
            assert not any(absent in path for path in paths if "/requests" in path)

    def test_the_change_and_incident_surfaces_are_untouched(self, app: FastAPI) -> None:
        """Phases 13 and 14 are FINAL; Phase 15 adds routes beside them."""
        paths = app.openapi()["paths"]
        # Named rather than counted: the Change count changed when that
        # dashboard was redesigned, which says nothing about whether Phase 15
        # disturbed it. Incident is counted, and its own suite owns the number:
        # nine since the team narrowing, the lifecycle and the longest-resolved
        # list were added there on purpose.
        assert {
            "/api/analytics/changes/summary",
            "/api/analytics/changes/by-team",
            "/api/analytics/changes/by-type",
            "/api/analytics/changes/volume",
            "/api/analytics/changes/trend",
            "/api/analytics/changes/longest-delayed",
        } <= set(paths)
        incident_routes = {p for p in paths if p.startswith("/api/analytics/incidents")}
        # Nine of its own, plus the redesigned dashboard's ten (counted by its own suite).
        assert len(incident_routes) == 9 + 10


class TestTimeContract:
    """One contract, reused - and deliberately absent from the snapshots."""

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_each_range_endpoint_takes_from_to_and_timezone(
        self, app: FastAPI, endpoint: str
    ) -> None:
        names = {p["name"] for p in app.openapi()["paths"][endpoint]["get"].get("parameters", [])}
        assert {"from", "to", "timezone"} <= names

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_a_reversed_range_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        response = healthy_client.get(
            endpoint, params={**VALID, "from": VALID["to"], "to": VALID["from"]}
        )
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", SNAPSHOT_ENDPOINTS + OPTION_ENDPOINTS)
    def test_no_snapshot_endpoint_declares_a_time_parameter(
        self, app: FastAPI, endpoint: str
    ) -> None:
        names = {p["name"] for p in app.openapi()["paths"][endpoint]["get"].get("parameters", [])}
        assert not names & {"from", "to", "timezone"}


class TestAxisMetadata:
    """One axis, stated truthfully rather than assumed."""

    @pytest.mark.parametrize(
        "model",
        [
            RequestSummaryResponse,
            RequestTeamResponse,
            RequestUrgencyResponse,
            RequestPriorityResponse,
            RequestTrendResponse,
            RequestLifecycleResponse,
        ],
    )
    def test_every_range_response_carries_the_opened_envelope(self, model: type) -> None:
        """`sc_req_item` offers one business timestamp, so the singular
        envelope is a true statement about the whole response - unlike the
        incident dashboard, where it would be false about half the numbers."""
        fields = model.model_fields
        assert fields["time_axis"].default == "opened"
        assert fields["axis_field"].default == "opened_at"

    def test_the_team_list_carries_no_axis_at_all(self) -> None:
        """It is not a measurement, so there is no timestamp to state."""
        assert "time_axis" not in TeamOptionsResponse.model_fields
        assert "applied_range" not in TeamOptionsResponse.model_fields

    @pytest.mark.parametrize("model", [OpenRequestsResponse, OldestOpenRequestsResponse])
    def test_snapshot_responses_carry_no_applied_range(self, model: type) -> None:
        """They are not filtered by one. Echoing it would invite exactly the
        reading the two-section split exists to prevent."""
        assert "applied_range" not in model.model_fields
        assert "captured_at" in model.model_fields


class TestNoInventedLabels:
    """The sampled state strings must not exist in the runtime."""

    @pytest.mark.parametrize("path", REQUEST_RUNTIME)
    def test_no_sampled_label_appears_in_the_runtime(self, path: str) -> None:
        """A behavioural fixture proves the responses; this proves no map was
        written at all, including one that is currently unreachable."""
        source = pathlib.Path(path).read_text(encoding="utf-8")
        for label in SAMPLED_LABELS:
            # "Open" is an ordinary English word, so match it as a mapping
            # target rather than as a substring.
            pattern = rf'["\']{re.escape(label)}["\']'
            assert not re.search(pattern, source), f"{path} contains a sampled label: {label}"

    @pytest.mark.parametrize("value", [-5, 1, 2, 99, 2_147_483_647, None])
    def test_labels_are_the_neutral_function_of_the_value(self, value: int | None) -> None:
        expected_state = "ללא מצב" if value is None else f"מצב {value}"
        expected_urgency = "ללא דחיפות" if value is None else f"דחיפות {value}"
        expected_priority = "ללא עדיפות" if value is None else f"עדיפות {value}"
        assert request_activity.state_label(value) == expected_state
        assert request_activity.urgency_label(value) == expected_urgency
        assert request_activity.priority_label(value) == expected_priority

    def test_no_severity_name_appears_in_the_runtime(self) -> None:
        for path in REQUEST_RUNTIME:
            source = pathlib.Path(path).read_text(encoding="utf-8")
            for severity in ("Critical", "קריטי", "גבוהה", "בינונית", "נמוכה"):
                assert severity not in source


class TestReadOnlyAndSeparation:
    """SELECT-only, and nothing owned by another phase."""

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_every_statement_is_a_read(self, endpoint: str) -> None:
        for sql in statements_for(endpoint):
            normalised = " ".join(sql.split()).upper()
            assert normalised.startswith(("SELECT", "WITH"))
            for verb in ("INSERT ", "UPDATE ", "DELETE ", "MERGE ", "CREATE ", "DROP ", "ALTER "):
                assert verb not in normalised, f"{endpoint} issues {verb.strip()}"

    @pytest.mark.parametrize("path", REQUEST_RUNTIME)
    def test_no_ai_package_is_imported(self, path: str) -> None:
        modules = imported_modules(path)
        for module in modules:
            assert not module.startswith(FORBIDDEN_PACKAGES), f"{path} imports {module}"
            offending = set(module.split(".")) & set(FORBIDDEN_SEGMENTS)
            assert not offending, f"{path} imports {module} ({sorted(offending)})"

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_queries_an_ai_owned_table(self, endpoint: str) -> None:
        """Import guards can be bypassed by raw SQL; this reads the SQL."""
        for sql in statements_for(endpoint):
            lowered = sql.lower()
            for table in sorted(AI_OWNED_TABLES):
                assert not re.search(rf"\b{re.escape(table)}\b", lowered), (
                    f"{endpoint} queries {table}, which Phase 10/11 owns"
                )

    def test_the_owned_table_set_is_the_whole_phase_10_and_11_surface(self) -> None:
        """The guard cannot quietly fall behind the models it protects."""
        from app.models import assistant, search

        declared = {
            attribute.__table__.name
            for module in (search, assistant)
            for attribute in vars(module).values()
            if isinstance(attribute, type) and getattr(attribute, "__tablename__", None)
        }
        assert declared == set(AI_OWNED_TABLES)

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_consults_a_state_history_table(self, endpoint: str) -> None:
        """No request history exists; the guard states the intent so it
        survives one being added later."""
        for sql in statements_for(endpoint):
            lowered = sql.lower()
            for table in HISTORY_TABLES:
                assert table not in lowered, f"{endpoint} reads {table}"

    def test_no_classification_is_triggered(self) -> None:
        """Rendering a page must not mutate derived state."""
        source = pathlib.Path(REQUEST_RUNTIME[1]).read_text(encoding="utf-8")
        for forbidden in ("classify", "accept_classification", "ClassificationService"):
            assert forbidden not in source


class TestRangeMetricsAreNotFilteredByCurrentState:
    """The compiled range SQL must not mention the snapshot's membership."""

    @pytest.mark.parametrize(
        "endpoint",
        ["summary", "by-team", "by-urgency", "by-priority", "trend", "lifecycle"],
    )
    def test_no_range_statement_filters_on_active(self, endpoint: str) -> None:
        """A behavioural fixture proves the counts; this proves the clause is
        absent, which is the form the mistake actually takes.

        Bound to `sc_req_item.active` specifically. `teams.active` appears
        legitimately in the team-resolution query - that is a mapping row's own
        activeness, not the request's - and a bare search for "active" would
        fail on it while proving nothing.
        """
        for sql in statements_for(endpoint):
            lowered = " ".join(sql.split()).lower()
            assert "sc_req_item.active" not in lowered, (
                f"{endpoint} filters intake by current state"
            )

    @pytest.mark.parametrize(
        "endpoint", ["summary", "by-team", "by-urgency", "by-priority", "trend"]
    )
    def test_no_range_statement_filters_on_state(self, endpoint: str) -> None:
        """A hardcoded open-state list is the other shape of the same error.

        The one mention allowed is the visibility rule (``app.services.servicenow.visibility``):
        requests in the states the registry hides - Closed Incomplete and On Hold - are read and
        stored but are in no figure. It is the registry's list, not a list of open states.
        """
        from app.services.servicenow import vocabulary

        hidden = ", ".join(str(value) for value in vocabulary.hidden_request_states())
        visibility = f"(sc_req_item.state is null or (sc_req_item.state not in ({hidden})))"
        for sql in statements_for(endpoint):
            lowered = " ".join(sql.split()).lower().replace(visibility, "")
            assert "sc_req_item.state" not in lowered, f"{endpoint} filters intake by state"

    @pytest.mark.parametrize(
        "endpoint", ["summary", "by-team", "by-urgency", "by-priority", "trend", "lifecycle"]
    )
    def test_every_range_statement_applies_the_visibility_rule(self, endpoint: str) -> None:
        from app.services.servicenow import vocabulary

        hidden = ", ".join(str(value) for value in vocabulary.hidden_request_states())
        visibility = f"(sc_req_item.state is null or (sc_req_item.state not in ({hidden})))"
        reads = [
            " ".join(sql.split()).lower()
            for sql in statements_for(endpoint)
            if "from sc_req_item" in " ".join(sql.split()).lower()
        ]
        assert reads
        assert all(visibility in sql for sql in reads), f"{endpoint} lists hidden requests"


class TestNullOrderingIsStructural:
    """NULL-last must hold across the whole INTEGER domain."""

    @pytest.mark.parametrize("endpoint", ["by-urgency", "by-priority"])
    def test_the_ordering_uses_nulls_last_rather_than_a_sentinel(self, endpoint: str) -> None:
        grouped = [sql for sql in statements_for(endpoint) if "group by" in sql.lower()]
        assert grouped
        assert any("nulls last" in sql.lower() for sql in grouped)

    def test_no_finite_sentinel_survives_in_the_service(self) -> None:
        """No large integer literal exists anywhere in the service *code*.

        Read from the parse tree rather than the text, because the module's
        docstrings explain why `2147483647` is not a safe sentinel - and a
        substring search cannot tell an explanation from an implementation. A
        guard that fails on its own rationale protects nothing.
        """
        tree = ast.parse(pathlib.Path(REQUEST_RUNTIME[1]).read_text(encoding="utf-8"))
        literals = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            # `bool` is an `int` subclass, and `.is_(True)` is not a sentinel.
            and not isinstance(node.value, bool)
        ]
        oversized = [value for value in literals if abs(value) > 1_000]
        assert not oversized, f"a finite NULL-last sentinel remains: {oversized}"

    def test_that_guard_would_catch_a_real_sentinel(self) -> None:
        """The guard above passes trivially if its threshold is wrong.

        This pins that a sentinel-sized literal is actually caught, so the
        check cannot quietly become vacuous.
        """
        tree = ast.parse("x = func.coalesce(col, 1000000)")
        literals = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ]
        assert [value for value in literals if abs(value) > 1_000] == [1_000_000]


class TestSnapshotCoherence:
    """A snapshot must describe one instant, not several."""

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_a_snapshot_endpoint_issues_exactly_one_statement(self, endpoint: str) -> None:
        statements = statements_for(endpoint)
        assert len(statements) == 1, (
            f"{endpoint} issues {len(statements)} statements; a snapshot spread across "
            "several READ COMMITTED statements does not describe one instant"
        )

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_the_capture_clock_is_inside_that_statement(self, endpoint: str) -> None:
        [sql] = statements_for(endpoint)
        assert "statement_timestamp()" in sql.lower()

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_no_statement_is_a_bare_clock_read(self, endpoint: str) -> None:
        """The exact mutation: capture in its own statement, data in another."""
        for sql in statements_for(endpoint):
            normalised = " ".join(sql.split()).lower()
            assert not normalised.startswith("select statement_timestamp() as")

    def test_the_final_outer_select_orders_by_opened_at_then_sys_id(self) -> None:
        """The ordering that reaches the client, not a CTE's internal one.

        `/open/oldest` compiles to two `ORDER BY` clauses - `sc_req_item.…`
        inside the bounded `eligible` CTE and `eligible.…` on the outer select.
        A non-greedy regex matches the first, so deleting the outer clause would
        leave such a test passing while the API's ordering became
        planner-dependent. The top-level `Select` has no such ambiguity.
        """
        [statement] = built_statements_for("open/oldest")
        ordering = outer_order_by(statement)
        assert [(column, direction) for _, column, direction in ordering] == [
            ("opened_at", "asc"),
            ("sys_id", "asc"),
        ], f"the outermost SELECT orders by {ordering}"

    def test_that_outer_ordering_reads_the_ranked_relation_not_the_base_table(self) -> None:
        """Proof the assertion above is not reading the inner clause."""
        [statement] = built_statements_for("open/oldest")
        relations = {relation for relation, _, _ in outer_order_by(statement)}
        assert relations == {"eligible"}, relations

    def test_the_bounded_selection_keeps_its_own_ordering(self) -> None:
        """Both orderings are load-bearing and protect different things: the
        inner decides *which* rows the LIMIT keeps, the outer what order they
        are returned in."""
        [sql] = statements_for("open/oldest")
        bounded = re.search(r"ORDER BY (.+?)\s+LIMIT", sql, re.S | re.I)
        assert bounded, "the bounded eligible CTE no longer orders before its LIMIT"
        clause = " ".join(bounded.group(1).split()).lower()
        assert "opened_at asc" in clause, clause
        assert "sys_id asc" in clause, clause

    def test_the_two_snapshots_remain_separate_reads(self) -> None:
        """Coherence is per endpoint. They are still two requests."""
        assert len(statements_for("open")) == 1
        assert len(statements_for("open/oldest")) == 1
        assert statements_for("open") != statements_for("open/oldest")


class TestSnapshotQueryParametersAreRejected:
    """ "Not accepted" has to mean rejected, not silently ignored.

    FastAPI ignores undeclared query parameters, so leaving `from`/`to`/
    `timezone` off a snapshot handler's signature removes them from OpenAPI
    while still answering 200 on the wire. These assert the HTTP behaviour.
    """

    @pytest.mark.parametrize(
        "query",
        [
            "from=2026-08-01T00:00:00%2B03:00",
            "to=2026-09-01T00:00:00%2B03:00",
            "timezone=Asia/Jerusalem",
            "foo=bar",
            "limit=10",
        ],
    )
    def test_open_rejects_every_query_parameter_but_team(
        self, healthy_client: TestClient, query: str
    ) -> None:
        """`/open` declares only `team`; `limit` is not its parameter."""
        response = healthy_client.get(f"{PREFIX}/open?{query}")
        assert response.status_code == 422, f"{query} was accepted"

    @pytest.mark.parametrize(
        "query",
        [
            "from=2026-08-01T00:00:00%2B03:00",
            "to=2026-09-01T00:00:00%2B03:00",
            "timezone=Asia/Jerusalem",
            "foo=bar",
        ],
    )
    def test_oldest_rejects_everything_except_limit_and_team(
        self, healthy_client: TestClient, query: str
    ) -> None:
        response = healthy_client.get(f"{PREFIX}/open/oldest?{query}")
        assert response.status_code == 422, f"{query} was accepted"

    @pytest.mark.parametrize(
        "url",
        [
            f"{PREFIX}/open/oldest?limit=10",
            f"{PREFIX}/open/oldest?team={TEAM}",
            f"{PREFIX}/open/oldest?limit=10&team={TEAM}",
            f"{PREFIX}/open?team={TEAM}",
        ],
    )
    def test_the_declared_parameters_still_pass_the_guard(
        self, healthy_client: TestClient, url: str
    ) -> None:
        """The guard must reject the undeclared, not everything.

        `healthy_client` has no real database, so this asserts the request got
        *past* the guard rather than a 200 body.
        """
        assert healthy_client.get(url).status_code != 422

    @pytest.mark.parametrize(
        "query",
        [
            "from=2026-08-01T00:00:00%2B03:00",
            "timezone=Asia/Jerusalem",
            "team=anything",
            "foo=bar",
        ],
    )
    def test_the_team_list_takes_no_parameter_at_all(
        self, healthy_client: TestClient, query: str
    ) -> None:
        """The selector offers every team. A range or a team handed to it would be
        ignored, and a caller would believe the list had been narrowed."""
        assert healthy_client.get(f"{PREFIX}/teams?{query}").status_code == 422, query

    @pytest.mark.parametrize("endpoint", SNAPSHOT_ENDPOINTS)
    def test_a_bare_snapshot_request_passes_the_guard(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        assert healthy_client.get(endpoint).status_code != 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_the_range_endpoints_still_accept_their_contract(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        """The guard is scoped to the snapshots and must not leak."""
        assert healthy_client.get(endpoint, params=VALID).status_code != 422


class TestTeamNarrowing:
    """One assignment group narrows the whole page, and only ever by identity."""

    @pytest.mark.parametrize("endpoint", NARROWABLE_ENDPOINTS)
    def test_every_measurement_declares_an_optional_team(self, app: FastAPI, endpoint: str) -> None:
        parameters = app.openapi()["paths"][endpoint]["get"]["parameters"]
        team = next(p for p in parameters if p["name"] == "team")
        assert team["required"] is False
        # Bounded, because it is user input compared against a column.
        assert any(branch.get("maxLength") == 64 for branch in team["schema"]["anyOf"])

    @pytest.mark.parametrize("endpoint", NARROWABLE_ENDPOINTS)
    def test_a_team_does_not_change_the_time_contract(self, app: FastAPI, endpoint: str) -> None:
        """The two are independent: narrowing by team must not make a snapshot
        range-scoped, nor a range endpoint stop requiring its range."""
        names = {
            parameter["name"] for parameter in app.openapi()["paths"][endpoint]["get"]["parameters"]
        }
        has_range = endpoint in RANGE_ENDPOINTS
        assert ({"from", "to", "timezone"} <= names) is has_range

    @pytest.mark.parametrize("endpoint", sorted(NARROWABLE_CALLS))
    @pytest.mark.parametrize("team", [TEAM, HOSTILE_TEAM])
    def test_the_team_is_bound_never_interpolated(self, endpoint: str, team: str) -> None:
        """The value goes to PostgreSQL as a parameter. A value that reached the SQL
        text would be an injection, and the hostile one proves the difference."""
        statements = bound_statements_for(endpoint, team=team)
        assert any(team in params.values() for _, params in statements), (
            f"{endpoint} never bound the team"
        )
        for sql, _ in statements:
            assert team not in sql, f"{endpoint} pasted the team into the SQL text"

    @pytest.mark.parametrize("endpoint", sorted(NARROWABLE_CALLS))
    def test_every_statement_that_reads_the_table_is_narrowed(self, endpoint: str) -> None:
        """Not "some statement": each one that reads the table.

        A page narrowed in its headline and not in its list would show one team's
        count above another team's records, and nothing in either response would
        say so. Counted per statement, because a snapshot is several CTEs of one.

        A read is `FROM sc_req_item` followed by whitespace or the end: `EXTRACT(epoch
        FROM sc_req_item.opened_at ...)` also says `FROM sc_req_item`, and is a column
        reference inside a read, not a second one.
        """
        reads = 0
        predicates = 0
        for sql, _ in bound_statements_for(endpoint, team=TEAM):
            reads += len(re.findall(r"\bFROM sc_req_item(?![\w.])", sql))
            predicates += len(re.findall(r"sc_req_item\.assignment_group = ", sql))
        assert reads, f"{endpoint} reads no sc_req_item statement"
        assert predicates >= reads, (
            f"{endpoint} reads sc_req_item {reads} time(s) but narrows {predicates}"
        )

    @pytest.mark.parametrize("endpoint", sorted(NARROWABLE_CALLS))
    def test_no_team_means_no_predicate(self, endpoint: str) -> None:
        """Absent is the one spelling of "every team"; nothing is added for it."""
        for sql, params in bound_statements_for(endpoint):
            assert not re.search(r"sc_req_item\.assignment_group = ", sql)
            assert TEAM not in params.values()

    def test_an_empty_team_is_every_team(self) -> None:
        """`?team=` is how a cleared selector may arrive. It must not become a
        filter for the group whose id is the empty string."""
        from app.services.analytics.common import team_filter

        assert team_filter(RequestItem.assignment_group, "") == []
        assert team_filter(RequestItem.assignment_group, None) == []

    @pytest.mark.parametrize("endpoint", sorted(NARROWABLE_CALLS))
    def test_narrowing_never_changes_the_axis(self, endpoint: str) -> None:
        """The same columns decide membership with or without a team."""
        for column in ("opened_at", "resolved_at", "active"):
            before = " ".join(statements_for(endpoint)).lower().count(column)
            narrowed = " ".join(
                str(
                    statement.compile(
                        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
                    )
                )
                for statement in built_statements_for(endpoint, team=TEAM)
            )
            assert narrowed.lower().count(column) == before, (
                f"{endpoint}: {column} usage changed with a team"
            )


class TestTeamOptionsAreReadOnly:
    """The selector's list is the one endpoint with no measurement behind it."""

    def test_it_only_reads(self) -> None:
        session = CapturingSession()
        team_options(session, RequestItem.assignment_group)
        assert session.statements
        for statement in session.statements:
            sql = str(statement.compile(dialect=postgresql.dialect()))
            assert sql.strip().split(None, 1)[0].upper() in {"SELECT", "WITH"}
            words = set(re.findall(r"[A-Z]+", sql.upper()))
            assert not words & {"INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "DROP", "ALTER"}

    def test_it_reads_the_mirror_and_the_group_names_and_nothing_else(self) -> None:
        session = CapturingSession()
        team_options(session, RequestItem.assignment_group)
        joined = " ".join(
            str(statement.compile(dialect=postgresql.dialect())).lower()
            for statement in session.statements
        )
        for table in sorted(AI_OWNED_TABLES):
            assert not re.search(rf"\b{re.escape(table)}\b", joined), f"offers teams from {table}"
        for table in HISTORY_TABLES:
            assert table not in joined


class TestPhase17Boundary:
    """The next unbuilt phase, named as itself.

    Guarded the Phase 16 boundary until Phase 16 shipped. A guard that keeps
    asserting a phase which now exists is the failure the Phase 14 closure
    lesson is about, so it moves with the boundary.
    """

    def test_no_big_project_analytics_exist(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        assert not any(path.startswith("/api/analytics/big-project") for path in paths)

    def test_the_analytics_surface_is_the_four_built_dashboards(self, app: FastAPI) -> None:
        found = {
            path.split("/")[3]
            for path in app.openapi()["paths"]
            if path.startswith("/api/analytics/")
        }
        assert found == {"changes", "incidents", "requests", "problems"}
