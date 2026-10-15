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
from app.services.record_facts.first_response import FirstResponseService
from app.services.record_facts.forms import load_mapping
from app.services.record_facts.problem_nature import ProblemNatureService
from app.services.record_facts.request_variables import RequestVariablesService
from app.services.record_facts.results import StepResult, record_step_outcome
from app.services.record_facts.sla import SlaMatchesService
from app.services.search.exceptions import EmbeddingBackendError
from app.services.search.factory import build_embedding_backend
from app.services.search.service import SearchIndexService
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.exceptions import ServiceNowConfigurationError
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import load_resolved_schema
from app.services.sync.servicenow_sync import ServiceNowSyncService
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
    ServiceNow, and would be refused if it tried.
    """
    if job.domain not in SERVICENOW_DOMAINS:
        return contextlib.nullcontext()
    return access.synchronization(_CONTEXT_OF_TRIGGER.get(trigger, access.CONTEXT_SCHEDULED))


def _nobody_is_looking(job: DomainJob) -> bool:
    """Whether an interval run of a ServiceNow job should be skipped: no browser has it open.

    Only the interval runs wait for a browser; the nightly comparison and the run at start-up
    do not.
    A check that cannot be made is not a reason to stop: the run goes ahead.
    """
    if job.domain not in SERVICENOW_DOMAINS:
        return False
    settings = get_settings()
    if not settings.servicenow_sync_requires_browser:
        return False
    try:
        return not presence.browser_open(
            get_session_factory(), grace_seconds=settings.servicenow_sync_browser_grace_seconds
        )
    except Exception:  # noqa: BLE001 - the schedule must survive anything
        logger.exception("cloudvision_presence_check_failed", extra={"component": COMPONENT})
        return False


def run_job(job: DomainJob, *, trigger: str) -> JobOutcome:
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


def build_scheduler(
    jobs: list[DomainJob],
    settings: Settings,
    *,
    scheduler: BlockingScheduler | None = None,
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
            lambda bound=job: run_job(bound, trigger=TRIGGER_INTERVAL),
            trigger=_interval_trigger(settings, job.domain),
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


def _interval_trigger(settings: Settings, domain: str) -> IntervalTrigger:
    """The domain's interval, in phase with the others but for its start offset.

    An interval trigger with no start date first fires one interval from now; the children
    job's does so one interval *and its offset* from now, so every turn of it follows the
    mirror's by the same head start.
    """
    interval = timedelta(minutes=interval_minutes(settings, domain))
    offset = start_offset(domain)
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
        else:
            # Ask the job why rather than guessing, so a disabled domain says
            # something an operator can act on.
            entry["reason"] = job.run_once(trigger=TRIGGER_STARTUP).reason
        described.append(entry)
    return described


def build_jobs(
    service: ServiceNowSyncService,
    settings: Settings,
    *,
    monitor: WhatsAppExportMonitor | None,
) -> list[DomainJob]:
    return [
        ServiceNowDomainJob(service),
        WhatsAppDomainJob(monitor, disabled_reason="no_export_directory"),
        GrafanaDomainJob(settings),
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
        client, get_session_factory(), settings, engine=get_engine()
    )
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
            disabled_step("first_response", "not_configured"),
            disabled_step("request_variables", "not_configured"),
            disabled_step("sla_matches", "not_configured"),
        ]
    else:
        client = stack.enter_context(ServiceNowClient(servicenow_config))
        steps.append(
            (
                "first_response",
                FirstResponseService(
                    client,
                    session_factory,
                    lookback_days=settings.record_facts_lookback_days,
                    batch_size=settings.record_facts_batch_size,
                ).run,
            )
        )
        steps.append(
            (
                "sla_matches",
                SlaMatchesService(
                    client,
                    session_factory,
                    wanted_name=settings.false_urgent_sla_name,
                    wanted_sys_id=settings.false_urgent_sla_sys_id,
                    lookback_days=settings.record_facts_lookback_days,
                    batch_size=settings.record_facts_batch_size,
                ).run,
            )
        )
        steps.append(
            (
                "request_variables",
                RequestVariablesService(
                    client,
                    session_factory,
                    mapping=load_mapping(),
                    lookback_days=settings.record_facts_lookback_days,
                    batch_size=settings.record_facts_batch_size,
                ).run,
            )
        )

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
                ).run,
            )
        )

    if not steps:
        return DisabledDomainJob(DOMAIN_RECORD_FACTS, "nothing_configured")

    def remember(result: StepResult) -> None:
        record_step_outcome(session_factory, result, datetime.now(UTC))

    return RecordFactsDomainJob(steps, disabled=disabled, on_result=remember)


def schedule_startup_catch_up(scheduler: BlockingScheduler, jobs: list[DomainJob]) -> None:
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
            lambda bound=job: run_job(bound, trigger=TRIGGER_STARTUP),
            trigger=DateTrigger(run_date=now + start_offset(job.domain)),
            id=f"{JOB_IDS[job.domain]}:startup",
            name=f"CloudVision {job.domain} startup catch-up",
            max_instances=1,
            misfire_grace_time=None,
        )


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
            GrafanaDomainJob(settings),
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

        scheduler = build_scheduler(jobs, settings)

        def request_shutdown(signum: int, frame: FrameType | None) -> None:
            del frame
            logger.info(
                "cloudvision_scheduler_stopping",
                extra={"component": COMPONENT, "signal": signum},
            )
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
            schedule_startup_catch_up(scheduler, jobs)

        # Ctrl-C and SIGTERM both arrive here after the handler above has
        # already asked for an orderly shutdown; there is nothing left to do but
        # let the loop end.
        with contextlib.suppress(KeyboardInterrupt, SystemExit):  # pragma: no cover
            scheduler.start()

    logger.info("cloudvision_scheduler_stopped", extra={"component": COMPONENT})
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
