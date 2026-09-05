"""The assistant and the classifier may each have their own gateway.

They are different jobs. One is interactive and latency-bound; the other runs
inside a synchronisation page and is throughput-bound. A local deployment
routinely serves them from different processes - a chat model beside a smaller
classification model, or one of them remote while the other runs on the
machine - and a single shared URL forced them together.

Two properties matter, and both are the kind that fail silently:

**The right key goes to the right endpoint.** A per-capability endpoint that
inherited the shared gateway's credential would be sending one service's key to
another. That is worse than sending none: it fails as a 401 rather than as a
missing header, and it puts a real credential on a wire nobody intended.

**Every configured endpoint is validated.** A URL reachable through a new
variable that skipped the deployment policy would be an approval bypass with a
new name.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services.ai.factory import build_assistant_gateway, build_classifier_gateway

DSN = "postgresql+psycopg://u:p@127.0.0.1:5432/db"

ASSISTANT = "http://127.0.0.1:11434"
CLASSIFIER = "http://127.0.0.1:11435"
SHARED = "http://127.0.0.1:4000"


def settings(**overrides: Any) -> Settings:
    return Settings(database_url=DSN, frontend_origin="http://localhost:5173", **overrides)  # type: ignore[arg-type]


class Recorder:
    """Captures where a completion actually went, and with which header."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.authorizations: list[str | None] = []

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.urls.append(str(request.url))
            self.authorizations.append(request.headers.get("authorization"))
            return httpx.Response(
                200,
                json={
                    "model": "answered-by",
                    "choices": [{"message": {"content": "ok"}}],
                },
            )

        return httpx.MockTransport(handle)


class TestEachRoleCallsItsOwnEndpoint:
    def test_the_assistant_uses_its_own_url(self) -> None:
        recorder = Recorder()
        configured = settings(
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_model="qwen3:8b",
            ai_classifier_base_url=CLASSIFIER,
            ai_classifier_model="qwen3:8b",
        )

        gateway = build_assistant_gateway(configured, transport=recorder.transport())
        assert gateway is not None
        gateway.complete("שאלה")

        assert recorder.urls == [f"{ASSISTANT}/v1/chat/completions"]

    def test_the_classifier_uses_its_own_url(self) -> None:
        recorder = Recorder()
        configured = settings(
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_model="qwen3:8b",
            ai_classifier_base_url=CLASSIFIER,
            ai_classifier_model="qwen3:8b",
        )

        gateway = build_classifier_gateway(configured, transport=recorder.transport())
        assert gateway is not None
        gateway.complete("classify")

        assert recorder.urls == [f"{CLASSIFIER}/v1/chat/completions"]

    def test_the_shared_url_is_the_fallback(self) -> None:
        """An existing single-gateway configuration keeps working unchanged."""
        recorder = Recorder()
        configured = settings(
            ai_llm_base_url=SHARED,
            ai_assistant_model="a",
            ai_classifier_model="c",
        )

        assistant = build_assistant_gateway(configured, transport=recorder.transport())
        classifier = build_classifier_gateway(configured, transport=recorder.transport())
        assert assistant is not None and classifier is not None
        assistant.complete("x")
        classifier.complete("y")

        assert recorder.urls == [f"{SHARED}/v1/chat/completions"] * 2

    def test_one_role_may_override_while_the_other_falls_back(self) -> None:
        recorder = Recorder()
        configured = settings(
            ai_llm_base_url=SHARED,
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_model="a",
            ai_classifier_model="c",
        )

        build_assistant_gateway(configured, transport=recorder.transport()).complete("x")  # type: ignore[union-attr]
        build_classifier_gateway(configured, transport=recorder.transport()).complete("y")  # type: ignore[union-attr]

        assert recorder.urls == [
            f"{ASSISTANT}/v1/chat/completions",
            f"{SHARED}/v1/chat/completions",
        ]

    def test_a_role_with_no_endpoint_anywhere_builds_nothing(self) -> None:
        configured = settings(ai_assistant_model="a", ai_classifier_model="c")

        assert build_assistant_gateway(configured) is None
        assert build_classifier_gateway(configured) is None


class TestKeysStayWithTheirEndpoint:
    def test_each_role_sends_its_own_key(self) -> None:
        recorder = Recorder()
        configured = settings(
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_api_key=SecretStr("assistant-key"),
            ai_assistant_model="a",
            ai_classifier_base_url=CLASSIFIER,
            ai_classifier_api_key=SecretStr("classifier-key"),
            ai_classifier_model="c",
        )

        build_assistant_gateway(configured, transport=recorder.transport()).complete("x")  # type: ignore[union-attr]
        build_classifier_gateway(configured, transport=recorder.transport()).complete("y")  # type: ignore[union-attr]

        assert recorder.authorizations == ["Bearer assistant-key", "Bearer classifier-key"]

    def test_the_shared_key_travels_only_with_the_shared_endpoint(self) -> None:
        """The property this test exists for.

        The assistant names its own endpoint and no key of its own. Handing it
        the shared gateway's key would put a real credential on a wire nobody
        intended, and it would fail as a 401 rather than as a missing header -
        which is much harder to read.
        """
        recorder = Recorder()
        configured = settings(
            ai_llm_base_url=SHARED,
            ai_llm_api_key=SecretStr("shared-key"),
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_model="a",
            ai_classifier_model="c",
        )

        build_assistant_gateway(configured, transport=recorder.transport()).complete("x")  # type: ignore[union-attr]
        build_classifier_gateway(configured, transport=recorder.transport()).complete("y")  # type: ignore[union-attr]

        # The assistant went to its own endpoint with no credential; the
        # classifier fell back to the shared one and carried the shared key.
        assert recorder.authorizations == [None, "Bearer shared-key"]

    def test_a_role_key_without_a_role_endpoint_still_applies(self) -> None:
        """A key beside the shared URL is a deliberate override, not a mistake."""
        recorder = Recorder()
        configured = settings(
            ai_llm_base_url=SHARED,
            ai_llm_api_key=SecretStr("shared-key"),
            ai_assistant_api_key=SecretStr("assistant-key"),
            ai_assistant_model="a",
        )

        build_assistant_gateway(configured, transport=recorder.transport()).complete("x")  # type: ignore[union-attr]

        assert recorder.authorizations == ["Bearer assistant-key"]


