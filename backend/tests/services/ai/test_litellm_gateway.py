"""The shared LiteLLM-compatible transport.

A fake `httpx` transport throughout: no socket, no gateway, no key. What is
under test is the wire contract - what goes out, what comes back, and what a
failure is allowed to say about itself.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.services.ai.exceptions import (
    LLMGatewayTimeoutError,
    LLMGatewayUnavailableError,
)
from app.services.ai.gateway_types import LLMGatewayConfig
from app.services.ai.litellm_gateway import COMPLETIONS_PATH, LiteLLMGateway

BASE_URL = "https://models.ai-services.company-name/v1"
MODEL = "qwen3.6-27B-FP8"
SECRET = "sk-not-a-real-key-0123456789"


def config(**overrides: Any) -> LLMGatewayConfig:
    values: dict[str, Any] = {
        "gateway_type": "litellm",
        "base_url": BASE_URL,
        "classifier_model": MODEL,
        "timeout_seconds": 5.0,
    }
    values.update(overrides)
    return LLMGatewayConfig(**values)


def envelope(content: str, *, model: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"choices": [{"message": {"content": content}}]}
    if model is not None:
        body["model"] = model
    return body


class Recorder:
    """Captures the outbound request and returns a scripted response."""

    def __init__(self, response: httpx.Response | Exception) -> None:
        self.response = response
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if isinstance(self.response, Exception):
                raise self.response
            return self.response

        return httpx.MockTransport(handle)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    def payload(self) -> dict[str, Any]:
        return json.loads(self.last.content)


def gateway(recorder: Recorder, *, api_key: str | None = SECRET, **cfg: Any) -> LiteLLMGateway:
    return LiteLLMGateway(
        config(**cfg),
        MODEL,
        api_key=SecretStr(api_key) if api_key else None,
        transport=recorder.transport(),
    )


class TestRequest:
    def test_the_configured_model_is_sent(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("classify this")

        assert recorder.payload()["model"] == MODEL

    def test_the_prompt_is_sent_as_a_user_message(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("classify this")

        messages = recorder.payload()["messages"]
        assert messages == [{"role": "user", "content": "classify this"}]

    def test_it_posts_to_the_openai_compatible_path(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("x")

        assert recorder.last.url.path.endswith(COMPLETIONS_PATH)
        assert recorder.last.method == "POST"

    def test_sampling_is_off_so_a_classification_is_reproducible(self) -> None:
        # The same record must not land in different categories on different
        # runs; an operational decision has to be repeatable.
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("x")

        assert recorder.payload()["temperature"] == 0
        assert recorder.payload()["stream"] is False


class TestTheAnswerIsBounded:
    """A timeout decides how long we wait; only a ceiling decides how long it runs.

    Measured on this deployment: a request with no ceiling generated 15,675
    tokens against a 4,096-token server context from a 1,325-token prompt. Once
    generation crossed the context, llama.cpp shifted it and kept four tokens -
    discarding the instructions and the question - so the model had nothing left
    telling it to stop. The client gave up at 120 seconds and the user got a
    degraded answer; the same question answers in eight seconds when bounded.

    The GPU was not slow during any of that: 134 tokens/second throughout.
    """

    def test_a_configured_ceiling_is_sent(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder, max_output_tokens=2048).complete("x")

        assert recorder.payload()["max_tokens"] == 2048

    def test_no_ceiling_means_the_field_is_absent_rather_than_null(self) -> None:
        """A gateway that does not understand the field must be unaffected.

        Sending ``"max_tokens": null`` is not the same as sending nothing: some
        OpenAI-compatible servers reject an explicit null.
        """
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder, max_output_tokens=None).complete("x")

        assert "max_tokens" not in recorder.payload()


class TestThinkingIsOptional:
    """Thinking is paid for out of the output ceiling, so it has to be switchable.

    On the development server a reasoning model asked to choose three numbers spent
    700 tokens thinking, and on a harder question it spent the whole ceiling and
    answered nothing. ``reasoning_effort="none"`` made the same choice in 13 tokens.
    """

    def test_a_configured_effort_is_sent(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder, reasoning_effort="none").complete("x")

        assert recorder.payload()["reasoning_effort"] == "none"

    def test_no_effort_means_the_field_is_absent_rather_than_null(self) -> None:
        """A gateway that does not know the field must be sent nothing, not a null."""
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("x")

        assert "reasoning_effort" not in recorder.payload()


class TestAuthentication:
    def test_the_key_goes_into_the_authorization_header_and_nowhere_else(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder).complete("x")

        assert recorder.last.headers["Authorization"] == f"Bearer {SECRET}"
        assert SECRET not in recorder.last.content.decode()
        assert SECRET not in str(recorder.last.url)

    def test_no_header_is_sent_when_no_key_is_configured(self) -> None:
        # A gateway on the same host may need none, and sending an empty
        # bearer would be a confusing 401 rather than an honest anonymous call.
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        gateway(recorder, api_key=None).complete("x")

        assert "Authorization" not in recorder.last.headers

    def test_the_key_is_unwrapped_only_at_the_wire(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))
        client = gateway(recorder)

        assert SECRET not in repr(client)
        assert SECRET not in str(vars(client).get("_model", ""))


class TestResponse:
    def test_a_valid_envelope_is_accepted(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope('{"label":"Upgrade"}')))

        completion = gateway(recorder).complete("x")

        assert completion.content == '{"label":"Upgrade"}'
        assert completion.latency_ms >= 0

    def test_the_provider_reported_model_becomes_provenance(self) -> None:
        # An alias resolves to a concrete build; provenance should record
        # which one actually answered.
        recorder = Recorder(httpx.Response(200, json=envelope("ok", model="qwen3.6-27B-FP8-0142")))

        assert gateway(recorder).complete("x").model_id == "qwen3.6-27B-FP8-0142"

    def test_it_falls_back_to_the_configured_alias(self) -> None:
        recorder = Recorder(httpx.Response(200, json=envelope("ok")))

        assert gateway(recorder).complete("x").model_id == MODEL

    @pytest.mark.parametrize(
        "body",
        [
            {"choices": []},
            {"choices": [{}]},
            {"choices": [{"message": {}}]},
            {"no_choices": True},
        ],
    )
    def test_a_malformed_envelope_is_a_transport_failure(self, body: dict[str, Any]) -> None:
        recorder = Recorder(httpx.Response(200, json=body))

        with pytest.raises(LLMGatewayUnavailableError, match="unrecognised envelope"):
            gateway(recorder).complete("x")

    def test_a_null_content_is_an_unusable_answer_not_a_broken_gateway(self) -> None:
        """The layering that keeps a real outage visible.

        A structurally valid envelope carrying `null` content is what some
        providers return for a refusal or a tool call. The gateway answered;
        the answer is unusable. Calling that "unavailable" would file a
        working endpoint under the same counter as a dead one, and hide a
        genuine outage in the noise. The parser rejects the empty content.
        """
        recorder = Recorder(httpx.Response(200, json={"choices": [{"message": {"content": None}}]}))

        completion = gateway(recorder).complete("x")

        assert completion.content == ""

    def test_a_non_json_body_is_a_transport_failure(self) -> None:
        recorder = Recorder(httpx.Response(200, text="<html>gateway error</html>"))

        with pytest.raises(LLMGatewayUnavailableError):
            gateway(recorder).complete("x")


class TestFailures:
    @pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
    def test_client_errors_surface_as_unavailable(self, status: int) -> None:
        recorder = Recorder(httpx.Response(status, json={"error": SECRET}))

        with pytest.raises(LLMGatewayUnavailableError) as caught:
            gateway(recorder).complete("x")

        message = str(caught.value)
        assert str(status) in message
        # The body is never echoed: a provider error can quote the request,
        # and the request carried the key.
        assert SECRET not in message

    @pytest.mark.parametrize("status", [500, 502, 503])
    def test_server_errors_surface_as_unavailable(self, status: int) -> None:
        recorder = Recorder(httpx.Response(status, text="upstream down"))

        with pytest.raises(LLMGatewayUnavailableError, match=str(status)):
            gateway(recorder).complete("x")

    def test_a_timeout_is_its_own_failure(self) -> None:
        # Distinct from unavailable: a slow model and a wrong endpoint need
        # different operator responses.
        recorder = Recorder(httpx.TimeoutException("too slow"))

        with pytest.raises(LLMGatewayTimeoutError, match="did not answer in time"):
            gateway(recorder).complete("x")

    def test_a_transport_error_names_the_type_not_the_url(self) -> None:
        recorder = Recorder(httpx.ConnectError("connection refused"))

        with pytest.raises(LLMGatewayUnavailableError) as caught:
            gateway(recorder).complete("x")

        message = str(caught.value)
        assert "ConnectError" in message
        # An httpx message carries the full URL, and a gateway URL can hold a
        # deployment key in its path.
        assert "models.ai-services" not in message
        assert BASE_URL not in message

    def test_no_failure_message_contains_the_key(self) -> None:
        for response in (
            httpx.Response(401, json={"error": "invalid api key"}),
            httpx.Response(500, text="boom"),
            httpx.ConnectError("refused"),
            httpx.TimeoutException("slow"),
        ):
            recorder = Recorder(response)
            with pytest.raises(Exception) as caught:  # noqa: B017 - any gateway error
                gateway(recorder).complete("x")
            assert SECRET not in str(caught.value)


class TestNothingRendersTheEndpoint:
    """Two leaks the adversarial review found after the obvious ones were shut.

    `Settings` hides the gateway URL from `repr` and `model_dump` because its
    path can carry a deployment key. Both of these were ways the value got out
    anyway - one layer down, where nobody was looking.
    """

    PATH_SECRET = "sk-path-SENTINEL-42"

    def url(self) -> str:
        return f"https://gw.example/v1/{self.PATH_SECRET}"

    def test_the_config_dataclass_does_not_render_the_url(self) -> None:
        """A dataclass renders every field unless told not to.

        `gateway_config()` copies the raw URL out of `Settings`, so the
        protection one layer up ended at the copy.
        """
        config = LLMGatewayConfig(
            gateway_type="litellm", base_url=self.url(), classifier_model=MODEL
        )

        assert self.PATH_SECRET not in repr(config)
        assert self.PATH_SECRET not in str(config)
        # And the model alias, which is provenance, is still visible.
        assert MODEL in repr(config)

    def test_the_config_offers_a_sanitized_view_instead(self) -> None:
        config = LLMGatewayConfig(
            gateway_type="litellm", base_url=self.url(), classifier_model=MODEL
        )

        assert config.sanitised_endpoint() == "https://gw.example"
        assert config.base_url == self.url()

    def test_a_transport_failure_traceback_carries_no_url(self) -> None:
        """`raise ... from exc` renders the cause, and httpx quotes the URL.

        `str(error)` was already clean. The full traceback was not - and
        `logger.exception` prints the full traceback.
        """
        import traceback

        def boom(request: httpx.Request) -> httpx.Response:
            # httpx composes messages like this itself; the transport cannot
            # choose which form a real failure takes.
            raise httpx.ConnectError(f"Failed to establish connection to {request.url}")

        config = LLMGatewayConfig(
            gateway_type="litellm", base_url=self.url(), classifier_model=MODEL
        )
        client = LiteLLMGateway(
            config, MODEL, api_key=SecretStr(SECRET), transport=httpx.MockTransport(boom)
        )

        with pytest.raises(LLMGatewayUnavailableError) as caught:
            client.complete("x")

        rendered = "".join(
            traceback.format_exception(type(caught.value), caught.value, caught.value.__traceback__)
        )
        assert self.PATH_SECRET not in rendered
        assert SECRET not in rendered
        assert "gw.example" not in rendered
        # The diagnostically useful part survives.
        assert "ConnectError" in rendered

    def test_a_timeout_traceback_carries_no_url(self) -> None:
        import traceback

        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout(f"timed out reaching {request.url}")

        config = LLMGatewayConfig(
            gateway_type="litellm", base_url=self.url(), classifier_model=MODEL
        )
        client = LiteLLMGateway(
            config, MODEL, api_key=SecretStr(SECRET), transport=httpx.MockTransport(boom)
        )

        with pytest.raises(LLMGatewayTimeoutError) as caught:
            client.complete("x")

        rendered = "".join(
            traceback.format_exception(type(caught.value), caught.value, caught.value.__traceback__)
        )
        assert self.PATH_SECRET not in rendered
        assert "gw.example" not in rendered

    def test_an_unparseable_body_traceback_carries_no_response(self) -> None:
        # A JSON decode error quotes the document it failed on, and that
        # document is a provider response.
        import traceback

        recorder = Recorder(httpx.Response(200, text=f"not json {SECRET}"))
        config = LLMGatewayConfig(
            gateway_type="litellm", base_url=self.url(), classifier_model=MODEL
        )
        client = LiteLLMGateway(
            config, MODEL, api_key=SecretStr(SECRET), transport=recorder.transport()
        )

        with pytest.raises(LLMGatewayUnavailableError) as caught:
            client.complete("x")

        rendered = "".join(
            traceback.format_exception(type(caught.value), caught.value, caught.value.__traceback__)
        )
        assert SECRET not in rendered
