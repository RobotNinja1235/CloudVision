"""The Incident dashboard API surface.

Contract-level, no database: these pin that the nine endpoints exist, are
read-only, that the range endpoints take the one shared time contract while the
snapshot endpoints take no time input at all, that a team narrows every
measurement by identity and by binding, and that mixed-axis responses never
claim a single business axis.

The axis rule is the one worth stating. `/summary` and `/trend` each combine two
different timestamps, and a single envelope `axis_field` on either would be a
false statement about half the numbers in it — while still rendering perfectly.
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
from app.models.servicenow import Incident
from app.schemas.analytics import TeamOptionsResponse
from app.schemas.incident_analytics import (
    IncidentLifecycleResponse,
    IncidentPriorityResponse,
    IncidentSummaryResponse,
    IncidentTeamResponse,
    IncidentTrendResponse,
    LongestResolvedResponse,
    OldestOpenResponse,
    OpenIncidentsResponse,
)
from app.schemas.time_range import TimeRange
from app.services.analytics import incident_activity
from app.services.analytics.common import team_options

PREFIX = "/api/analytics/incidents"

RANGE_ENDPOINTS = [
    f"{PREFIX}/summary",
    f"{PREFIX}/by-team",
    f"{PREFIX}/by-priority",
    f"{PREFIX}/trend",
    f"{PREFIX}/lifecycle",
    f"{PREFIX}/resolved/longest",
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
#: The routes the Tickets/Requests/Problems redesign added to this prefix.
DASHBOARD_ROUTES = (
    "board",
    "first-response",
    "handling-duration",
    "status-records",
    "false-urgent",
    "false-urgent/records",
    "bar-records",
    "search-records",
    "search-fields",
    "record/{sys_id}",
)

#: An identity no fixture uses, and one that would be an injection if it were
#: ever pasted into SQL instead of bound.
TEAM = "f" * 32
HOSTILE_TEAM = "x' OR 1=1 --"

VALID = {
    "from": "2026-08-01T00:00:00+03:00",
    "to": "2026-09-01T00:00:00+03:00",
    "timezone": "Asia/Jerusalem",
}

#: Runtime packages Phase 14 analytics must not depend on. Real package names,
#: checked against the tree rather than guessed — a guard naming a package that
#: does not exist protects nothing and reports success forever.
FORBIDDEN_PACKAGES = (
    "app.services.ai",
    "app.services.assistant",
    "app.services.search",
    "app.services.change_classification",
)

#: Path segments that mark model machinery wherever it is moved to. Matched
#: against dotted module *segments*, never as raw substrings.
FORBIDDEN_SEGMENTS = ("llm", "gateway", "embedding", "embeddings", "retrieval", "rag")

#: The Phase 14 runtime, as files.
INCIDENT_RUNTIME = (
    "app/api/routes/incident_analytics.py",
    "app/services/analytics/incident_activity.py",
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
#: reading the current mirror.
HISTORY_TABLES = ("change_state_history", "incident_state_history")


class CapturingSession:
    """A Session stand-in that records statements instead of running them.

    Lets the read-only and table-separation guards inspect the SQL the service
    *actually builds*, with no database and no production seam added for
    testing.
    """

    def __init__(self) -> None:
        self.statements: list[object] = []

    def execute(self, statement, *args, **kwargs):  # noqa: ANN001, ANN201
        self.statements.append(statement)
        return _EmptyResult(str(statement))


class _EmptyResult:
    """Enough of a Result for the service to finish building its answer.

    Each statement is answered in kind: the snapshot clock query wants an aware
    datetime, and every other scalar wants a count. Returning one type for both
    would make the service raise before it finished building its SQL, and every
    guard downstream would fail for the wrong reason.
    """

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

    def one(self):  # noqa: ANN201
        return SimpleNamespace(
            records=0,
            duration_avg=None,
            duration_n=0,
            missing=0,
            future=0,
        )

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
    "summary": lambda s: incident_activity.summary(s, _window()),
    "by-team": lambda s: incident_activity.opened_by_team(s, _window()),
    "by-priority": lambda s: incident_activity.opened_by_priority(s, _window()),
    "trend": lambda s: incident_activity.opened_resolved_trend(s, _window()),
    "lifecycle": lambda s: incident_activity.lifecycle(s, _window(), team=None),
    "resolved/longest": lambda s: incident_activity.longest_resolution(s, _window(), limit=10),
    "open": lambda s: incident_activity.open_by_state(s),
    "open/oldest": lambda s: incident_activity.oldest_open(s, limit=10),
}


def narrowed_calls(team: str) -> dict[str, Any]:
    """The same calls with a team, so a guard can compare the two."""
    return {
        "summary": lambda s: incident_activity.summary(s, _window(), team=team),
        "by-team": lambda s: incident_activity.opened_by_team(s, _window(), team=team),
        "by-priority": lambda s: incident_activity.opened_by_priority(s, _window(), team=team),
        "trend": lambda s: incident_activity.opened_resolved_trend(s, _window(), team=team),
        "lifecycle": lambda s: incident_activity.lifecycle(s, _window(), team=team),
        "resolved/longest": lambda s: incident_activity.longest_resolution(
            s, _window(), limit=10, team=team
        ),
        "open": lambda s: incident_activity.open_by_state(s, team=team),
        "open/oldest": lambda s: incident_activity.oldest_open(s, limit=10, team=team),
    }


def built_statements_for(endpoint: str, *, team: str | None = None) -> list[Select]:
    """The statement *objects* one endpoint builds, before compilation.

    Compiled SQL is a string, and a string cannot say which of several
    `ORDER BY` clauses belongs to the outermost SELECT. `/open/oldest` nests a
    CTE carrying its own ordering, so the structural ordering guard reads the
    statement tree rather than parsing text.
    """
    session = CapturingSession()
    calls = SERVICE_CALLS if team is None else narrowed_calls(team)
    calls[endpoint](session)
    return list(session.statements)


def bound_statements_for(endpoint: str, *, team: str | None = None) -> list[tuple[str, dict]]:
    """Each statement as PostgreSQL receives it: text and parameters, separately.

    The literal-binds rendering above is right for reading what a query says and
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
    of a structure the production code never touches; nothing in `app/` depends
    on it.
    """
    ordering: list[tuple[str | None, str, str]] = []
    for clause in statement._order_by_clauses:
        modifier = getattr(clause, "modifier", None)
        # A bare column is ascending by SQL default; only an explicit modifier
        # can make it otherwise.
        direction = {operators.asc_op: "asc", operators.desc_op: "desc"}.get(modifier, "asc")
        element = getattr(clause, "element", clause)
        relation = getattr(getattr(element, "table", None), "name", None)
        ordering.append((relation, getattr(element, "name", str(element)), direction))
    return ordering


def imported_modules(path: str) -> set[str]:
    """Every module this file imports, from the parse tree.

    A substring scan cannot tell an import from a docstring, and these modules
    discuss retrieval and classification in prose precisely to explain why they
    are not used.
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


