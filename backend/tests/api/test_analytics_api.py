"""The Change Activity dashboard API surface.

Contract-level, no database: what these pin is that the endpoints exist, are
read-only, take the one shared time contract rather than inventing dates, and
return aggregates rather than rows.

The last of those is the one worth stating. "Compute the metrics in
PostgreSQL" is only enforceable if the response shape makes the alternative
impossible - an endpoint that returned change records would let a frontend
average them, and nothing else would notice.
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
from sqlalchemy.dialects import postgresql

from app.models.assistant import AiConversation, AiMessage, AiMessageSource
from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.schemas.analytics import (
    LongestDelayedResponse,
    SummaryResponse,
    TeamMetricsResponse,
    TrendResponse,
    TypeCountsResponse,
    VolumeResponse,
)
from app.schemas.time_range import TimeRange
from app.services.analytics import change_activity

PREFIX = "/api/analytics/changes"
#: Phase 13's original six. Every one takes the shared from/to/timezone
#: contract, which is what the parametrised tests below exercise.
ENDPOINTS = [
    f"{PREFIX}/summary",
    f"{PREFIX}/by-team",
    f"{PREFIX}/by-type",
    f"{PREFIX}/volume",
    f"{PREFIX}/trend",
    f"{PREFIX}/longest-delayed",
]

#: The redesigned dashboard's endpoints.
#:
#: Listed separately rather than appended: they are a different contract. Each
#: takes an optional ``team`` filter, and the five ``/completed/*`` ones are
#: restricted to ``u_state = 3`` at the query layer. Folding them into
#: ``ENDPOINTS`` would put ``/teams`` - which takes no range at all - into
#: every parametrised time-contract test.
DASHBOARD_ENDPOINTS = [
    f"{PREFIX}/teams",
    f"{PREFIX}/lifecycle",
    # The activities behind one shape of the strip (a page of ten), by the strip's own filter.
    f"{PREFIX}/lifecycle/records",
    f"{PREFIX}/completed/delay-by-team",
    f"{PREFIX}/completed/overrun-by-team",
    f"{PREFIX}/completed/top-delay",
    f"{PREFIX}/completed/top-overrun",
    f"{PREFIX}/completed/types-by-team",
    # The activities behind one bar of a chart (delay, overrun, type), by the chart's own filter.
    f"{PREFIX}/completed/bar-records",
    # Every activity of the strip, narrowed by the words typed in the page's search bar.
    f"{PREFIX}/search-records",
    # The fields that list can be filtered and ordered by, and the choices of each.
    f"{PREFIX}/search-fields",
]

ALL_CHANGE_ENDPOINTS = [*ENDPOINTS, *DASHBOARD_ENDPOINTS]

VALID = {
    "from": "2026-08-01T00:00:00+03:00",
    "to": "2026-09-01T00:00:00+03:00",
    "timezone": "Asia/Jerusalem",
}

#: Runtime packages Phase 13 analytics must not depend on. These are real
#: package names in this repository, checked against the tree rather than
#: guessed - a guard that names a package which does not exist protects
#: nothing and reports success forever.
FORBIDDEN_PACKAGES = (
    "app.services.ai",
    "app.services.assistant",
    "app.services.search",
    "app.services.change_classification",
)

#: Path segments that mark model machinery wherever it is moved to. Matched
#: against dotted module *segments*, never as raw substrings: a variable named
#: `gateway_total` or a stdlib module is not a dependency, and a guard that
#: cannot tell the difference gets disabled the first time it cries wolf.
FORBIDDEN_SEGMENTS = ("llm", "gateway", "embedding", "embeddings", "retrieval", "rag")

#: The Phase 13 runtime, as files. Both are inspected by every import guard.
ANALYTICS_RUNTIME = (
    "app/api/routes/analytics.py",
    "app/services/analytics/change_activity.py",
)

#: Tables that would mean the dashboard re-derived a classification instead of
#: reading the accepted one. `change_type_values` is deliberately absent: it is
#: the Hebrew label lookup, and joining it is correct.
CLASSIFICATION_TABLES = ("change_classifications", "change_state_history")

#: The persistence owned by Phase 10 (search/RAG) and Phase 11 (assistant).
#:
#: Named as model classes and resolved to table names through `__table__`,
#: rather than written out as strings. A hand-kept string set is how this guard
#: went stale the first time: it listed three of the six tables, so a direct
#: `SELECT ... FROM ai_messages` passed every check - no forbidden import, a
#: perfectly read-only statement, and a table the denylist had never heard of.
#:
#: Deriving from the classes means a renamed table is picked up automatically,
#: and a renamed *class* breaks this import loudly instead of quietly shrinking
#: the set to nothing.
SEARCH_OWNED_MODELS = (SearchIndexGeneration, SearchDocument, SearchChunk)
ASSISTANT_OWNED_MODELS = (AiConversation, AiMessage, AiMessageSource)

AI_OWNED_TABLES = frozenset(
    model.__table__.name for model in (*SEARCH_OWNED_MODELS, *ASSISTANT_OWNED_MODELS)
)


def _tables_defined_in(module) -> set[str]:  # noqa: ANN001
    """Every mapped table a model module declares."""
    return {
        attribute.__table__.name
        for attribute in vars(module).values()
        if isinstance(attribute, type) and getattr(attribute, "__tablename__", None)
    }


class CapturingSession:
    """A Session stand-in that records statements instead of running them.

    This is what lets the read-only and classification-authority guards inspect
    the SQL the service *actually builds*, with no database and no production
    seam added for testing. Every result is empty, which is a real answer: the
    service's job here is to construct correct statements, and it does that
    identically whether or not rows come back.
    """

    def __init__(self) -> None:
        self.statements: list[object] = []

    def execute(self, statement, *args, **kwargs):  # noqa: ANN001, ANN201
        self.statements.append(statement)
        return _EmptyResult()


class _EmptyResult:
    """Enough of a Result for the service to finish building its answer."""

    def all(self) -> list:
        return []

    def one(self):  # noqa: ANN201
        # The summary reads these by name and coerces them with int().
        return SimpleNamespace(
            records=0,
            unused_avg=None,
            unused_n=0,
            exceeded_avg=None,
            exceeded_n=0,
            delay_avg=None,
            delay_n=0,
            on_time_n=0,
        )

    def scalar_one(self) -> int:
        return 0


def _window() -> TimeRange:
    return TimeRange(
        start=datetime(2026, 8, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        end=datetime(2026, 9, 1, tzinfo=ZoneInfo("Asia/Jerusalem")),
        timezone="Asia/Jerusalem",
    )


#: Every endpoint, as the call its route actually makes.
SERVICE_CALLS = {
    "summary": lambda s, w: change_activity.summary(s, w),
    "by-team": lambda s, w: change_activity.team_metrics(s, w),
    "by-type": lambda s, w: change_activity.type_counts(s, w),
    "volume": lambda s, w: change_activity.volume_by_team(s, w),
    "trend": lambda s, w: change_activity.type_trend(s, w),
    "longest-delayed": lambda s, w: change_activity.longest_delayed(s, w, limit=10),
}


def statements_for(endpoint: str) -> list[str]:
    """The SQL one endpoint issues, compiled against PostgreSQL."""
    session = CapturingSession()
    SERVICE_CALLS[endpoint](session, _window())
    return [
        str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for statement in session.statements
    ]


def imported_modules(path: str) -> set[str]:
    """Every module this file imports, from the parse tree.

    A substring scan cannot tell an import from a docstring: the word
    "retrieval" appears in the prose explaining why retrieval is *not* used
    here, and an earlier version of this guard fired on its own explanation.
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
        """A dashboard reads. There is no Phase 13 write endpoint."""
        assert set(app.openapi()["paths"][endpoint]) == {"get"}

    def test_the_analytics_surface_is_exactly_these_routes(self, app: FastAPI) -> None:
        """The Change Activity surface is exactly these six.

        Scoped to `/api/analytics/changes` rather than to all of
        `/api/analytics`: Phase 14 added the incident dashboard alongside this
        one. What this guards is that *this* phase's surface has not grown, not
        that no other dashboard may exist.
        """
        found = {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/changes")
        }
        assert found == set(ALL_CHANGE_ENDPOINTS)


