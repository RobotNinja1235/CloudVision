"""The AI/Home endpoints.

Two routes: ask a question, and restore a conversation. There is deliberately
no endpoint that lists or deletes conversations. Phase 11 builds the assistant,
not a chat-history product, and every endpoint added now is one that has to be
secured when authentication arrives.

The service is constructed per request rather than at import, so importing the
application never builds a gateway, never resolves an endpoint and never
performs inference. Startup and ``/api/health`` stay free of model calls, which
is a Phase 01 guarantee this phase inherits rather than restates.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DatabaseStatusDep, SessionDep, SettingsDep
from app.db.session import get_session_factory
from app.schemas.assistant import (
    AIReadinessResponse,
    ChatRequest,
    ChatResponse,
    ComponentReadinessResponse,
    ConversationMessage,
    ConversationResponse,
    ModelProvenance,
    TimingsMs,
)
from app.services.ai import readiness
from app.services.ai.factory import build_assistant_gateway
from app.services.assistant import conversations
from app.services.assistant.service import AssistantService
from app.services.search.factory import build_embedding_backend

router = APIRouter(prefix="/ai")


def _service(settings: SettingsDep) -> AssistantService:
    """One service for one request.

    Both dependencies are optional and stay that way. A deployment with no
    gateway still answers structured questions; one with no embedding backend
    still answers those and says plainly that it cannot search. Refusing to
    construct the service because an optional dependency is missing would take
    the working half of the feature down with the absent half.
    """
    return AssistantService(
        get_session_factory(),
        build_assistant_gateway(settings),
        build_embedding_backend(settings),
        timezone=settings.app_timezone,
        top_k=settings.ai_assistant_retrieval_top_k,
        context_turns=settings.ai_assistant_max_conversation_turns,
        default_recent_days=settings.ai_assistant_default_recent_days,
    )


@router.post("/chat", response_model=ChatResponse, status_code=status.HTTP_200_OK)
def chat(payload: ChatRequest, settings: SettingsDep) -> ChatResponse:
    """Answer one question from CloudVision's current data.

    Always ``200``. A gateway outage, an empty index and a question CloudVision
    cannot support are all *answers* here, carried in the body with
    ``insufficient_evidence`` set - not transport failures. The turn happened;
    what it found is the content.
    """
    result = _service(settings).ask(
        payload.message,
        conversation_id=payload.conversation_id,
        # Validated by the schema, so an unknown zone was already rejected with
        # a 422 rather than silently becoming the configured default.
        timezone=payload.timezone,
    )
    return ChatResponse(
        conversation_id=result.conversation_id,
        message_id=result.message_id,
        answer=result.answer,
        route=result.route,  # type: ignore[arg-type]
        status=result.status,  # type: ignore[arg-type]
        sources=result.sources,
        insufficient_evidence=result.insufficient_evidence,
        model=ModelProvenance(name=result.model_name, version=result.model_version),
        timings_ms=TimingsMs(**result.timings.as_dict()),
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
    status_code=status.HTTP_200_OK,
)
def conversation(conversation_id: int, session: SessionDep) -> ConversationResponse:
    """The turns of one conversation, with the evidence each answer cited."""
    messages = conversations.transcript(session, conversation_id)
    if not messages:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    return ConversationResponse(
        conversation_id=conversation_id,
        messages=[ConversationMessage(**message) for message in messages],  # type: ignore[arg-type]
    )


@router.get(
    "/readiness",
    response_model=AIReadinessResponse,
    status_code=status.HTTP_200_OK,
    summary="Whether the AI assistant can answer, and what is standing in the way",
)
def ai_readiness(
    session: SessionDep,
    settings: SettingsDep,
    database_status: DatabaseStatusDep,
) -> AIReadinessResponse:
    """Report AI readiness without contacting anything.

    Always ``200``, including when nothing is ready. "The AI is not
    configured" is a true and useful answer, and returning 503 for it would
    make a correctly configured deployment with search switched off look
    broken to every uptime check pointed at this path.

    Nothing here calls a gateway or embeds anything, so a UI may poll it and a
    dead endpoint can never make the page that reports the outage slow.
    """
    if database_status != "ok":
        # Readiness reads the active generation from PostgreSQL. Without it
        # the index question is unanswerable, and guessing "unavailable" would
        # send an operator to rebuild an index that may be perfectly fine.
        return AIReadinessResponse(
            assistant_ready=False,
            database="unavailable",
            reasons=[readiness.REASON_DATABASE_UNAVAILABLE],
            components=[],
        )

    state = readiness.evaluate(session, settings)
    return AIReadinessResponse(
        assistant_ready=state.assistant_ready,
        database="ok",
        reasons=list(state.reasons),
        components=[
            ComponentReadinessResponse(**component.as_dict()) for component in state.components
        ],
    )


__all__ = ["router"]
