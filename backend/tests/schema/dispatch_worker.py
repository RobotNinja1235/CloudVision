"""One process of the cross-process dispatch test: ask for a claimed table at a given moment.

Run as ``python -m tests.schema.dispatch_worker`` with the test database in ``DATABASE_URL`` and
``WORKER_HOST`` / ``WORKER_NOW`` / ``WORKER_START_AT`` (an epoch second to wait for, so every
process asks at the same moment) in the environment. Prints one JSON line: how the gate
answered and how many requests actually reached the far side.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

import httpx

from app.db.session import get_session_factory
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowDispatchRefused
from app.services.sync.dispatch_gate import MODE_ENFORCE, SlotDispatchGate
from app.services.sync.slots import SlotBudget


def main() -> int:
    host = os.environ["WORKER_HOST"]
    now = datetime.fromisoformat(os.environ["WORKER_NOW"])
    start_at = float(os.environ["WORKER_START_AT"])
    factory = get_session_factory()
    budget = SlotBudget(factory, interval_seconds=3600, source_instance=host, clock=lambda: now)
    gate = SlotDispatchGate(factory, budget, mode=MODE_ENFORCE, clock=lambda: now)
    reached: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        reached.append(request.url.path)
        return httpx.Response(200, json={"result": []}, headers={"X-Total-Count": "0"})

    client = ServiceNowClient(
        ServiceNowConfig(base_url=f"https://{host}", username="u", password="p", max_retries=0),
        transport=httpx.MockTransport(handle),
    )
    budget.anchor()  # the anchor is read before the race, so the race is about the claim
    while time.time() < start_at:
        time.sleep(0.005)
    outcome = "sent"
    with access.synchronization(access.CONTEXT_SCHEDULED, gate=gate):
        try:
            client.get_records("incident", fields=["sys_id"], limit=1)
        except ServiceNowDispatchRefused as refused:
            outcome = refused.reason
    print(json.dumps({"outcome": outcome, "reached": len(reached)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
