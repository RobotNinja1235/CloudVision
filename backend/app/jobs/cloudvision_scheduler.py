"""The CloudVision scheduler.

    python -m app.jobs.cloudvision_scheduler

One process, three independent domain jobs:

                      cloudvision_scheduler
                     /          |          \\
              ServiceNow    WhatsApp     Grafana
                  job          job         job

**One scheduler, not three daemons.** Three processes would each need their own
signal handling, their own restart story and their own connection pool, and an
operator would have to know which of them was the reason a source looked stale.
The domains are independent *jobs*, which is where independence is actually
needed; the scheduling is one thing and is owned here.

**Independence is per job, not per process.** Each domain has its own interval,
its own `max_instances=1`, its own failure handling and its own durable state.
A WhatsApp export that fails to parse cannot roll back a ServiceNow cycle that
already committed - they do not share a transaction, and they no longer share a
job. A Grafana DCI run that fails - or a Grafana domain that is not configured
and reports `disabled` - cannot stop either of them, because every job reports
its outcome instead of raising.

That last point is a real change from the previous scheduler, where the WhatsApp
monitor ran *inside* the ServiceNow cycle. It was isolated by a try/except
there, but it also could not run on its own cadence, and it did not run at all
while the ServiceNow advisory lock was held by another process - the one case
where noticing a replaced export matters most.

**Overlap is prevented twice**, and both are needed: APScheduler's
`max_instances=1` stops this process from starting a second run of a job, and
the PostgreSQL advisory locks inside each service stop a *second process* from
doing so. The second is what makes a stray manual CLI safe.

Read-only toward ServiceNow: every request is a GET, enforced by the transport
guard rather than by convention.
"""

from __future__ import annotations

import contextlib
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import FrameType

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.paths import resolve_export_directory
from app.db.session import get_engine, get_session_factory
from app.jobs import resilience
from app.jobs.domains.activity_children_job import (
    ActivityChildrenDomainJob,
    ActivityChildrenReconcileJob,
)
from app.jobs.domains.base import (
    DOMAIN_ACTIVITY_CHILDREN,
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
    DOMAIN_GRAFANA,
    DOMAIN_RECORD_FACTS,
    DOMAIN_SERVICENOW,
    DOMAIN_WHATSAPP,
    STATUS_FAILED,
    STATUS_SKIPPED,
    DisabledDomainJob,
    DomainJob,
    JobOutcome,
)
from app.jobs.domains.grafana_job import GrafanaDomainJob
from app.jobs.domains.record_facts_job import RecordFactsDomainJob, Step, disabled_step
from app.jobs.domains.servicenow_job import ServiceNowDomainJob
from app.jobs.domains.whatsapp_job import WhatsAppDomainJob
from app.jobs.scheduler_lock import scheduler_ownership
from app.services import presence
from app.services.activity_children.service import (
    RECONCILE_HOUR,
    RECONCILE_ZONE,
    ActivityChildrenSyncService,
)
from app.services.change_classification.factory import (
    build_classification_model,
    build_classification_service,
)
from app.services.classification_memory import ClassificationMemory
from app.services.dci.inspection import GrafanaInspector
from app.services.record_facts import feeds_step
from app.services.record_facts.activity_nature import ActivityNatureService
from app.services.record_facts.forms import load_mapping
from app.services.record_facts.problem_nature import ProblemNatureService
from app.services.record_facts.request_variables import RequestVariablesService
from app.services.record_facts.results import StepResult, record_step_outcome
from app.services.record_facts.service_names import STEP as SERVICE_NAMES_STEP
from app.services.record_facts.service_names import ServiceNamesService
from app.services.record_facts.sla import SlaMatchesService
from app.services.record_facts.team_names import STEP as TEAM_NAMES_STEP
from app.services.record_facts.team_names import TeamNamesService
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import build_embedding_backend
from app.services.search.service import SearchIndexService
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig, configured_instance
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.dispatch_gate import gate_for
from app.services.sync.general_sync import gate as general_gate
from app.services.sync.servicenow_sync import ServiceNowSyncService
from app.services.sync.slots import ensure_anchor, next_slot_start
from app.services.sync.source_round import build_round_service, build_slot_budget
from app.services.whatsapp import selector
from app.services.whatsapp.importer import WhatsAppExportImporter
from app.services.whatsapp.monitor import MonitorConfig, WhatsAppExportMonitor
from app.services.whatsapp_correlation.service import WhatsAppCorrelationService
from app.services.whatsapp_correlation.types import GROUPING_VERSION, GroupingConfig

logger = get_logger(__name__)

COMPONENT = "cloudvision_scheduler"

#: The one canonical export file, re-exported from the selector.
#:
#: Named "monitored" for history rather than behaviour: nothing polls it. The
#: upload endpoint replaces this file and records what it did, and the scheduler
#: reads database rows. Defined in the selector rather than here because the web
#: process must not have to import the scheduler to learn the name, and
#: re-exported so existing callers and runbooks keep working.
MONITORED_EXPORT_NAME = selector.MONITORED_EXPORT_NAME