class TestSurface:
    def test_every_endpoint_is_registered(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        for endpoint in ENDPOINTS:
            assert endpoint in paths

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_each_is_read_only(self, app: FastAPI, endpoint: str) -> None:
        """A dashboard reads. There is no Phase 14 write endpoint."""
        assert set(app.openapi()["paths"][endpoint]) == {"get"}

    def test_the_incident_surface_is_exactly_these_nine_routes(self, app: FastAPI) -> None:
        """Six range-scoped, two snapshots, and the selector's list.

        Named rather than loosened: a tenth route has to be added here on
        purpose, with its axis stated, instead of arriving unannounced.
        """
        found = {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/incidents")
        }
        # The redesigned dashboard's six routes sit beside these nine; tests/schema/
        # test_dashboards.py owns them, and naming them here keeps both sets closed.
        dashboard = {f"{PREFIX}/{name}" for name in DASHBOARD_ROUTES}
        assert found - dashboard == set(ENDPOINTS)
        assert dashboard <= found
        assert len(ENDPOINTS) == 9

    def test_the_change_dashboard_surface_is_untouched(self, app: FastAPI) -> None:
        """Phase 13 is FINAL; Phase 14 adds routes beside it, never inside it."""
        found = {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/changes")
        }
        # Named rather than counted. The count changed when the Change
        # dashboard was redesigned and gained its own endpoints, which says
        # nothing about whether *this* phase disturbed Phase 13 - the question
        # the test exists to answer. The six are still there, unchanged.
        assert {
            "/api/analytics/changes/summary",
            "/api/analytics/changes/by-team",
            "/api/analytics/changes/by-type",
            "/api/analytics/changes/volume",
            "/api/analytics/changes/trend",
            "/api/analytics/changes/longest-delayed",
        } <= found


class TestTimeContract:
    """One contract, reused — and deliberately absent from the snapshots."""

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_each_range_endpoint_takes_from_to_and_timezone(
        self, app: FastAPI, endpoint: str
    ) -> None:
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][endpoint]["get"].get("parameters", [])
        }
        assert {"from", "to", "timezone"} <= names

    @pytest.mark.parametrize("endpoint", SNAPSHOT_ENDPOINTS + OPTION_ENDPOINTS)
    def test_snapshot_endpoints_accept_no_time_parameters(
        self, app: FastAPI, endpoint: str
    ) -> None:
        """Not ignored — not accepted.

        The separation between "what happened in this period" and "what is true
        now" is enforced by the signature, so a snapshot cannot be served under
        a date filter by accident.
        """
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][endpoint]["get"].get("parameters", [])
        }
        assert not ({"from", "to", "timezone"} & names), f"{endpoint} accepts {sorted(names)}"

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_a_reversed_range_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        response = healthy_client.get(
            endpoint, params={**VALID, "from": VALID["to"], "to": VALID["from"]}
        )
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_a_naive_timestamp_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        response = healthy_client.get(endpoint, params={**VALID, "from": "2026-08-01T00:00:00"})
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_an_unknown_timezone_is_rejected(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        response = healthy_client.get(endpoint, params={**VALID, "timezone": "Mars/Olympus"})
        assert response.status_code == 422

    def test_the_range_endpoints_use_the_shared_dependency(self) -> None:
        """The signature, not just the behaviour.

        A second date-parsing implementation that happened to validate the same
        way would still be a second contract to keep in step.
        """
        from typing import get_args, get_type_hints

        from app.api.routes import incident_analytics

        for handler in (
            incident_analytics.read_summary,
            incident_analytics.read_by_team,
            incident_analytics.read_by_priority,
            incident_analytics.read_trend,
            incident_analytics.read_lifecycle,
            incident_analytics.read_longest_resolved,
        ):
            hint = get_type_hints(handler, include_extras=True)["window"]
            assert get_args(hint)[0] is TimeRange

    def test_the_snapshot_handlers_take_no_window(self) -> None:
        from app.api.routes import incident_analytics

        for handler in (
            incident_analytics.read_open,
            incident_analytics.read_oldest_open,
            incident_analytics.read_teams,
        ):
            assert "window" not in handler.__annotations__


class TestAxisMetadata:
    """Singular axis metadata only where it is true."""

    def test_single_axis_responses_carry_envelope_metadata(self) -> None:
        for model in (IncidentTeamResponse, IncidentPriorityResponse):
            assert "time_axis" in model.model_fields
            assert "axis_field" in model.model_fields

    def test_the_summary_carries_no_envelope_axis(self) -> None:
        """Three figures, two populations. One envelope axis would be a lie."""
        fields = set(IncidentSummaryResponse.model_fields)
        assert "time_axis" not in fields
        assert "axis_field" not in fields

    def test_the_trend_carries_no_envelope_axis(self) -> None:
        fields = set(IncidentTrendResponse.model_fields)
        assert "time_axis" not in fields
        assert "axis_field" not in fields

    def test_each_summary_metric_states_its_own_axis(self) -> None:
        from app.schemas.incident_analytics import (
            OpenedMetric,
            ResolutionDurationMetric,
            ResolvedMetric,
        )

        assert OpenedMetric.model_fields["axis"].default.axis_field == "opened_at"
        assert ResolvedMetric.model_fields["axis"].default.axis_field == "resolved_at"
        assert ResolutionDurationMetric.model_fields["axis"].default.axis_field == "resolved_at"

    def test_the_resolved_axis_is_named_as_current_mirror(self) -> None:
        """The name carries the limitation, so the API cannot imply history."""
        from typing import get_args

        from app.schemas.incident_analytics import IncidentTimeAxis

        assert set(get_args(IncidentTimeAxis)) == {"opened", "resolved_current_mirror"}

    def test_the_lifecycle_is_single_axis_on_arrival(self) -> None:
        """Its population is the opened one, so the envelope may say so."""
        response = IncidentLifecycleResponse.model_fields
        assert response["time_axis"].default == "opened"
        assert response["axis_field"].default == "opened_at"

    def test_the_longest_resolved_list_is_on_the_resolution_axis(self) -> None:
        """A different population from the arrival panels, and it says so."""
        response = LongestResolvedResponse.model_fields
        assert response["time_axis"].default == "resolved_current_mirror"
        assert response["axis_field"].default == "resolved_at"

    def test_a_trend_series_carries_an_axis(self) -> None:
        from app.schemas.incident_analytics import TrendSeries

        assert "axis" in TrendSeries.model_fields

    def test_snapshot_responses_carry_no_applied_range(self) -> None:
        """They have no range; echoing one would invite the wrong reading."""
        for model in (OpenIncidentsResponse, OldestOpenResponse):
            assert "applied_range" not in model.model_fields
            assert "captured_at" in model.model_fields


class TestResponsesAreAggregates:
    """The browser is never sent rows to add up."""

    @pytest.mark.parametrize(
        "model",
        [
            IncidentSummaryResponse,
            IncidentTeamResponse,
            IncidentPriorityResponse,
            IncidentTrendResponse,
            IncidentLifecycleResponse,
            OpenIncidentsResponse,
            TeamOptionsResponse,
        ],
    )
    def test_no_metric_response_carries_source_records(self, model: type) -> None:
        for forbidden in ("incidents", "records", "rows"):
            assert forbidden not in model.model_fields

    @pytest.mark.parametrize("model", [OldestOpenResponse, LongestResolvedResponse])
    def test_only_the_two_bounded_lists_return_records(self, model: type) -> None:
        assert "incidents" in model.model_fields

    def test_the_longest_resolved_list_is_bounded_like_the_oldest_one(self, app: FastAPI) -> None:
        parameters = app.openapi()["paths"][f"{PREFIX}/resolved/longest"]["get"]["parameters"]
        limit = next(p for p in parameters if p["name"] == "limit")
        assert limit["schema"]["maximum"] == incident_activity.MAX_OLDEST_LIMIT
        assert limit["schema"]["default"] == incident_activity.DEFAULT_OLDEST_LIMIT

    def test_an_over_limit_longest_resolved_request_is_rejected(
        self, healthy_client: TestClient
    ) -> None:
        response = healthy_client.get(f"{PREFIX}/resolved/longest", params={**VALID, "limit": 500})
        assert response.status_code == 422

    def test_the_record_limit_is_enforced_by_the_schema(self, app: FastAPI) -> None:
        parameters = app.openapi()["paths"][f"{PREFIX}/open/oldest"]["get"]["parameters"]
        limit = next(p for p in parameters if p["name"] == "limit")
        assert limit["schema"]["maximum"] == incident_activity.MAX_OLDEST_LIMIT
        assert limit["schema"]["default"] == incident_activity.DEFAULT_OLDEST_LIMIT

    def test_an_over_limit_request_is_rejected(self, healthy_client: TestClient) -> None:
        response = healthy_client.get(f"{PREFIX}/open/oldest", params={"limit": 500})
        assert response.status_code == 422

    def test_the_duration_metric_exposes_both_counts(self) -> None:
        from app.schemas.incident_analytics import ResolutionDurationMetric

        assert "qualifying_count" in ResolutionDurationMetric.model_fields
        assert "contributing_count" in ResolutionDurationMetric.model_fields

    def test_the_duration_average_is_nullable(self) -> None:
        from app.schemas.incident_analytics import ResolutionDurationMetric

        assert (
            ResolutionDurationMetric(qualifying_count=0, contributing_count=0).average_seconds
            is None
        )

    def test_no_response_carries_a_range_scoped_exclusion_count(self) -> None:
        """A record with no axis timestamp has no position on that axis."""
        for model in (
            IncidentSummaryResponse,
            IncidentTeamResponse,
            IncidentPriorityResponse,
            IncidentTrendResponse,
        ):
            offenders = [field for field in model.model_fields if "excluded" in field]
            assert not offenders, f"{model.__name__} reports {offenders}"


class TestNoAiOnThisPage:
    """The deterministic boundary, stated as package dependencies."""

    @pytest.mark.parametrize("path", INCIDENT_RUNTIME)
    def test_no_ai_module_is_imported(self, path: str) -> None:
        """No AI, assistant, search/RAG or classification package."""
        for module in imported_modules(path):
            for package in FORBIDDEN_PACKAGES:
                assert module != package and not module.startswith(f"{package}."), (
                    f"{path} imports {module}, which belongs to {package}"
                )

    @pytest.mark.parametrize("path", INCIDENT_RUNTIME)
    def test_no_model_machinery_is_imported_under_any_name(self, path: str) -> None:
        """Matched on dotted segments, so a stdlib module never trips it."""
        for module in imported_modules(path):
            segments = {segment.lower() for segment in module.split(".")}
            offending = segments & set(FORBIDDEN_SEGMENTS)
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

    def test_no_classification_is_triggered(self) -> None:
        """Rendering a page must not mutate derived state."""
        source = pathlib.Path("app/services/analytics/incident_activity.py").read_text(
            encoding="utf-8"
        )
        for forbidden in ("classify", "accept_classification", "ClassificationService"):
            assert forbidden not in source


class TestCurrentMirrorSemantics:
    """Resolution figures read the current row, never a history table."""

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_consults_a_state_history_table(self, endpoint: str) -> None:
        """No incident history table exists; the guard states the intent so it
        survives one being added later."""
        for sql in statements_for(endpoint):
            lowered = sql.lower()
            for table in HISTORY_TABLES:
                assert table not in lowered, f"{endpoint} reads {table}"

    def test_the_resolved_population_binds_to_resolved_at(self) -> None:
        """Compiled SQL, not a source token: a query filtering on the sync
        watermark would still contain the string `resolved_at` somewhere."""
        statements = statements_for("summary")
        resolved = [sql for sql in statements if "resolved_at" in sql.lower()]
        assert resolved, "no summary statement filters on resolved_at"
        for sql in resolved:
            assert "sys_updated_on" not in sql.lower()
        # And the opened half is a separate statement on the other column.
        opened = [
            sql
            for sql in statements
            if "opened_at" in sql.lower() and "resolved_at" not in sql.lower()
        ]
        assert opened, "the opened count does not filter on opened_at alone"

    def test_the_opened_population_binds_to_opened_at(self) -> None:
        """Only the statements against `incident`; the team-name lookup reads
        `teams` and correctly has no axis at all."""
        for endpoint in ("by-team", "by-priority"):
            incident_statements = [
                sql for sql in statements_for(endpoint) if "from incident" in sql.lower()
            ]
            assert incident_statements, f"{endpoint} queries no incident statement"
            for sql in incident_statements:
                lowered = sql.lower()
                assert "opened_at" in lowered
                assert "sys_created_on" not in lowered

    def test_grouping_binds_to_the_raw_columns(self) -> None:
        """`GROUP BY` is read from the compiled statement, not from a token."""
        for endpoint, column in (
            ("by-priority", "incident.priority"),
            ("by-team", "incident.assignment_group"),
        ):
            grouped = [
                match.group(1)
                for sql in statements_for(endpoint)
                for match in [re.search(r"GROUP BY (.+?)(?:\s+ORDER BY|\s+LIMIT|$)", sql, re.S)]
                if match
            ]
            assert grouped, f"{endpoint} issues no grouped statement"
            assert any(column in clause for clause in grouped), (
                f"{endpoint} does not group by {column}: {grouped}"
            )

    def test_the_open_snapshot_binds_to_active(self) -> None:
        """Not a hardcoded list of open state numbers."""
        statements = [sql for sql in statements_for("open") if "from incident" in sql.lower()]
        assert statements, "the open snapshot queries no incident statement"
        assert all("active" in sql.lower() for sql in statements)
        # A hardcoded open-state list would show up as a state predicate.
        assert not any("state IN" in sql for sql in statements)


class TestReadOnly:
    """Read-only, proved from the statements rather than the HTTP verb."""

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_every_statement_is_a_select(self, endpoint: str) -> None:
        """A GET handler can still issue a DELETE; this reads what it sends.

        `WITH` is accepted alongside `SELECT` because the snapshot endpoints are
        single CTE statements. That is not a loosening: PostgreSQL does allow a
        data-modifying CTE, and the companion test below rejects every write and
        schema verb anywhere in the statement — including inside a `WITH` list.
        The two together are what make this read-only.
        """
        for sql in statements_for(endpoint):
            first = sql.strip().split(None, 1)[0].upper()
            assert first in {"SELECT", "WITH"}, f"{endpoint} issues a {first} statement"

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_emits_a_write_or_schema_verb(self, endpoint: str) -> None:
        """Named verbs, so a write buried in a CTE is still caught."""
        forbidden = ("INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "CREATE", "ALTER", "DROP")
        for sql in statements_for(endpoint):
            words = set(re.findall(r"[A-Z]+", sql.upper()))
            offending = words & set(forbidden)
            assert not offending, f"{endpoint} statement contains {sorted(offending)}"

    def test_the_service_only_reads(self) -> None:
        source = pathlib.Path("app/services/analytics/incident_activity.py").read_text(
            encoding="utf-8"
        )
        for forbidden in ("session.add", "session.merge", "session.delete", "session.commit"):
            assert forbidden not in source

    def test_the_snapshot_clock_comes_from_the_database(self) -> None:
        """Not Python's clock, and not the browser's."""
        source = pathlib.Path("app/services/analytics/incident_activity.py").read_text(
            encoding="utf-8"
        )
        assert "statement_timestamp" in source
        assert "datetime.now" not in source
        assert "utcnow" not in source


class TestPriorityHasNoSeveritySemantics:
    """The number is real; its meaning is not CloudVision's to assert."""

    def test_the_label_is_the_stored_number(self) -> None:
        assert incident_activity.priority_label(1) == "עדיפות 1"
        assert incident_activity.priority_label(99) == "עדיפות 99"

    def test_a_null_priority_has_its_own_label(self) -> None:
        assert incident_activity.priority_label(None) == "ללא עדיפות"

    def test_no_severity_name_appears_in_the_service(self) -> None:
        source = pathlib.Path("app/services/analytics/incident_activity.py").read_text(
            encoding="utf-8"
        )
        for invented in ("Critical", "קריטי", "חמור", "חומרה"):
            assert invented not in source

    def test_the_sort_order_is_documented_as_presentation_only(self) -> None:
        """A ranking would be a severity claim; this one is a display order."""
        from app.schemas.incident_analytics import PriorityBucket

        description = PriorityBucket.model_fields["sort_order"].description or ""
        assert "severity" in description.lower()


class TestStateLabels:
    """Integer identity, and an unknown value survives."""

    def test_the_labels_are_keyed_by_integer(self) -> None:
        from app.models.servicenow import INCIDENT_STATE_LABELS

        assert all(isinstance(key, int) for key in INCIDENT_STATE_LABELS)

    def test_the_verified_choices_are_the_documented_seven(self) -> None:
        from app.models.servicenow import INCIDENT_STATE_LABELS

        # The six of the standard instance, and 4 - Awaiting Caller - which the owner's does have.
        assert set(INCIDENT_STATE_LABELS) == {1, 2, 3, 4, 6, 7, 8}

    def test_an_unknown_state_renders_as_its_number(self) -> None:
        label, display = incident_activity.state_label(42)
        assert label == "מצב 42"
        assert display is None

    def test_a_known_state_carries_both_labels(self) -> None:
        label, display = incident_activity.state_label(7)
        assert display == "Closed"
        assert label == "סגור"


class TestNoServiceNowWrite:
    def test_the_service_builds_only_select_statements(self) -> None:
        tree = ast.parse(
            pathlib.Path("app/services/analytics/incident_activity.py").read_text(encoding="utf-8")
        )
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        for mutation in ("insert", "update", "delete"):
            assert mutation not in called


class TestPhase17Boundary:
    """The next unbuilt phase, named as itself.

    This guarded the Phase 15 boundary until Phase 15 shipped, and the Phase 16
    boundary until Phase 16 shipped. It was not wrong to exist - it named the
    wrong phase from the moment the boundary moved, so it moves with it. A
    guard that keeps asserting a phase which now exists is the failure the
    Phase 14 closure lesson is about.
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


class TestSnapshotCoherence:
    """A snapshot must describe one instant, not several.

    The failure this guards is invisible in every output: read the clock in one
    statement and the rows in another, and at READ COMMITTED a commit landing
    between them leaves `captured_at` timestamping a database state the response
    never reflected. The numbers still look reasonable. Nothing in the payload
    reveals it.
    """

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_a_snapshot_endpoint_issues_exactly_one_statement(self, endpoint: str) -> None:
        """Not "a clock statement and then some reads" — one statement."""
        statements = statements_for(endpoint)
        assert len(statements) == 1, (
            f"{endpoint} issues {len(statements)} statements; a snapshot spread across "
            "several READ COMMITTED statements does not describe one instant"
        )

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_the_capture_clock_is_inside_that_statement(self, endpoint: str) -> None:
        """`statement_timestamp()` must be part of the snapshot query itself."""
        [sql] = statements_for(endpoint)
        assert "statement_timestamp()" in sql.lower()

    @pytest.mark.parametrize("endpoint", ["open", "open/oldest"])
    def test_no_statement_is_a_bare_clock_read(self, endpoint: str) -> None:
        """The exact mutation: capture in its own statement, data in another."""
        for sql in statements_for(endpoint):
            normalised = " ".join(sql.split()).lower()
            assert not normalised.startswith("select statement_timestamp() as"), (
                "the capture clock is read in its own statement, so the rows that "
                "follow it come from a different snapshot"
            )

    def test_the_open_snapshot_derives_every_fact_from_one_capture(self) -> None:
        """Buckets, total and unknown count all hang off the same statement."""
        [sql] = statements_for("open")
        lowered = sql.lower()
        assert "capture" in lowered
        assert "active is true" in lowered
        assert "active is null" in lowered

    def test_the_oldest_snapshot_derives_age_and_eligibility_from_one_capture(self) -> None:
        """Age, eligibility and both exclusion counts share the capture value."""
        [sql] = statements_for("open/oldest")
        lowered = sql.lower()
        assert "capture" in lowered
        # Eligibility and age both reference the captured instant rather than a
        # value bound from a previous round trip.
        assert "captured_at" in lowered
        assert "opened_at is null" in lowered

    def test_the_final_outer_select_orders_by_opened_at_then_sys_id(self) -> None:
        """The ordering that reaches the client, not a CTE's internal one.

        The behavioural fixture proves the rows come back sorted; this proves
        the clause that makes that guaranteed rather than lucky. PostgreSQL
        does not promise a CTE's ordering survives into the enclosing select,
        so the outer select repeats it.

        Reading the compiled text cannot check that. `/open/oldest` compiles to
        two `ORDER BY` clauses — `incident.…` inside the bounded `eligible`
        CTE and `eligible.…` on the outer select — and a non-greedy regex
        matches the first, which is the CTE's. Delete the outer clause and such
        a test still passes while the API's ordering has quietly become
        planner-dependent.

        The top-level `Select` has no such ambiguity: a clause inside a CTE
        belongs to that CTE's own statement and cannot appear here.
        """
        [statement] = built_statements_for("open/oldest")
        ordering = outer_order_by(statement)
        assert [(column, direction) for _, column, direction in ordering] == [
            ("opened_at", "asc"),
            ("sys_id", "asc"),
        ], f"the outermost SELECT orders by {ordering}"

    def test_that_outer_ordering_reads_the_ranked_relation_not_the_base_table(self) -> None:
        """Proof the assertion above is not reading the inner clause.

        The inner ordering is over `incident`; the outer is over the `eligible`
        CTE. Naming the relation is what makes the two impossible to confuse -
        if this ever said `incident`, the check above would be inspecting the
        wrong ORDER BY and the outer one could be missing unnoticed.
        """
        [statement] = built_statements_for("open/oldest")
        relations = {relation for relation, _, _ in outer_order_by(statement)}
        assert relations == {"eligible"}, relations

    def test_the_bounded_selection_keeps_its_own_ordering(self) -> None:
        """Both orderings are load-bearing, and they protect different things.

        The inner one decides *which* rows the LIMIT keeps; the outer one
        decides what order they are returned in. Removing either is a defect,
        so neither test substitutes for the other.
        """
        [sql] = statements_for("open/oldest")
        bounded = re.search(r"ORDER BY (.+?)\s+LIMIT", sql, re.S | re.I)
        assert bounded, "the bounded eligible CTE no longer orders before its LIMIT"
        clause = " ".join(bounded.group(1).split()).lower()
        assert "opened_at asc" in clause, clause
        assert "sys_id asc" in clause, clause

    def test_the_two_snapshots_remain_separate_reads(self) -> None:
        """Coherence is per endpoint. They are still two requests.

        Nothing may require their capture instants to match, and this states
        that as a contract rather than leaving it to be assumed.
        """
        assert len(statements_for("open")) == 1
        assert len(statements_for("open/oldest")) == 1
        # Two statements in total across the two endpoints - not one shared.
        assert statements_for("open") != statements_for("open/oldest")


class TestPriorityOrderingIsStructural:
    """NULL-last must hold across the whole integer domain."""

    def test_the_ordering_uses_nulls_last_rather_than_a_sentinel(self) -> None:
        """A magic number only works until a real priority exceeds it."""
        grouped = [sql for sql in statements_for("by-priority") if "group by" in sql.lower()]
        assert grouped
        assert any("nulls last" in sql.lower() for sql in grouped)

    def test_no_finite_sentinel_survives_in_the_service(self) -> None:
        source = pathlib.Path("app/services/analytics/incident_activity.py").read_text(
            encoding="utf-8"
        )
        for sentinel in ("1_000_000", "1000000", "UNKNOWN_PRIORITY_SORT"):
            assert sentinel not in source, f"a finite NULL-last sentinel remains: {sentinel}"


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

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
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

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_every_statement_that_reads_incidents_is_narrowed(self, endpoint: str) -> None:
        """Not "some statement": each one that reads the table.

        A page narrowed in its headline and not in its list would show one team's
        count above another team's tickets, and nothing in either response would
        say so. Counted per statement, because a snapshot is several CTEs of one.

        A read is `FROM incident` followed by whitespace or the end: `EXTRACT(epoch
        FROM incident.resolved_at ...)` also says `FROM incident`, and is a column
        reference inside a read, not a second one.
        """
        reads = 0
        predicates = 0
        for sql, _ in bound_statements_for(endpoint, team=TEAM):
            reads += len(re.findall(r"\bFROM incident(?![\w.])", sql))
            predicates += len(re.findall(r"incident\.assignment_group = ", sql))
        assert reads, f"{endpoint} reads no incident statement"
        assert predicates >= reads, (
            f"{endpoint} reads incident {reads} time(s) but narrows {predicates}"
        )

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_team_means_no_predicate(self, endpoint: str) -> None:
        """Absent is the one spelling of "every team"; nothing is added for it."""
        for sql, params in bound_statements_for(endpoint):
            assert not re.search(r"incident\.assignment_group = ", sql)
            assert TEAM not in params.values()

    def test_an_empty_team_is_every_team(self) -> None:
        """`?team=` is how a cleared selector may arrive. It must not become a
        filter for the group whose id is the empty string."""
        from app.services.analytics.common import team_filter

        assert team_filter(Incident.assignment_group, "") == []
        assert team_filter(Incident.assignment_group, None) == []

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_narrowing_never_changes_the_axis(self, endpoint: str) -> None:
        """The same columns decide membership with or without a team."""
        for column in ("opened_at", "resolved_at", "active"):
            before = " ".join(statements_for(endpoint)).lower().count(column)
            narrowed_sql = [
                str(
                    statement.compile(
                        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
                    )
                )
                for statement in built_statements_for(endpoint, team=TEAM)
            ]
            after = " ".join(narrowed_sql).lower().count(column)
            assert after == before, f"{endpoint}: {column} usage changed with a team"


class TestTeamOptionsAreReadOnly:
    """The selector's list is the one endpoint with no measurement behind it."""

    def test_it_only_reads(self) -> None:
        session = CapturingSession()
        team_options(session, Incident.assignment_group)
        assert session.statements
        for statement in session.statements:
            sql = str(statement.compile(dialect=postgresql.dialect()))
            assert sql.strip().split(None, 1)[0].upper() in {"SELECT", "WITH"}
            words = set(re.findall(r"[A-Z]+", sql.upper()))
            assert not words & {"INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "DROP", "ALTER"}

    def test_it_reads_the_mirror_and_the_group_names_and_nothing_else(self) -> None:
        session = CapturingSession()
        team_options(session, Incident.assignment_group)
        joined = " ".join(
            str(statement.compile(dialect=postgresql.dialect())).lower()
            for statement in session.statements
        )
        for table in sorted(AI_OWNED_TABLES):
            assert not re.search(rf"\b{re.escape(table)}\b", joined), f"offers teams from {table}"
        for table in HISTORY_TABLES:
            assert table not in joined


class TestSnapshotQueryParametersAreRejected:
    """ "Not accepted" has to mean rejected, not silently ignored.

    FastAPI ignores undeclared query parameters, so leaving `from`/`to`/
    `timezone` off a snapshot handler's signature removes them from OpenAPI
    while still answering 200 on the wire. A caller passing a range would get
    unfiltered current state back and have every reason to believe the filter
    had been applied. These assert the HTTP behaviour, not the schema.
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
            f"{PREFIX}/open",
            f"{PREFIX}/open?team={TEAM}",
            f"{PREFIX}/open/oldest",
            f"{PREFIX}/open/oldest?limit=10",
            f"{PREFIX}/open/oldest?limit=10&team={TEAM}",
        ],
    )
    def test_a_permitted_request_passes_the_guard(
        self, healthy_client: TestClient, url: str
    ) -> None:
        """The guard is the only gate this class is about.

        This suite has no database, so a permitted request cannot reach 200
        here - it reaches the handler and fails on the connection instead.
        Reaching the handler at all is the proof: the guard did not reject it.
        The end-to-end 200 lives in the integration suite, where a real database
        exists.
        """
        assert healthy_client.get(url).status_code != 422

    def test_a_rejected_range_parameter_explains_itself(self, healthy_client: TestClient) -> None:
        """The error says why, so nobody concludes the endpoint is broken."""
        response = healthy_client.get(f"{PREFIX}/open?from=2026-08-01T00:00:00%2B03:00")
        assert response.status_code == 422
        body = response.json()
        assert "current state" in str(body)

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
        response = healthy_client.get(f"{PREFIX}/teams?{query}")
        assert response.status_code == 422, f"{query} was accepted"

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_the_range_endpoints_still_accept_their_range(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        """The guard is scoped to the two snapshot routes.

        Range endpoints keep their own contract, and this correction must not
        change framework behaviour for anything else - so a valid range must
        still pass validation rather than being rejected as unexpected.
        """
        assert healthy_client.get(endpoint, params=VALID).status_code != 422

    @pytest.mark.parametrize("endpoint", RANGE_ENDPOINTS)
    def test_the_range_endpoints_still_reject_a_bad_range(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        """And their own validation is untouched."""
        response = healthy_client.get(
            endpoint, params={**VALID, "from": VALID["to"], "to": VALID["from"]}
        )
        assert response.status_code == 422
