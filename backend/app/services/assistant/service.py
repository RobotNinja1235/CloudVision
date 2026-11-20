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

**Who writes the answer** depends on what was asked, and that decision is the
heart of this module:

* a question that asks for records - a count, a list, a breakdown, a service, one
  record - is answered **deterministically** from what PostgreSQL returned. A model
  asked to rephrase a number added nothing and, on a measured set, sometimes
  contradicted it;
* a question about a technology is answered from the reference article's own words:
  the editor's short answer for a bare definition, a model working from the retrieved
  passages for anything deeper, and always checked sentence by sentence afterwards;
* a question that wants narrative about records gets the deterministic facts first and
  a model-written explanation after them, validated against both.

Finally, this module is where a turn's *status* is decided. Several very
different situations end without a grounded answer - nothing matched, the index
is not built, the named record does not exist, the model replied with garbage -
and each is reported as itself. See :mod:`app.services.assistant.outcomes`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.ai.embedding_types import EmbeddingBackend
from app.services.ai.gateway_types import LLMGateway
from app.services.assistant import (
    claims,
    conversations,
    evidence,
    general_explanation,
    planner,
    record_answers,
    retrieval_adapter,
    selection,
    technical_questions,
)
from app.services.assistant.evidence import EvidencePackage, RecordEvidence
from app.services.assistant.generation import (
    DEFAULT_PROMPT_BUDGET_TOKENS,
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
from app.services.assistant.rendering import (
    format_moment,
    render_facts,
    render_record,
    state_label,
)
from app.services.assistant.structured_queries import (
    StructuredFact,
    UnsupportedQueryError,
    record_summary,
    service_names,
    team_names,
)
from app.services.assistant.structured_queries import execute as execute_structured
from app.services.search.sources import SERVICENOW_MODELS
from app.services.servicenow import registry as servicenow_registry

logger = get_logger(__name__)

COMPONENT = "assistant"

#: How many earlier turns are shown to the planner and the model. Bounded
#: because an unbounded history is an unbounded prompt, and because a
#: conversation's tenth turn rarely needs its first.
DEFAULT_CONTEXT_TURNS = 6

#: Words that make a question about a service a question about its *state right now*.
_STATUS_WORDS = re.compile(
    r"(?:כרגע|עכשיו|פועל|פועלת|זמין|זמינה|תקין|תקינה|למטה|נפל|נפלה|סטטוס|מצב|up|down|available)",
    re.IGNORECASE,
)

#: Words that make a question about a service a question about who is responsible for it.
_OWNER_WORDS = re.compile(
    r"(?:אחראי|אחראית|בעלים|בבעלות|מטפל|מתפעל|צוות|owner|team)", re.IGNORECASE
)

#: How many chunks an explanation retrieves at least, whatever the configured page size.
TECHNICAL_TOP_K = 24

#: What a technical question gets when no sentence of the imported library answers it.
_CLAUSE_NOT_ANSWERED = (
    "אין תשובה על החלק השני של השאלה, זה שמבקש רשומות. אפשר לשאול אותו בנפרד, "
    "עם שם השירות וסוג הרשומות."
)

_NO_PASSAGE = (
    "במאמרי הידע המיובאים אין משפט שעונה על השאלה הזו, ולכן אין תשובה עליה. "
    "אפשר לנסח אותה אחרת או לשאול על נושא אחר."
)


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
    #: How far the records behind this answer are to be believed as the company's: the live
    #: registry profile's trust (`demo_only` for the development instance, whatever the data looks
    #: like). Never inferred from the records: a demo row with a company-sounding name is demo.
    data_trust: str = "demo_only"


@dataclass
class _Turn:
    """What every step of one turn shares."""

    key: int
    plan: QuestionPlan
    question: str
    zone: str
    now: datetime
    timings: TurnTimings
    started: float
    package: EvidencePackage = field(default_factory=EvidencePackage)


def _unknown_subject_answer(plan: QuestionPlan) -> str:
    """The honest answer for a name the reference library does not hold.

    Never "the nearest thing": a question about Memcached is not answered with a
    description of Redis because both are caches. What is offered instead is the
    library's closest *name*, as a question.
    """
    unknown = ", ".join(plan.unknown_subjects or (plan.technology_subject,))
    answer = f"לא נמצא מסמך ידע טכני מאומת על {unknown} בספריית הידע המיובאת."
    if plan.suggestions:
        suggested = " או ".join(plan.suggestions)
        answer += f" האם התכוונת ל־{suggested}? אפשר לשאול עליו."
    else:
        answer += " אין שימוש במסמך של מוצר אחר כדי להמציא הגדרה."
    return answer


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
        prompt_budget_tokens: int = DEFAULT_PROMPT_BUDGET_TOKENS,
        general_explanations: bool = False,
    ) -> None:
        self._sessions = session_factory
        self._gateway = gateway
        self._backend = backend
        self._timezone = timezone
        self._top_k = top_k
        self._context_turns = context_turns
        self._default_recent_days = default_recent_days
        self._prompt_budget = prompt_budget_tokens
        #: A labelled general explanation for a technology the library does not hold.
        self._general_explanations = general_explanations

    # -- the turn ---------------------------------------------------------------------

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

        turn = _Turn(
            key=conversation_key,
            plan=plan,
            question=question,
            zone=zone,
            now=now or datetime.now(UTC),
            timings=timings,
            started=started,
        )

        if plan.company_only:
            return self._company_only(turn)
        if plan.technology_subject or plan.open_concept:
            return self._technical(turn)

        # -- a named record that does not exist -----------------------------
        if plan.unresolved_records and not plan.exact_records:
            return self._finish(
                turn,
                answer=record_not_found_message(plan.unresolved_records),
                status=AnswerStatus.RECORD_NOT_FOUND,
                cited=[],
            )
        return self._operational(turn)

    # -- company-only -------------------------------------------------------------------

    def _company(self, turn: _Turn, subject: str, *, footprint: bool = True):
        """The company half of a question, from the catalogue, the profile and the records."""
        package = turn.package
        with self._sessions() as session:
            company = technical_questions.company_evidence(
                session,
                subject,
                start=len(package.records) + 1,
                fact_start=len(package.facts) + 1,
                question=turn.plan.company_clause or turn.question,
                now=turn.now,
                timezone=turn.zone,
                footprint=footprint,
                window=turn.plan.time_range if turn.plan.overview else None,
                detailed=turn.plan.overview,
            )
        package.records.extend(company.sources)
        package.facts.extend(company.facts)
        return company

    def _clause_answer(self, turn: _Turn, subject: str) -> str:
        """The records a composite question asked for alongside the definition.

        "מה זה SSO ואילו פעילויות היו עבורו בחודש האחרון?" has a second half that is a
        question about the company's records, with its own dataset and window. It is
        planned as the question it is - with the subject carried over from the first half -
        and answered by PostgreSQL, so the listing is the listing and not a count of the
        last ninety days.
        """
        plan = turn.plan
        with self._sessions() as session:
            sub = planner.plan(
                session,
                plan.operational_clause,
                planner.PlanningContext(
                    timezone=turn.zone,
                    now=turn.now,
                    inherited=ConversationContext(technology_subject=subject),
                ),
            )
            if sub.route not in (Route.STRUCTURED, Route.HYBRID) or sub.structured_request is None:
                return ""
            facts: list[StructuredFact] = []
            queries = [
                (sub.structured_request, sub.filters, sub.time_range),
                *((q.request, q.filters, q.time_range) for q in sub.extra_queries),
            ]
            for request, filters, window in queries:
                facts.append(
                    execute_structured(
                        session,
                        request,
                        filters=filters,
                        time_range=window,
                        evidence_id=f"Q{len(turn.package.facts) + len(facts) + 1}",
                    )
                )
        turn.package.facts.extend(facts)
        return render_facts(facts, window_label="", timezone=turn.zone)

    def _company_only(self, turn: _Turn) -> TurnResult:
        plan = turn.plan
        company = self._company(turn, plan.technology_subject)
        answer = "לגבי הארגון: " + company.text
        if plan.operational_clause:
            # The second question of "who owns it and what are its problems": answered
            # from the records, or said not to have been - never dropped.
            clause = self._clause_answer(turn, plan.technology_subject)
            answer += "\n\n" + (clause or _CLAUSE_NOT_ANSWERED)
        return self._finish(
            turn,
            answer=answer,
            status=AnswerStatus.ANSWERED if company.sources else AnswerStatus.NO_EVIDENCE,
            cited=list(
                dict.fromkeys(
                    [
                        *(item.evidence_id for item in company.sources),
                        *(fact.evidence_id for fact in turn.package.facts),
                    ]
                )
            ),
        )

    # -- a question about a technology ------------------------------------------------------

    def _general_explanation(self, turn: _Turn) -> TurnResult | None:
        """A labelled explanation from the model's own knowledge, or ``None`` for the refusal.

        Only when the deployment turned it on, there is a model, and the question is a definition
        or an explanation. The model is given the general part of the question and nothing of the
        company's; its reply is validated (:mod:`general_explanation`) and shown under a label the
        code writes. Whatever goes wrong - a model that is unsure, down, or that answered in a
        shape that may not be shown - leaves the refusal that stood, never a half answer. The
        company's half of the question is answered apart, from the company's records, as always.
        """
        plan = turn.plan
        if not self._general_explanations or self._gateway is None:
            return None
        if plan.technical_kind not in ("definition", "explanation"):
            return None
        # The general part only: a company clause ("...ואיך הוא משמש אצלנו?") is the company's
        # records' to answer, and a model asked about "us" would only guess.
        general = plan.focus.strip()
        if not general:
            general = turn.question
            if plan.company_clause:
                general = general.replace(plan.company_clause, " ")
            general = " ".join(general.split())
        if not general:
            return None
        stage = time.perf_counter()
        try:
            explanation = general_explanation.explain(self._gateway, general)
        except (AnswerUnavailableError, InvalidModelResponseError) as exc:
            logger.warning(
                "assistant_general_explanation_not_shown",
                extra={"component": COMPONENT, "reason": type(exc).__name__},
            )
            return None
        finally:
            turn.timings.generation = (time.perf_counter() - stage) * 1000
        if explanation is None:
            return None
        return self._with_company(
            turn,
            answer=f"{general_explanation.GENERAL_LABEL}\n{explanation.text}",
            cited=[],
            status=AnswerStatus.ANSWERED,
            model_id=explanation.model_id,
        )

    def _technical(self, turn: _Turn) -> TurnResult:
        plan = turn.plan
        package = turn.package

        if plan.unknown_subjects and not plan.knowledge_keys:
            # The library holds nothing under this name - and since the general technology
            # articles were retired (knowledge-packs/RETIRED.md) it holds almost nothing at all.
            # What CloudVision does know about the name is the company's: the catalogue row and
            # its records, or that there is none. That is always said beside the missing
            # explanation, not only when the question asked about "us": it is the one half of the
            # question this system can answer.
            explained = self._general_explanation(turn)
            if explained is not None:
                return explained
            answer = _unknown_subject_answer(plan)
            company = self._company(turn, plan.technology_subject, footprint=False)
            answer += "\n\nלגבי הארגון: " + company.text
            cited = [item.evidence_id for item in company.sources]
            status = AnswerStatus.PARTIAL if company.sources else AnswerStatus.NO_EVIDENCE
            return self._finish(turn, answer=answer, status=status, cited=cited)

        # -- no transaction: embedding and retrieval ------------------------
        stage = time.perf_counter()
        if self._backend is None:
            return self._retrieval_unavailable(turn, "no_embedding_backend")
        # An explanation reads sentences, not chunks: it casts a wider net than a record
        # question and ranks the sentences afterwards (see :func:`selection.build_candidates`).
        top_k = (
            max(self._top_k, TECHNICAL_TOP_K)
            if plan.technical_kind == "explanation"
            else self._top_k
        )
        outcome = retrieval_adapter.retrieve(self._sessions, self._backend, plan, top_k=top_k)
        turn.timings.retrieval = (time.perf_counter() - stage) * 1000
        if not outcome.available:
            logger.info(
                "assistant_retrieval_unavailable",
                extra={"component": COMPONENT, "reason": outcome.unavailable_reason},
            )
            return self._retrieval_unavailable(turn, outcome.unavailable_reason)
        package.records.extend(evidence.from_results(outcome.results))

        # An editor's short answer is preferable to asking a weak model to rephrase a
        # definition - but only for a *bare definition*. A deeper question asked about
        # the same product is answered from the passages that bear on it.
        if plan.technical_kind == "definition" and plan.primary_key:
            source = next(
                (
                    item
                    for item in package.records
                    if item.source_kind == "general_knowledge"
                    and item.source_identity == plan.primary_key
                ),
                None,
            )
            if source is not None:
                with self._sessions() as session:
                    curated = technical_questions.curated_short_answer(session, plan.primary_key)
                if curated:
                    return self._with_company(
                        turn,
                        answer=f"{curated} [{source.evidence_id}]",
                        cited=[source.evidence_id],
                        status=AnswerStatus.ANSWERED,
                        model_id=None,
                    )

        if plan.unknown_subjects:
            # The question set a known technology beside one the library has never heard
            # of ("what is the difference between Redis and Memcached?"). Nothing is said
            # about the unknown one, and the known one is not made to stand in for it.
            return self._unknown_beside_known(turn)

        # The answer to a technical question is assembled from the library's own sentences:
        # the model chooses which numbered sentences answer the question, and nothing in the
        # answer is written by it (see :mod:`selection`).
        question = plan.focus or turn.question
        candidates = selection.build_candidates(package.records, question)
        if plan.open_concept and not selection.shares_vocabulary(candidates):
            # The question named nothing, so the sentences are all it can be judged by: none
            # of them says anything about what was asked, and the nearest article is not an
            # answer for being near.
            return self._finish(turn, answer=_NO_PASSAGE, status=AnswerStatus.NO_EVIDENCE, cited=[])
        if self._gateway is None:
            return self._selected(
                turn,
                selection.heuristic(question, candidates),
                AnswerStatus.GATEWAY_UNAVAILABLE,
            )

        stage = time.perf_counter()
        try:
            chosen = selection.choose(self._gateway, question, candidates)
        except InvalidModelResponseError as exc:
            logger.warning(
                "assistant_invalid_model_response",
                extra={"component": COMPONENT, "reason": str(exc)},
            )
            turn.timings.generation = (time.perf_counter() - stage) * 1000
            return self._selected(
                turn,
                selection.heuristic(question, candidates),
                AnswerStatus.INVALID_MODEL_RESPONSE,
            )
        except AnswerUnavailableError as exc:
            logger.warning(
                "assistant_gateway_unavailable",
                extra={"component": COMPONENT, "reason": type(exc).__name__},
            )
            turn.timings.generation = (time.perf_counter() - stage) * 1000
            return self._selected(
                turn,
                selection.heuristic(question, candidates),
                AnswerStatus.GATEWAY_UNAVAILABLE,
            )
        turn.timings.generation = (time.perf_counter() - stage) * 1000
        chosen = selection.ensure_coverage(question, chosen, candidates)
        chosen = selection.ensure_relevant(chosen, candidates)
        chosen = selection.ensure_comparison_summary(question, chosen, candidates)
        chosen = selection.ensure_reasoning(question, chosen)
        if plan.open_concept and not selection.supports_open_answer(question, chosen):
            # What was chosen does not say anything about what was asked: the nearest articles
            # were nearest to the *kind* of question, and the answer is "the library has none".
            chosen = selection.Selection(insufficient=True, model_id=chosen.model_id, calls=1)

        if not chosen.units:
            return self._finish(
                turn,
                answer=_NO_PASSAGE,
                status=AnswerStatus.NO_EVIDENCE,
                cited=[],
                model_id=chosen.model_id or None,
            )
        return self._with_company(
            turn,
            answer=selection.compose(chosen),
            cited=chosen.cited,
            status=AnswerStatus.ANSWERED,
            model_id=chosen.model_id or None,
        )

    def _selected(
        self, turn: _Turn, chosen: selection.Selection, failure: AnswerStatus
    ) -> TurnResult:
        """When the model could not choose: the sentences closest to the question, as written.

        A sentence of the library quoted with its marker is always grounded. It is a blunter
        answer than a chosen one, and it is never wrong about what the library says, which is
        the right trade when the alternative is no answer or an unchecked one.
        """
        if not chosen.units:
            return self._finish(
                turn,
                answer=_NO_PASSAGE,
                status=AnswerStatus.NO_EVIDENCE,
                cited=[],
                gateway_available=failure is not AnswerStatus.GATEWAY_UNAVAILABLE,
            )
        reason = (
            "המודל אינו זמין כרגע"
            if failure is AnswerStatus.GATEWAY_UNAVAILABLE
            else "המודל לא הצליח לבחור משפטים"
        )
        return self._finish(
            turn,
            answer=f"{reason}, ולכן אלה המשפטים הקרובים ביותר לשאלה במאמרי הידע:\n"
            + selection.compose(chosen),
            status=AnswerStatus.PARTIAL,
            cited=chosen.cited,
            gateway_available=failure is not AnswerStatus.GATEWAY_UNAVAILABLE,
        )

    def _with_company(
        self,
        turn: _Turn,
        *,
        answer: str,
        cited: list[str],
        status: AnswerStatus,
        model_id: str | None,
    ) -> TurnResult:
        """Add the company half - from the company's own records, clearly separate."""
        plan = turn.plan
        if plan.company_part and status is AnswerStatus.ANSWERED:
            company = self._company(
                turn,
                plan.technology_subject,
                # "What is the Redis service?" may warrant a short catalogue note, not
                # four unsolicited 90-day record queries. Only an explicit company
                # clause asks for the wider operational footprint.
                footprint=bool(plan.company_clause) and not plan.operational_clause,
            )
            answer += "\n\nלגבי הארגון: " + company.text
            clause = (
                self._clause_answer(turn, plan.technology_subject)
                if plan.operational_clause
                else ""
            )
            if clause:
                answer += "\n\n" + clause
            cited = list(
                dict.fromkeys(
                    [
                        *cited,
                        *(item.evidence_id for item in company.sources),
                        *(fact.evidence_id for fact in turn.package.facts),
                    ]
                )
            )
        return self._finish(turn, answer=answer, status=status, cited=cited, model_id=model_id)

    def _unknown_beside_known(self, turn: _Turn) -> TurnResult:
        plan = turn.plan
        unknown = ", ".join(plan.unknown_subjects)
        known = plan.technology_subject
        lines = [
            f"לא נמצא מסמך ידע טכני מאומת על {unknown} בספריית הידע המיובאת, ולכן אי אפשר "
            f"להשוות או להסביר את ההבדל בינו לבין {known}."
        ]
        cited: list[str] = []
        if plan.primary_key or plan.knowledge_keys:
            key = plan.primary_key or plan.knowledge_keys[0]
            source = next(
                (item for item in turn.package.records if item.source_identity == key), None
            )
            if source is not None:
                with self._sessions() as session:
                    curated = technical_questions.curated_short_answer(session, key)
                if curated:
                    lines.append(f"מה שנמצא בספרייה על {known}: {curated} [{source.evidence_id}]")
                    cited.append(source.evidence_id)
        return self._finish(
            turn,
            answer="\n\n".join(lines),
            status=AnswerStatus.PARTIAL if cited else AnswerStatus.NO_EVIDENCE,
            cited=cited,
        )

    def _retrieval_unavailable(self, turn: _Turn, reason: str) -> TurnResult:
        plan = turn.plan
        answer = (
            "המסמך הטכני קיים בספריית הידע, אך עדיין אינו עדכני באינדקס "
            "החיפוש הפעיל. יש לרענן את אינדקס הידע לפני שאפשר יהיה לענות ממנו."
            if (plan.technology_subject or plan.open_concept) and reason == "knowledge_not_indexed"
            else MESSAGES[AnswerStatus.RETRIEVAL_UNAVAILABLE]
        )
        return self._finish(
            turn,
            answer=answer,
            status=AnswerStatus.RETRIEVAL_UNAVAILABLE,
            cited=[],
            retrieval_available=False,
        )

    # -- a question about this company's records ------------------------------------------------

    def _operational(self, turn: _Turn) -> TurnResult:
        plan = turn.plan
        package = turn.package
        status = AnswerStatus.ANSWERED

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
                        # **The named records constrain the query.** The executor has
                        # always accepted these and nothing passed them, so a plan that
                        # had resolved INC0000001 executed over every incident and
                        # reported the population as the answer.
                        identities=retrieval_adapter.exact_identities_for(
                            plan, plan.structured_request.table
                        ),
                    )
                package.facts.append(fact)
                # The other datasets the question named: each is answered, none is dropped.
                for extra in plan.extra_queries:
                    with self._sessions() as session:
                        package.facts.append(
                            execute_structured(
                                session,
                                extra.request,
                                filters=extra.filters,
                                time_range=extra.time_range,
                                evidence_id=f"Q{len(package.facts) + 1}",
                                # A record of another dataset the question named is looked
                                # up by its own identity; a listing has none to pass.
                                identities=(
                                    retrieval_adapter.exact_identities_for(
                                        plan, extra.request.table
                                    )
                                    if extra.request.operation is StructuredOperation.RECORD_LOOKUP
                                    else ()
                                ),
                            )
                        )
            except UnsupportedQueryError as exc:
                # The plan asked for something this layer will not approximate. Better
                # an honest clarification than a number that means something other than
                # what was asked.
                plan = QuestionPlan(
                    route=Route.CLARIFICATION,
                    question=plan.question,
                    normalized_question=plan.normalized_question,
                    clarification_question=(
                        f"אי אפשר לפרש את השאלה על הנתונים הקיימים. ({exc}) אפשר לנסח אותה אחרת?"
                    ),
                )
                turn.plan = plan
            turn.timings.structured = (time.perf_counter() - stage) * 1000

        if plan.route is Route.CLARIFICATION:
            return self._finish(
                turn,
                answer=plan.clarification_question,
                status=AnswerStatus.CLARIFICATION,
                cited=[],
            )

        # -- a pure structured question is answered by PostgreSQL ---------
        if plan.route is Route.STRUCTURED:
            return self._structured_answer(turn)

        # -- no transaction: embedding and retrieval ------------------------
        retrieval_available = True
        reason = ""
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
                    self._attach_state(package, turn.zone)
            if not retrieval_available:
                # Not the same as finding nothing, and never reported as such.
                logger.info(
                    "assistant_retrieval_unavailable",
                    extra={"component": COMPONENT, "reason": reason},
                )
                status = (
                    AnswerStatus.PARTIAL if package.facts else AnswerStatus.RETRIEVAL_UNAVAILABLE
                )
            turn.timings.retrieval = (time.perf_counter() - stage) * 1000

        # -- semantic-only with no index: nothing to ground an answer on ----
        if status is AnswerStatus.RETRIEVAL_UNAVAILABLE:
            return self._retrieval_unavailable(turn, reason)

        # -- no transaction: the gateway ------------------------------------
        stage = time.perf_counter()
        gateway_available = True
        if self._gateway is None:
            gateway_available = False
            answer, cited, status = self._without_phrasing(
                turn, status, AnswerStatus.GATEWAY_UNAVAILABLE
            )
            model_id = None
        else:
            try:
                generated = generate(
                    self._gateway,
                    turn.question,
                    package,
                    plan,
                    budget_tokens=self._prompt_budget,
                    timezone=turn.zone,
                )
                answer = generated.answer
                cited = generated.cited_evidence_ids
                if generated.rejected_prose:
                    logger.warning(
                        "assistant_contradicted_structured_fact",
                        extra={"component": COMPONENT, "reason": generated.rejected_prose},
                    )
                model_id = generated.model_id or None
                if status is not AnswerStatus.PARTIAL:
                    status = (
                        AnswerStatus.NO_EVIDENCE
                        if generated.insufficient_evidence and not package.facts
                        else AnswerStatus.ANSWERED
                    )
                else:
                    # PARTIAL here can only have come from retrieval being unavailable
                    # while facts survived (see above), so that is the half to name.
                    answer = f"{partial_message(AnswerStatus.RETRIEVAL_UNAVAILABLE)}\n\n{answer}"
            except InvalidModelResponseError as exc:
                # The endpoint answered; what it said cannot be validated. Its text never
                # reaches the user - unvalidated model output shown as a company answer is
                # the failure this path exists for. An authoritative fact computed before
                # the call is unaffected by the model's failure to describe it.
                answer, cited, status = self._without_phrasing(
                    turn, status, AnswerStatus.INVALID_MODEL_RESPONSE
                )
                model_id = None
                logger.warning(
                    "assistant_invalid_model_response",
                    extra={"component": COMPONENT, "reason": str(exc)},
                )
            except AnswerUnavailableError as exc:
                # The gateway is down. Nothing else is: the mirror, the index and every
                # dashboard are unaffected, and saying so plainly is more useful than a
                # generic error.
                gateway_available = False
                answer, cited, status = self._without_phrasing(
                    turn, status, AnswerStatus.GATEWAY_UNAVAILABLE
                )
                model_id = None
                logger.warning(
                    "assistant_gateway_unavailable",
                    extra={"component": COMPONENT, "reason": type(exc).__name__},
                )
        turn.timings.generation = (time.perf_counter() - stage) * 1000

        answer = self._with_record_details(turn, answer, cited)
        return self._finish(
            turn,
            answer=answer,
            status=status,
            cited=cited,
            model_id=model_id,
            gateway_available=gateway_available,
            retrieval_available=retrieval_available,
        )

    # -- deterministic answers ---------------------------------------------------------------

    def _structured_answer(self, turn: _Turn) -> TurnResult:
        """Counts, lists, groupings, one service and one record: PostgreSQL says it."""
        plan = turn.plan
        package = turn.package
        facts = package.facts
        cited = [fact.evidence_id for fact in facts]
        question = turn.question

        record_facts = [
            fact
            for fact in facts
            if fact.operation is StructuredOperation.RECORD_LOOKUP and fact.value
        ]
        if record_facts:
            return self._record_answer(turn, record_facts)

        is_service_lookup = bool(
            plan.structured_request is not None
            and plan.structured_request.operation is StructuredOperation.SERVICE_LOOKUP
        )
        answer = render_facts(
            facts,
            window_label="",
            timezone=turn.zone,
            status_question=is_service_lookup and bool(_STATUS_WORDS.search(question)),
            owner_question=is_service_lookup and bool(_OWNER_WORDS.search(question)),
            content_question=planner.asks_for_content(question),
            requester_question=planner.asks_for_requester(question),
            question=question,
        )
        return self._finish(turn, answer=answer, status=AnswerStatus.ANSWERED, cited=cited)

    def _record_answer(self, turn: _Turn, facts: list) -> TurnResult:
        """The named records, with what the first says about the question asked of it.

        Every record the question named is shown, whichever dataset it is in: a question about
        a change and a problem together has two subjects, and answering for the first only
        would drop the second without a word.
        """
        question = turn.question
        fact = facts[0]
        row = fact.value[0]
        pieces: list[str] = []
        cited = [item.evidence_id for item in facts]
        assessed = (
            record_answers.assess(row, fact.table, question, now=turn.now, timezone=turn.zone)
            if record_answers.asks_about_record(question)
            else record_answers.RecordAnswer("")
        )
        if record_answers.asks_team(question):
            pieces.append(record_answers.team_line(row, fact.table))
        # The field the question asked about is answered with that field, before the card.
        pieces.extend(record_answers.field_lines(row, fact.table, question, timezone=turn.zone))
        if assessed.direct:
            pieces.append(assessed.direct)
        pieces.append(render_record(row, fact.table, turn.zone))
        pieces.extend(assessed.notes)
        with self._sessions() as session:
            details, lines = record_answers.details_evidence(
                session, row, question, start=len(turn.package.records) + 1
            )
        if details is not None:
            turn.package.records.append(details)
            cited.append(details.evidence_id)
        if lines:
            pieces.append("\n".join(lines))
        # Several named records: each is a card.
        for extra in fact.value[1:]:
            pieces.append(render_record(extra, fact.table, turn.zone))
        for other in facts[1:]:
            pieces.extend(render_record(extra, other.table, turn.zone) for extra in other.value)
        if record_answers.asks_relation(question):
            pieces.append(
                record_answers.relation_note([item for fact_ in facts for item in fact_.value])
            )
        return self._finish(
            turn, answer="\n\n".join(pieces), status=AnswerStatus.ANSWERED, cited=cited
        )

    def _with_record_details(self, turn: _Turn, answer: str, cited: list[str]) -> str:
        """Add the plan's related rows, or the outcome assessment, to a narrative answer."""
        facts = [
            fact
            for fact in turn.package.facts
            if fact.operation is StructuredOperation.RECORD_LOOKUP and fact.value
        ]
        if not facts:
            return answer
        row = facts[0].value[0]
        question = turn.question
        extra: list[str] = []
        extra.extend(record_answers.field_lines(row, facts[0].table, question, timezone=turn.zone))
        if record_answers.asks_about_record(question):
            assessed = record_answers.assess(
                row, facts[0].table, question, now=turn.now, timezone=turn.zone
            )
            if assessed.direct:
                extra.append(assessed.direct)
        with self._sessions() as session:
            details, lines = record_answers.details_evidence(
                session, row, question, start=len(turn.package.records) + 1
            )
        if details is not None:
            turn.package.records.append(details)
            cited.append(details.evidence_id)
        if lines:
            extra.append("\n".join(lines))
        return "\n\n".join([*extra, answer]) if extra else answer

    def _attach_state(self, package: EvidencePackage, zone: str) -> None:
        """Put each retrieved record's state and dates beside its text, read from the mirror now.

        The embedded text leaves them out on purpose (they change at every step of a
        record's life without its meaning changing), so a model reading only the retrieved
        text cannot tell a planned activity from a finished one. The source can.
        """
        wanted: dict[str, list[RecordEvidence]] = {}
        for record in package.records:
            if record.source_kind == "servicenow" and record.source_table in _MIRRORS:
                wanted.setdefault(record.source_table, []).append(record)
        if not wanted:
            return
        with self._sessions() as session:
            for table, records in wanted.items():
                model = SERVICENOW_MODELS[table]
                rows = (
                    session.execute(
                        select(model).where(model.sys_id.in_([r.source_identity for r in records]))
                    )
                    .scalars()
                    .all()
                )
                names = service_names(session, list(rows))
                groups = team_names(session, list(rows))
                by_id = {
                    row.sys_id: record_summary(row, service_names=names, team_names=groups)
                    for row in rows
                }
                for record in records:
                    summary = by_id.get(record.source_identity)
                    if summary is not None:
                        record.metadata["state_line"] = _state_line(table, summary, zone)

    def _without_phrasing(
        self,
        turn: _Turn,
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
        plan = turn.plan
        package = turn.package
        if not package.facts:
            return MESSAGES[failure], [], failure

        rendered = render_facts(package.facts, timezone=turn.zone, question=turn.question)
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
        turn: _Turn,
        *,
        answer: str,
        status: AnswerStatus,
        cited: list[str],
        model_id: str | None = None,
        gateway_available: bool = True,
        retrieval_available: bool = True,
    ) -> TurnResult:
        """Persist the turn and shape the result. One exit, one policy."""
        # Text that came from a record is whatever somebody typed into ServiceNow.
        answer = claims.strip_html(answer)
        plan = turn.plan
        package = turn.package
        turn.timings.total = (time.perf_counter() - turn.started) * 1000
        sources = package.selected(cited)
        insufficient = status in NOT_GROUNDED

        with self._sessions() as session:
            conversations.append_turn(
                session,
                turn.key,
                question=turn.question,
                answer=answer,
                route=str(plan.route),
                status=str(status),
                package=package,
                cited=cited,
                model_id=model_id,
                latency_ms=int(turn.timings.total),
                insufficient_evidence=insufficient,
                timings=turn.timings.as_dict(),
                context=_context_after(plan, package),
            )
            message_id = conversations.last_assistant_message_id(session, turn.key)
            session.commit()

        return TurnResult(
            conversation_id=turn.key,
            message_id=message_id,
            answer=answer,
            route=str(plan.route),
            status=str(status),
            sources=sources,
            insufficient_evidence=insufficient,
            model_name=model_id,
            timings=turn.timings,
            gateway_available=gateway_available,
            retrieval_available=retrieval_available,
            data_trust=servicenow_registry.get_registry().trust,
        )


_MIRRORS = frozenset({CHANGE_TABLE, INCIDENT_TABLE, PROBLEM_TABLE, REQUEST_ITEM_TABLE})


def _state_line(table: str, summary: dict[str, Any], zone: str) -> str:
    """The live facts about a retrieved record, in the words the product uses."""
    pieces: list[str] = []
    label = state_label(table, summary.get("state"))
    if label:
        pieces.append(f"סטטוס: {label}")
    if table == CHANGE_TABLE:
        planned = format_moment(summary.get("planned_start"), zone)
        if planned:
            pieces.append(f"תחילה מתוכננת: {planned}")
        actual = format_moment(summary.get("actual_start"), zone)
        pieces.append(f"התחילה בפועל: {actual}" if actual else "לא תועדה התחלה בפועל")
        if summary.get("team"):
            pieces.append(f"צוות: {summary['team']}")
    else:
        opened = format_moment(summary.get("opened_at"), zone)
        if opened:
            pieces.append(f"נפתח: {opened}")
    if summary.get("service"):
        pieces.append(f"שירות: {summary['service']}")
    return "; ".join(pieces)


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