EXIT_OK = 0
EXIT_PREFLIGHT_FAILED = 4
#: Another scheduler already owns this deployment. Not a failure of this
#: process's configuration - the system is already being scheduled - so it is a
#: distinct code an operator (or a supervisor) can treat as "nothing to do".
EXIT_ALREADY_RUNNING = 5

ALREADY_RUNNING_MESSAGE = (
    "A CloudVision scheduler is already running for this database. "
    "There is one scheduler per deployment, and both "
    "`app.jobs.cloudvision_scheduler` and `app.jobs.servicenow_sync_scheduler` "
    "start the same one - so this process has nothing to do and is exiting."
)

TRIGGER_STARTUP = "startup"
TRIGGER_INTERVAL = "interval"
TRIGGER_NIGHTLY = "nightly"
#: A round that could not start because the database or the network was not back yet, tried again
#: a little later in the same slot. A label like the others: the budget is the slot's.
TRIGGER_RETRY = "retry"

#: What this process is. The API server is deliberately not a scheduler: one
#: inside an ASGI app runs once per worker, so two workers would mean two cycles
#: racing for the same watermark.
SCHEDULER_ROLE = "background CloudVision source scheduler"

JOB_IDS = {
    DOMAIN_SERVICENOW: "servicenow_incremental_sync",
    DOMAIN_WHATSAPP: "whatsapp_export_monitor",
    DOMAIN_GRAFANA: "grafana_observations",
    DOMAIN_ACTIVITY_CHILDREN: "activity_children_sync",
    DOMAIN_ACTIVITY_CHILDREN_RECONCILE: "activity_children_reconcile",
    DOMAIN_RECORD_FACTS: "record_facts",
}

#: A nightly comparison that was missed by more than this - the system was off at
#: 03:00 - is not run late. It waits for the next night.
NIGHTLY_MISFIRE_GRACE_SECONDS = 2 * 3600


#: How long after the Change mirror's turn the activity-children job takes its own.
#:
#: Both read the same instance on the same cadence. Started together they race: a Change the
#: mirror publishes in this cycle is not yet in the mirror when the children job looks, so
#: its related data would wait for the *next* cycle. A short offset - far longer than a
#: cycle takes when the instance is healthy - makes the children job see what the mirror
#: just published, so a new activity and its sections appear in the same ten-minute turn.
#: It is a head start, not a lock: if the mirror overruns, the children job simply reads
#: what is there and the rest follows next turn, exactly as before.
ACTIVITY_CHILDREN_OFFSET = timedelta(seconds=90)

#: The record-facts job's head start is longer still: it reads the tickets, requests and problems
#: the mirror cycle has just published, and asks for the first response of a ticket that did not
#: exist a moment ago.
RECORD_FACTS_OFFSET = timedelta(seconds=150)


def start_offset(domain: str) -> timedelta:
    """How far behind the common tick this domain starts (the dependent jobs are late)."""
    if domain == DOMAIN_ACTIVITY_CHILDREN:
        return ACTIVITY_CHILDREN_OFFSET
    if domain == DOMAIN_RECORD_FACTS:
        return RECORD_FACTS_OFFSET
    return timedelta(0)


def interval_minutes(settings: Settings, domain: str) -> int:
    """This domain's cadence.

    ServiceNow keeps its existing ten-minute default; changing it here would
    silently alter how often an external system is polled. WhatsApp defaults to
    the same cadence it effectively had when it ran inside the ServiceNow cycle,
    so moving it to its own job is not also a frequency change - and it reaches
    no external service at all, being a local file, the database and a local
    embedding endpoint.
    """
    if domain in (DOMAIN_SERVICENOW, DOMAIN_ACTIVITY_CHILDREN, DOMAIN_RECORD_FACTS):
        return settings.servicenow_sync_interval_minutes
    if domain == DOMAIN_WHATSAPP:
        return getattr(
            settings,
            "whatsapp_monitor_interval_minutes",
            settings.servicenow_sync_interval_minutes,
        )
    return getattr(settings, "grafana_sync_interval_minutes", 60)


#: The domains whose jobs read ServiceNow. Only these enter a ServiceNow context.
SERVICENOW_DOMAINS = frozenset(
    {
        DOMAIN_SERVICENOW,
        DOMAIN_ACTIVITY_CHILDREN,
        DOMAIN_ACTIVITY_CHILDREN_RECONCILE,
        DOMAIN_RECORD_FACTS,
    }
)

#: Which authorized context each way of being run is.
_CONTEXT_OF_TRIGGER = {
    "startup": access.CONTEXT_STARTUP,
    "interval": access.CONTEXT_SCHEDULED,
    "nightly": access.CONTEXT_NIGHTLY,
}


