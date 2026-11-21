"""Reading what Grafana holds, beyond the panels the DCI source names.

The DCI source reads two things: the configured dashboard and the queries of the configured panels.
It knows what it was told to look for, and when Grafana answers in another shape it can say only
that the answer was rejected. The owner asked to be able to see what Grafana returns, in general, so
that the company's Grafana - which answers differently from the one the contract was written against
- can be understood and worked with (2026-11-21).

An inspection reads, in this order, and keeps every answer (:mod:`app.services.dci.captures`):

1. ``GET /api/health`` - the version Grafana says it is;
2. ``GET /api/search`` - the dashboards the token can see, with their folders and tags: how an
   operator who does not yet know the dashboard's uid finds it;
3. ``GET /api/datasources`` - the datasources, by name and type (the token usually may not; the
   refusal is kept, because it says which permission is missing);
4. ``GET /api/dashboards/uid/<uid>`` - the configured dashboard, with all its panels and variables;
5. ``POST /api/ds/query`` once per panel - what each panel's own queries return, whether or not the
   DCI source reads that panel.

All of it is read-only: the transport lets nothing but a ``GET`` and the query API's ``POST`` (which
runs a query and changes nothing) leave the process. It is bounded - a number of panels, a time
budget, and a stop after repeated failures - because it asks of the company's Grafana what a person
opening the dashboard would ask of it, and no more.

It needs only an address and a token. The dashboard is optional: without one the inspection stops
after the search, and the search is what names it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.dci import GRAFANA_PHASE_INSPECTION
from app.services.dci import contract
from app.services.dci.captures import (
    ERROR_NOT_ASKED,
    PURPOSE_DASHBOARD,
    PURPOSE_DATASOURCES,
    PURPOSE_HEALTH,
    PURPOSE_SEARCH,
    Exchange,
    GrafanaCaptureStore,
    Recorder,
    latest_request_at,
    panel_purpose,
)
from app.services.dci.grafana import (
    QUERY_PATH,
    GrafanaClient,
    GrafanaEndpoint,
    GrafanaSourceError,
    redact,
)
from app.services.dci.source import panels_of

logger = get_logger(__name__)

COMPONENT = "grafana_inspection"

HEALTH_PATH = "/api/health"
SEARCH_PATH = "/api/search"
DATASOURCES_PATH = "/api/datasources"

#: How many dashboards one search lists. A Grafana with more is read in its own order.
SEARCH_LIMIT = 200

#: The whole reading may take this long; what it has not asked by then is named, not asked.
DEFAULT_BUDGET_SECONDS = 120.0

#: This many panel requests failing one after another stops the reading: a token that is refused or
#: a Grafana that is down is refused or down for the next panel too, and asking forty times says it
#: forty times.
STOP_AFTER_FAILURES = 3

#: Failures that say "not this panel's fault".
_SYSTEMIC = frozenset(
    {
        contract.ERROR_AUTHENTICATION,
        contract.ERROR_AUTHORIZATION,
        contract.ERROR_TLS,
        contract.ERROR_TIMEOUT,
        contract.ERROR_CONNECTION,
        contract.ERROR_RATE_LIMITED,
    }
)

STATUS_DONE = "done"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
STATUS_NOT_DUE = "not_due"


@dataclass(frozen=True)
class InspectionOutcome:
    """What one inspection did. Counts and a word; never a credential and never an answer."""

    status: str
    requests: int = 0
    failed: int = 0
    panels_total: int = 0
    panels_asked: int = 0
    panels_not_asked: int = 0
    elapsed_ms: int = 0
    reason: str | None = None

    def as_detail(self) -> dict[str, Any]:
        return {
            "inspection": self.status,
            "requests": self.requests,
            "failed": self.failed,
            "panels_total": self.panels_total,
            "panels_asked": self.panels_asked,
            "panels_not_asked": self.panels_not_asked,
        }


ClientFactory = Callable[[GrafanaEndpoint, Recorder], GrafanaClient]


def _default_client(access: GrafanaEndpoint, recorder: Recorder) -> GrafanaClient:
    return GrafanaClient(access, recorder=recorder)


class _Counting:
    """The recorder the inspection hands the client: it keeps the store's rows and counts them."""

    def __init__(self, store: Recorder) -> None:
        self._store = store
        self.requests = 0
        self.failed = 0

    def __call__(self, exchange: Exchange) -> None:
        if exchange.error_kind != ERROR_NOT_ASKED:
            self.requests += 1
            if exchange.error_kind is not None or (exchange.status_code or 0) >= 400:
                self.failed += 1
        self._store(exchange)


