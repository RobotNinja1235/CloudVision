"""The post-commit refresh hook on the ServiceNow sync path.

One property matters here and it is the phase's hardest constraint: the
authoritative mirror must never be able to fail because a derived index did.
The hook runs after the page transaction has committed, it swallows everything,
and nothing depends on it succeeding.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace

import pytest

from app.services.search.exceptions import (
    EmbeddingBackendError,
    IncompatibleGenerationError,
    NoActiveGenerationError,
)
from app.services.search.indexing import IndexCounters
from app.services.sync.servicenow_sync import ServiceNowSyncService

RESOLVED = SimpleNamespace(internal_name="change_request")


class Recorder:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, list[str]]] = []

    def refresh_targets(self, source_table: str, sys_ids: list[str]) -> IndexCounters:
        self.calls.append((source_table, sys_ids))
        if self.error is not None:
            raise self.error
        return IndexCounters(scanned=len(sys_ids), indexed=len(sys_ids))


def hook(service: object | None) -> ServiceNowSyncService:
    instance = ServiceNowSyncService.__new__(ServiceNowSyncService)
    instance._search_service = service  # type: ignore[attr-defined]
    return instance


class TestTheHookIsOptional:
    def test_no_service_configured_is_a_no_op(self) -> None:
        """The default. Synchronisation is fully correct without an index."""
        hook(None)._refresh_search_index(RESOLVED, ["a" * 32])

    def test_an_empty_page_calls_nothing(self) -> None:
        recorder = Recorder()
        hook(recorder)._refresh_search_index(RESOLVED, [])
        assert recorder.calls == []

    def test_a_committed_page_is_handed_to_the_index(self) -> None:
        recorder = Recorder()
        hook(recorder)._refresh_search_index(RESOLVED, ["a" * 32, "b" * 32])
        assert recorder.calls == [("change_request", ["a" * 32, "b" * 32])]


class TestTheMirrorSurvivesAnything:
    @pytest.mark.parametrize(
        "error",
        [
            EmbeddingBackendError("the backend is down"),
            NoActiveGenerationError("nothing is indexed yet"),
            IncompatibleGenerationError("the model changed"),
            RuntimeError("an unexpected defect"),
            KeyError("a bug in the indexer"),
        ],
        ids=lambda exc: type(exc).__name__,
    )
    def test_every_indexing_failure_is_swallowed(self, error: Exception) -> None:
        """The page is already committed; there is nothing to roll back to.

        Raising here would fail the table, hold its watermark back, and make
        ServiceNow freshness depend on the availability of an embedding model.
        """
        hook(Recorder(error))._refresh_search_index(RESOLVED, ["a" * 32])

    def test_no_active_generation_is_an_ordinary_state(self) -> None:
        """A deployment that has never built an index still synchronises."""
        recorder = Recorder(NoActiveGenerationError("no generation"))
        hook(recorder)._refresh_search_index(RESOLVED, ["a" * 32])
        assert recorder.calls  # it was attempted, and it was survived


class TestTheHookIsOutsideTheTransaction:
    def test_it_runs_after_the_page_commit(self) -> None:
        """Structural, because the ordering is the whole guarantee.

        Inside `_process_page`, the call to the index hook must appear after
        the session context that commits the mirror rows has closed. An
        embedding call inside that transaction would hold a database
        transaction open across a model call and let a slow backend roll back
        a perfectly good page.
        """
        source = inspect.getsource(ServiceNowSyncService._process_page)
        tree = ast.parse(inspect.cleandoc(source))
        function = tree.body[0]
        assert isinstance(function, ast.FunctionDef)

        with_indexes = [
            index for index, node in enumerate(function.body) if isinstance(node, ast.With)
        ]
        hook_indexes = [
            index
            for index, node in enumerate(function.body)
            if "_refresh_search_index" in ast.unparse(node)
        ]
        assert with_indexes and hook_indexes
        assert min(hook_indexes) > max(with_indexes)

    def test_the_indexer_opens_its_own_sessions(self) -> None:
        """It holds a factory, not a session.

        Borrowing the caller's session would put the whole pass into one
        transaction - which is exactly the coupling this phase exists to avoid.
        """
        from app.services.search.indexing import DocumentIndexer

        parameters = list(inspect.signature(DocumentIndexer.__init__).parameters)
        assert "session_factory" in parameters
        assert "session" not in parameters
