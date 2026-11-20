"""The AI/Home endpoints.

Ask a question, restore a conversation, and - since Phase 15.2 - keep the
history of them: list, search, rename, hide.

Phase 11 deliberately shipped none of that, on the reasoning that every
endpoint added is one that has to be secured when authentication arrives. That
reasoning still holds and the routes below are written to it: they read and
write conversation *metadata* only, they never accept a record identity from
the client, and the one that removes something removes nothing - it sets a
timestamp, and the messages and their cited evidence stay exactly where they
are.

**No route here answers a question.** Continuing a session is
``POST /ai/chat`` with a ``conversation_id``, which is the path that already
plans, retrieves, generates and writes the trail. A second way to append a turn
would be a second assistant, with its own idea of what a source is.

The service is constructed per request rather than at import, so importing the
application never builds a gateway, never resolves an endpoint and never
performs inference. Startup and ``/api/health`` stay free of model calls, which
is a Phase 01 guarantee this phase inherits rather than restates.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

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
    RecordPageResponse,
    SessionDetailResponse,
    SessionListResponse,
    SessionRenameRequest,
    SessionSummaryResponse,
    TimingsMs,
)
from app.services.ai import readiness
from app.services.ai.factory import build_assistant_gateway
from app.services.assistant import conversations, pages, sessions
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
        prompt_budget_tokens=settings.ai_assistant_prompt_budget_tokens,
        general_explanations=settings.ai_assistant_general_explanations_enabled,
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
        data_trust=result.data_trust,  # type: ignore[arg-type]
    )


@router.get(
    "/sessions",
    response_model=SessionListResponse,
    status_code=status.HTTP_200_OK,
    summary="Chat history, newest activity first",
)
def list_sessions(
    session: SessionDep,
    q: str | None = Query(
        default=None,
        max_length=256,
        description="Match conversations whose title contains this text",
    ),
    limit: int = Query(default=sessions.DEFAULT_PAGE_SIZE, ge=1, le=sessions.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
) -> SessionListResponse:
    """One page of history.

    Hidden conversations are absent, and there is no parameter to include them.
    An administrative view over deleted threads is a real thing to want and a
    different thing to build - it needs an authenticated caller to be worth
    anything, and shipping it as a query flag on an unauthenticated API would
    make "deleted" mean "hidden from people who do not know the parameter".
    """
    page = sessions.list_sessions(session, query=q, limit=limit, offset=offset)
    return SessionListResponse(
        sessions=[
            SessionSummaryResponse(
                id=item.id,
                title=item.title,
                created_at=item.created_at,
                updated_at=item.updated_at,
                last_message_at=item.last_message_at,
                message_count=item.message_count,
            )
            for item in page.sessions
        ],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get(
    "/sessions/{conversation_id}",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="One conversation, with its turns and the evidence each answer cited",
)
def read_session(conversation_id: int, session: SessionDep) -> SessionDetailResponse:
    """Reopen a conversation.

    Reading, and only reading: opening history creates nothing. The id the
    caller already holds is the id they keep, so the next question continues
    this thread instead of starting a copy of it.
    """
    detail = sessions.session_detail(session, conversation_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    return SessionDetailResponse(
        id=detail["id"],  # type: ignore[arg-type]
        title=detail["title"],  # type: ignore[arg-type]
        created_at=detail["created_at"],  # type: ignore[arg-type]
        updated_at=detail["updated_at"],  # type: ignore[arg-type]
        last_message_at=detail["last_message_at"],  # type: ignore[arg-type]
        messages=[
            ConversationMessage(**message)  # type: ignore[arg-type]
            for message in detail["messages"]  # type: ignore[union-attr]
        ],
    )


@router.patch(
    "/sessions/{conversation_id}",
    response_model=SessionSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Rename a conversation",
)
def rename_session(
    conversation_id: int, payload: SessionRenameRequest, session: SessionDep
) -> SessionSummaryResponse:
    """Change a conversation's name, and nothing else.

    Not its messages, and not its place in the list: renaming is not talking,
    and moving a conversation to the top of today because its title was
    corrected would misreport when it was last used.
    """
    try:
        renamed = sessions.rename(session, conversation_id, payload.title)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if renamed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    session.commit()
    return SessionSummaryResponse(
        id=renamed.id,
        title=sessions.display_title(renamed.title),
        created_at=renamed.created_at,
        updated_at=renamed.updated_at,
        last_message_at=renamed.last_message_at,
        message_count=0,
    )


@router.delete(
    "/sessions/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hide a conversation from history",
)
def delete_session(conversation_id: int, session: SessionDep) -> None:
    """Soft delete.

    The thread leaves the history; the messages and the sources each answer
    cited stay in the database. What CloudVision said, and what it stood on
    when it said it, is a record - and a tidying gesture is not a reason to
    destroy one.
    """
    if sessions.soft_delete(session, conversation_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    session.commit()


@router.get(
    "/sessions/{conversation_id}/messages/{message_id}/sources/{evidence_id}/rows",
    response_model=RecordPageResponse,
    status_code=status.HTTP_200_OK,
    summary="Another page of the records an answer's table showed",
)
def read_record_page(
    conversation_id: int,
    message_id: int,
    evidence_id: str,
    session: SessionDep,
    offset: int = Query(default=0, ge=0, le=pages.MAX_OFFSET),
    states: str | None = Query(
        default=None,
        pattern=r"^-?\d{1,6}(,-?\d{1,6}){0,19}$",
        description="Stored states to narrow the listing to, comma separated (a click on a chip)",
    ),
) -> RecordPageResponse:
    """The ten records at ``offset`` of the listing a stored answer cited.

    The caller names the answer and the evidence, never what to look for: the query is the one
    stored with that evidence, so a page can only show what the question had already
    established. The one thing it may add is a narrowing to some of the answer's own stored
    states (``states``): the records of the answer that a status chip stands for. Anything else -
    a hidden conversation, evidence that is not a listing - is the same 404.
    """
    page = pages.read_page(
        session,
        conversation_id,
        message_id,
        evidence_id,
        offset,
        states=tuple(int(state) for state in states.split(",")) if states else (),
    )
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="listing not found")
    return RecordPageResponse(
        rows=page.rows, offset=page.offset, page_size=page.page_size, total=page.total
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
