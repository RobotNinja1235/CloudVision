"""Read-only ServiceNow integration.

CloudVision never writes to ServiceNow. Only read operations are exported, and
:class:`~app.services.servicenow.client.ReadOnlyTransport` blocks any non-GET
request before it reaches the network.
"""

from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.discovery import DiscoveryEngine, discover
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowAuthorizationError,
    ServiceNowConfigurationError,
    ServiceNowConnectionError,
    ServiceNowError,
    ServiceNowNotFoundError,
    ServiceNowRateLimitError,
    ServiceNowReadOnlyViolation,
    ServiceNowResponseError,
    ServiceNowTimeoutError,
    ServiceNowUnavailableError,
)
from app.services.servicenow.models import (
    DiscoveredField,
    DiscoveredTable,
    LogicalDataset,
    ServiceNowDiscoveryResult,
)
from app.services.servicenow.source_schema import (
    ResolvedServiceNowSchema,
    ResolvedTable,
    load_resolved_schema,
)

__all__ = [
    "DiscoveredField",
    "DiscoveredTable",
    "DiscoveryEngine",
    "LogicalDataset",
    "ResolvedServiceNowSchema",
    "ResolvedTable",
    "ServiceNowAuthenticationError",
    "ServiceNowAuthorizationError",
    "ServiceNowClient",
    "ServiceNowConfig",
    "ServiceNowConfigurationError",
    "ServiceNowConnectionError",
    "ServiceNowDiscoveryResult",
    "ServiceNowError",
    "ServiceNowNotFoundError",
    "ServiceNowRateLimitError",
    "ServiceNowReadOnlyViolation",
    "ServiceNowResponseError",
    "ServiceNowTimeoutError",
    "ServiceNowUnavailableError",
    "discover",
    "load_resolved_schema",
]
