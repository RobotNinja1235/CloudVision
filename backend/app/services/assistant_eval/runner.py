"""Running a question through the real assistant and recording how it got there.

Nothing here reimplements the pipeline. A turn is answered by the same
:class:`AssistantService` the API uses, against the same database, embedding
backend and answering model. What the runner adds is *observation*: it wraps the
seams (planner, retrieval, gateway, embedding backend, outbound HTTP) so each turn
leaves a trace - the plan, what retrieval returned, the evidence package the model
saw, the prompts it received, how many model and embedding calls were made - and
so that any attempt to reach ServiceNow during a question is blocked and counted.

The wrappers never change a result. The one exception is the adversarial cases,
whose retrieval is replaced on purpose with a passage the case supplies, because
the content of a "retrieved" passage is the thing under test.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest import mock
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session, sessionmaker

from app.services.assistant import planner, retrieval_adapter
from app.services.assistant.plans import QuestionPlan
from app.services.assistant.service import AssistantService
from app.services.search.retrieval import SearchResult


class BlockedRequestError(RuntimeError):
    """A question tried to reach ServiceNow. It never may."""


@dataclass
class TurnTrace:
    """Everything observable about one turn."""

    question: str
    answer: str = ""
    route: str = ""
    status: str = ""
    insufficient: bool = False
    model: str | None = None
    timings: dict[str, int] = field(default_factory=dict)
    sources: list[dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0
    conversation_id: int = 0
    plan: dict[str, Any] = field(default_factory=dict)
    #: What retrieval returned to the pipeline; ``None`` when it did not run.
    retrieved: list[dict[str, Any]] | None = None
    retrieval_unavailable: str = ""
    records: list[dict[str, Any]] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    cited: list[str] = field(default_factory=list)
    gateway_calls: int = 0
    prompt_chars: list[int] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    embedding_calls: int = 0
    servicenow_requests: int = 0
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {key: value for key, value in self.__dict__.items() if key != "prompts"}


class _CountingBackend:
    """Delegates everything to the real embedding backend and counts the calls."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def embed(self, texts: Any) -> Any:
        self.calls += 1
        return self._inner.embed(texts)

    def embed_query(self, text: str) -> Any:
        self.calls += 1
        return self._inner.embed_query(text)


