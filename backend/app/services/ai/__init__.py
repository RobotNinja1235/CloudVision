"""AI capability contracts.

Configuration and boundaries only. This package makes no inference call, no
embedding call and no network request of any kind; the implementations
arrive with the phases that own them.
"""

from __future__ import annotations

from app.services.ai.embedding_types import (
    BACKEND_DISABLED,
    EmbeddingBackend,
    EmbeddingBackendConfig,
)
from app.services.ai.gateway_types import LLMGateway, LLMGatewayConfig

__all__ = [
    "BACKEND_DISABLED",
    "EmbeddingBackend",
    "EmbeddingBackendConfig",
    "LLMGateway",
    "LLMGatewayConfig",
]