def _servicenow_context(job: DomainJob, trigger: str) -> contextlib.AbstractContextManager[object]:
    """The ServiceNow context a job runs in: the schedule's, never one a caller chose.

    A job of another domain (WhatsApp, Grafana) gets none - it has no business with
    ServiceNow, and would be refused if it tried. The context carries the dispatch gate of the
    deployment (:mod:`app.services.sync.dispatch_gate`): every GET of the job passes the hourly
    budget at the transport, whatever code sends it.
    """
    if job.domain not in SERVICENOW_DOMAINS:
        return contextlib.nullcontext()
    name = _CONTEXT_OF_TRIGGER.get(trigger, access.CONTEXT_SCHEDULED)
    gate = gate_for(get_settings(), get_session_factory(), name)
    return access.synchronization(name, gate=gate)


def _nobody_is_looking(job: DomainJob) -> bool:
    """Whether an interval run of a ServiceNow job should be skipped: no browser has it open.

    Only the interval runs wait for a browser; the nightly comparison and the run at start-up
    do not.
    A check that cannot be made is not a reason to stop: the run goes ahead.
    """
    if job.domain not in SERVICENOW_DOMAINS:
        return False
    settings = get_settings()
    if not settings.servicenow_polling_needs_browser:
        return False
    try:
        return not presence.browser_open(
            get_session_factory(), grace_seconds=settings.servicenow_sync_browser_grace_seconds
        )
    except Exception:  # noqa: BLE001 - the schedule must survive anything
        logger.exception("cloudvision_presence_check_failed", extra={"component": COMPONENT})
        return False


@dataclass(frozen=True)
class ReadinessGate:
    """What a ServiceNow round needs before it starts, and what to do when it is not there.

    ``check`` waits (a short while) for the database and the network; ``retry`` schedules the job
    again a little later. A round that does not start spends nothing: the slot's budget is claimed
    only when a request is about to leave.
    """

    check: Callable[[DomainJob], resilience.Readiness]
    retry: Callable[[DomainJob], None]
    #: Why a ServiceNow round should wait for the system's first sync (the general sync), or None.
    #: Only the deployment's gate asks the database (see :func:`first_sync_waiting`); a gate built
    #: without it never holds a round up.
    first_sync: Callable[[DomainJob], str | None] | None = None


def run_job(job: DomainJob, *, trigger: str, gate: ReadinessGate | None = None) -> JobOutcome:
    """Run one domain job and log its outcome. Never raises.

    An exception escaping into APScheduler is logged by the library but can also
    drop the job from the schedule, which ends that source's synchronisation
    permanently and looks exactly like a quiet system. Jobs report instead; this
    is the belt to their braces.
    """
    if trigger == TRIGGER_INTERVAL and _nobody_is_looking(job):
        outcome = JobOutcome(domain=job.domain, status=STATUS_SKIPPED, reason="no_browser_open")
        logger.info(
            "cloudvision_job_completed",
            extra={"component": COMPONENT, "trigger": trigger, **outcome.as_log_fields()},
        )
        return outcome
    if gate is not None and job.domain in SERVICENOW_DOMAINS:
        verdict = gate.check(job)
        if not verdict.ready:
            outcome = JobOutcome(
                domain=job.domain, status=STATUS_SKIPPED, reason=f"not_ready_{verdict.missing}"
            )
            logger.warning(
                "cloudvision_job_not_ready",
                extra={
                    "component": COMPONENT,
                    "trigger": trigger,
                    "missing": verdict.missing,
                    "waited_seconds": round(verdict.waited_seconds, 1),
                    **outcome.as_log_fields(),
                },
            )
            gate.retry(job)
            return outcome
        waiting = gate.first_sync(job) if gate.first_sync is not None else None
        if waiting is not None:
            # The hourly sync reads what changed since a position, and a database that was never
            # loaded has none: the first sync comes first (see
            # :mod:`app.services.sync.general_sync`). Not a failure and not retried - the next
            # interval asks again.
            outcome = JobOutcome(domain=job.domain, status=STATUS_SKIPPED, reason=waiting)
            logger.info(
                "cloudvision_job_waiting_for_the_first_sync",
                extra={"component": COMPONENT, "trigger": trigger, **outcome.as_log_fields()},
            )
            return outcome
    try:
        with _servicenow_context(job, trigger):
            outcome = job.run_once(trigger=trigger)
    except Exception as exc:  # noqa: BLE001 - the schedule must survive anything
        logger.exception(
            "cloudvision_job_crashed",
            extra={
                "component": COMPONENT,
                "domain": job.domain,
                "trigger": trigger,
                "error": sanitize_message(exc),
            },
        )
        return JobOutcome(domain=job.domain, status=STATUS_FAILED, reason="exception")

    level = logger.warning if outcome.status == STATUS_FAILED else logger.info
    level(
        "cloudvision_job_completed",
        extra={"component": COMPONENT, "trigger": trigger, **outcome.as_log_fields()},
    )
    return outcome


