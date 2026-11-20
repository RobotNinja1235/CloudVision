"""The assistant API surface.

Like the sync tests, these assert what the API does *not* offer as much as what
it does. Two properties are worth pinning here rather than leaving to review:

**The response shape cannot leak the deployment.** A chat response carries a
model alias as provenance. It must never carry the gateway URL, an API key, an
authorization header, or a configuration dump - and the way that regresses is
someone adding a debugging field, not someone deciding to expose credentials.

**Importing the application performs no inference.** The service is built per
request, so importing the app never constructs a gateway, resolves an endpoint
or calls a model. That is a Phase 01 guarantee this phase inherits, and the
cheapest way to break it is to move a construction to module scope.

These need no database: request validation runs before the handler, and the
rest is the OpenAPI document.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.assistant import (
    ChatRequest,
    ChatResponse,
    ConversationMessage,
    ConversationResponse,
)

CHAT_PATH = "/api/ai/chat"
CONVERSATION_PATH = "/api/ai/conversations/{conversation_id}"

#: Substrings that would mean a deployment detail escaped into the API.
FORBIDDEN_FIELD_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
    "base_url",
    "endpoint",
    "gateway_url",
    "credential",
)


READINESS_PATH = "/api/ai/readiness"
SESSIONS_PATH = "/api/ai/sessions"
SESSION_PATH = "/api/ai/sessions/{conversation_id}"
RECORD_PAGE_PATH = (
    "/api/ai/sessions/{conversation_id}/messages/{message_id}/sources/{evidence_id}/rows"
)


class TestSurface:
    def test_both_endpoints_are_registered(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        assert CHAT_PATH in paths
        assert CONVERSATION_PATH in paths

    def test_chat_is_reachable_only_by_post(self, app: FastAPI) -> None:
        assert set(app.openapi()["paths"][CHAT_PATH]) == {"post"}

    def test_a_conversation_is_reachable_only_by_get(self, app: FastAPI) -> None:
        """Phase 11's read-only route, unchanged.

        Phase 15.2 added the history product this deliberately was not, but it
        added it beside this route rather than through it: renaming and hiding
        live under `/ai/sessions`, and this path still only reads.
        """
        assert set(app.openapi()["paths"][CONVERSATION_PATH]) == {"get"}

    def test_there_is_no_endpoint_that_lists_conversations(self, app: FastAPI) -> None:
        """Deliberately absent, and absent in a way a test will notice."""
        assert "/api/ai/conversations" not in app.openapi()["paths"]

    def test_the_ai_surface_is_exactly_these_routes(self, app: FastAPI) -> None:
        """Small, and small in a way a test notices when it stops being.

        Readiness joined chat and conversation because "AI unavailable" was the
        only thing the page could say, and it covers four unrelated situations.

        Phase 15.2 added the two session paths, and the count is the point of
        keeping this test rather than deleting it: `/ai/sessions` lists and
        searches history, `/ai/sessions/{id}` reads, renames and hides one
        conversation. Both act on conversation *metadata* in CloudVision's own
        tables. Neither answers a question - continuing a session is still
        `POST /ai/chat` with a `conversation_id`, because a second way to
        append a turn would be a second assistant.

        The record-page path reads: it names an answer and the evidence that listed the records,
        and runs the query stored with that evidence at another offset. It takes no filter and
        no question, so a table can page and cannot be made to look for anything else.
        """
        ai_paths = {path for path in app.openapi()["paths"] if path.startswith("/api/ai")}
        assert ai_paths == {
            CHAT_PATH,
            CONVERSATION_PATH,
            READINESS_PATH,
            SESSIONS_PATH,
            SESSION_PATH,
            RECORD_PAGE_PATH,
        }

    def test_the_record_page_path_takes_nothing_to_look_for(self, app: FastAPI) -> None:
        """The offset, and the states a chip narrows to: no text, no body, no other filter.

        A page can show only what was asked. ``states`` can only take records out of the stored
        query's answer - it is intersected with it and never widens it (``test_record_pages_api``).
        """
        operation = app.openapi()["paths"][RECORD_PAGE_PATH]["get"]
        assert {parameter["name"] for parameter in operation["parameters"]} == {
            "conversation_id",
            "message_id",
            "evidence_id",
            "offset",
            "states",
        }
        assert "requestBody" not in operation

    def test_no_session_route_can_answer_a_question(self, app: FastAPI) -> None:
        """The reuse rule, as a property of the surface.

        Only one path in the whole API accepts a question, and it is the one
        that plans, retrieves, generates and writes provenance. A session route
        that took a `message` would be a second execution path with its own
        idea of what a source is.
        """
        paths = app.openapi()["paths"]
        for path in (SESSIONS_PATH, SESSION_PATH):
            for method, operation in paths[path].items():
                body = operation.get("requestBody")
                if body is None:
                    continue
                rendered = str(body)
                assert "message" not in rendered, f"{method.upper()} {path} accepts a message"

    def test_readiness_is_reachable_only_by_get(self, app: FastAPI) -> None:
        assert set(app.openapi()["paths"][READINESS_PATH]) == {"get"}


class TestRequestValidation:
    def test_an_empty_message_is_rejected(self, healthy_client: TestClient) -> None:
        """Rejected by the schema, before anything expensive is reached."""
        assert healthy_client.post(CHAT_PATH, json={"message": ""}).status_code == 422

    def test_a_missing_message_is_rejected(self, healthy_client: TestClient) -> None:
        assert healthy_client.post(CHAT_PATH, json={}).status_code == 422

    def test_an_oversized_message_is_rejected(self, healthy_client: TestClient) -> None:
        """A bounded prompt is a bounded cost, and the bound is enforced here."""
        response = healthy_client.post(CHAT_PATH, json={"message": "x" * 4001})
        assert response.status_code == 422

    def test_a_non_integer_conversation_id_is_rejected(self, healthy_client: TestClient) -> None:
        response = healthy_client.post(
            CHAT_PATH, json={"message": "מה קרה?", "conversation_id": "not-an-id"}
        )
        assert response.status_code == 422


class TestResponseCannotLeakTheDeployment:
    def test_the_chat_response_exposes_no_credential_shaped_field(self) -> None:
        for field in ChatResponse.model_fields:
            assert not any(marker in field.lower() for marker in FORBIDDEN_FIELD_MARKERS), field

    def test_the_conversation_response_exposes_no_credential_shaped_field(self) -> None:
        for field in ConversationResponse.model_fields:
            assert not any(marker in field.lower() for marker in FORBIDDEN_FIELD_MARKERS), field

    def test_model_provenance_is_an_alias_and_a_version_only(self) -> None:
        """What answered, never how to reach it."""
        provenance = ChatResponse.model_fields["model"].annotation
        assert set(provenance.model_fields) == {"name", "version"}  # type: ignore[union-attr]

    def test_the_documented_schema_carries_no_credential_shaped_property(
        self, app: FastAPI
    ) -> None:
        """The OpenAPI document is what a client reads; check it directly."""
        schemas = app.openapi()["components"]["schemas"]
        for name in ("ChatResponse", "ModelProvenance", "ConversationResponse"):
            for prop in schemas[name].get("properties", {}):
                assert not any(marker in prop.lower() for marker in FORBIDDEN_FIELD_MARKERS), (
                    f"{name}.{prop}"
                )


class TestNoInferenceAtImport:
    def test_importing_the_route_module_builds_no_gateway(self) -> None:
        """Construction lives in a per-request helper, not at module scope.

        Startup and ``/api/health`` stay free of model calls only for as long
        as this holds.
        """
        from app.api.routes import assistant as module

        assert not hasattr(module, "_GATEWAY")
        assert not hasattr(module, "_SERVICE")

    def test_health_is_unaffected_by_the_assistant(self, healthy_client: TestClient) -> None:
        """The assistant being registered must not change the health contract."""
        assert healthy_client.get("/api/health").status_code == 200


class TestCors:
    def test_the_browser_may_post_a_question(self, healthy_client: TestClient) -> None:
        """Chat is a POST, so the preflight has to allow it.

        The origin list stays explicit - a wildcard would let any site read
        these responses.
        """
        response = healthy_client.options(
            CHAT_PATH,
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert response.status_code in (200, 204)
        allowed = response.headers.get("access-control-allow-methods", "")
        assert "POST" in allowed
        assert response.headers.get("access-control-allow-origin") != "*"


class TestTimezoneContract:
    """The field is documented as a per-turn override, so it must be one.

    It was previously accepted and ignored, which is the worst of the three
    options: a client sets it, the API reports success, and every relative date
    in the answer is resolved against a different day than the caller meant.
    Either honour it or do not offer it - and this phase honours it.
    """

    def test_a_known_zone_is_accepted(self, healthy_client: TestClient) -> None:
        response = healthy_client.post(
            CHAT_PATH, json={"message": "מה קרה היום?", "timezone": "Pacific/Honolulu"}
        )
        assert response.status_code != 422

    def test_an_unknown_zone_is_rejected_rather_than_ignored(
        self, healthy_client: TestClient
    ) -> None:
        """A silent fallback would answer about a day nobody asked about."""
        response = healthy_client.post(
            CHAT_PATH, json={"message": "מה קרה היום?", "timezone": "Mars/Olympus"}
        )
        assert response.status_code == 422

    def test_a_malformed_zone_is_rejected(self, healthy_client: TestClient) -> None:
        response = healthy_client.post(
            CHAT_PATH, json={"message": "מה קרה היום?", "timezone": "../../etc/passwd"}
        )
        assert response.status_code == 422

    def test_omitting_it_is_valid_and_means_the_configured_zone(
        self, healthy_client: TestClient
    ) -> None:
        response = healthy_client.post(CHAT_PATH, json={"message": "מה קרה היום?"})
        assert response.status_code != 422

    def test_the_field_is_documented_as_what_it_does(self) -> None:
        """Schema, implementation and documentation have to agree."""
        description = ChatRequest.model_fields["timezone"].description or ""
        assert "override" in description.lower() or "overriding" in description.lower()


class TestStatusIsExposed:
    """A client must be able to tell the failure modes apart.

    "Nothing matched" and "the index is not built" produce very different
    follow-up actions, and a user who can only read the prose cannot
    distinguish them reliably.
    """

    def test_the_response_carries_a_status(self) -> None:
        assert "status" in ChatResponse.model_fields

    def test_every_service_status_is_representable_in_the_api(self) -> None:
        """The two vocabularies cannot drift apart silently."""
        from typing import get_args

        from app.services.assistant.outcomes import AnswerStatus

        documented = set(get_args(ChatResponse.model_fields["status"].annotation))
        assert {str(status) for status in AnswerStatus} == documented

    def test_a_restored_conversation_carries_status_too(self) -> None:
        """Reopening a conversation must not lose why a turn ended."""
        assert "status" in ConversationMessage.model_fields


class TestBoundedBehaviourIsConfigurable:
    """The documented limits are real settings, wired to the service.

    Each is a cost an operator should be able to tune without editing code,
    and each has a ceiling because the failure mode is an unbounded prompt or
    an unbounded query.
    """

    @pytest.mark.parametrize(
        "name",
        [
            "ai_assistant_max_conversation_turns",
            "ai_assistant_default_recent_days",
            "ai_assistant_retrieval_top_k",
        ],
    )
    def test_the_setting_exists(self, name: str) -> None:
        assert name in Settings.model_fields

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("ai_assistant_max_conversation_turns", 0),
            ("ai_assistant_max_conversation_turns", 1000),
            ("ai_assistant_default_recent_days", 0),
            ("ai_assistant_retrieval_top_k", 0),
            ("ai_assistant_retrieval_top_k", 10_000),
        ],
    )
    def test_a_value_outside_its_bounds_is_rejected(self, name: str, value: int) -> None:
        """A ceiling that is only a comment is not a ceiling."""
        with pytest.raises(ValidationError):
            Settings(**{name: value})  # type: ignore[arg-type]

    def test_the_service_is_built_with_them(self, settings: Settings) -> None:
        """Configured and then ignored would be worse than not offered."""
        from app.api.routes.assistant import _service

        built = _service(settings)
        assert built._top_k == settings.ai_assistant_retrieval_top_k
        assert built._context_turns == settings.ai_assistant_max_conversation_turns
        assert built._default_recent_days == settings.ai_assistant_default_recent_days
