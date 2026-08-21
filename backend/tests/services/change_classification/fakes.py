"""Deterministic stand-ins for a local model.

No test downloads a model, opens a socket or needs an endpoint. Each fake
reproduces one thing a real local model actually does - answering well,
answering in a code fence, inventing a category, being unreachable - so the
service's behaviour is pinned against reality rather than against an
idealised model that always cooperates.

Every fake counts its calls, because "did the model get asked at all" is the
single most important assertion in this phase: the fingerprint exists to
prevent inference, and a test that cannot see the call count cannot prove it.
"""

from __future__ import annotations

import json
from typing import Any

from app.services.change_classification.exceptions import (
    ClassificationModelTimeoutError,
    ClassificationModelUnavailableError,
)
from app.services.change_classification.types import RawClassificationResponse


class CountingModel:
    """Base fake: records every prompt it was given."""

    model_id = "fake-local-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    @property
    def calls(self) -> int:
        return len(self.prompts)

    @property
    def last_prompt(self) -> str:
        return self.prompts[-1]

    def classify(self, prompt: str) -> RawClassificationResponse:  # pragma: no cover
        self.prompts.append(prompt)
        raise NotImplementedError


class FixedResponseModel(CountingModel):
    """Returns a fixed body verbatim, whatever it is."""

    def __init__(self, content: str, model_id: str = "fake-local-model") -> None:
        super().__init__()
        self.content = content
        self.model_id = model_id

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        return RawClassificationResponse(content=self.content, model_id=self.model_id)


class FixedLabelModel(FixedResponseModel):
    """A well-behaved model that answers with one label and confidence."""

    def __init__(
        self,
        label: str,
        confidence: float = 0.95,
        reason: str = "the change installs a newer version",
        model_id: str = "fake-local-model",
    ) -> None:
        super().__init__(
            json.dumps({"label": label, "confidence": confidence, "reason": reason}),
            model_id=model_id,
        )


class SequenceModel(CountingModel):
    """Answers differently on each call, for reclassification scenarios."""

    def __init__(self, *contents: str) -> None:
        super().__init__()
        self._contents = list(contents)

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        index = min(len(self.prompts) - 1, len(self._contents) - 1)
        return RawClassificationResponse(content=self._contents[index], model_id=self.model_id)


class LowConfidenceModel(FixedLabelModel):
    def __init__(self, label: str = "Migration", confidence: float = 0.20) -> None:
        super().__init__(label, confidence=confidence, reason="weak evidence")


class InvalidJsonModel(FixedResponseModel):
    def __init__(self) -> None:
        super().__init__("I think this is probably an upgrade of some kind.")


class InvalidLabelModel(FixedResponseModel):
    """Answers with a category outside the taxonomy."""

    def __init__(self, label: str = "Housekeeping") -> None:
        super().__init__(json.dumps({"label": label, "confidence": 0.99, "reason": "made up"}))


class InvalidConfidenceModel(FixedResponseModel):
    def __init__(self, confidence: Any = 95) -> None:
        super().__init__(
            json.dumps({"label": "Upgrade", "confidence": confidence, "reason": "percent"})
        )


class UnavailableModel(CountingModel):
    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        raise ClassificationModelUnavailableError("the local model could not be reached")


class TimeoutModel(CountingModel):
    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        raise ClassificationModelTimeoutError("the local model did not answer in time")


class FlakyModel(CountingModel):
    """Fails a set number of times, then answers. Exercises bounded retry."""

    def __init__(self, failures: int, label: str = "Upgrade") -> None:
        super().__init__()
        self._remaining_failures = failures
        self._body = json.dumps({"label": label, "confidence": 0.9, "reason": "ok"})

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        if self._remaining_failures > 0:
            self._remaining_failures -= 1
            raise ClassificationModelUnavailableError("temporarily unreachable")
        return RawClassificationResponse(content=self._body, model_id=self.model_id)


class ExplodingModel(CountingModel):
    """Raises something the service does not expect at all.

    Used to prove the sync survives a bug in the classifier, not only a
    well-behaved transport failure.
    """

    def classify(self, prompt: str) -> RawClassificationResponse:
        self.prompts.append(prompt)
        raise RuntimeError("classifier bug")


__all__ = [
    "CountingModel",
    "ExplodingModel",
    "FixedLabelModel",
    "FixedResponseModel",
    "FlakyModel",
    "InvalidConfidenceModel",
    "InvalidJsonModel",
    "InvalidLabelModel",
    "LowConfidenceModel",
    "SequenceModel",
    "TimeoutModel",
    "UnavailableModel",
]