class TestAnEmptyKeySettingMeansNoKey:
    """`EMBEDDING_API_KEY=` with nothing after it is the normal shape.

    A `.env` written from the template has the line present and empty for
    every service that needs no credential. Pydantic reads that as
    `SecretStr("")`, which is not `None`, and the header built from it was
    `Authorization: Bearer ` - a trailing space and no value.

    That is an *illegal* header value, so h11 rejects the request before it
    leaves the process and the operator sees `LocalProtocolError`: a transport
    error naming nothing they could connect to an empty line in their config.
    """

    @pytest.mark.parametrize(
        "field",
        [
            "ai_llm_api_key",
            "ai_assistant_api_key",
            "ai_classifier_api_key",
            "embedding_api_key",
        ],
    )
    def test_an_empty_key_becomes_none(self, field: str) -> None:
        assert getattr(settings(**{field: ""}), field) is None

    @pytest.mark.parametrize(
        "field",
        [
            "ai_llm_api_key",
            "ai_assistant_api_key",
            "ai_classifier_api_key",
            "embedding_api_key",
        ],
    )
    def test_a_whitespace_only_key_becomes_none(self, field: str) -> None:
        assert getattr(settings(**{field: "   "}), field) is None

    def test_a_real_key_survives(self) -> None:
        configured = settings(ai_assistant_api_key="a-real-key")

        assert configured.ai_assistant_api_key is not None
        assert configured.ai_assistant_api_key.get_secret_value() == "a-real-key"

    def test_no_authorization_header_is_sent_for_an_empty_key(self) -> None:
        """The behaviour the normalisation exists to produce."""
        recorder = Recorder()
        configured = settings(
            ai_assistant_base_url=ASSISTANT,
            ai_assistant_api_key="",
            ai_assistant_model="qwen3:8b",
        )

        build_assistant_gateway(configured, transport=recorder.transport()).complete("x")  # type: ignore[union-attr]

        assert recorder.authorizations == [None]


class TestEveryEndpointFacesThePolicy:
    @pytest.mark.parametrize(
        "field",
        ["ai_llm_base_url", "ai_assistant_base_url", "ai_classifier_base_url"],
    )
    def test_an_external_endpoint_needs_the_opt_in(self, field: str) -> None:
        with pytest.raises(ValueError, match="host is external"):
            settings(**{field: "https://api.openai.com/v1"})

    @pytest.mark.parametrize(
        ("field", "name"),
        [
            ("ai_assistant_base_url", "AI_ASSISTANT_BASE_URL"),
            ("ai_classifier_base_url", "AI_CLASSIFIER_BASE_URL"),
        ],
    )
    def test_the_message_names_the_variable_to_fix(self, field: str, name: str) -> None:
        """An operator told "AI_LLM_BASE_URL" would go and check the wrong line."""
        with pytest.raises(ValueError) as error:
            settings(**{field: "https://api.openai.com/v1"})

        assert name in str(error.value)

    @pytest.mark.parametrize(
        "field",
        ["ai_assistant_base_url", "ai_classifier_base_url"],
    )
    def test_credentials_in_the_url_are_refused_without_echoing_them(self, field: str) -> None:
        with pytest.raises(ValueError) as error:
            settings(**{field: "https://user:s3cret@127.0.0.1:11434"})

        assert "s3cret" not in str(error.value)

    @pytest.mark.parametrize(
        "field",
        ["ai_assistant_base_url", "ai_classifier_base_url"],
    )
    def test_the_endpoint_is_excluded_from_diagnostics(self, field: str) -> None:
        """A base URL can carry a deployment key in its path."""
        configured = settings(**{field: "http://127.0.0.1:11434/secret-path"})

        assert "secret-path" not in repr(configured)
        assert field not in configured.model_dump()

    def test_the_safe_summary_shows_scheme_and_host_only(self) -> None:
        configured = settings(
            ai_assistant_base_url="http://127.0.0.1:11434/secret-path",
            ai_assistant_model="a",
        )

        summary = configured.safe_summary()

        assert summary["ai_assistant_endpoint"] == "http://127.0.0.1:11434"
        assert "secret-path" not in str(summary)


class TestReadinessSeesAPerCapabilityGateway:
    def test_an_assistant_endpoint_alone_counts_as_configured(self) -> None:
        """A deployment can be fully configured with AI_LLM_BASE_URL empty.

        Reading "configured" from the shared variable would report such a
        deployment as having no AI at all.
        """
        configured = settings(ai_assistant_base_url=ASSISTANT, ai_assistant_model="qwen3:8b")

        assert configured.ai_llm_is_configured
        assert configured.ai_assistant_is_configured
        # ...and the classifier is still unconfigured, which is its own fact.
        assert not configured.ai_classifier_is_configured
