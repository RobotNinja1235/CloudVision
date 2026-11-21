"""The Grafana domain job: one DCI synchronisation run per interval.

Phase 17.1 left this as an honest placeholder, disabled because no source
contract existed. Phase 19 supplies the contract - see `app.services.dci` - and
this job is now the scheduling boundary around it, not a second copy of it.

Outcomes, and why each is what it is:

``disabled``
    Not configured. The missing settings are named; their values never are.
    Credentials alone are not a configuration: without a dashboard and panels
    there is nothing to read, and reporting "ready" would be the same mistake
    the placeholder existed to avoid.
``ok``
    A candidate inventory was validated and published.
``failed``
    Grafana could not be read, or what it returned was rejected. Nothing was
    published, the previous projection stays, and it ages into ``UNKNOWN`` if
    the failures continue. The reason is the error kind.
``skipped``
    Another run holds the DCI lock.

A Grafana failure is contained here. It cannot roll back a ServiceNow cycle or
stop the WhatsApp job, because each domain job runs and reports on its own.

**The inspection** (2026-11-21). After the sync, once a day (``GRAFANA_INSPECTION_INTERVAL_HOURS``),
the job reads the whole dashboard once, panel by panel, so that what Grafana returns - beyond the
panels the DCI source names - can be seen in the window beside the sources. It is separate from the
sync in everything that matters: it runs after the sync's outcome is settled, a failure of it never
changes that outcome, and it is built only by the scheduler (``inspector_factory``), so a job
constructed anywhere else reads nothing it was not asked to.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from app.core.config import Settings
from app.core.logging import get_logger, register_secret
from app.jobs.domains.base import (
    DOMAIN_GRAFANA,
    STATUS_DISABLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SKIPPED,
    JobOutcome,
)
from app.services.dci.config import DciConfigurationError, DciSourceConfig
from app.services.dci.grafana import redact
from app.services.dci.ingest import OUTCOME_BUSY, OUTCOME_PUBLISHED, DciIngestionService
from app.services.dci.inspection import STATUS_NOT_DUE, GrafanaInspector

logger = get_logger(__name__)

REASON_NOT_CONFIGURED = "not_configured"
REASON_INVALID_CONFIGURATION = "invalid_configuration"

ServiceFactory = Callable[[DciSourceConfig], DciIngestionService]
InspectorFactory = Callable[[Settings], GrafanaInspector | None]


def _default_factory(config: DciSourceConfig) -> DciIngestionService:
    # Imported here so building the job - which the scheduler does at startup
    # and the tests do constantly - opens no database engine.
    from app.services.dci.runtime import build_ingestion_service

    return build_ingestion_service(config)


class GrafanaDomainJob:
    domain = DOMAIN_GRAFANA

    def __init__(
        self,
        settings: Settings,
        *,
        service_factory: ServiceFactory | None = None,
        inspector_factory: InspectorFactory | None = None,
    ) -> None:
        self._settings = settings
        self._inspector_factory = inspector_factory
        self._inspector: GrafanaInspector | None = None
        self._config: DciSourceConfig | None = None
        self._missing: tuple[str, ...] = ()
        self._reason = REASON_NOT_CONFIGURED
        try:
            self._config = DciSourceConfig.from_settings(settings)
            # This job logs tracebacks for failures nobody anticipated; the
            # formatters keep the token out of them.
            register_secret(self._config.token)
        except DciConfigurationError as exc:
            self._missing = exc.missing
            if not exc.missing:
                self._reason = REASON_INVALID_CONFIGURATION
                logger.warning(
                    "grafana_dci_configuration_invalid",
                    extra={"domain": self.domain, "error": redact(exc)},
                )
        self._factory = service_factory or _default_factory
        self._service: DciIngestionService | None = None

    @property
    def enabled(self) -> bool:
        return self._config is not None

    def run_once(self, *, trigger: str) -> JobOutcome:
        if self._config is None:
            detail = {"missing": list(self._missing)} if self._missing else {}
            return JobOutcome(
                domain=self.domain, status=STATUS_DISABLED, reason=self._reason, detail=detail
            )

        started = time.monotonic()
        try:
            if self._service is None:
                self._service = self._factory(self._config)
            outcome = self._service.run(trigger=trigger)
        except Exception as exc:  # noqa: BLE001 - must never end the schedule
            logger.exception(
                "grafana_job_crashed",
                extra={"domain": self.domain, "trigger": trigger, "error": redact(exc)},
            )
            return JobOutcome(
                domain=self.domain,
                status=STATUS_FAILED,
                reason="exception",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )

        if outcome.outcome == OUTCOME_PUBLISHED:
            status = STATUS_OK
        elif outcome.outcome == OUTCOME_BUSY:
            status = STATUS_SKIPPED
        else:
            status = STATUS_FAILED
        detail = {"run_id": outcome.run_id, **outcome.detail} if outcome.run_id else outcome.detail
        detail = {**detail, **self._inspect()}
        return JobOutcome(
            domain=self.domain,
            status=status,
            reason=outcome.reason or outcome.outcome,
            detail=detail,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    def _inspect(self) -> dict[str, object]:
        """The inspection the scheduler owes, if any: its counters, or nothing.

        Never raises and never changes the sync's outcome: it runs after that is settled.
        """
        if self._inspector_factory is None:
            return {}
        try:
            if self._inspector is None:
                self._inspector = self._inspector_factory(self._settings)
            if self._inspector is None:
                return {}
            outcome = self._inspector.run()
            return {} if outcome.status == STATUS_NOT_DUE else outcome.as_detail()
        except Exception as exc:  # noqa: BLE001 - must never end the schedule
            logger.warning(
                "grafana_inspection_not_run",
                extra={"domain": self.domain, "error": redact(exc)},
                exc_info=True,
            )
            return {}


__all__ = [
    "REASON_INVALID_CONFIGURATION",
    "REASON_NOT_CONFIGURED",
    "GrafanaDomainJob",
]