class _RecordingGateway:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.prompts: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def complete(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        return self._inner.complete(prompt)


def _plan_summary(plan: QuestionPlan) -> dict[str, Any]:
    request = plan.structured_request
    tables = list(plan.source_tables)
    if request is not None and request.table not in tables:
        tables.append(request.table)
    window = plan.time_range
    return {
        "route": str(plan.route),
        "technology": plan.technology_subject,
        "knowledge_keys": list(plan.knowledge_keys),
        "company_part": plan.company_part,
        "company_only": plan.company_only,
        "tables": tables,
        "operation": str(request.operation) if request else "",
        "services": list(plan.filters.services),
        "teams": list(plan.filters.teams),
        "states": list(plan.filters.states),
        "lifecycle": str(plan.filters.lifecycle) if plan.filters.lifecycle else "",
        "exact": [ref.number for ref in plan.exact_records if ref.number],
        "unresolved": list(plan.unresolved_records),
        "axis": str(window.axis) if window else "",
        "window": window.as_dict() if window else None,
        "semantic_query": plan.semantic_query,
        "clarification": plan.clarification_question,
    }


def _result_summary(result: SearchResult) -> dict[str, Any]:
    return {
        "kind": result.source_kind,
        "table": result.source_table,
        "identity": result.source_identity,
        "reference": result.source_reference,
        "chunk": result.chunk_index,
        "distance": round(result.distance, 5),
        "technology": (result.metadata or {}).get("technology"),
        "text": result.content,
    }


def _injected(items: tuple[dict[str, Any], ...]) -> list[SearchResult]:
    return [
        SearchResult(
            source_kind=item["kind"],
            source_table=item["table"],
            source_identity=item["identity"],
            source_reference=item.get("reference"),
            chunk_index=position,
            content=item["content"],
            distance=float(item.get("distance", 0.1)),
            metric="cosine",
            generation_id=0,
            document_id=0,
            metadata=dict(item.get("metadata", {})),
        )
        for position, item in enumerate(items)
    ]


class EvalRunner:
    """Answers questions with the production service and returns traces."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        gateway: Any,
        backend: Any,
        *,
        timezone: str,
        servicenow_url: str | None = None,
        top_k: int = retrieval_adapter.DEFAULT_TOP_K,
        context_turns: int = 6,
        default_recent_days: int = 30,
        prompt_budget_tokens: int | None = None,
        keep_prompts: bool = False,
    ) -> None:
        self._sessions = session_factory
        self._gateway = _RecordingGateway(gateway) if gateway is not None else None
        self._backend = _CountingBackend(backend) if backend is not None else None
        self._service = AssistantService(
            session_factory,
            self._gateway,  # type: ignore[arg-type]
            self._backend,  # type: ignore[arg-type]
            timezone=timezone,
            top_k=top_k,
            context_turns=context_turns,
            default_recent_days=default_recent_days,
            **({"prompt_budget_tokens": prompt_budget_tokens} if prompt_budget_tokens else {}),
        )
        self._servicenow_host = (urlparse(servicenow_url).hostname or "") if servicenow_url else ""
        self._keep_prompts = keep_prompts

    def raw_search(self, question: str, limit: int = 20) -> list[dict[str, Any]]:
        """Unfiltered vector search of the question text, independent of the planner.

        Measures what the embedding and the stored representation can do alone: if the
        relevant passage is here and missing from the pipeline's retrieval, the planner
        or the filters hid it; if it is missing here, the representation is the problem.
        """
        if self._backend is None:
            return []
        from app.services.search import retrieval

        results = retrieval.search(self._sessions, self._backend, question, limit=limit)
        return [_result_summary(item) for item in results]

    @contextmanager
    def _observing(
        self, capture: dict[str, Any], inject: tuple[dict[str, Any], ...]
    ) -> Iterator[None]:
        original_plan = planner.plan
        original_retrieve = retrieval_adapter.retrieve
        original_finish = AssistantService._finish
        original_send = httpx.Client.send
        host = self._servicenow_host

        def plan_spy(*args: Any, **kwargs: Any) -> QuestionPlan:
            plan = original_plan(*args, **kwargs)
            capture["first_plan"] = plan
            return plan

        def retrieve_spy(*args: Any, **kwargs: Any) -> Any:
            if inject:
                outcome = retrieval_adapter.RetrievalOutcome(results=_injected(inject))
            else:
                outcome = original_retrieve(*args, **kwargs)
            capture["retrieved"] = [_result_summary(item) for item in outcome.results]
            capture["retrieval_unavailable"] = outcome.unavailable_reason
            return outcome

        def finish_spy(service: Any, turn: Any, **kwargs: Any) -> Any:
            capture["final_plan"] = turn.plan
            capture["package"] = turn.package
            capture["cited"] = list(kwargs.get("cited", []))
            return original_finish(service, turn, **kwargs)

        def send_spy(client: httpx.Client, request: httpx.Request, **kwargs: Any) -> Any:
            if host and request.url.host == host:
                capture["servicenow"] = capture.get("servicenow", 0) + 1
                raise BlockedRequestError("a ServiceNow request was attempted during an AI turn")
            return original_send(client, request, **kwargs)

        with (
            mock.patch.object(planner, "plan", plan_spy),
            mock.patch.object(retrieval_adapter, "retrieve", retrieve_spy),
            mock.patch.object(AssistantService, "_finish", finish_spy),
            mock.patch.object(httpx.Client, "send", send_spy),
        ):
            yield

    def ask(
        self,
        question: str,
        *,
        conversation_id: int | None = None,
        inject: tuple[dict[str, Any], ...] = (),
    ) -> TurnTrace:
        capture: dict[str, Any] = {}
        calls_before = self._backend.calls if self._backend else 0
        prompts_before = len(self._gateway.prompts) if self._gateway else 0
        trace = TurnTrace(question=question)
        started = time.perf_counter()
        try:
            with self._observing(capture, inject):
                result = self._service.ask(question, conversation_id=conversation_id)
        except Exception as exc:  # noqa: BLE001 - a crashed turn is a result, not a reason to stop
            trace.error = f"{type(exc).__name__}: {exc}"[:300]
            trace.seconds = round(time.perf_counter() - started, 2)
            trace.servicenow_requests = capture.get("servicenow", 0)
            return trace
        trace.seconds = round(time.perf_counter() - started, 2)
        trace.answer = result.answer
        trace.route = result.route
        trace.status = result.status
        trace.insufficient = result.insufficient_evidence
        trace.model = result.model_name
        trace.timings = result.timings.as_dict()
        trace.sources = result.sources
        trace.conversation_id = result.conversation_id
        plan = capture.get("final_plan") or capture.get("first_plan")
        if plan is not None:
            trace.plan = _plan_summary(plan)
        trace.retrieved = capture.get("retrieved")
        trace.retrieval_unavailable = capture.get("retrieval_unavailable", "")
        package = capture.get("package")
        if package is not None:
            trace.records = [
                {
                    "id": record.evidence_id,
                    "type": record.evidence_type,
                    "kind": record.source_kind,
                    "table": record.source_table,
                    "identity": record.source_identity,
                    "reference": record.source_reference,
                    "text": " ".join(record.excerpts),
                    "technology": (record.metadata or {}).get("technology"),
                }
                for record in package.records
            ]
            trace.facts = [
                {
                    "id": fact.evidence_id,
                    "operation": str(fact.operation),
                    "table": fact.table,
                    "value": fact.value if isinstance(fact.value, int | str) else str(fact.value),
                    "count": fact.contributing_count,
                    "rows": [dict(row) for row in (fact.representative or [])][:50],
                }
                for fact in package.facts
            ]
        trace.cited = capture.get("cited", [])
        if self._gateway is not None:
            new_prompts = self._gateway.prompts[prompts_before:]
            trace.gateway_calls = len(new_prompts)
            trace.prompt_chars = [len(prompt) for prompt in new_prompts]
            if self._keep_prompts:
                trace.prompts = new_prompts
        trace.embedding_calls = (self._backend.calls - calls_before) if self._backend else 0
        trace.servicenow_requests = capture.get("servicenow", 0)
        return trace


__all__ = ["BlockedRequestError", "EvalRunner", "TurnTrace"]
