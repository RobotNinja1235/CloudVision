"""One turn, end to end.

The shape of this module is a claim about transaction boundaries, so it is
worth reading as one:

    short read   -> conversation context
    short read   -> plan, structured facts
    (no transaction) -> query embedding, retrieval, gateway call
    short write  -> the assistant turn and its sources

Every model call and every network call happens between transactions, never
inside one. Holding a PostgreSQL transaction open across a gateway request pins
a connection for as long as the model takes to think, and on a bad day that is
the whole timeout. Phase 10 already refuses to do it for query embedding; this
refuses for the same reason.

The other property this file exists to guarantee: **conversation history
resolves intent and never supplies facts.** A follow-up inherits a typed
population from the previous turn - which table, which team, which window,
which record - so "וכמה מהם היו מיגרציות?" is answerable at all. What it never
inherits is an answer. The records are read again, every turn, from the current
database and the current active generation, and the previous assistant message
is not consulted for anything.

Finally, this module is where a turn's *status* is decided. Several very
different situations end without a grounded answer - nothing matched, the index
is not built, the named record does not exist, the model replied with garbage -
and each is reported as itself. See :mod:`app.services.assistant.outcomes`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.ai.gateway_types import LLMGateway
from app.services.assistant import conversations, evidence, planner, retrieval_adapter
from app.services.assistant.evidence import EvidencePackage
from app.services.assistant.generation import (
    AnswerUnavailableError,
    InvalidModelResponseError,
    generate,
)
from app.services.assistant.outcomes import (
    MESSAGES,
    NOT_GROUNDED,
    AnswerStatus,
    partial_message,
    record_not_found_message,
)
from app.services.assistant.plans import (
    ConversationContext,
    QuestionPlan,
    Route,
    StructuredOperation,
)
from app.services.assistant.rendering import render_facts
from app.services.assistant.structured_queries import UnsupportedQueryError
from app.services.assistant.structured_queries import execute as execute_structured

logger = get_logger(__name__)

COMPONENT = "assistant"

#: How many earlier turns are shown to the planner and the model. Bounded
#: because an unbounded history is an unbounded prompt, and because a
#: conversation's tenth turn rarely needs its first.
DEFAULT_CONTEXT_TURNS = 6


@dataclass
class TurnTimings:
    """Where the time went, in milliseconds. Counters only."""

    planning: float = 0.0
    structured: float = 0.0
    retrieval: float = 0.0
    generation: float = 0.0
    total: float = 0.0

    def as_dict(self) -> dict[str, int]:
        return {
            "planning": int(self.planning),
            "structured": int(self.structured),
            "retrieval": int(self.retrieval),
            "generation": int(self.generation),
            "total": int(self.total),
        }


@dataclass
class TurnResult:
    """Everything the API needs, and nothing the API should not see."""

    conversation_id: int
    message_id: int
    answer: str
    route: str
    status: str = str(AnswerStatus.ANSWERED)
    sources: list[dict[str, Any]] = field(default_factory=list)
    insufficient_evidence: bool = False
    model_name: str | None = None
    model_version: str | None = None
    timings: TurnTimings = field(default_factory=TurnTimings)
    gateway_available: bool = True
    retrieval_available: bool = True


class AssistantService:
    """Answers one question at a time, against current data."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        gateway: LLMGateway | None,
        backend: EmbeddingBackend | None,
        *,
        timezone: str,
        top_k: int = retrieval_adapter.DEFAULT_TOP_K,
        context_turns: int = DEFAULT_CONTEXT_TURNS,
        default_recent_days: int = 30,
    ) -> None:
        self._sessions = session_factory
        self._gateway = gateway
        self._backend = backend
        self._timezone = timezone
        self._top_k = top_k
        self._context_turns = context_turns
        self._default_recent_days = default_recent_days

    def ask(
        self,
        question: str,
        *,
        conversation_id: int | None = None,
        now: datetime | None = None,
        timezone: str | None = None,
    ) -> TurnResult:
        """Answer one question.

        ``timezone`` overrides the configured application timezone for this
        turn only. It is validated by the caller - an unknown zone must never
        reach here and silently become UTC - and nothing about it is written
        back to settings.
        """
        started = time.perf_counter()
        timings = TurnTimings()
        zone = timezone or self._timezone

        # -- short transaction: context and planning ------------------------
        stage = time.perf_counter()
        with self._sessions() as session:
            conversation = conversations.ensure(session, conversation_id, question)
            inherited = conversations.inherited_context(
                session, conversation.id, limit=self._context_turns
            )
            context = planner.PlanningContext(
                timezone=zone,
                now=now,
                default_recent_days=self._default_recent_days,
                inherited=inherited,
            )
            plan = planner.plan(session, question, context)
            conversation_key = conversation.id
            session.commit()
        timings.planning = (time.perf_counter() - stage) * 1000

        package = EvidencePackage()
        status = AnswerStatus.ANSWERED

        # -- a named record that does not exist -----------------------------
        if plan.unresolved_records and not plan.exact_records:
            return self._finish(
                conversation_key,
                plan,
                question=question,
                answer=record_not_found_message(plan.unresolved_records),
                status=AnswerStatus.RECORD_NOT_FOUND,
                package=package,
                cited=[],
                model_id=None,
                timings=timings,
                started=started,
            )

        # -- short transaction: authoritative facts -------------------------
        if plan.needs_structured and plan.structured_request is not None:
            stage = time.perf_counter()
            try:
                with self._sessions() as session:
                    fact = execute_structured(
                        session,
                        plan.structured_request,
                        filters=plan.filters,
                        time_range=plan.time_range,
                        # **The named records constrain the query.** The executor
                        # has always accepted these and nothing passed them, so a
                        # plan that had resolved INC0000001 executed over every
                        # incident and reported the population as the answer.
                        identities=retrieval_adapter.exact_identities_for(
                            plan, plan.structured_request.table
                        ),
                    )
                package.facts.append(fact)
            except UnsupportedQueryError as exc:
                # The plan asked for something this layer will not approximate.
                # Better an honest clarification than a number that means
                # something other than what was asked.
                plan = QuestionPlan(
                    route=Route.CLARIFICATION,
                    question=plan.question,
                    normalized_question=plan.normalized_question,
                    clarification_question=(
                        f"לא הצלחתי לפרש את השאלה על הנתונים הקיימים. ({exc}) אפשר לנסח אותה אחרת?"
                    ),
                )
            timings.structured = (time.perf_counter() - stage) * 1000

        # -- no transaction: embedding and retrieval ------------------------
        retrieval_available = True
        if plan.needs_semantic:
            stage = time.perf_counter()
            if self._backend is None:
                retrieval_available = False
                reason = "no_embedding_backend"
            else:
                outcome = retrieval_adapter.retrieve(
                    self._sessions, self._backend, plan, top_k=self._top_k
                )
                retrieval_available = outcome.available
                reason = outcome.unavailable_reason
                if outcome.available:
                    package.records.extend(
                        evidence.from_results(
                            outcome.results,
                            exact_identities=retrieval_adapter.exact_identities(plan.exact_records),
                        )
                    )
            if not retrieval_available:
                # Not the same as finding nothing, and never reported as such.
                logger.info(
                    "assistant_retrieval_unavailable",
                    extra={"component": COMPONENT, "reason": reason},
                )
                status = (
                    AnswerStatus.PARTIAL if package.facts else AnswerStatus.RETRIEVAL_UNAVAILABLE
                )
            timings.retrieval = (time.perf_counter() - stage) * 1000

        # -- semantic-only with no index: nothing to ground an answer on ----
        if status is AnswerStatus.RETRIEVAL_UNAVAILABLE:
            return self._finish(
                conversation_key,
                plan,
                question=question,
                answer=MESSAGES[AnswerStatus.RETRIEVAL_UNAVAILABLE],
                status=status,
                package=package,
                cited=[],
                model_id=None,
                timings=timings,
                started=started,
                retrieval_available=False,
            )

        # -- no transaction: the gateway ------------------------------------
        stage = time.perf_counter()
        gateway_available = True
        if plan.route is Route.CLARIFICATION:
            answer, cited = plan.clarification_question, []
            status, model_id = AnswerStatus.CLARIFICATION, None
        elif self._gateway is None:
            gateway_available = False
            answer, cited, status = self._without_phrasing(
                plan, package, status, AnswerStatus.GATEWAY_UNAVAILABLE
            )
            model_id = None
        else:
            try:
                # The answer arrives already composed: authoritative facts from
                # PostgreSQL, the model's prose after them and only if it did
                # not contradict them. See `assistant.authority`.
                generated = generate(self._gateway, plan.question, package, plan)
                answer = generated.answer
                if generated.rejected_prose:
                    logger.warning(
                        "assistant_contradicted_structured_fact",
                        extra={"component": COMPONENT, "reason": generated.rejected_prose},
                    )
                cited = generated.cited_evidence_ids
                model_id = generated.model_id or None
                if status is not AnswerStatus.PARTIAL:
                    status = (
                        AnswerStatus.NO_EVIDENCE
                        if generated.insufficient_evidence
                        else AnswerStatus.ANSWERED
                    )
                else:
                    # PARTIAL here can only have come from retrieval being
                    # unavailable while facts survived (see above), so that is
                    # the half to name. Passed explicitly rather than defaulted:
                    # the default is now "unspecified", and it should be.
                    answer = f"{partial_message(AnswerStatus.RETRIEVAL_UNAVAILABLE)}\n\n{answer}"
            except InvalidModelResponseError as exc:
                # The endpoint answered; what it said cannot be validated. Its
                # text never reaches the user - unvalidated model output shown
                # as a company answer is the failure this path exists for. An
                # authoritative fact computed before the call is unaffected by
                # the model's failure to describe it, so it still stands.
                answer, cited, status = self._without_phrasing(
                    plan, package, status, AnswerStatus.INVALID_MODEL_RESPONSE
                )
                model_id = None
                logger.warning(
                    "assistant_invalid_model_response",
                    extra={"component": COMPONENT, "reason": str(exc)},
                )
            except AnswerUnavailableError as exc:
                # The gateway is down. Nothing else is: the mirror, the index
                # and every dashboard are unaffected, and saying so plainly is
                # more useful than a generic error.
                gateway_available = False
                answer, cited, status = self._without_phrasing(
                    plan, package, status, AnswerStatus.GATEWAY_UNAVAILABLE
                )
                model_id = None
                logger.warning(
                    "assistant_gateway_unavailable",
                    extra={"component": COMPONENT, "reason": type(exc).__name__},
                )
        timings.generation = (time.perf_counter() - stage) * 1000

        return self._finish(
            conversation_key,
            plan,
            question=question,
            answer=answer,
            status=status,
            package=package,
            cited=cited,
            model_id=model_id,
            timings=timings,
            started=started,
            gateway_available=gateway_available,
            retrieval_available=retrieval_available,
        )

    def _without_phrasing(
        self,
        plan: QuestionPlan,
        package: EvidencePackage,
        current: AnswerStatus,
        failure: AnswerStatus,
    ) -> tuple[str, list[str], AnswerStatus]:
        """The answer when the model could not phrase one.

        The gateway is phrasing infrastructure. For a structured question
        PostgreSQL is the authority, and it has already answered: discarding a
        computed count because the model is unreachable throws away the one
        part of the response CloudVision is certain about. So when this turn
        produced authoritative facts they are rendered deterministically and
        the turn is a success.

        What that success means depends on what else the question wanted:

        * a pure structured question is **complete** - only the wording came
          from here instead of from a model, and nothing is missing;
        * a hybrid question is **partial** - the number stands, the narrative
          half does not, and the answer says which is which.

        With no facts there is nothing to fall back on, and ``failure`` is
        reported as itself. That keeps a semantic question honest: the gateway
        being down is not permission to invent an answer.
        """
        if not package.facts:
            return MESSAGES[failure], [], failure

        rendered = render_facts(
            package.facts,
            window_label=plan.time_range.label if plan.time_range else "",
        )
        # Only the facts are cited. The deterministic renderer describes them
        # and nothing else, so attaching retrieved records would show cards
        # this answer never referred to - the policy CV-11-005 established.
        cited = [fact.evidence_id for fact in package.facts]

        if plan.route is Route.HYBRID or current is AnswerStatus.PARTIAL:
            # `failure` is what actually went wrong, so the message says so
            # rather than blaming the semantic search by default.
            return f"{partial_message(failure)}\n\n{rendered}", cited, AnswerStatus.PARTIAL
        return rendered, cited, AnswerStatus.ANSWERED

    def _finish(
        self,
        conversation_key: int,
        plan: QuestionPlan,
        *,
        question: str,
        answer: str,
        status: AnswerStatus,
        package: EvidencePackage,
        cited: list[str],
        model_id: str | None,
        timings: TurnTimings,
        started: float,
        gateway_available: bool = True,
        retrieval_available: bool = True,
    ) -> TurnResult:
        """Persist the turn and shape the result. One exit, one policy."""
        timings.total = (time.perf_counter() - started) * 1000
        sources = package.selected(cited)
        insufficient = status in NOT_GROUNDED

        with self._sessions() as session:
            conversations.append_turn(
                session,
                conversation_key,
                question=question,
                answer=answer,
                route=str(plan.route),
                status=str(status),
                package=package,
                cited=cited,
                model_id=model_id,
                latency_ms=int(timings.total),
                insufficient_evidence=insufficient,
                timings=timings.as_dict(),
                context=_context_after(plan, package),
            )
            message_id = conversations.last_assistant_message_id(session, conversation_key)
            session.commit()

        return TurnResult(
            conversation_id=conversation_key,
            message_id=message_id,
            answer=answer,
            route=str(plan.route),
            status=str(status),
            sources=sources,
            insufficient_evidence=insufficient,
            model_name=model_id,
            timings=timings,
            gateway_available=gateway_available,
            retrieval_available=retrieval_available,
        )


def _context_after(plan: QuestionPlan, package: EvidencePackage) -> ConversationContext:
    """The plan's context, plus where a listing actually stopped.

    The planner expresses intent and cannot know how many rows came back - the
    executor decides that against the real total. So the page position is
    recorded here, after the fact, which is the only place both are in hand.

    ``next_offset`` is zero when everything was shown. That is what lets the
    next "תראה לי עוד" say "that was all of them" instead of quietly starting
    the same list over.
    """
    context = plan.context
    request = plan.structured_request
    if request is None or request.operation is not StructuredOperation.LIST_RECORDS:
        return context

    listed = next(
        (fact for fact in package.facts if fact.operation is StructuredOperation.LIST_RECORDS),
        None,
    )
    if listed is None:
        return context

    shown = request.offset + len(listed.value or [])
    return replace(
        context,
        listed_table=request.table,
        next_offset=shown if shown < listed.contributing_count else 0,
    )


__all__ = ["DEFAULT_CONTEXT_TURNS", "AssistantService", "TurnResult", "TurnTimings"]
