"""A redirect is not followed into a second request (spec T08).

The client is built with ``follow_redirects=False``. This is the wire count that says so: an answer
that redirects makes exactly one request, the redirect is an error and not a second GET, and the
dispatch gate - which would have counted a second request against the table's one - is never asked
for it.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowError


def client_for(handler: httpx.MockTransport) -> ServiceNowClient:
    config = ServiceNowConfig(
        base_url="https://cloudvision-demo.invalid",
        username="u",
        password="p",
        max_retries=2,
        retry_backoff_seconds=0.0,
    )
    return ServiceNowClient(config, transport=handler, sleep=lambda _s: None)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_makes_one_request_and_an_error(status: int) -> None:
    reached: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        reached.append(request.url.path)
        return httpx.Response(status, headers={"Location": "https://elsewhere.invalid/next"})

    client = client_for(httpx.MockTransport(handle))

    with pytest.raises(ServiceNowError):
        client.get_records("incident", limit=1)

    assert reached == ["/api/now/table/incident"]
    context = access.current()
    assert context is not None and context.ledger.by_table() == {"incident": 1}
