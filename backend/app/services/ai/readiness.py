"""Why the AI assistant can or cannot answer, as structured state.

"AI unavailable" is not a diagnosis. It is the same sentence whether nobody
configured a gateway, the gateway is down, the search index was never built,
or the index holds vectors from a model that is no longer configured - and
those four have nothing in common except the sentence. An operator shown only
that sentence has to read the source to find out which one they are in.

So this answers the question in parts, and each part is a fact somebody can
act on:

``api`` / ``database``
    Already answered by ``/api/health``; repeated here so one call describes
    the whole picture rather than two that have to be correlated by hand.

``llm``
    Is a gateway endpoint configured, and does the assistant have a model
    alias to call? Both, because either alone builds no gateway.

``embedding``
    Is a backend selected, and does it produce vectors that mean anything?
    ``deterministic-fake`` answers every call successfully and ranks nothing,
    so a deployment running it has search that returns rows in an order no
    reader would call relevance. Saying "configured" and stopping there would
    be true and useless.

``classifier``
    A separate capability from the assistant, and reported separately because
    it fails separately: it has its own endpoint, its own model alias, and one
    condition the assistant does not have - permission to send record text to
    that endpoint at all. A deployment can have a perfectly working assistant
    and a classifier that is refusing every record, and one line saying "AI is
    ready" would cover both.

``rag_index``
    Is there an active generation, and was it built by the backend that is
    configured now? A generation built with the fake backend is not searchable
    with a real one - the vectors are not comparable - and the compatibility
    key is what proves it either way.

**Nothing here contacts anything.** No gateway call, no embedding request, no
ServiceNow request. Readiness is read from configuration and from PostgreSQL,
so asking whether AI is ready can never itself be slow, cost a model call, or
send text anywhere. Reachability is a different question, and one this endpoint
deliberately does not pretend to answer: a gateway that responded to a health
probe a second ago can still fail the next real request.

**No secret, and no endpoint, ever appears in the output.** Not the key, not
the base URL, not a sanitised host. A readiness endpoint is unauthenticated
like the rest of the API, and the set of things it may say is deliberately
smaller than the set of things it knows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.search.builders import INDEX_DOCUMENT_VERSION
from app.services.search.documents import CHUNK_VERSION
from app.services.search.embedding import compatibility_key
from app.services.search.exceptions import EmbeddingBackendError, SearchIndexError
from app.services.search.factory import build_embedding_backend
from app.services.search.repository import active_generation

# --- reason codes ---------------------------------------------------------
#
# Stable strings, because a UI branches on them and an operator greps for
# them. Each names a condition, never a remedy: the remedy belongs in the
# runbook, where it can be specific about this deployment.

REASON_LLM_NOT_CONFIGURED = "llm_not_configured"
REASON_ASSISTANT_MODEL_NOT_CONFIGURED = "assistant_model_not_configured"
REASON_EMBEDDING_NOT_CONFIGURED = "embedding_not_configured"
REASON_EMBEDDING_NOT_PRODUCTION_READY = "embedding_backend_not_production_ready"
REASON_EMBEDDING_MISCONFIGURED = "embedding_backend_misconfigured"
REASON_RAG_INDEX_UNAVAILABLE = "rag_index_unavailable"
REASON_RAG_INDEX_INCOMPATIBLE = "rag_index_incompatible"
REASON_DATABASE_UNAVAILABLE = "database_unavailable"
REASON_CLASSIFIER_NOT_CONFIGURED = "classifier_not_configured"
REASON_CLASSIFIER_MODEL_NOT_CONFIGURED = "classifier_model_not_configured"
#: The classifier is configured and refuses to send anything. Named for the
#: rule rather than the remedy: the remedy is either declaring the development
#: data synthetic or moving to a company profile, and which of those is right
#: is not a decision a reason code should appear to make.
REASON_CLASSIFIER_CONTENT_FORBIDDEN = "classifier_content_forbidden_by_data_policy"

#: The states one component can be in.
#:
#: ``degraded`` exists for the case that would otherwise have to be reported
#: as ready: a component that is configured and working, and whose output is
#: not fit for the purpose a user is about to put it to. The deterministic
#: embedding backend is exactly that, and calling it ``ready`` would make this
#: endpoint agree with a demo that then retrieves nonsense.
STATE_READY = "ready"
STATE_DEGRADED = "degraded"
STATE_NOT_CONFIGURED = "not_configured"
STATE_UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ComponentReadiness:
    """One component, its state, and why."""

    name: str
    state: str
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def is_usable(self) -> bool:
        """Whether this component can do its job at all.

        ``degraded`` counts as usable: the assistant will answer, and the
        answer will be worse. Treating it as unusable would take a working
        demo offline over a quality judgement, and treating it as ready would
        hide the judgement entirely.
        """
        return self.state in {STATE_READY, STATE_DEGRADED}

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class AIReadiness:
    """The whole picture, and the single question the UI asks of it."""

    components: tuple[ComponentReadiness, ...]

    #: Components the assistant genuinely depends on. The classifier is
    #: absent on purpose: a Change with no derived type is still retrievable,
    #: describable and countable, so a classifier that cannot run must not be
    #: able to report the assistant as down.
    ASSISTANT_COMPONENTS = ("llm", "embedding", "rag_index")

    @property
    def assistant_ready(self) -> bool:
        """Whether a question asked now can come back grounded and phrased.

        The conjunction is deliberate and it is not "everything is green":
        the assistant needs a model to phrase with, a backend to embed the
        question, and an index compatible with that backend to search. A
        degraded embedding backend still satisfies it - the answer is
        grounded in retrieved records, just retrieved badly - which is why
        ``reasons`` stays worth reading even when this is true.
        """
        return all(
            component.is_usable
            for component in self.components
            if component.name in self.ASSISTANT_COMPONENTS
        )

    @property
    def reasons(self) -> tuple[str, ...]:
        """Every reason code currently standing, in component order."""
        return tuple(c.reason for c in self.components if c.reason is not None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "assistant_ready": self.assistant_ready,
            "reasons": list(self.reasons),
            "components": [component.as_dict() for component in self.components],
        }


def _llm(settings: Settings) -> ComponentReadiness:
    # The *assistant's* endpoint, which may be its own or the shared fallback.
    # Asking whether any gateway exists would report ready on a deployment
    # that had configured only the classifier's.
    if not settings.assistant_gateway_base_url:
        return ComponentReadiness(
            name="llm",
            state=STATE_NOT_CONFIGURED,
            reason=REASON_LLM_NOT_CONFIGURED,
        )
    if not settings.ai_assistant_model:
        # An endpoint with no alias builds no gateway. Reported as its own
        # reason because the remedy is a different variable, and an operator
        # told only "not configured" would go looking at the URL they had
        # just set.
        return ComponentReadiness(
            name="llm",
            state=STATE_NOT_CONFIGURED,
            reason=REASON_ASSISTANT_MODEL_NOT_CONFIGURED,
        )
    return ComponentReadiness(
        name="llm",
        state=STATE_READY,
        # The alias is configuration and is safe to show; it is what an
        # operator needs to confirm the right model is wired up. The endpoint
        # is not shown, in any form.
        detail={"assistant_model": settings.ai_assistant_model},
    )


def _classifier(settings: Settings) -> ComponentReadiness:
    """Whether the change classifier could run a record right now.

    Deliberately **not** part of ``assistant_ready``. Classification is
    enrichment: a Change with no ``db_change_type`` is a Change the assistant
    can still retrieve, describe and count. Folding it into the assistant's
    readiness would take a working demo offline over a column.
    """
    if not settings.classifier_gateway_base_url:
        return ComponentReadiness(
            name="classifier",
            state=STATE_NOT_CONFIGURED,
            reason=REASON_CLASSIFIER_NOT_CONFIGURED,
        )
    if not settings.ai_classifier_model:
        return ComponentReadiness(
            name="classifier",
            state=STATE_NOT_CONFIGURED,
            reason=REASON_CLASSIFIER_MODEL_NOT_CONFIGURED,
        )
    if not settings.ai_classifier_may_send_content:
        # Configured, reachable in principle, and forbidden to send anything.
        # `unavailable` rather than `not_configured`: nothing is missing, a
        # rule is being enforced, and an operator told "not configured" would
        # go looking for an empty variable that is already set.
        return ComponentReadiness(
            name="classifier",
            state=STATE_UNAVAILABLE,
            reason=REASON_CLASSIFIER_CONTENT_FORBIDDEN,
            detail={
                "deployment_profile": settings.deployment_profile.value,
                "data_policy": settings.ai_data_policy.value,
                "development_data_declared_synthetic": (settings.ai_development_data_is_synthetic),
            },
        )
    return ComponentReadiness(
        name="classifier",
        state=STATE_READY,
        detail={
            "classifier_model": settings.ai_classifier_model,
            # Which rule permitted the content, so "ready" is not read as
            # "this deployment may send anything anywhere".
            "content_permitted_by": (
                "company_internal_allowed"
                if settings.ai_may_send_company_data
                else "synthetic_development_loopback"
            ),
        },
    )


def _embedding(settings: Settings) -> ComponentReadiness:
    if not settings.embedding_is_configured:
        return ComponentReadiness(
            name="embedding",
            state=STATE_NOT_CONFIGURED,
            reason=REASON_EMBEDDING_NOT_CONFIGURED,
            detail={"backend": settings.embedding_backend},
        )
    try:
        # Construction only. This validates the configuration combination -
        # a URL without a model, a fake backend with a URL beside it - and
        # contacts nothing.
        build_embedding_backend(settings)
    except SearchIndexError:
        return ComponentReadiness(
            name="embedding",
            state=STATE_UNAVAILABLE,
            reason=REASON_EMBEDDING_MISCONFIGURED,
            detail={"backend": settings.embedding_backend},
        )
    if not settings.embedding_is_semantic:
        return ComponentReadiness(
            name="embedding",
            state=STATE_DEGRADED,
            reason=REASON_EMBEDDING_NOT_PRODUCTION_READY,
            detail={"backend": settings.embedding_backend},
        )
    return ComponentReadiness(
        name="embedding",
        state=STATE_READY,
        detail={"backend": settings.embedding_backend, "model": settings.embedding_model},
    )


def _rag_index(session: Session, settings: Settings) -> ComponentReadiness:
    generation = active_generation(session)
    if generation is None:
        return ComponentReadiness(
            name="rag_index",
            state=STATE_UNAVAILABLE,
            reason=REASON_RAG_INDEX_UNAVAILABLE,
        )

    detail: dict[str, Any] = {
        "generation_id": generation.id,
        "embedding_backend": generation.embedding_backend,
        "embedding_model": generation.embedding_model,
        "dimension": generation.dimension,
    }

    backend = None
    try:
        backend = build_embedding_backend(settings)
    except SearchIndexError:
        # Already reported against the embedding component. Repeating it here
        # as an index problem would send an operator to rebuild an index that
        # is fine.
        return ComponentReadiness(
            name="rag_index",
            state=STATE_UNAVAILABLE,
            reason=REASON_RAG_INDEX_INCOMPATIBLE,
            detail=detail,
        )
    if backend is None:
        return ComponentReadiness(
            name="rag_index",
            state=STATE_UNAVAILABLE,
            reason=REASON_RAG_INDEX_INCOMPATIBLE,
            detail=detail,
        )

    try:
        expected = compatibility_key(backend, INDEX_DOCUMENT_VERSION, CHUNK_VERSION)
    except EmbeddingBackendError:
        # The real backend learns its width by asking the service, so this is
        # the one place readiness would otherwise make a network call. It is
        # not treated as an index fault: an unreachable service says nothing
        # about whether the stored generation is sound.
        return ComponentReadiness(
            name="rag_index",
            state=STATE_UNAVAILABLE,
            reason=REASON_RAG_INDEX_INCOMPATIBLE,
            detail=detail,
        )

    if expected != generation.compatibility_key:
        # The active index was built by a different backend, model, width,
        # document convention or chunking rule. Retrieval refuses to search
        # it, and it says so here rather than at the first question.
        return ComponentReadiness(
            name="rag_index",
            state=STATE_UNAVAILABLE,
            reason=REASON_RAG_INDEX_INCOMPATIBLE,
            detail=detail,
        )
    return ComponentReadiness(name="rag_index", state=STATE_READY, detail=detail)


def evaluate(session: Session, settings: Settings) -> AIReadiness:
    """The current readiness of every AI component. Contacts nothing."""
    return AIReadiness(
        components=(
            _llm(settings),
            _embedding(settings),
            _rag_index(session, settings),
            _classifier(settings),
        )
    )


__all__ = [
    "REASON_ASSISTANT_MODEL_NOT_CONFIGURED",
    "REASON_CLASSIFIER_CONTENT_FORBIDDEN",
    "REASON_CLASSIFIER_MODEL_NOT_CONFIGURED",
    "REASON_CLASSIFIER_NOT_CONFIGURED",
    "REASON_DATABASE_UNAVAILABLE",
    "REASON_EMBEDDING_MISCONFIGURED",
    "REASON_EMBEDDING_NOT_CONFIGURED",
    "REASON_EMBEDDING_NOT_PRODUCTION_READY",
    "REASON_LLM_NOT_CONFIGURED",
    "REASON_RAG_INDEX_INCOMPATIBLE",
    "REASON_RAG_INDEX_UNAVAILABLE",
    "STATE_DEGRADED",
    "STATE_NOT_CONFIGURED",
    "STATE_READY",
    "STATE_UNAVAILABLE",
    "AIReadiness",
    "ComponentReadiness",
    "evaluate",
]