class _Retrier:
    """Schedules a job that could not start to be tried again in a couple of minutes.

    A chain of retries is bounded (``max_attempts``) and forgotten once it has been quiet for a
    quarter of an hour, so a network that is down for a day does not make a retry every two
    minutes for ever, and the next hourly slot starts afresh.
    """

    QUIET = timedelta(minutes=15)

    def __init__(
        self,
        scheduler: BlockingScheduler,
        *,
        delay_seconds: int,
        max_attempts: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._scheduler = scheduler
        self._delay = timedelta(seconds=delay_seconds)
        self._max = max_attempts
        self._clock = clock
        self._attempts: dict[str, tuple[int, datetime]] = {}
        self._gate: ReadinessGate | None = None

    def bind(self, gate: ReadinessGate) -> None:
        self._gate = gate

    def __call__(self, job: DomainJob) -> None:
        now = self._clock()
        count, last = self._attempts.get(job.domain, (0, now))
        if now - last > self.QUIET:
            count = 0
        count += 1
        self._attempts[job.domain] = (count, now)
        if count > self._max:
            logger.error(
                "cloudvision_retry_given_up",
                extra={"component": COMPONENT, "domain": job.domain, "attempts": count - 1},
            )
            return
        self._scheduler.add_job(
            lambda bound=job: run_job(bound, trigger=TRIGGER_RETRY, gate=self._gate),
            trigger=DateTrigger(run_date=now + self._delay),
            id=f"{JOB_IDS[job.domain]}:retry",
            name=f"CloudVision {job.domain} retry {count}",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=None,
        )


def first_sync_waiting(settings: Settings) -> Callable[[DomainJob], str | None]:
    """Whether a round waits for the first sync, asked of this deployment's own database."""
    instance = configured_instance(settings)

    def waiting(job: DomainJob) -> str | None:
        del job
        return general_gate.waiting_reason(get_session_factory(), instance)

    return waiting


def build_readiness_gate(
    scheduler: BlockingScheduler,
    settings: Settings,
    *,
    database: Callable[[], bool] | None = None,
    network: Callable[[], bool] | None = None,
    first_sync: Callable[[DomainJob], str | None] | None = None,
) -> ReadinessGate:
    """The gate of this deployment: its database, its ServiceNow host, its retry."""
    host = settings.servicenow_host
    database = database or (lambda: resilience.database_answers(get_engine()))
    network = network or (lambda: resilience.host_answers(host) if host else True)
    retrier = _Retrier(
        scheduler,
        delay_seconds=settings.scheduler_not_ready_retry_seconds,
        max_attempts=settings.scheduler_not_ready_max_attempts,
    )

    def check(job: DomainJob) -> resilience.Readiness:
        del job
        return resilience.wait_until_ready(
            database=database,
            network=network,
            wait_seconds=settings.scheduler_ready_wait_seconds,
            poll_seconds=5.0,
        )

    gate = ReadinessGate(check=check, retry=retrier, first_sync=first_sync)
    retrier.bind(gate)
    return gate


def build_scheduler(
    jobs: list[DomainJob],
    settings: Settings,
    *,
    scheduler: BlockingScheduler | None = None,
    anchor: datetime | None = None,
    gate: ReadinessGate | None = None,
) -> BlockingScheduler:
    """Register one APScheduler job per enabled domain, without starting it.

    A disabled domain is registered as nothing at all rather than as a job that
    returns immediately: a schedule entry firing every ten minutes to report
    that Grafana is still not configured is noise, and the status is already
    reported once at startup where it is useful.
    """
    instance = scheduler or BlockingScheduler(timezone="UTC")
    for job in jobs:
        if not job.enabled:
            continue
        if getattr(job, "nightly", False):
            # 03:00 on the clock in Israel, summer and winter time included - not
            # "every 24 hours from when the process started", and not the host's own
            # zone. A run missed by more than the grace is skipped, never run late.
            instance.add_job(
                lambda bound=job: run_job(bound, trigger=TRIGGER_NIGHTLY),
                trigger=CronTrigger(hour=RECONCILE_HOUR, minute=0, timezone=RECONCILE_ZONE),
                id=JOB_IDS[job.domain],
                name=f"CloudVision {job.domain} nightly job",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=NIGHTLY_MISFIRE_GRACE_SECONDS,
            )
            continue
        instance.add_job(
            # Default-argument binding, not closure capture: a bare `lambda:
            # run_job(job, ...)` would have every registered job call whichever
            # one the loop variable ended on.
            lambda bound=job: run_job(bound, trigger=TRIGGER_INTERVAL, gate=gate),
            trigger=_interval_trigger(settings, job.domain, anchor),
            id=JOB_IDS[job.domain],
            name=f"CloudVision {job.domain} domain job",
            # A run that overruns its interval must not be joined by the next.
            max_instances=1,
            # After downtime, fire once rather than once per missed interval.
            # Every domain's window is state-driven, so one catch-up covers the
            # whole gap.
            coalesce=True,
            misfire_grace_time=None,
        )
    return instance


def _interval_trigger(
    settings: Settings, domain: str, anchor: datetime | None = None
) -> IntervalTrigger:
    """The domain's interval, in phase with the others but for its start offset.

    With an ``anchor`` (the schedule's grid, written once and shared by every process) a ServiceNow
    domain fires on the grid: ``anchor + k * interval``, the next one after now - so the slot a
    round belongs to is the same for every worker and a restart does not shift the schedule, and a
    round that runs long does not push the next one back. The children job and the feeds follow the
    mirror by the same head start, inside the same slot.

    Without one (a test, a domain that is not a ServiceNow reader) the trigger first fires one
    interval - and its offset - from now, as it always did.
    """
    interval = timedelta(minutes=interval_minutes(settings, domain))
    offset = start_offset(domain)
    if anchor is not None and domain in SERVICENOW_DOMAINS:
        return IntervalTrigger(
            minutes=interval_minutes(settings, domain),
            start_date=next_slot_start(datetime.now(UTC), anchor, interval) + offset,
        )
    if not offset:
        return IntervalTrigger(minutes=interval_minutes(settings, domain))
    return IntervalTrigger(
        minutes=interval_minutes(settings, domain),
        start_date=datetime.now(UTC) + interval + offset,
    )


def build_export_monitor(
    settings: Settings, *, search_service: SearchIndexService | None = None
) -> WhatsAppExportMonitor | None:
    """The watched-export monitor, or None when there is nothing to watch.

    The directory is resolved against the repository, never the process working
    directory - see `app.core.paths`. Starting the scheduler from `backend/`
    used to report `no_export_directory` and disable WhatsApp ingestion, which
    is a path bug wearing a configuration message.
    """
    directory = resolve_export_directory(settings.whatsapp_export_dir)
    if not directory.is_dir():
        logger.info(
            "whatsapp_monitor_disabled",
            extra={
                "component": COMPONENT,
                "reason": "no_export_directory",
                "directory": str(directory),
            },
        )
        return None

    session_factory = get_session_factory()
    return WhatsAppExportMonitor(
        session_factory,
        MonitorConfig(
            monitored_path=(directory / MONITORED_EXPORT_NAME).resolve(),
            # The automatic path is held to the same containment rule as
            # `--file`, revalidated on every cycle rather than trusted from
            # construction. The owner replaces this file between cycles; what it
            # is replaced with is exactly what containment exists to check.
            export_dir=directory,
            # Part of the semantic identity, not decoration: correcting a wrong
            # date order or timezone must force reprocessing even though the
            # file's bytes have not moved.
            date_order=settings.whatsapp_export_date_order,
            timezone=settings.whatsapp_timezone,
            conversation_gap_minutes=settings.whatsapp_conversation_gap_minutes,
        ),
        importer=WhatsAppExportImporter(
            session_factory,
            date_order=settings.whatsapp_export_date_order,
            timezone=settings.whatsapp_timezone,
            conversation_gap_minutes=settings.whatsapp_conversation_gap_minutes,
        ),
        publisher=WhatsAppCorrelationService(
            session_factory,
            config=GroupingConfig(
                gap=timedelta(minutes=settings.whatsapp_conversation_gap_minutes),
                grouping_version=GROUPING_VERSION,
            ),
        ),
        indexer=None if search_service is None else _WhatsAppIndexRefresh(search_service),
        engine=get_engine(),
    )


class _WhatsAppIndexRefresh:
    """Adapts the search service to the monitor's one-method indexer contract.

    A named adapter rather than a lambda so the failure mode is readable in a
    traceback, and so the monitor does not have to know the search service's
    much wider surface.

    **`reconcile`, not `refresh`.** This used to call the forward pass, which
    indexes everything that owes work and stops there. It never retired the
    projection the new one supersedes, so a conversation document from a
    replaced export stayed *current* and retrievable: live inspection found
    import 4's conversation still active while import 5 was the selected
    projection. `reconcile` is the forward pass followed by the reverse pass
    that retires what no longer belongs.

    This is not a corpus rebuild. The forward half skips unchanged documents by
    hash and the reverse half retires only representations that have stopped
    being eligible; unrelated sources are untouched.

    The result is returned rather than discarded, because the monitor now judges
    it - a pass that reports `failed > 0` without raising must not be recorded
    as a completed publication.
    """

    def __init__(self, service: SearchIndexService) -> None:
        self._service = service

    def refresh_whatsapp(self) -> object:
        return self._service.reconcile()


def build_search_index_service(settings: Settings) -> SearchIndexService | None:
    """The post-commit index refresh, or None when search is switched off.

    None on any configuration problem, deliberately. This hook exists to make
    records searchable sooner; synchronisation is correct without it, and a
    misconfigured embedding backend must not stop the mirror being updated.
    """
    try:
        backend = build_embedding_backend(settings)
    except EmbeddingBackendError:
        logger.warning(
            "search_index_hook_unavailable",
            extra={"component": COMPONENT, "reason": "backend_not_configured"},
        )
        return None
    if backend is None:
        return None
    return SearchIndexService(get_session_factory(), backend, engine=get_engine())


def describe_jobs(jobs: list[DomainJob], settings: Settings) -> list[dict[str, object]]:
    """Startup status, one line per domain. Counters and names only."""
    described: list[dict[str, object]] = []
    for job in jobs:
        entry: dict[str, object] = {
            "domain": job.domain,
            "enabled": job.enabled,
        }
        if job.enabled:
            entry["interval_minutes"] = interval_minutes(settings, job.domain)
            if job.domain in SERVICENOW_DOMAINS:
                # Said at start-up, because "hourly" means two different things: every hour, or
                # every hour while somebody has the application open.
                entry["polling"] = settings.servicenow_polling_policy
        else:
            # Ask the job why rather than guessing, so a disabled domain says
            # something an operator can act on.
            entry["reason"] = job.run_once(trigger=TRIGGER_STARTUP).reason
        described.append(entry)
    return described


def _build_inspector(settings: Settings) -> GrafanaInspector | None:
    """The Grafana inspection the scheduler owes, built when first needed."""
    from app.services.dci.runtime import build_inspector

    return build_inspector(settings)


def build_jobs(
    service: ServiceNowSyncService,
    settings: Settings,
    *,
    monitor: WhatsAppExportMonitor | None,
) -> list[DomainJob]:
    return [
        ServiceNowDomainJob(service),
        WhatsAppDomainJob(monitor, disabled_reason="no_export_directory"),
        GrafanaDomainJob(settings, inspector_factory=_build_inspector),
    ]


def build_servicenow_job(
    stack: contextlib.ExitStack,
    settings: Settings,
    *,
    search_service: SearchIndexService | None,
) -> tuple[DomainJob, str | None]:
    """The ServiceNow domain job, or a disabled one, plus the host for logging.

    **A ServiceNow configuration problem disables ServiceNow and nothing else.**
    This used to be a preflight check in `main` that returned before any job was
    built, so a bad instance URL - or a missing discovery file - stopped the
    whole scheduler, and WhatsApp ingestion stopped with it. Two unrelated
    sources, one failure.

    The client's lifetime is registered on the caller's `ExitStack` so it is
    still closed exactly once, without the rest of the scheduler having to live
    inside a `with` block that only ServiceNow needs.
    """
    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
        schema = load_resolved_schema()
    except ServiceNowConfigurationError as exc:
        logger.warning(
            "servicenow_domain_disabled",
            extra={
                "component": COMPONENT,
                "domain": DOMAIN_SERVICENOW,
                "reason": "not_configured",
                "detail": sanitize_message(exc),
            },
        )
        return (
            DisabledDomainJob(DOMAIN_SERVICENOW, "not_configured"),
            None,
        )

    client = stack.enter_context(ServiceNowClient(servicenow_config))
    service = ServiceNowSyncService(
        client,
        get_session_factory(),
        schema,
        engine=get_engine(),
        # None when local AI is disabled, which is the default. The sync is
        # fully correct without it.
        classification_service=build_classification_service(settings),
        # Likewise None by default. Reconciliation is what makes indexing
        # correct; this only makes it prompt.
        search_service=search_service,
        page_size=settings.servicenow_import_page_size,
        overlap_seconds=settings.servicenow_sync_overlap_seconds,
        clock_skew_seconds=settings.servicenow_sync_clock_skew_seconds,
        strict_single_request=settings.servicenow_sync_strict_single_request,
        strict_page_limit=settings.servicenow_sync_strict_page_limit,
        slot_budget=build_slot_budget(get_session_factory(), settings),
        require_total_count=settings.servicenow_sync_require_total_count,
    )
    return ServiceNowDomainJob(service), servicenow_config.host


def build_activity_children_jobs(
    stack: contextlib.ExitStack, settings: Settings
) -> list[DomainJob]:
    """The cycle and the nightly comparison that fill the activity record's tables.

    Their own client, so their requests do not share a connection with the Change
    cycle's. A ServiceNow configuration problem disables them - like the Change job -
    and nothing else.
    """
    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
    except ServiceNowConfigurationError:
        return [
            DisabledDomainJob(DOMAIN_ACTIVITY_CHILDREN, "not_configured"),
            DisabledDomainJob(DOMAIN_ACTIVITY_CHILDREN_RECONCILE, "not_configured"),
        ]
    if not settings.activity_children_sync_enabled:
        return [
            DisabledDomainJob(DOMAIN_ACTIVITY_CHILDREN, "sync_disabled"),
            DisabledDomainJob(DOMAIN_ACTIVITY_CHILDREN_RECONCILE, "sync_disabled"),
        ]
    client = stack.enter_context(ServiceNowClient(servicenow_config))
    service = ActivityChildrenSyncService(
        client,
        get_session_factory(),
        settings,
        engine=get_engine(),
        # The same hourly budget as the mirror's and the round's: a detection stream and the files
        # window's list are each asked once per slot, and a start-up inside the hour asks for none.
        slot_budget=build_slot_budget(get_session_factory(), settings),
        strict_single_request=settings.servicenow_sync_strict_single_request,
        strict_page_limit=settings.servicenow_sync_strict_page_limit,
        require_total_count=settings.servicenow_sync_require_total_count,
    )
    if not settings.activity_children_nightly_reconcile_enabled:
        # No deletions are synchronised: the nightly inventory exists to find them.
        return [
            ActivityChildrenDomainJob(service),
            DisabledDomainJob(DOMAIN_ACTIVITY_CHILDREN_RECONCILE, "deletions_not_synchronised"),
        ]
    return [ActivityChildrenDomainJob(service), ActivityChildrenReconcileJob(service)]


def build_record_facts_job(stack: contextlib.ExitStack, settings: Settings) -> DomainJob:
    """The record-facts job: the steps this deployment has the means to run.

    A step needs ServiceNow (the first response, the request form) or the classifier model (the
    nature of a problem). One that has neither is reported disabled and the others still run; a
    deployment with none of them has no job at all. Their own client, like the children job's, so
    their requests do not share a connection with the Change cycle's.
    """
    if not settings.record_facts_enabled:
        return DisabledDomainJob(DOMAIN_RECORD_FACTS, "record_facts_disabled")

    session_factory = get_session_factory()
    steps: list[Step] = []
    disabled: list[StepResult] = []

    try:
        servicenow_config = ServiceNowConfig.from_settings(settings)
    except ServiceNowConfigurationError:
        disabled += [
            disabled_step("feeds", "not_configured"),
            disabled_step("request_variables", "not_configured"),
            disabled_step("sla_matches", "not_configured"),
            disabled_step(TEAM_NAMES_STEP, "not_configured"),
            disabled_step(SERVICE_NAMES_STEP, "not_configured"),
        ]
    else:
        client = stack.enter_context(ServiceNowClient(servicenow_config))
        # The one step that reaches ServiceNow: every table the steps below need is read here,
        # once per round, and they read what it kept. It runs first.
        steps.append(
            (
                feeds_step.STEP,
                feeds_step.build_step(
                    build_round_service(
                        client,
                        session_factory,
                        settings,
                        engine=get_engine(),
                        slot_budget=build_slot_budget(session_factory, settings),
                    )
                ),
            )
        )
        steps.append(
            (
                "sla_matches",
                SlaMatchesService(
                    session_factory, lookback_days=settings.record_facts_lookback_days
                ).run,
            )
        )
        steps.append(
            (
                "request_variables",
                RequestVariablesService(
                    session_factory,
                    mapping=load_mapping(),
                    lookback_days=settings.record_facts_lookback_days,
                ).run,
            )
        )
        # Local - it reads PostgreSQL and writes PostgreSQL: the team names the records carry become
        # the dictionary every page reads, now that the group table is not read from the instance.
        # There are records to read only where ServiceNow is configured.
        steps.append((TEAM_NAMES_STEP, TeamNamesService(session_factory).run))
        # The same for the services: names from the records, teams from the weekly categories.
        steps.append((SERVICE_NAMES_STEP, ServiceNamesService(session_factory).run))

    model = build_classification_model(settings)
    if model is None:
        disabled.append(disabled_step("problem_nature", "no_classifier_gateway_configured"))
    else:
        steps.append(
            (
                "problem_nature",
                ProblemNatureService(
                    model,
                    session_factory,
                    lookback_days=settings.record_facts_lookback_days,
                    concurrency=settings.record_facts_classifier_concurrency,
                    min_confidence=settings.problem_nature_min_confidence,
                    memory=ClassificationMemory(session_factory),
                ).run,
            )
        )

    # The nature of each activity (``מהות הפעילות``): the same model, asked about every change
    # that is owed an answer, so a database built from empty has them a few minutes after its
    # first sync - as it has the nature of each problem.
    classification = build_classification_service(settings)
    if classification is None:
        disabled.append(disabled_step("activity_nature", "no_classifier_gateway_configured"))
    else:
        steps.append(
            (
                "activity_nature",
                ActivityNatureService(
                    classification,
                    session_factory,
                    concurrency=settings.record_facts_classifier_concurrency,
                ).run,
            )
        )

    if not steps:
        return DisabledDomainJob(DOMAIN_RECORD_FACTS, "nothing_configured")

    def remember(result: StepResult) -> None:
        record_step_outcome(session_factory, result, datetime.now(UTC))

    return RecordFactsDomainJob(steps, disabled=disabled, on_result=remember)


def schedule_startup_catch_up(
    scheduler: BlockingScheduler, jobs: list[DomainJob], gate: ReadinessGate | None = None
) -> None:
    """Run each enabled domain once, immediately, as its own scheduled job.

    Direct sequential calls were the previous approach, and they had two
    problems the scheduled cycles did not: a slow domain delayed every *other*
    domain's first run, and - because they ran before `scheduler.start()` - a
    long one delayed the whole schedule becoming active. One unreachable source
    could therefore keep an unrelated, healthy source idle indefinitely.

    As one-shot date jobs they run in the scheduler's own executor, with the
    same per-job isolation and the same `max_instances` guard as any interval
    cycle, while the loop is already live.
    """
    now = datetime.now(UTC)
    for job in jobs:
        if not job.enabled or getattr(job, "nightly", False):
            # The nightly comparison is a night's work: a start-up in the middle of
            # the day does not make it due.
            continue
        scheduler.add_job(
            lambda bound=job: run_job(bound, trigger=TRIGGER_STARTUP, gate=gate),
            trigger=DateTrigger(run_date=now + start_offset(job.domain)),
            id=f"{JOB_IDS[job.domain]}:startup",
            name=f"CloudVision {job.domain} startup catch-up",
            max_instances=1,
            misfire_grace_time=None,
        )


def handle_resume(scheduler: BlockingScheduler, away_seconds: float) -> None:
    """The machine was asleep (or the process frozen) for ``away_seconds``: start work again.

    Every pooled database connection died with the sleep, so they are dropped (the next query
    opens a fresh one instead of meeting a dead one), and the schedule is woken: what fell due
    while asleep runs now, once (``coalesce``), instead of when the process's own timer wakes.
    A job that finds the network or the database not back yet waits for them before it asks
    anything (:class:`ReadinessGate`) and is tried again in the same slot.
    """
    logger.warning(
        "cloudvision_scheduler_resumed",
        extra={"component": COMPONENT, "away_seconds": round(away_seconds)},
    )
    get_engine().dispose()
    scheduler.wakeup()


def main(argv: list[str] | None = None) -> int:
    del argv  # No options: cadence and behaviour come from configuration.
    settings = get_settings()
    configure_logging(settings)

    search_service = build_search_index_service(settings)

    with contextlib.ExitStack() as stack:
        # One scheduler per deployment, whichever entry point started it. The
        # canonical module and the compatibility wrapper take the same lock, so
        # running both does not produce two schedules.
        owns = stack.enter_context(scheduler_ownership(get_engine()))
        if not owns:
            print(ALREADY_RUNNING_MESSAGE, file=sys.stderr)
            return EXIT_ALREADY_RUNNING

        servicenow_job, servicenow_host = build_servicenow_job(
            stack, settings, search_service=search_service
        )
        monitor = build_export_monitor(settings, search_service=search_service)
        jobs: list[DomainJob] = [
            servicenow_job,
            WhatsAppDomainJob(monitor, disabled_reason="no_export_directory"),
            GrafanaDomainJob(settings, inspector_factory=_build_inspector),
            *build_activity_children_jobs(stack, settings),
            build_record_facts_job(stack, settings),
        ]

        if not any(job.enabled for job in jobs):
            # Nothing to schedule at all. Reported rather than looping forever
            # on an empty schedule, which looks like a healthy process.
            logger.error(
                "cloudvision_scheduler_no_enabled_domains",
                extra={"component": COMPONENT, "jobs": describe_jobs(jobs, settings)},
            )
            return EXIT_PREFLIGHT_FAILED

        # The hourly grid: written once, shared by every process that reads this database, never
        # moved. Every ServiceNow reader fires on it.
        anchor = ensure_anchor(get_session_factory(), datetime.now(UTC))
        # The scheduler is made first: the gate's retry registers jobs on it.
        scheduler = BlockingScheduler(timezone="UTC")
        gate = build_readiness_gate(scheduler, settings, first_sync=first_sync_waiting(settings))
        scheduler = build_scheduler(jobs, settings, scheduler=scheduler, anchor=anchor, gate=gate)
        watch = resilience.ResumeWatch(
            lambda away: handle_resume(scheduler, away),
            beat_seconds=settings.scheduler_resume_beat_seconds,
            gap_seconds=settings.scheduler_resume_gap_seconds,
        )

        def request_shutdown(signum: int, frame: FrameType | None) -> None:
            del frame
            logger.info(
                "cloudvision_scheduler_stopping",
                extra={"component": COMPONENT, "signal": signum},
            )
            watch.stop()
            # wait=True lets an in-flight cycle finish its current page and
            # release its advisory lock, instead of leaving a run stuck in
            # `running` until the lock's session is reaped.
            scheduler.shutdown(wait=True)

        for received in (signal.SIGINT, signal.SIGTERM):
            signal.signal(received, request_shutdown)

        logger.info(
            "cloudvision_scheduler_started",
            extra={
                "component": COMPONENT,
                "role": SCHEDULER_ROLE,
                "sn_host": servicenow_host,
                "overlap_seconds": settings.servicenow_sync_overlap_seconds,
                "run_on_start": settings.servicenow_sync_run_on_start,
                "jobs": describe_jobs(jobs, settings),
            },
        )

        if settings.servicenow_sync_run_on_start:
            # Catch up immediately rather than carrying the downtime gap for a
            # whole interval. Safe because every domain's window is state-driven.
            schedule_startup_catch_up(scheduler, jobs, gate)

        # Ctrl-C and SIGTERM both arrive here after the handler above has
        # already asked for an orderly shutdown; there is nothing left to do but
        # let the loop end.
        watch.start()
        with contextlib.suppress(KeyboardInterrupt, SystemExit):  # pragma: no cover
            scheduler.start()
        watch.stop()

    logger.info("cloudvision_scheduler_stopped", extra={"component": COMPONENT})
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