class TestTimeContract:
    """One contract, reused. Not a second date schema."""

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_each_takes_from_to_and_timezone(self, app: FastAPI, endpoint: str) -> None:
        names = {
            parameter["name"]
            for parameter in app.openapi()["paths"][endpoint]["get"].get("parameters", [])
        }
        assert {"from", "to", "timezone"} <= names

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_a_reversed_range_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        response = healthy_client.get(
            endpoint,
            params={**VALID, "from": VALID["to"], "to": VALID["from"]},
        )
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_a_naive_timestamp_is_rejected(self, healthy_client: TestClient, endpoint: str) -> None:
        response = healthy_client.get(endpoint, params={**VALID, "from": "2026-08-01T00:00:00"})
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_an_unknown_timezone_is_rejected(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        response = healthy_client.get(endpoint, params={**VALID, "timezone": "Mars/Olympus"})
        assert response.status_code == 422

    @pytest.mark.parametrize("endpoint", ENDPOINTS)
    def test_missing_parameters_are_rejected(
        self, healthy_client: TestClient, endpoint: str
    ) -> None:
        assert healthy_client.get(endpoint).status_code == 422

    def test_the_endpoints_use_the_shared_dependency(self) -> None:
        """The signature, not just the behaviour.

        A second date-parsing implementation that happened to validate the
        same way would still be a second contract to keep in step.
        """
        from typing import get_args, get_type_hints

        from app.api.routes import analytics
        from app.schemas.time_range import TimeRange

        for handler in (
            analytics.read_summary,
            analytics.read_by_team,
            analytics.read_by_type,
            analytics.read_volume,
            analytics.read_trend,
            analytics.read_longest_delayed,
        ):
            # `from __future__ import annotations` makes every annotation a
            # string, so reading `__annotations__` directly compares against
            # the text "TimeRangeDep" and can never match the class.
            hint = get_type_hints(handler, include_extras=True)["window"]
            assert get_args(hint)[0] is TimeRange


class TestResponsesAreAggregates:
    """The browser is never sent rows to add up."""

    @pytest.mark.parametrize(
        "model",
        [SummaryResponse, TeamMetricsResponse, TypeCountsResponse, VolumeResponse, TrendResponse],
    )
    def test_no_metric_response_carries_source_records(self, model: type) -> None:
        assert "activities" not in model.model_fields
        assert "records" not in model.model_fields
        assert "rows" not in model.model_fields

    def test_only_the_bounded_list_returns_records(self) -> None:
        """And it is a list by definition, capped so it stays one."""
        assert "activities" in LongestDelayedResponse.model_fields
        assert change_activity.MAX_ACTIVITY_LIMIT <= 50

    def test_the_record_limit_is_enforced_by_the_schema(self, app: FastAPI) -> None:
        parameters = app.openapi()["paths"][f"{PREFIX}/longest-delayed"]["get"]["parameters"]
        limit = next(p for p in parameters if p["name"] == "limit")
        assert limit["schema"]["maximum"] == change_activity.MAX_ACTIVITY_LIMIT

    def test_an_average_carries_its_contributing_count(self) -> None:
        """Otherwise a figure resting on two of forty records reads as solid."""
        from app.schemas.analytics import MetricAverage

        assert {"average", "unit", "qualifying_count", "contributing_count"} == set(
            MetricAverage.model_fields
        )

    def test_an_average_is_nullable(self) -> None:
        """A missing measurement is not a measurement of zero."""
        from app.schemas.analytics import MetricAverage

        assert (
            MetricAverage(unit="percent", qualifying_count=3, contributing_count=0).average is None
        )


class TestSemanticsAreDeclared:
    def test_each_response_states_the_axis_it_used(self) -> None:
        """Two panels filter on different timestamps by design.

        A response that did not say which would be impossible to reconcile
        with the one beside it.
        """
        assert TeamMetricsResponse.model_fields["axis_field"].default == "db_actual_end_date"
        assert TypeCountsResponse.model_fields["axis_field"].default == "start_date"
        assert VolumeResponse.model_fields["axis_field"].default == "start_date"
        assert TrendResponse.model_fields["axis_field"].default == "start_date"

    def test_the_two_axes_are_different(self) -> None:
        assert change_activity.EXECUTION_AXIS is not change_activity.PLANNED_AXIS

    def test_no_field_calls_unused_percent_utilisation(self) -> None:
        """`db_actual_unused_percents` is the share NOT used.

        Phase 11 shipped that inversion as CV-11-010. 20 % unused describes a
        change that used 80 % of its window.
        """
        for model in (SummaryResponse, TeamMetricsResponse):
            for name in model.model_fields:
                assert "utilis" not in name.lower()
                assert "utiliz" not in name.lower()


class TestNoAiOnThisPage:
    """The deterministic boundary, stated as package dependencies.

    Every number on this page is computed by PostgreSQL from columns Phase 06
    and Phase 07 already settled. The failure this guards is not a model being
    called outright - nobody would write that - but analytics quietly acquiring
    a dependency on the retrieval stack and drifting into "close enough"
    answers that no longer reconcile with the database.
    """

    @pytest.mark.parametrize("path", ANALYTICS_RUNTIME)
    def test_no_ai_module_is_imported(self, path: str) -> None:
        """No import from any AI, assistant, search/RAG or classification package.

        Guards the gap the reviewer found: an earlier version rejected only
        `app.services.ai`, so `app.services.search.repository` - the Phase 10
        retrieval stack - would have passed while breaking the same boundary.
        Whole packages are named, because a dependency on any part of them is
        the defect regardless of what is imported.
        """
        for module in imported_modules(path):
            for package in FORBIDDEN_PACKAGES:
                assert module != package and not module.startswith(f"{package}."), (
                    f"{path} imports {module}, which belongs to {package}"
                )

    @pytest.mark.parametrize("path", ANALYTICS_RUNTIME)
    def test_no_model_machinery_is_imported_under_any_name(self, path: str) -> None:
        """The same boundary, held if those packages are ever moved or renamed.

        Matched on dotted path *segments*, so `app.services.ai.embedding_types`
        fails while a local variable called `gateway_total` or a standard
        library module never does. A guard that cries wolf gets deleted.
        """
        for module in imported_modules(path):
            segments = {segment.lower() for segment in module.split(".")}
            offending = segments & set(FORBIDDEN_SEGMENTS)
            assert not offending, f"{path} imports {module} ({sorted(offending)})"

    def test_no_classification_module_is_imported(self) -> None:
        """The dashboard consumes the accepted classification, never produces it.

        Bound to the real Phase 07 runtime package rather than to the substring
        "classif", which would also reject the `change_type_values` lookup this
        page legitimately reads for Hebrew labels.
        """
        for path in ANALYTICS_RUNTIME:
            for module in imported_modules(path):
                assert not module.startswith("app.services.change_classification"), (
                    f"{path} imports {module}"
                )

    def test_no_classification_is_triggered(self) -> None:
        """Rendering a page must not mutate derived state."""
        source = pathlib.Path("app/services/analytics/change_activity.py").read_text(
            encoding="utf-8"
        )
        for forbidden in ("classify", "accept_classification", "ClassificationService"):
            assert forbidden not in source

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_queries_an_ai_owned_table(self, endpoint: str) -> None:
        """Import guards can be bypassed by raw SQL; this reads the SQL.

        Phase 10 and Phase 11 own their own persistence. An analytics statement
        touching it would be reaching into the retrieval or assistant stack
        without importing a line of either - `session.execute(text("SELECT
        count(*) FROM ai_messages"))` passes every import check and is a
        perfectly valid read-only statement.

        Matched on word boundaries against the model-derived set, so this
        covers all six owned tables and keeps covering them if one is renamed.
        """
        for sql in statements_for(endpoint):
            lowered = sql.lower()
            for table in sorted(AI_OWNED_TABLES):
                assert not re.search(rf"\b{re.escape(table)}\b", lowered), (
                    f"{endpoint} queries {table}, which Phase 10/11 owns"
                )

    def test_the_owned_table_set_is_the_whole_phase_10_and_11_surface(self) -> None:
        """The guard cannot quietly fall behind the models it protects.

        A new table added to either module - a second chunk table, a message
        feedback table - would otherwise be unguarded until someone noticed.
        This fails the moment that happens, which is the only reliable way a
        denylist stays complete.
        """
        from app.models import assistant, search

        declared = _tables_defined_in(search) | _tables_defined_in(assistant)
        assert declared == set(AI_OWNED_TABLES), (
            "Phase 10/11 model modules declare tables the analytics guard does "
            f"not cover: {sorted(declared - set(AI_OWNED_TABLES))}"
        )

    def test_the_authoritative_source_tables_stay_permitted(self) -> None:
        """This guard is about separation, not about forbidding reads.

        Phase 03/06/07 tables are exactly what the dashboard is supposed to
        aggregate, and a guard that crept into rejecting them would have to be
        switched off.
        """
        for table in ("change_request", "teams", "change_type_values"):
            assert table not in AI_OWNED_TABLES

        used = " ".join(
            sql.lower() for endpoint in SERVICE_CALLS for sql in statements_for(endpoint)
        )
        assert "change_request" in used, "the dashboard must read the mirror table"

    def test_the_dashboard_reads_the_accepted_column_directly(self) -> None:
        """Type grouping is `change_request.db_change_type`, in the real SQL.

        The reviewer's objection to the reconstructed version was exact: it
        proved the token appeared *somewhere* in the file, which a query
        grouping by a classification-history column would also satisfy. This
        compiles the statements the service actually builds and reads their
        GROUP BY clause.

        Only an accepted Phase 07 classification writes `db_change_type` - a
        below-threshold attempt is recorded but never promoted - so joining the
        attempt table or re-applying a confidence threshold here would either
        duplicate that rule or contradict it.
        """
        for endpoint in ("by-type", "trend"):
            grouped = [
                match.group(1)
                for sql in statements_for(endpoint)
                for match in [re.search(r"GROUP BY (.+?)(?:\s+ORDER BY|\s+LIMIT|$)", sql, re.S)]
                if match
            ]
            assert grouped, f"{endpoint} issues no grouped statement"
            assert any("change_request.db_change_type" in clause for clause in grouped), (
                f"{endpoint} does not group by change_request.db_change_type: {grouped}"
            )

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_consults_classification_history(self, endpoint: str) -> None:
        """No attempt table, no history table, no confidence predicate.

        `change_type_values` is deliberately permitted: it is the Hebrew label
        lookup, and reading it is correct.
        """
        for sql in statements_for(endpoint):
            lowered = sql.lower()
            for table in CLASSIFICATION_TABLES:
                assert table not in lowered, f"{endpoint} reads {table}"
            assert "confidence" not in lowered, f"{endpoint} filters on confidence"


class TestNoServiceNowWrite:
    """Read-only, proved from the statements rather than from the HTTP verb."""

    def test_the_service_only_reads(self) -> None:
        source = pathlib.Path("app/services/analytics/change_activity.py").read_text(
            encoding="utf-8"
        )
        for forbidden in ("session.add", "session.merge", "session.delete", "session.commit"):
            assert forbidden not in source

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_the_service_performs_no_write(self, endpoint: str) -> None:
        """Every statement an endpoint issues is a SELECT.

        The reconstructed version only checked that the routes were GET, which
        proves nothing about the database: a GET handler can issue
        `session.execute(text("DELETE FROM change_request"))` and remain a
        perfectly valid GET. This captures what the service actually sends.
        """
        for sql in statements_for(endpoint):
            first = sql.strip().split(None, 1)[0].upper()
            assert first == "SELECT", f"{endpoint} issues a {first} statement"

    @pytest.mark.parametrize("endpoint", sorted(SERVICE_CALLS))
    def test_no_endpoint_emits_a_write_or_schema_verb(self, endpoint: str) -> None:
        """Named verbs, so a write buried in a CTE or subquery is still caught."""
        forbidden = ("INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "CREATE", "ALTER", "DROP")
        for sql in statements_for(endpoint):
            words = set(re.findall(r"[A-Z]+", sql.upper()))
            offending = words & set(forbidden)
            assert not offending, f"{endpoint} statement contains {sorted(offending)}"

    def test_the_routes_are_get_only(self, app: FastAPI) -> None:
        """The published surface, as a second and weaker line of defence."""
        for path, operations in app.openapi()["paths"].items():
            if path.startswith("/api/analytics"):
                assert set(operations) == {"get"}, f"{path} exposes {sorted(operations)}"

    def test_the_service_builds_only_select_statements(self) -> None:
        tree = ast.parse(
            pathlib.Path("app/services/analytics/change_activity.py").read_text(encoding="utf-8")
        )
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        for mutation in ("insert", "update", "delete"):
            assert mutation not in called


class TestTeamMappingIsFourStated:
    """A team label carries how much it can be trusted."""

    @staticmethod
    def _models() -> dict[str, type]:
        from app.schemas import analytics

        return {
            "TeamBucket": analytics.TeamBucket,
            "VolumeBucket": analytics.VolumeBucket,
            "DelayedActivity": analytics.DelayedActivity,
        }

    def test_every_team_carrying_model_reports_a_mapping_status(self) -> None:
        for name, model in self._models().items():
            assert "mapping_status" in model.model_fields, f"{name} lost mapping_status"

    def test_no_team_model_still_exposes_a_bare_mapped_boolean(self) -> None:
        """The boolean is the defect, not merely an older spelling.

        `mapped: false` cannot distinguish "no local team maps this group" from
        "two teams claim it and we cannot say which" - and those need different
        actions from whoever maintains the mapping.
        """
        for name, model in self._models().items():
            assert "mapped" not in model.model_fields, f"{name} still exposes mapped"

    def test_the_four_states_are_exactly_the_documented_ones(self) -> None:
        from typing import get_args

        from app.schemas.analytics import MappingStatus

        assert set(get_args(MappingStatus)) == {"mapped", "unmapped", "ambiguous", "none"}

    def test_the_service_and_the_schema_agree_on_the_state_names(self) -> None:
        from typing import get_args

        from app.schemas.analytics import MappingStatus

        service_states = {
            change_activity.MAPPING_MAPPED,
            change_activity.MAPPING_UNMAPPED,
            change_activity.MAPPING_AMBIGUOUS,
            change_activity.MAPPING_NONE,
        }
        assert service_states == set(get_args(MappingStatus))


class TestNoRangeScopedExclusionCount:
    """A window cannot exclude a record that has no position in time."""

    def test_no_response_model_carries_an_excluded_missing_axis_field(self) -> None:
        from app.schemas import analytics

        responses = [
            analytics.SummaryResponse,
            analytics.TeamMetricsResponse,
            analytics.TypeCountsResponse,
            analytics.VolumeResponse,
            analytics.TrendResponse,
            analytics.LongestDelayedResponse,
        ]
        for model in responses:
            offenders = [field for field in model.model_fields if "excluded" in field]
            assert not offenders, f"{model.__name__} still reports {offenders}"

    def test_coverage_is_still_reported_where_it_is_actually_true(self) -> None:
        """Removing the false claim must not remove the true one.

        Per-metric coverage is range-scoped and correct: these counts describe
        the selected population, and they do move when the range moves.
        """
        from app.schemas.analytics import MetricAverage

        assert "qualifying_count" in MetricAverage.model_fields
        assert "contributing_count" in MetricAverage.model_fields


class DocumentationFiles:
    """The binding documents, read from disk relative to this test file.

    Resolved from `__file__` rather than the working directory: a check that
    silently passes because it could not find the file it was meant to read is
    worse than no check at all.
    """

    ROOT = pathlib.Path(__file__).resolve().parents[3]

    @classmethod
    def _read(cls, relative: str) -> str:
        path = cls.ROOT / relative
        assert path.is_file(), f"{path} not found"
        return path.read_text(encoding="utf-8")

    @classmethod
    def phases(cls) -> str:
        return cls._read("docs/PHASES.md")

    @classmethod
    def contract(cls) -> str:
        return cls._read("docs/phases/13/PHASE_13_IMPLEMENTATION.md")

    @classmethod
    def spec(cls) -> str:
        return cls._read("docs/PROJECT_SPEC.md")

    @classmethod
    def live_status_block(cls) -> str:
        """The top-level current-state declaration in PHASES.md.

        This is the block a reader trusts for "where is the project right
        now", and it is the one that went stale while the Phase 13 section
        farther down was correct. A document can contradict itself, and only
        the live block is load-bearing.
        """
        text = cls.phases()
        start = text.index("## Current implementation status")
        return text[start : text.index("###", start)]

    @classmethod
    def contract_header(cls) -> str:
        """Everything above the contract document's first horizontal rule."""
        text = cls.contract()
        return text[: text.index("\n---")]

    @classmethod
    def contract_status(cls) -> str:
        text = cls.contract()
        start = text.index("## 1. Status")
        return text[start : text.index("## 2.", start)]


#: Phrasings that assert Phase 13 was never built. Any of these in a live
#: block, attached to Phase 13, is the exact regression this catches.
NOT_STARTED_MARKERS = (
    "not started",
    "next implementation phase",
    "ready to implement",
    "ready to start",
    "planning only",
    "no phase 13 code",
    "planned -",
    "planned —",
)


def _sentences(text: str) -> list[str]:
    """Sentences, with markdown hard-wrapping undone first.

    These documents wrap at about 80 columns, so splitting on newlines cuts
    sentences in half - and half a sentence can lose the "No" that made it a
    denial, or lose the claim that made it false. Lines are rejoined within
    each block (paragraph, bullet, table row) before splitting, so wrapping
    stops mattering while genuinely separate statements stay separate.
    """
    blocks = re.split(r"\n\s*\n|\n(?=\s*[-*|])", text)
    sentences: list[str] = []
    for block in blocks:
        joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
        sentences.extend(part for part in re.split(r"(?<=[.!?])\s+", joined) if part.strip())
    return sentences


def _declares(block: str, phase: int, status: str) -> bool:
    """Whether one sentence ties this phase number to this status.

    Anchored on the phase number and bounded to a single sentence, so a claim
    about one phase can never be satisfied by wording that belongs to another.

    That is not hypothetical. The guard this replaced asserted Phase 14 had not
    started by looking for the bare words "not started" anywhere in the block.
    When Phase 14 closed, the assertion became false and the test kept passing
    anyway - the new Phase 15 entry supplied the words. A phase claim has to be
    matched to its phase, or it is not evidence about that phase at all.
    """
    pattern = re.compile(rf"phase {phase}\b[^.]{{0,120}}?\b{status}\b", re.IGNORECASE)
    return any(pattern.search(sentence) for sentence in _sentences(block))


def _phase_entry(block: str, phase: int) -> str:
    """One phase's whole entry in the live status block.

    From the top-level bullet naming the phase up to the next top-level bullet,
    so the nested detail lines are included. Sentence-level matching is not
    enough here: a sub-bullet reading "The planning package has not yet been
    independently reviewed" never repeats the phase number, so a guard that
    only collected sentences containing "Phase 15" would not see the very claim
    it exists to catch.

    Bounded at the next top-level bullet, so it can never read a neighbouring
    phase's text - which is what keeps a Phase 15 assertion from being
    satisfied by Phase 14's or Phase 16's wording.
    """
    lines = block.splitlines()
    marker = re.compile(rf"^- \*\*Phase {phase}\b", re.IGNORECASE)
    collected: list[str] = []
    for line in lines:
        if collected:
            # A new top-level bullet ends this entry; indented lines continue it.
            if line.startswith("- "):
                break
            collected.append(line)
        elif marker.match(line):
            collected.append(line)
    return " ".join(part.strip() for part in collected)


def _phase_13_claims(block: str) -> list[str]:
    """Every sentence in a live block that makes a claim about Phase 13.

    A sentence is kept whenever it mentions Phase 13 - **including** when it
    also mentions Phase 14. Two earlier versions of this helper got that wrong:
    the first excluded whole lines mentioning Phase 14, the second excluded
    such sentences, and both left the same hole. "Phase 13 implementation has
    not started, while Phase 14 has not started" is one sentence naming both,
    and it is precisely the false claim this is here to catch.

    Sentences that mention only Phase 14 are simply not Phase 13 claims, so
    they never reach the caller and "Phase 14 has not started" stays sayable.
    """
    return [sentence for sentence in _sentences(block) if "phase 13" in sentence.lower()]


class TestLifecycleDocumentationIsTruthful:
    """Live status declarations must agree with what exists.

    Phase 13 shipped while three separate documents still described it as
    unstarted planning. Each was individually plausible - a header nobody
    re-read, a status section written before implementation, a summary bullet
    left over from the previous phase - and together they made the
    documentation say the opposite of the repository.
    """

    def test_the_live_status_block_does_not_call_phase_13_unstarted(self) -> None:
        for line in _phase_13_claims(DocumentationFiles.live_status_block()):
            lowered = line.lower()
            for marker in NOT_STARTED_MARKERS:
                assert marker not in lowered, f"stale live claim in PHASES.md: {line.strip()!r}"

    def test_the_live_status_block_states_phase_13_is_final(self) -> None:
        block = DocumentationFiles.live_status_block().lower()
        assert "phase 13" in block
        assert "phases 01–16 are completed and final" in block, (
            "the live status block does not declare Phase 13 FINAL"
        )
        # Scoped to Phase 13's own entry. Read over the whole block this
        # asserted that *no* phase may be described as non-final, which is a
        # claim about Phase 13 only by accident - and it blocked Phase 15 from
        # declaring the truth about itself.
        thirteen = _phase_entry(DocumentationFiles.live_status_block(), 13).lower()
        assert "not final" not in thirteen, "the Phase 13 entry still hedges on Phase 13"

    def test_the_live_status_block_states_phase_14_is_final(self) -> None:
        """Phase 14 closed, and the live block must say so about Phase 14.

        This replaces a guard that asserted Phase 14 had *not* started. That
        claim outlived its phase, and then kept passing for the wrong reason:
        it searched the whole block for the bare words "not started", which the
        Phase 15 entry supplies. It would have gone on passing however Phase 14
        was described.
        """
        block = DocumentationFiles.live_status_block()
        assert _declares(block, 14, "final"), (
            "the live status block does not declare Phase 14 FINAL"
        )
        for marker in NOT_STARTED_MARKERS:
            assert not _declares(block, 14, re.escape(marker)), (
                f"the live status block still calls Phase 14 {marker!r}"
            )

    def test_the_live_status_block_states_phase_15_planning_was_accepted(self) -> None:
        """Phase 15's plan was independently reviewed and accepted.

        Asserted on the Phase 15 sentences only. A previous version of this
        guard checked merely that Phase 15 was not called FINAL, which every
        unstarted and every abandoned phase also satisfies - it could not tell
        the actual state apart from three others.
        """
        entry = _phase_entry(DocumentationFiles.live_status_block(), 15).lower()
        assert entry, "the live status block has no Phase 15 entry"
        assert "accepted" in entry, (
            "the Phase 15 entry does not say its plan was independently accepted"
        )
        # The positive claim is not enough on its own: a contradicting sentence
        # can sit beside it and the entry would still contain "accepted".
        for stale in ("not yet been independently reviewed", "not yet ready to implement"):
            assert stale not in entry, f"the Phase 15 entry still says {stale!r}"

    def test_the_live_status_block_states_phase_15_implementation_is_complete(self) -> None:
        """The implementation exists and is finished, not merely under way.

        This replaces a guard that asserted the implementation was "in
        progress". That was true when written and stopped being true when the
        implementation was completed and committed - and worse, it would now
        pass on the *closure* verification being in progress, which is a
        different fact about a different activity. A guard satisfied by wording
        it was not written to check is exactly the false positive this suite
        keeps having to remove.

        The negative half stays: an entry still saying the implementation has
        not started would be describing a repository that no longer exists.
        """
        block = DocumentationFiles.live_status_block()
        entry = _phase_entry(block, 15).lower()
        assert "implemented" in entry or "implementation complete" in entry, (
            "the Phase 15 entry does not say its implementation is complete"
        )
        for stale in ("has not started", "not yet started", "implementation is in progress"):
            assert stale not in entry, f"the Phase 15 entry still says {stale!r}"
        assert not _declares(block, 15, "not started"), (
            "the live status block still says Phase 15 has not started"
        )

    def test_the_live_status_block_states_phase_15_implementation_review_passed(self) -> None:
        """The implementation's own review passed - a separate fact from the
        plan's review, and from the phase being closed.

        Asserted independently because the three can come apart: a plan can be
        accepted while its implementation is still unreviewed, and an
        implementation can pass review while the phase stays open. Merging them
        into one substring check would let any of the three stand in for the
        others.
        """
        entry = _phase_entry(DocumentationFiles.live_status_block(), 15).lower()
        assert "reviewed" in entry, (
            "the Phase 15 entry does not say its implementation was reviewed"
        )
        for stale in (
            "has not yet been reviewed",
            "not yet been independently reviewed",
            "awaiting independent",
        ):
            assert stale not in entry, f"the Phase 15 entry still says {stale!r}"

    def test_the_live_status_block_records_the_phase_15_implementation_commit(self) -> None:
        """The implementation is committed and pushed, and the entry says which.

        The commit hash is the part worth pinning: "committed" without a
        reference is a claim nobody can check, and the lifecycle block is the
        one place a reader looks to find out what shipped.
        """
        entry = _phase_entry(DocumentationFiles.live_status_block(), 15).lower()
        assert "committed" in entry, "the Phase 15 entry does not say it is committed"
        assert "5b40bed" in entry, (
            "the Phase 15 entry does not record the implementation commit hash"
        )

    def test_the_live_status_block_states_phase_15_closure_verification_passed(self) -> None:
        """Closure verification passed - the fact that authorises FINAL.

        Its own assertion because it is its own fact, and the last one to
        become true. An entry could carry an accepted plan, a complete
        implementation and a recorded commit while closure was still running;
        that state existed in this repository and was correct at the time.
        """
        entry = _phase_entry(DocumentationFiles.live_status_block(), 15).lower()
        assert "closure verification passed" in entry, (
            "the Phase 15 entry does not say closure verification passed"
        )
        for stale in (
            "closure verification is in progress",
            "closure verification is pending",
            "what remains is closure verification",
        ):
            assert stale not in entry, f"the Phase 15 entry still says {stale!r}"

    def test_the_live_status_block_states_phase_15_is_final(self) -> None:
        """The Phase 15 entry declares the phase FINAL, in those words.

        This replaces the pre-closure guard that required NOT FINAL. That claim
        was true and worth protecting right up to the closure commit, and moving
        it is the point rather than an inconvenience: a lifecycle guard asserts
        what is true of the phase it names, and moves when the phase moves.

        **Positive, not merely the absence of a denial.** Asserting only that
        "not final" is gone would also be satisfied by an entry that said
        nothing about final status at all - which is how a phase ends up
        treated as closed without anyone recording that it was closed.
        """
        entry = _phase_entry(DocumentationFiles.live_status_block(), 15).lower()
        assert entry, "the live status block has no Phase 15 entry"
        assert re.search(r"\bis final\b", entry), (
            "the Phase 15 entry does not declare the phase FINAL"
        )
        # The contradiction check, in the direction that now matters.
        assert "not final" not in entry, "the Phase 15 entry still says the phase is NOT FINAL"

    def test_the_live_status_block_states_phase_16_is_final(self) -> None:
        """Phase 16 closed, and the block must say so about Phase 16.

        This replaces a guard that asserted Phase 16 was "implemented on
        feature branch" and explicitly *not* FINAL. That was true while the
        Phase 16.1 stabilization branch was open and stopped being true when it
        was accepted at `303244f` - the same way the Phase 14 guard before it
        outlived its phase.

        Separate from every Phase 15 claim on purpose: the two are independent
        facts, and proving one with the other's wording is what went wrong
        before. Both halves are still asserted - the positive claim, so an
        entry that simply stopped mentioning the phase would fail, and the
        negative one, so a closed phase cannot be recorded as unstarted.
        """
        block = DocumentationFiles.live_status_block()
        assert _declares(block, 16, "final"), (
            "the live status block does not declare Phase 16 FINAL"
        )
        for marker in NOT_STARTED_MARKERS:
            assert not _declares(block, 16, re.escape(marker)), (
                f"the live status block still calls Phase 16 {marker!r}"
            )

    def test_the_earlier_phases_are_still_declared_final(self) -> None:
        """Closing a phase must not disturb the phases behind it.

        The range moves forward as each one closes - 01-15 while Phase 16 was
        still on its branch, 01-16 now that it is FINAL for product execution.
        What is pinned is that the closed phases are still *declared* closed,
        not the particular number.
        """
        assert "Phases 01–16 are completed and FINAL" in DocumentationFiles.live_status_block()

    def test_the_contract_header_is_not_a_planning_header(self) -> None:
        header = DocumentationFiles.contract_header().lower()
        for marker in ("ready to implement", "ready to start", "planned —", "planned -"):
            assert marker not in header, f"contract header still says {marker!r}"

    def test_the_contract_header_states_the_real_lifecycle(self) -> None:
        header = DocumentationFiles.contract_header().lower()
        assert "final" in header
        assert "not final" not in header, "the contract header still hedges"
        assert "cv-13-001" in header, "the header does not record the accepted findings"

    def test_the_contract_status_section_does_not_deny_the_code_exists(self) -> None:
        section = DocumentationFiles.contract_status().lower()
        for marker in ("planning only", "no phase 13 code exists"):
            assert marker not in section, f"section 1 still claims {marker!r}"

    def test_the_contract_status_section_states_the_real_lifecycle(self) -> None:
        section = DocumentationFiles.contract_status().lower()
        assert "phase 13 is final" in section
        assert "96fccd5" in section, "section 1 does not record the implementation commit"
        # The chronology stays on the record. A finding that was real is worth
        # more as history than a document that looks like it never went wrong.
        for finding in ("cv-13-009", "cv-13-011", "cv-13-012"):
            assert finding in section, f"section 1 no longer records {finding}"

    def test_no_document_still_hedges_on_phase_13(self) -> None:
        """The inverse of the gate this once held.

        Until acceptance, every "Phase 13 ... FINAL" had to be negated. Now the
        opposite: none of them may be. The matcher is unchanged and still
        directional, so "Its **final** independent acceptance returned READY FOR
        PHASE 13" - a Phase 12 sentence where "final" is an adjective - is not
        read as a Phase 13 status claim.
        """
        claim = re.compile(r"phase 13\b[^.]{0,60}?\bfinal\b", re.IGNORECASE)
        for name, text in (
            ("PHASES.md", DocumentationFiles.phases()),
            ("PHASE_13_IMPLEMENTATION.md", DocumentationFiles.contract()),
        ):
            for match in claim.finditer(text):
                span = match.group(0).lower()
                assert "not final" not in span, (
                    f"{name} still says Phase 13 is not final: {match.group(0).strip()!r}"
                )


class TestMappingContractDocumentation:
    """`mapped` is a claim about a label, and the docs must say so.

    The schema permits several active `teams` rows to carry one
    `servicenow_group_sys_id`, and the model defines no canonical row. So
    documenting `mapped` as "exactly one active local team" describes a
    guarantee the database does not make, and hides the accepted behaviour
    that identical-name duplicates resolve to their shared name.
    """

    @staticmethod
    def _section() -> str:
        text = DocumentationFiles.spec()
        start = text.index("### 10.3 Grouping identity")
        return text[start : text.index("### 10.3a", start)]

    def test_mapped_is_not_defined_as_a_unique_team_row(self) -> None:
        assert "exactly one active local team" not in self._section().lower(), (
            "`mapped` is documented as unique row identity, which the schema does "
            "not guarantee and the resolver does not claim"
        )

    def test_mapped_is_defined_as_unambiguous_display_attribution(self) -> None:
        assert "unambiguous display name" in self._section().lower()

    def test_identical_duplicate_names_are_documented_as_mapped(self) -> None:
        """Case C: several active rows, same name - the accepted collapse."""
        section = self._section().lower()
        assert "same name" in section or "identical" in section
        assert "shared name" in section

    def test_conflicting_names_are_documented_as_ambiguous(self) -> None:
        """Case B: several active rows, differing names - no name shown."""
        section = self._section().lower()
        assert "differing" in section
        assert "ambiguous" in section

    def test_the_absence_of_canonical_row_selection_is_documented(self) -> None:
        section = self._section().lower()
        assert "no lowest" in section or "no canonical-row selection" in section

    def test_no_affirmative_canonical_selection_rule_is_documented(self) -> None:
        """A denial and a rule can both be present, and only one can be true.

        The accepted text says no canonical row is chosen. Nothing stopped a
        later edit from adding "choose the lowest teams.id when multiple
        mappings exist" further down, leaving the section asserting both - and
        a reader would reasonably follow the affirmative instruction.

        So each sentence that talks about picking a row by rank has to be a
        denial. Sentence-scoped rather than section-scoped, because the section
        as a whole legitimately contains these words.
        """
        triggers = ("lowest", "smallest", "minimum", "canonical", "first row")
        rank_words = ("teams.id", "team row", "row", "id")
        denials = ("no ", "not ", "never", "rather than", "without", "cannot", "rejected")

        for sentence in _sentences(self._section()):
            lowered = sentence.lower()
            if not any(trigger in lowered for trigger in triggers):
                continue
            if not any(word in lowered for word in rank_words):
                continue
            assert any(denial in lowered for denial in denials), (
                "the mapping section states an affirmative canonical-row rule, "
                f"contradicting its own denial: {sentence.strip()!r}"
            )

    def test_the_documented_states_match_the_runtime_states(self) -> None:
        """Derived from the code, so the table cannot drift from the schema."""
        from typing import get_args

        from app.schemas.analytics import MappingStatus

        section = self._section()
        for state in get_args(MappingStatus):
            assert f"`{state}`" in section, f"state {state!r} is undocumented"

    def test_the_runtime_state_names_are_the_ones_documented(self) -> None:
        """Pins the behaviour the prose now describes.

        Without this, restoring "exactly one active local team" to the spec
        could be defended as documenting a changed resolver. It would not be:
        the resolver still distinguishes mapped from ambiguous, and this
        asserts that independently of any prose.
        """
        assert (
            change_activity.MAPPING_MAPPED,
            change_activity.MAPPING_UNMAPPED,
            change_activity.MAPPING_AMBIGUOUS,
            change_activity.MAPPING_NONE,
        ) == ("mapped", "unmapped", "ambiguous", "none")


class TestDocumentationMatchesTheRoutes:
    """The endpoint list in the docs is derived from the app, not from memory.

    An endpoint that exists but is undocumented is how `/volume` came to be
    missing from the phase documentation while shipping. Deriving the check
    from the router means the docs cannot silently fall behind the code.
    """

    @staticmethod
    def _analytics_paths(app: FastAPI) -> set[str]:
        # The OpenAPI schema, not `app.routes`: an included router stays lazy
        # in this FastAPI version, and the schema is the published surface
        # anyway - which is what the docs are supposed to describe.
        # Scoped to this dashboard: Phase 14 documents its own endpoints in
        # its own section, and this check is about Phase 13's.
        return {
            path for path in app.openapi()["paths"] if path.startswith("/api/analytics/changes")
        }

    @staticmethod
    def _phases_text() -> str:
        return DocumentationFiles.phases()

    def test_every_change_endpoint_exists(self, app: FastAPI) -> None:
        paths = self._analytics_paths(app)
        assert paths == set(ALL_CHANGE_ENDPOINTS)

    def test_the_completed_only_endpoints_declare_their_filter(self, app: FastAPI) -> None:
        """The restriction is part of the API contract, not a UI convention.

        A consumer reading the schema can see that these five return completed
        activities only; one reading a comment in the frontend could not.
        """
        schemas = app.openapi()["components"]["schemas"]
        for name in ("CompletedTeamAverages", "TopActivitiesResponse", "TypesByTeamResponse"):
            properties = schemas[name]["properties"]
            assert "completed_only" in properties
            assert "completed_u_state" in properties

    def test_every_dashboard_endpoint_takes_an_optional_team(self, app: FastAPI) -> None:
        """Absent means every team. A required parameter would make "all
        teams" impossible to express."""
        paths = app.openapi()["paths"]
        for path in DASHBOARD_ENDPOINTS:
            if path.endswith("/teams"):
                continue  # the selector's own source; it lists every team
            if path.endswith(("/search-records", "/search-fields")):
                continue  # the page's whole list, found by words and conditions: no team here
            parameters = {
                parameter["name"]: parameter
                for parameter in paths[path]["get"].get("parameters", [])
            }
            assert "team" in parameters, path
            assert parameters["team"]["required"] is False, path

    def test_every_endpoint_is_documented(self, app: FastAPI) -> None:
        text = self._phases_text()
        for path in sorted(self._analytics_paths(app)):
            assert path in text, f"{path} is not documented in docs/PHASES.md"

    def test_volume_is_documented_as_a_separate_axis_b_endpoint(self) -> None:
        """`/volume` and `/by-team` are both per-team and are not duplicates.

        They answer different questions on different axes, and the reason has
        to survive in writing - otherwise the next reader merges them.
        """
        text = self._phases_text()
        assert "/api/analytics/changes/volume" in text
        assert "not merged" in text or "deliberately not merged" in text

    def test_the_phase_13_section_agrees_with_the_live_status_block(self) -> None:
        """A document may not contradict itself.

        The Phase 13 section was once correct while the summary block above it
        was stale, which is how that contradiction survived a review: whichever
        one a reader happened to open, it looked right. Both now declare the
        same FINAL state, and this holds them together.
        """
        text = self._phases_text()
        marker = text.index("# Phase 13 — Change Activity Statistics Dashboard")
        section = text[marker : marker + 900].lower()
        assert "**status:** final" in section
        assert "not final" not in section
        assert "96fccd5" in section, "the section does not record the implementation commit"
        for stale in ("ready to implement", "ready to start", "planned —", "planned -"):
            assert stale not in section
