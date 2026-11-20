"""Request and response shapes for the assistant endpoints.

The response is narrow on purpose, matching the policy the health and sync
endpoints already follow. It carries the answer, the evidence the backend
assembled, and sanitised model provenance - the alias that answered, and how
long each stage took.

It never carries the gateway URL, an API key, an authorization header, or a
configuration dump. The model alias is provenance; everything around it is a
credential or a deployment detail, and neither belongs in a chat response.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

Route = Literal["structured", "semantic", "hybrid", "clarification"]

#: Why a turn ended as it did. Mirrors
#: :class:`app.services.assistant.outcomes.AnswerStatus` so a client can tell
#: "nothing matched" from "the index is not built" without parsing prose.
Status = Literal[
    "answered",
    "clarification",
    "no_evidence",
    "record_not_found",
    "retrieval_unavailable",
    "partial",
    "gateway_unavailable",
    "invalid_model_response",
]


class ChatRequest(BaseModel):
    """One turn from the user."""

    message: str = Field(
        min_length=1, max_length=4000, description="The question, in Hebrew or English"
    )
    conversation_id: int | None = Field(
        default=None,
        description="Continue an existing conversation, or start one when omitted",
    )
    timezone: str | None = Field(
        default=None,
        description=(
            "IANA timezone name overriding the configured application timezone for "
            "this turn. Affects how relative dates and day/week boundaries are "
            "resolved. Rejected with 422 when it is not a known zone."
        ),
    )

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        """Reject an unknown zone rather than quietly falling back.

        A silent fallback would answer "what happened today?" against a
        different day than the user meant, and every number in the reply would
        be correct for a day they did not ask about.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {cleaned!r}") from exc
        return cleaned


class ModelProvenance(BaseModel):
    """What answered. Never how to reach it."""

    name: str | None = Field(default=None, description="Sanitised model alias the gateway reported")
    version: str | None = Field(
        default=None, description="Model version, when the gateway reports one"
    )


class TimingsMs(BaseModel):
    """Per-stage latency in milliseconds."""

    planning: int = 0
    structured: int = 0
    retrieval: int = 0
    generation: int = 0
    total: int = 0


class ChatResponse(BaseModel):
    """One assistant turn and the evidence behind it."""

    conversation_id: int
    message_id: int
    answer: str
    route: Route
    status: Status = Field(
        default="answered",
        description="Why the turn ended as it did; see the Status literal",
    )
    sources: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Application-assembled evidence, never model-produced citations",
    )
    insufficient_evidence: bool = Field(
        default=False,
        description="True when CloudVision held nothing that supports an answer",
    )
    model: ModelProvenance = Field(default_factory=ModelProvenance)
    timings_ms: TimingsMs = Field(default_factory=TimingsMs)
    data_trust: Literal["company", "company_unverified", "demo_only"] = Field(
        default="demo_only",
        description=(
            "How far the records behind the answer are to be believed as the company's. "
            "`demo_only` is the development instance, whatever its data looks like; the default "
            "is the cautious one."
        ),
    )


class ConversationMessage(BaseModel):
    message_id: int
    role: Literal["user", "assistant"]
    content: str
    route: str | None = None
    status: str | None = None
    created_at: str
    insufficient_evidence: bool = False
    sources: list[dict[str, Any]] = Field(default_factory=list)


class ConversationResponse(BaseModel):
    """Enough to restore the open conversation on the AI/Home page."""

    conversation_id: int
    messages: list[ConversationMessage] = Field(default_factory=list)


class ComponentReadinessResponse(BaseModel):
    """One AI component's state, and the reason code behind it.

    `detail` carries only non-secret configuration a reader needs to confirm
    the right thing is wired up: a model alias, a backend name, a generation
    id. No endpoint appears in it, in any form - not the URL, not a host, not
    a sanitised prefix. The API is unauthenticated, and what a diagnostic may
    say is deliberately narrower than what it knows.
    """

    name: str
    state: Literal["ready", "degraded", "not_configured", "unavailable"]
    reason: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class AIReadinessResponse(BaseModel):
    """Whether the assistant can answer, and what is standing in the way."""

    assistant_ready: bool
    database: Literal["ok", "unavailable"]
    reasons: list[str] = Field(default_factory=list)
    components: list[ComponentReadinessResponse] = Field(default_factory=list)


class SessionSummaryResponse(BaseModel):
    """One row of chat history.

    No message bodies. The sidebar renders a title and a time, and shipping
    every transcript to draw that would send the whole conversation history to
    the browser on page load.
    """

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None = None
    message_count: int


class SessionListResponse(BaseModel):
    """One page of history.

    ``total`` counts what the current filter matches, not the table, so a
    search that narrows to three results says three.
    """

    sessions: list[SessionSummaryResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
    has_more: bool


class SessionDetailResponse(BaseModel):
    """One conversation, restored.

    The same message shape the conversation endpoint returns, so a reopened
    session and a live turn present evidence identically - each answer carrying
    the sources it cited, and no others.
    """

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None = None
    messages: list[ConversationMessage] = Field(default_factory=list)


class RecordPageResponse(BaseModel):
    """One page of the records an answer's table showed."""

    rows: list[dict[str, Any]] = Field(description="The records, newest first")
    offset: int = Field(ge=0, description="How many records come before this page")
    page_size: int = Field(ge=1, description="How many records a full page holds")
    total: int = Field(ge=0, description="How many records the whole listing has now")


class SessionRenameRequest(BaseModel):
    """A new name for a conversation.

    ``min_length`` is on the raw string; a title of nothing but spaces passes
    that and is rejected by the service, which is where the normalisation
    lives. Length is capped at the column's width rather than left to fail at
    the write.
    """

    title: str = Field(min_length=1, max_length=256, description="The conversation's new name")


__all__ = [
    "AIReadinessResponse",
    "ChatRequest",
    "ComponentReadinessResponse",
    "ChatResponse",
    "ConversationMessage",
    "ConversationResponse",
    "ModelProvenance",
    "RecordPageResponse",
    "SessionDetailResponse",
    "SessionListResponse",
    "SessionRenameRequest",
    "SessionSummaryResponse",
    "Status",
    "TimingsMs",
]
