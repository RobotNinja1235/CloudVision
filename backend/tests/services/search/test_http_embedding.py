"""The real embedding backend, against a scripted service.

Every test here drives the actual `httpx.Client` through a mock transport
rather than mocking the backend itself. The things most likely to be wrong in
a client like this - the order vectors come back in, how a batch is split, what
an error message carries - are all properties of the code between the payload
and the parsed response, and a mocked client removes exactly that code from the
test.

The one behaviour worth stating twice: **order is a contract**. The caller
pairs the returned vectors with its own list positionally, so a response that
came back out of order would attach every vector to the wrong document, and
each vector would still be individually valid. Nothing downstream could catch
it; the answers would simply be wrong.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.http_embedding import (
    EMBEDDINGS_PATH,
    HTTP_BACKEND,
    OpenAICompatibleEmbeddingBackend,
)

BASE_URL = "http://127.0.0.1:8080"


class Service:
    """A scripted embeddings endpoint, and a record of what it was sent."""

    def __init__(
        self,
        *,
        dimension: int = 4,
        model: str = "e5-local",
        status_code: int = 200,
        body: Any | None = None,
        shuffle: bool = False,
        error: Exception | None = None,
    ) -> None:
        self.dimension = dimension
        self.model = model
        self.status_code = status_code
        self.body = body
        self.shuffle = shuffle
        self.error = error
        self.requests: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.error is not None:
            raise self.error
        payload = json.loads(request.content)
        self.requests.append(payload)
        self.headers.append(request.headers)
        if self.body is not None:
            return httpx.Response(self.status_code, json=self.body)
        if self.status_code >= 400:
            return httpx.Response(self.status_code, json={"error": "nope"})

        inputs = payload["input"]
        items = [
            {
                "index": position,
                "embedding": [float(position + 1)] * self.dimension,
            }
            for position in range(len(inputs))
        ]
        if self.shuffle:
            # A service is allowed to answer in any order; the `index` is what
            # says which input each item belongs to.
            items = list(reversed(items))
        return httpx.Response(200, json={"model": self.model, "data": items})


def backend(service: Service, **kwargs: Any) -> OpenAICompatibleEmbeddingBackend:
    return OpenAICompatibleEmbeddingBackend(
        base_url=BASE_URL,
        model=kwargs.pop("model", "e5-local"),
        transport=service.transport(),
        **kwargs,
    )


class TestItSpeaksTheProtocol:
    def test_it_posts_the_openai_shaped_body(self) -> None:
        service = Service()
        result = backend(service).embed(["one", "two"])

        # The probe first, then the batch.
        assert service.requests[-1]["model"] == "e5-local"
        assert service.requests[-1]["input"] == ["one", "two"]
        assert len(result.vectors) == 2

    def test_it_calls_the_embeddings_path(self) -> None:
        seen: list[str] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}]})

        client = OpenAICompatibleEmbeddingBackend(
            base_url=BASE_URL, model="m", transport=httpx.MockTransport(handle)
        )
        client.embed(["x"])

        assert seen[0] == EMBEDDINGS_PATH

    def test_it_sends_the_key_as_a_bearer_header(self) -> None:
        service = Service()
        backend(service, api_key=SecretStr("s3cret-key")).embed(["x"])

        assert service.headers[0]["authorization"] == "Bearer s3cret-key"

    def test_it_sends_no_authorization_when_there_is_no_key(self) -> None:
        service = Service()
        backend(service).embed(["x"])

        assert "authorization" not in service.headers[0]


class TestIdentityIsDiscovered:
    def test_the_dimension_comes_from_the_service(self) -> None:
        """Never a constant, and never the configured value alone.

        `Vector()` accepts any width, so a wrong dimension does not fail - it
        defines a vector space nothing else is comparable to.
        """
        assert backend(Service(dimension=384)).dimension == 384

    def test_the_dimension_is_learned_once(self) -> None:
        service = Service()
        client = backend(service)

        # Reading the property is what triggers the probe, so these are
        # calls rather than assertions.
        assert client.dimension == client.dimension
        client.embed(["a"])

        # One probe, one batch. A property that re-probed would put a network
        # call behind an attribute access.
        assert len(service.requests) == 2

    def test_a_configured_dimension_that_disagrees_is_an_error(self) -> None:
        with pytest.raises(EmbeddingBackendError, match="EMBEDDING_DIMENSION"):
            assert backend(Service(dimension=768), expected_dimension=1024).dimension

    def test_a_configured_dimension_that_agrees_is_accepted(self) -> None:
        assert backend(Service(dimension=768), expected_dimension=768).dimension == 768

    def test_the_model_alias_is_the_identity_not_what_answered(self) -> None:
        """The alias is stable; a resolved build name is not.

        The alias is part of the compatibility key, so following the service
        would invalidate a good index the first time a provider renamed a
        build.
        """
        client = backend(Service(model="e5-local-2024-06-b"), model="e5-local")

        assert client.model_id == "e5-local"
        assert client.model_version == "e5-local-2024-06-b"

    def test_an_echoed_alias_is_not_recorded_as_a_version(self) -> None:
        client = backend(Service(model="e5-local"), model="e5-local")

        assert client.model_version is None

    def test_it_reports_its_own_backend_type(self) -> None:
        assert backend(Service()).backend_type == HTTP_BACKEND


class TestOrderAndBatching:
    def test_vectors_come_back_in_input_order(self) -> None:
        service = Service(shuffle=True)

        result = backend(service).embed(["first", "second", "third"])

        # Item n was built as [n+1]*dimension, so input order is recoverable.
        assert [vector[0] for vector in result.vectors] == [1.0, 2.0, 3.0]

    def test_a_large_input_is_split_into_batches(self) -> None:
        service = Service()
        client = backend(service, batch_size=2)

        result = client.embed(["a", "b", "c", "d", "e"])

        # The probe, then three batches of 2, 2 and 1.
        batches = [payload["input"] for payload in service.requests[1:]]
        assert batches == [["a", "b"], ["c", "d"], ["e"]]
        assert len(result.vectors) == 5

    def test_an_empty_input_makes_no_embedding_request(self) -> None:
        service = Service()

        result = backend(service).embed([])

        assert result.vectors == ()
        # Only the identity probe. Asking a model to embed nothing burns a
        # round trip to be told nothing.
        assert len(service.requests) == 1

    def test_every_vector_carries_the_identity(self) -> None:
        result = backend(Service(dimension=4, model="srv"), model="cfg").embed(["a"])

        assert result.model_id == "cfg"
        assert result.model_version == "srv"
        assert result.dimension == 4


class TestFailuresAreHonestAndQuiet:
    def test_a_rejected_request_reports_the_status_only(self) -> None:
        with pytest.raises(EmbeddingBackendError) as error:
            backend(Service(status_code=401)).embed(["x"])

        assert "401" in str(error.value)
        # The body could echo the key back.
        assert "nope" not in str(error.value)

    def test_a_timeout_is_reported_without_the_url(self) -> None:
        service = Service(error=httpx.ConnectTimeout("timed out"))

        with pytest.raises(EmbeddingBackendError) as error:
            backend(service).embed(["x"])

        assert "did not answer in time" in str(error.value)
        assert BASE_URL not in str(error.value)

    def test_a_transport_failure_is_reported_without_the_url(self) -> None:
        service = Service(error=httpx.ConnectError("refused"))

        with pytest.raises(EmbeddingBackendError) as error:
            backend(service).embed(["x"])

        assert BASE_URL not in str(error.value)

    def test_the_error_never_carries_the_key(self) -> None:
        service = Service(status_code=403)

        with pytest.raises(EmbeddingBackendError) as error:
            backend(service, api_key=SecretStr("s3cret-key")).embed(["x"])

        assert "s3cret-key" not in str(error.value)

    def test_a_wrong_count_is_refused(self) -> None:
        service = Service(body={"model": "m", "data": [{"index": 0, "embedding": [1.0]}]})

        with pytest.raises(EmbeddingBackendError, match="for 2 inputs"):
            client = backend(service)
            # The probe succeeds (one input, one vector); the batch does not.
            client.embed(["a", "b"])

    def test_a_non_numeric_vector_is_refused(self) -> None:
        service = Service(body={"model": "m", "data": [{"index": 0, "embedding": ["nan-ish"]}]})

        with pytest.raises(EmbeddingBackendError, match="non-numeric"):
            assert backend(service).dimension

    def test_an_unrecognised_envelope_is_refused(self) -> None:
        service = Service(body={"unexpected": True})

        with pytest.raises(EmbeddingBackendError):
            assert backend(service).dimension

    def test_a_model_is_required(self) -> None:
        with pytest.raises(EmbeddingBackendError, match="EMBEDDING_MODEL"):
            OpenAICompatibleEmbeddingBackend(base_url=BASE_URL, model="")
