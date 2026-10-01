"""One DCI synchronisation run: read, validate, publish - or leave everything as it was.

The order is the whole design::

    lock -> close abandoned runs -> run record -> read Grafana -> build candidate
         -> publish -> record success

and a failure at any step before *publish* changes nothing but the run record.
The previous accepted projection stays in place and simply ages: once its
observations pass the freshness threshold, every line reads ``UNKNOWN``. That is
the honest outcome of a source that stopped answering - never a green topology
kept alive by the last good poll, and never a red one invented by the failure.

**Every run ends.** A classified source failure, a rejection, a database error
and an exception nobody anticipated all finish the run record as ``failed``
with a reason. A run whose *process* died cannot finish itself, so the next run
- which holds the same lock, and so knows no other run is live - closes it as
``abandoned``.

**Publication is one transaction.** Sites, circuits, observations and the
`sync_state` marker commit together, so a reader sees the whole new inventory
or none of it.

**Absence is not deletion.** A circuit missing from a complete, accepted
inventory is counted, and deactivated only after `absence_grace_runs`
consecutive accepted runs. A failed or rejected run never counts, because it
proves nothing about the inventory. A circuit that reappears is reactivated
with its identity and history intact. While it is missing, the read model
reports it as ``UNKNOWN`` - kept, but not vouched for.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger, register_secret
from app.models.dci import DciLink, DciObservation, DciSite
from app.models.sync import SyncRun, SyncState
from app.services.dci import contract
from app.services.dci.config import DciSourceConfig
from app.services.dci.grafana import GrafanaSourceError, redact
from app.services.dci.mapping import Candidate, Rejection, build_candidate
from app.services.dci.source import SourceInventory
from app.services.sync.locking import advisory_lock_key

logger = get_logger(__name__)

COMPONENT = "grafana_dci"
RUN_TYPE = "grafana_sync"
DCI_SYNC_LOCK_NAME = "cloudvision:grafana:dci_sync"
DCI_SYNC_LOCK_KEY = advisory_lock_key(DCI_SYNC_LOCK_NAME)

OUTCOME_PUBLISHED = "published"
OUTCOME_REJECTED = "rejected"
OUTCOME_FAILED = "failed"
OUTCOME_BUSY = "busy"


@dataclass(frozen=True)
class IngestionOutcome:
    outcome: str
    reason: str | None = None
    run_id: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)


class DciIngestionService:
    def __init__(
        self,
        *,
        config: DciSourceConfig,
        read: Callable[[], SourceInventory],
        sessions: Callable[[], AbstractContextManager[Session]],
        lock: Callable[[], AbstractContextManager[bool]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._config = config
        self._read = read
        self._sessions = sessions
        self._lock = lock
        self._clock = clock
        # The catch-all below logs a traceback, and an unanticipated exception
        # can quote anything. The formatters scrub registered secrets from the
        # whole line, traceback included; the token this run uses is one.
        register_secret(config.token)

    def run(self, *, trigger: str) -> IngestionOutcome:
        with self._lock() as acquired:
            if not acquired:
                return IngestionOutcome(OUTCOME_BUSY, reason="lock_held")
            return self._run_locked(trigger)

    def _run_locked(self, trigger: str) -> IngestionOutcome:
        self._close_abandoned_runs()
        run_id = self._start_run(trigger)
        try:
            return self._pipeline(run_id)
        except Exception as exc:
            # Whatever went wrong, the run record must not stay `running`: a
            # durable "still in progress" for a run that is over is a lie the
            # status page would keep telling.
            logger.exception(
                "dci_run_crashed",
                extra={"component": COMPONENT, "run_id": run_id, "error": redact(exc)},
            )
            self._finish_failed(run_id, contract.ERROR_INTERNAL, type(exc).__name__)
            return IngestionOutcome(OUTCOME_FAILED, reason=contract.ERROR_INTERNAL, run_id=run_id)

    def _pipeline(self, run_id: int) -> IngestionOutcome:
        try:
            inventory = self._read()
        except GrafanaSourceError as exc:
            self._finish_failed(run_id, exc.kind, str(exc))
            return IngestionOutcome(OUTCOME_FAILED, reason=exc.kind, run_id=run_id)

        candidate = build_candidate(inventory, self._config)
        if isinstance(candidate, Rejection):
            self._finish_failed(
                run_id,
                candidate.kind,
                candidate.detail,
                records_seen=candidate.rows_seen,
                extra={"rejected": True, "diagnostics": candidate.diagnostics},
            )
            return IngestionOutcome(
                OUTCOME_REJECTED,
                reason=candidate.kind,
                run_id=run_id,
                detail={"rows": candidate.rows_seen},
            )

        try:
            with self._sessions() as session:
                counts = publish(
                    session,
                    candidate,
                    run_id=run_id,
                    grace_runs=self._config.absence_grace_runs,
                    basis="source_time" if "time" in self._config.fields else "query_time",
                    provenance={
                        "dashboard_version": inventory.dashboard_version,
                        "panel_ids": list(inventory.panel_ids),
                    },
                    finished_at=self._clock(),
                )
                session.commit()
        except SQLAlchemyError as exc:
            logger.exception(
                "dci_publication_failed",
                extra={"component": COMPONENT, "run_id": run_id, "error": redact(exc)},
            )
            self._finish_failed(run_id, contract.ERROR_PERSISTENCE, type(exc).__name__)
            return IngestionOutcome(
                OUTCOME_FAILED, reason=contract.ERROR_PERSISTENCE, run_id=run_id
            )

        logger.info("dci_published", extra={"component": COMPONENT, "run_id": run_id, **counts})
        return IngestionOutcome(OUTCOME_PUBLISHED, run_id=run_id, detail=counts)

    # -- run records ---------------------------------------------------------

    def _close_abandoned_runs(self) -> int:
        """End runs a killed process left `running`.

        Called while holding the DCI lock, and every run is started under that
        lock - so no other run can be in progress, and any `running` row is one
        whose process died before it could finish it. Nothing it did was
        published: publication and the run's own `succeeded` commit together.
        """
        with self._sessions() as session:
            stale = session.scalars(
                select(SyncRun).where(
                    SyncRun.source_name == contract.SOURCE_NAME,
                    SyncRun.run_type == RUN_TYPE,
                    SyncRun.status == "running",
                )
            ).all()
            for run in stale:
                run.status = "failed"
                run.finished_at = self._clock()
                run.error_summary = (
                    f"{contract.ERROR_ABANDONED}: the process running it ended before it finished"
                )
                run.extra = {**(run.extra or {}), "error_kind": contract.ERROR_ABANDONED}
            session.commit()
        if stale:
            logger.warning(
                "dci_abandoned_runs_closed",
                extra={"component": COMPONENT, "runs": [run.id for run in stale]},
            )
        return len(stale)

    def _start_run(self, trigger: str) -> int:
        with self._sessions() as session:
            run = SyncRun(
                source_name=contract.SOURCE_NAME,
                source_table=contract.SOURCE_TABLE,
                run_type=RUN_TYPE,
                status="running",
                extra={"trigger": trigger},
            )
            session.add(run)
            session.commit()
            return run.id

    def _finish_failed(
        self,
        run_id: int,
        kind: str,
        message: str,
        *,
        records_seen: int = 0,
        extra: dict[str, Any] | None = None,
    ) -> None:
        safe = redact(message, self._config.token)
        logger.warning(
            "dci_run_failed",
            extra={"component": COMPONENT, "run_id": run_id, "error_kind": kind, "error": safe},
        )
        with self._sessions() as session:
            run = session.get(SyncRun, run_id)
            if run is None:  # pragma: no cover - the row was committed above
                return
            run.status = "failed"
            run.finished_at = self._clock()
            run.records_seen = records_seen
            run.error_summary = f"{kind}: {safe}"[:2000]
            run.extra = {**(run.extra or {}), "error_kind": kind, **(extra or {})}
            session.commit()


def publish(
    session: Session,
    candidate: Candidate,
    *,
    run_id: int,
    grace_runs: int,
    basis: str,
    provenance: dict[str, Any],
    finished_at: datetime,
) -> dict[str, int]:
    """Write one accepted candidate. The caller commits."""
    # -- sites --------------------------------------------------------------
    sites = {site.site_key: site for site in session.scalars(select(DciSite))}
    wanted_sites = set(candidate.sites)
    for key in candidate.sites:
        site = sites.get(key)
        if site is None:
            site = DciSite(site_key=key, display_name=key, active=True, extra={})
            session.add(site)
            sites[key] = site
        else:
            site.display_name = key
            site.active = True
    removed_sites = {key for key, site in sites.items() if site.active and key not in wanted_sites}
    for key in removed_sites:
        sites[key].active = False
    session.flush()

    # -- circuits -----------------------------------------------------------
    links = {link.link_key: link for link in session.scalars(select(DciLink))}
    site_ids = {key: site.id for key, site in sites.items()}
    inserted_links = 0
    for item in candidate.links:
        link = links.get(item.key)
        extra = {"labels": item.labels, "missing_runs": 0, "last_seen_run_id": run_id}
        if link is None:
            link = DciLink(
                link_key=item.key,
                site_a_id=site_ids[item.site_a],
                site_b_id=site_ids[item.site_b],
                link_type=contract.FAMILY_TO_STORED[item.family],
                display_name=item.line,
                active=True,
                extra={**extra, "first_seen_run_id": run_id},
            )
            session.add(link)
            links[item.key] = link
            inserted_links += 1
        else:
            link.site_a_id = site_ids[item.site_a]
            link.site_b_id = site_ids[item.site_b]
            link.link_type = contract.FAMILY_TO_STORED[item.family]
            link.display_name = item.line
            link.active = True
            # A new dict, so the JSONB change is seen by the unit of work.
            link.extra = {**(link.extra or {}), **extra}

    present = {item.key for item in candidate.links}
    removed_site_ids = {sites[key].id for key in removed_sites}
    missing_links = 0
    deactivated_links = 0
    for key, link in links.items():
        if key in present or not link.active:
            continue
        missing = int((link.extra or {}).get("missing_runs", 0)) + 1
        update: dict[str, Any] = {"missing_runs": missing}
        endpoint_gone = link.site_a_id in removed_site_ids or link.site_b_id in removed_site_ids
        if endpoint_gone or missing >= grace_runs:
            # A circuit whose site left the inventory cannot outlive it: the
            # topology would reference a site it no longer returns.
            link.active = False
            update["deactivated_run_id"] = run_id
            update["deactivated_because"] = "site_removed" if endpoint_gone else "absent"
            deactivated_links += 1
        else:
            missing_links += 1
        link.extra = {**(link.extra or {}), **update}
    session.flush()

    # -- observations -------------------------------------------------------
    observations = [
        {
            "dci_link_id": links[item.key].id,
            "observed_at": item.observed_at,
            "status": contract.STATUS_TO_STORED[item.status],
            "source_name": contract.SOURCE_NAME,
            "source_observation_key": None,
            "payload_hash": item.payload_hash,
            # Column key, not the ORM attribute: this is a Core insert.
            "metadata": {"run_id": run_id, "basis": basis},
        }
        for item in candidate.links
    ]
    inserted_observations = 0
    conflicting_observations = 0
    if observations:
        table = DciObservation.__table__
        # RETURNING, not rowcount: a multi-row insert's rowcount is not
        # reliably reported through the driver, and "how many were new" is
        # the idempotency evidence a repeated poll is judged by.
        inserted = {
            (link_id, observed_at)
            for link_id, observed_at in session.execute(
                insert(table)
                .values(observations)
                .on_conflict_do_nothing(constraint="uq_dci_observation_point")
                .returning(table.c.dci_link_id, table.c.observed_at)
            ).all()
        }
        inserted_observations = len(inserted)
        conflicting_observations = _conflicting_samples(session, observations, inserted)

    # -- publication marker -------------------------------------------------
    state = session.scalars(
        select(SyncState).where(
            SyncState.source_name == contract.SOURCE_NAME,
            SyncState.source_table == contract.SOURCE_TABLE,
        )
    ).one_or_none()
    if state is None:
        state = SyncState(source_name=contract.SOURCE_NAME, source_table=contract.SOURCE_TABLE)
        session.add(state)
    state.last_successful_watermark = candidate.queried_at
    state.last_successful_run_id = run_id
    state.updated_at = finished_at

    pairs = candidate.pairs
    counts = {
        "sites": len(candidate.sites),
        "links": len(candidate.links),
        "pairs": len(pairs),
        "rows": candidate.rows_seen,
        "links_inserted": inserted_links,
        "links_missing": missing_links,
        "links_deactivated": deactivated_links,
        "sites_deactivated": len(removed_sites),
        "observations_inserted": inserted_observations,
        "observation_conflicts": conflicting_observations,
        **{f"status_{status.lower()}": 0 for status in contract.STATUSES},
    }
    for item in candidate.links:
        counts[f"status_{item.status.lower()}"] += 1

    run = session.get(SyncRun, run_id)
    if run is not None:
        run.status = "succeeded"
        run.finished_at = finished_at
        run.watermark_to = candidate.queried_at
        run.records_seen = candidate.rows_seen
        run.records_inserted = inserted_observations
        run.records_updated = len(candidate.links) - inserted_links
        run.extra = {
            **(run.extra or {}),
            **counts,
            "diagnostics": candidate.diagnostics,
            "provenance": provenance,
        }
    return counts


def _conflicting_samples(
    session: Session,
    observations: list[dict[str, Any]],
    inserted: set[tuple[int, datetime]],
) -> int:
    """Samples the source re-reported for an instant already stored, differently.

    Stored samples are treated as **immutable**: the first report of an instant
    is kept. Whether a source may correct a past sample is a property of the
    source, and the demo cannot show it (it has no sample time, so every poll is
    a new instant). Until a real source settles it, a disagreement is not
    silently equal to agreement: it is counted in the run and logged, so the
    difference between what the run saw and what the API serves is visible.
    """
    repeated = {
        (item["dci_link_id"], item["observed_at"]): item["payload_hash"]
        for item in observations
        if (item["dci_link_id"], item["observed_at"]) not in inserted
    }
    if not repeated:
        return 0
    table = DciObservation.__table__
    stored = session.execute(
        select(table.c.dci_link_id, table.c.observed_at, table.c.payload_hash).where(
            tuple_(table.c.dci_link_id, table.c.observed_at).in_(list(repeated))
        )
    ).all()
    conflicts = sum(
        1 for link_id, observed_at, payload in stored if repeated[(link_id, observed_at)] != payload
    )
    if conflicts:
        logger.warning(
            "dci_observation_conflicts",
            extra={"component": COMPONENT, "conflicts": conflicts},
        )
    return conflicts


__all__ = [
    "DCI_SYNC_LOCK_KEY",
    "DCI_SYNC_LOCK_NAME",
    "OUTCOME_BUSY",
    "OUTCOME_FAILED",
    "OUTCOME_PUBLISHED",
    "OUTCOME_REJECTED",
    "DciIngestionService",
    "IngestionOutcome",
    "publish",
]