def _not_asked(purpose: str, reason: str, at: datetime) -> Exchange:
    """A row that says why a request was not sent, so the window can say it too."""
    return Exchange(
        purpose=purpose,
        method="POST",
        path=QUERY_PATH,
        request_body=None,
        started_at=at,
        elapsed_ms=0,
        attempts=0,
        status_code=None,
        error_kind=ERROR_NOT_ASKED,
        error_message=reason,
        body_text=None,
        response_bytes=None,
        content_type=None,
    )


def panel_queries(panel: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """The queries a panel runs, as Grafana would send them - or why they cannot be sent.

    More lenient than the DCI source's own reading, which refuses what it cannot be sure of: an
    inspection wants to see whatever Grafana will answer. What it still cannot do is guess: a
    datasource named by a dashboard variable is resolved by the browser, and the API has no way to.
    """
    targets = [target for target in (panel.get("targets") or []) if isinstance(target, dict)]
    if not targets:
        return [], "the panel has no query"
    queries: list[dict[str, Any]] = []
    for index, target in enumerate(targets):
        datasource = target.get("datasource") or panel.get("datasource")
        uid = datasource.get("uid") if isinstance(datasource, dict) else None
        if not isinstance(uid, str) or not uid or uid.startswith("$"):
            return (
                [],
                "the datasource is named by a dashboard variable, which only the browser resolves",
            )
        ref = target.get("refId")
        queries.append(
            {
                **target,
                "refId": ref
                if isinstance(ref, str) and ref.strip()
                else chr(ord("A") + index % 26),
                "datasource": datasource,
            }
        )
    return queries, None


class GrafanaInspector:
    """One reading of Grafana, and the rule for when the scheduler owes one."""

    def __init__(
        self,
        access: GrafanaEndpoint,
        *,
        dashboard_uid: str | None,
        sessions: sessionmaker[Session],
        keep_bytes: int,
        max_panels: int = 30,
        interval_hours: int = 24,
        budget_seconds: float = DEFAULT_BUDGET_SECONDS,
        client_factory: ClientFactory = _default_client,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._access = access
        self._dashboard_uid = (dashboard_uid or "").strip() or None
        self._sessions = sessions
        self._keep = keep_bytes
        self._max_panels = max(1, max_panels)
        self._interval = timedelta(hours=interval_hours)
        self._budget = budget_seconds
        self._client_factory = client_factory
        self._clock = clock

    # -- when -----------------------------------------------------------------------------------

    def due(self) -> bool:
        """Whether the scheduler owes a reading: none was made yet, or the last is too old.

        ``GRAFANA_INSPECTION_INTERVAL_HOURS=0``: never from the scheduler (the command still can).
        """
        if self._interval <= timedelta(0):
            return False
        last = latest_request_at(
            self._sessions, host=self._access.host, phase=GRAFANA_PHASE_INSPECTION
        )
        return last is None or self._clock() - last >= self._interval

    # -- the reading ----------------------------------------------------------------------------

    def run(self, *, force: bool = False) -> InspectionOutcome:
        """Read Grafana once, panel by panel, keeping every answer. Never raises."""
        if not force and not self.due():
            return InspectionOutcome(STATUS_NOT_DUE, reason="not_due")
        # Real time, not the injected clock: it is compared with the moment each request was made.
        started_at = datetime.now(UTC)
        began = time.monotonic()
        store = GrafanaCaptureStore(
            self._sessions,
            host=self._access.host,
            phase=GRAFANA_PHASE_INSPECTION,
            token=self._access.token,
            keep_bytes=self._keep,
        )
        counting = _Counting(store)
        panels_total = asked = skipped = 0
        reason: str | None = None
        try:
            with self._client_factory(self._access, counting) as client:
                self._read(client, HEALTH_PATH, PURPOSE_HEALTH, None)
                self._read(
                    client,
                    SEARCH_PATH,
                    PURPOSE_SEARCH,
                    {"type": "dash-db", "limit": str(SEARCH_LIMIT)},
                )
                self._read(client, DATASOURCES_PATH, PURPOSE_DATASOURCES, None)
                if self._dashboard_uid is None:
                    reason = "no_dashboard"
                else:
                    panels_total, asked, skipped, reason = self._read_dashboard(
                        client, counting, began
                    )
        except Exception as exc:  # noqa: BLE001 - an inspection must never end the schedule
            logger.warning(
                "grafana_inspection_crashed",
                extra={"component": COMPONENT, "error": redact(exc, self._access.token)},
                exc_info=True,
            )
            return InspectionOutcome(
                STATUS_FAILED,
                requests=counting.requests,
                failed=counting.failed,
                elapsed_ms=int((time.monotonic() - began) * 1000),
                reason="exception",
            )
        finally:
            store.prune(older_than=started_at)

        status = STATUS_DONE if counting.failed == 0 and skipped == 0 else STATUS_PARTIAL
        if counting.requests and counting.failed == counting.requests:
            status = STATUS_FAILED
        outcome = InspectionOutcome(
            status,
            requests=counting.requests,
            failed=counting.failed,
            panels_total=panels_total,
            panels_asked=asked,
            panels_not_asked=skipped,
            elapsed_ms=int((time.monotonic() - began) * 1000),
            reason=reason,
        )
        logger.info(
            "grafana_inspection_finished",
            extra={"component": COMPONENT, "host": self._access.host, **outcome.as_detail()},
        )
        return outcome

    def _read(
        self,
        client: GrafanaClient,
        path: str,
        purpose: str,
        params: dict[str, str] | None,
    ) -> Any | None:
        """One ``GET``, kept whether it worked or not; the answer or None."""
        try:
            return client.read_json(path, purpose=purpose, params=params)
        except GrafanaSourceError:
            # Already reported to the store with Grafana's own words; the reading goes on.
            return None

    def _read_dashboard(
        self, client: GrafanaClient, counting: _Counting, began: float
    ) -> tuple[int, int, int, str | None]:
        """The dashboard and each of its panels: (panels, asked, not asked, why it stopped)."""
        assert self._dashboard_uid is not None
        try:
            dashboard = client.get_dashboard(self._dashboard_uid, purpose=PURPOSE_DASHBOARD)
        except GrafanaSourceError as exc:
            return 0, 0, 0, exc.kind

        candidates = [
            panel
            for panel in panels_of(dashboard)
            if isinstance(panel.get("id"), int)
            and panel.get("type") != "row"
            and isinstance(panel.get("targets"), list)
            and panel["targets"]
        ]
        asked = skipped = 0
        stopped: str | None = None
        consecutive = 0
        for number, panel in enumerate(candidates):
            purpose = panel_purpose(int(panel["id"]))
            now = self._clock()
            if number >= self._max_panels:
                stopped = stopped or "panel_limit"
                skipped += 1
                counting(_not_asked(purpose, "more panels than GRAFANA_INSPECTION_MAX_PANELS", now))
                continue
            if stopped is not None:
                skipped += 1
                counting(_not_asked(purpose, f"the reading stopped early ({stopped})", now))
                continue
            if time.monotonic() - began > self._budget:
                stopped = "time_budget"
                skipped += 1
                counting(_not_asked(purpose, "the time budget of the reading was used up", now))
                continue
            queries, why = panel_queries(panel)
            if why is not None:
                skipped += 1
                counting(_not_asked(purpose, why, now))
                continue
            try:
                client.query(queries, purpose=purpose)
                consecutive = 0
            except GrafanaSourceError as exc:
                consecutive = consecutive + 1 if exc.kind in _SYSTEMIC else 0
                if consecutive >= STOP_AFTER_FAILURES:
                    stopped = "repeated_failures"
            asked += 1
        return len(candidates), asked, skipped, stopped


__all__ = [
    "DATASOURCES_PATH",
    "HEALTH_PATH",
    "SEARCH_PATH",
    "STATUS_DONE",
    "STATUS_FAILED",
    "STATUS_NOT_DUE",
    "STATUS_PARTIAL",
    "GrafanaInspector",
    "InspectionOutcome",
    "panel_queries",
]
