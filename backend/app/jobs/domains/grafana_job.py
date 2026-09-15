"""The Grafana domain job - a scheduling boundary, and honestly nothing else.

**There is no Grafana ingestion in CloudVision yet, and this module does not
invent one.**

What the repository actually contains today, audited rather than assumed:

* `GRAFANA_URL` and `GRAFANA_SERVICE_ACCOUNT_TOKEN` settings, which are read by
  nothing;
* a `SOURCE_GRAFANA` identifier constant;
* the DCI model foundations, whose own docstring says Grafana "becomes the
  authoritative source in a later phase" and which note that a stable
  observation key is not yet known.

There is no client, no query, no dataset specification, no importer, no
persistence contract and no observation schema. Writing one here would mean
inventing an API shape, a checkpoint field and a table's meaning, and the first
real Grafana instance would disagree with all three. Worse, it would produce
rows that look like observations and are not.

So this job exists to hold the *place* in the scheduler, and to report
`disabled` with the exact missing contract. It never reports success, because a
pipeline that fetched nothing from a system nobody configured has not succeeded
at anything.

Activating it later requires, at minimum:

1. a decided Grafana query/API contract (which endpoint, which datasource,
   which series or annotation kind is authoritative);
2. a durable monotonic checkpoint from that source - a timestamp or an id that
   the source guarantees is non-decreasing and resumable;
3. a local persistence contract with a stable observation identity, so a replay
   after a restart is idempotent rather than duplicating;
4. an owner decision about whether any of it is retrievable through search,
   which it is not today and must not silently become.

Until those exist, a truthful `DISABLED_NOT_CONFIGURED` is the correct output.
"""

from __future__ import annotations

from app.core.config import Settings
from app.jobs.domains.base import DOMAIN_GRAFANA, STATUS_DISABLED, JobOutcome

#: Why the job is off, in the words an operator needs to act on it.
REASON_NO_SOURCE_CONTRACT = "no_source_contract"
REASON_NOT_CONFIGURED = "not_configured"

#: What is missing, reported so "disabled" is actionable rather than mysterious.
MISSING_CONTRACT = (
    "grafana_query_contract",
    "durable_observation_checkpoint",
    "local_observation_persistence",
)


class GrafanaDomainJob:
    """A placeholder that refuses to pretend.

    Two different kinds of "off" are distinguished, because they need different
    actions. Credentials absent is an operator's configuration task. Credentials
    present but no ingestion contract is an engineering task, and is the state
    this repository is actually in - which is exactly the case a job that only
    checked for a token would report as "ready".
    """

    domain = DOMAIN_GRAFANA

    def __init__(self, settings: Settings) -> None:
        self._configured = bool(
            (settings.grafana_url or "").strip() and settings.grafana_service_account_token
        )

    @property
    def enabled(self) -> bool:
        # False regardless of credentials: there is no pipeline to enable.
        return False

    @property
    def credentials_present(self) -> bool:
        return self._configured

    def run_once(self, *, trigger: str) -> JobOutcome:
        del trigger  # Nothing runs, so nothing distinguishes one trigger.
        return JobOutcome(
            domain=self.domain,
            status=STATUS_DISABLED,
            reason=REASON_NO_SOURCE_CONTRACT if self._configured else REASON_NOT_CONFIGURED,
            detail={
                "credentials_present": self._configured,
                "missing": list(MISSING_CONTRACT),
            },
        )


__all__ = [
    "MISSING_CONTRACT",
    "REASON_NOT_CONFIGURED",
    "REASON_NO_SOURCE_CONTRACT",
    "GrafanaDomainJob",
]
