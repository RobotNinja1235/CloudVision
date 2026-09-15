"""Noticing that the watched export changed, and finishing what that starts.

The owner's actual workflow is to replace `input-export/_chat.txt` in place.
Nothing about that produces a new filename, a new directory entry or an
operator command, so until Phase 17.1 the only way CloudVision learned about it
was somebody running the import by hand.

This module is what the ordinary ten-minute scheduler calls to find out. It is
deliberately not a second scheduler, not a watcher thread and not a FastAPI
startup hook: one process already runs on a cadence with a cross-process lock,
and adding another would mean two things racing for the same import identity.

Four ideas carry the weight.

**Cheap to ask, expensive only when something changed.** A filesystem can answer
`(mtime_ns, size)` without reading the file. A changed signature is a reason to
hash; an unchanged one lets the cycle cost one `stat` and nothing else. That is
what makes this safe to run every ten minutes forever.

**But a signature is a hint, never proof.** A replacement that preserves the
timestamp and happens to be the same length is indistinguishable from no change
at all - and timestamp-preserving copies are a thing real tools do on purpose.
So an unchanged signature is trusted only for a bounded time: past
`rehash_after`, and on every restart, the file is hashed regardless. The hash is
the proof, and it is the same hash the importer's own idempotence is keyed on.

**Semantics are part of the identity.** The parser, fingerprint and grouping
versions decide how the same bytes are read. A version bump means the file would
now import differently, so it must defeat the no-op even though nothing on disk
moved. Without this, a semantics change would be invisible to exactly the
mechanism whose job is to notice change.

**Stages are separate, and "unchanged" never means "nothing to do".** An import
can succeed and its projection fail. A projection can publish while the search
refresh is still owed. The monitor records how far this content actually got and
resumes from there, so a failure recovers on the next ordinary cycle rather than
waiting for the file to change again. Collapsing the stages into one flag is
precisely how a half-published projection survives indefinitely.

What this module will not do: acknowledge success it did not achieve. A failed
parse leaves the previous projection authoritative and records no hash, so the
next cycle tries again rather than treating the broken file as done.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.whatsapp import (
    MONITOR_STAGE_IMPORTED,
    MONITOR_STAGE_INDEXED,
    MONITOR_STAGE_PROJECTED,
    WhatsAppMonitorState,
)
from app.services.sync.locking import advisory_lock, advisory_lock_key
from app.services.whatsapp import selector
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportPathError,
    NoEligibleExportError,
    UnsupportedExportError,
    WhatsAppIngestionError,
)
from app.services.whatsapp.noise import NOISE_VERSION
from app.services.whatsapp.stages import judge_projection, judge_publication
from app.services.whatsapp.types import FINGERPRINT_VERSION, PARSER_VERSION, ExportFile
from app.services.whatsapp_correlation.types import GROUPING_VERSION

logger = get_logger(__name__)

COMPONENT = "whatsapp_monitor"

#: Its own lock, not the correlation one. The monitor holds this for a whole
#: cycle - stat, hash, import, publish - and the correlation service takes its
#: own lock inside that. Sharing one key would deadlock the nested call.
WHATSAPP_MONITOR_LOCK_NAME = "cloudvision:whatsapp:export_monitor"
WHATSAPP_MONITOR_LOCK_KEY = advisory_lock_key(WHATSAPP_MONITOR_LOCK_NAME)

#: How long an unchanged filesystem signature is believed before the file is
#: hashed anyway. Six hours: long enough that the common case costs one `stat`,
#: short enough that a timestamp-preserving replacement is noticed the same day.
DEFAULT_REHASH_AFTER = timedelta(hours=6)

#: How many times a file caught mid-copy is retried within one cycle, and how
#: long between attempts. Bounded and short: a genuinely in-flight copy is far
#: more cheaply handled by giving up and letting the next cycle look again than
#: by sleeping through it here and holding the lock.
COPY_RETRY_ATTEMPTS = 2
COPY_RETRY_DELAY_SECONDS = 1.0

# -- outcomes ---------------------------------------------------------------

#: The monitored path does not exist. A truthful no-input state, not a failure -
#: a deployment that has never been given an export is perfectly valid.
OUTCOME_NO_INPUT = "no_input"
#: Bytes and semantics are what we already processed, and every stage is done.
OUTCOME_UNCHANGED = "unchanged"
#: Bytes unchanged, but a stage was owed and has now been retried.
OUTCOME_RESUMED = "resumed"
#: New or changed content, imported and published.
OUTCOME_IMPORTED = "imported"
#: The file was moving while we read it. Nothing was imported; next cycle.
OUTCOME_DEFERRED = "deferred"
#: Something failed. The previous projection remains authoritative.
OUTCOME_FAILED = "failed"
#: Another monitor cycle holds the lock.
OUTCOME_BUSY = "busy"


def current_semantics(
    *,
    date_order: str | None = None,
    timezone: str | None = None,
    conversation_gap_minutes: int | None = None,
) -> str:
    """Everything that decides how bytes become messages and groups.

    One comparable string, so a change to *any* input defeats the no-op. Written
    as `name=value` pairs rather than positionally, because a bare tuple would
    silently change meaning the moment another input were inserted.

    `noise` is here for the same reason it is in the import identifier: a change
    to the ingestion filter changes which lines an export yields, so an export
    already processed under the old policy must be re-processed under the new
    one. Leaving it out would make the filter unchangeable for every file the
    monitor had already seen.

    **The version constants are not sufficient on their own**, which is what an
    independent review found. Three *settings* change interpretation just as
    decisively as a version bump does, and none of them was represented:

    * `date_order` decides whether `05/06/2026` is June or May - a whole
      conversation moved by months;
    * `timezone` decides what instant a wall-clock timestamp denotes, which
      changes every bucket and every rendered date;
    * `conversation_gap_minutes` decides where one conversation ends and the
      next begins, which changes the groups the projection publishes.

    An operator who corrected a wrong `WHATSAPP_EXPORT_DATE_ORDER` would have
    seen the monitor report `unchanged` for ever, because the bytes had not
    moved - and the misread conversation would have stayed published.

    Omitted values are rendered explicitly rather than skipped, so a deployment
    that has not configured one cannot silently produce the same string as one
    that has.
    """
    return (
        f"parser={PARSER_VERSION};"
        f"fingerprint={FINGERPRINT_VERSION};"
        f"grouping={GROUPING_VERSION};"
        f"noise={NOISE_VERSION};"
        f"date_order={date_order or '-'};"
        f"timezone={timezone or '-'};"
        f"gap_minutes={conversation_gap_minutes if conversation_gap_minutes is not None else '-'}"
    )


@dataclass(frozen=True)
class MonitorOutcome:
    """What one cycle did, and why. Never carries message content."""

    outcome: str
    reason: str
    monitored_path: str
    source_import_id: int | None = None
    stage: str | None = None
    #: Hash prefix only - enough to correlate two log lines, never the file.
    content_hash_prefix: str | None = None
    hashed: bool = False
    elapsed_ms: float = 0.0
    counts: dict[str, Any] = field(default_factory=dict)

    @property
    def did_work(self) -> bool:
        return self.outcome in (OUTCOME_IMPORTED, OUTCOME_RESUMED)


class Importer(Protocol):
    """The subset of the export importer the monitor uses."""

    def import_export(self, export: ExportFile, *, dry_run: bool = False) -> Any: ...


class Publisher(Protocol):
    """The subset of the correlation service the monitor uses."""

    def run(self, *, dry_run: bool = False, source_import_id: int | None = None) -> Any: ...


class Indexer(Protocol):
    """The subset of the search service the monitor uses, when one exists."""

    def refresh_whatsapp(self) -> Any: ...


@dataclass
class MonitorConfig:
    monitored_path: Path
    rehash_after: timedelta = DEFAULT_REHASH_AFTER
    #: The canonical export directory the monitored file must live inside.
    #:
    #: When set, the path is revalidated through the *same* selector the manual
    #: importer uses, on every cycle. The automatic path used to skip that
    #: entirely - it joined the directory and the filename once at construction
    #: and trusted the result forever - so a file replaced between cycles by a
    #: symlink or junction pointing outside the directory would have been read
    #: without complaint, while `--file` pointing at the same target was refused.
    #: One rule, one implementation, applied at access time.
    #:
    #: `None` keeps the legacy behaviour for tests that construct a monitor over
    #: a temporary directory of their own.
    export_dir: Path | None = None
    #: The effective interpretation settings, which are part of the semantic
    #: identity - see `current_semantics`. Passed in rather than read from
    #: configuration here so the monitor stays constructible without an
    #: environment, and so a test can change one and observe the consequence.
    date_order: str | None = None
    timezone: str | None = None
    conversation_gap_minutes: int | None = None


class WhatsAppExportMonitor:
    """One cycle of "has the watched export changed, and is anything owed".

    Collaborators are injected rather than constructed here so a test can drive
    the state machine without a parser, a projection or an embedding backend -
    and so the scheduler can pass `indexer=None`, which is the default and is
    fully correct: reconciliation finds the same documents later by asking the
    index what it is missing.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: MonitorConfig,
        *,
        importer: Importer,
        publisher: Publisher,
        indexer: Indexer | None = None,
        engine: Engine | None = None,
        clock: Any = None,
    ) -> None:
        self._sessions = session_factory
        self._config = config
        self._importer = importer
        self._publisher = publisher
        self._indexer = indexer
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(tz=UTC))
        #: Whether *this* process has read the file at least once.
        #:
        #: A persisted signature was written by whatever process ran last, which
        #: after a restart is not this one. The first cycle therefore hashes
        #: regardless of how recent that signature looks - see `_must_hash`.
        self._verified_this_process = False

    # -- entry point --------------------------------------------------------

    def run_cycle(self) -> MonitorOutcome:
        """One guarded cycle.

        The lock is the monitor's own and is held across the whole cycle, so a
        manual import racing a scheduled one cannot both decide the file is new.
        A cycle that cannot take it returns immediately: the other holder is
        already doing this work.
        """
        if self._engine is None:
            return self._cycle()
        with advisory_lock(
            self._engine, WHATSAPP_MONITOR_LOCK_KEY, component=COMPONENT
        ) as acquired:
            if not acquired:
                return MonitorOutcome(
                    outcome=OUTCOME_BUSY,
                    reason="another monitor cycle holds the lock",
                    monitored_path=str(self._config.monitored_path),
                )
            return self._cycle()

    # -- the state machine --------------------------------------------------

    def _validate_path(self) -> tuple[Path, str | None]:
        """The monitored file as of *now*, and why it was refused if it was.

        Revalidated every cycle rather than trusted from construction: the file
        is replaced by the owner between cycles, and what it is replaced *with*
        is exactly what containment protects against.

        A file that is simply absent is not a refusal - that is the truthful
        `no_input` state, decided further down - so only a containment or
        suffix refusal comes back as a reason.
        """
        directory = self._config.export_dir
        configured = self._config.monitored_path
        if directory is None:
            return configured, None

        try:
            return selector.resolve_explicit(Path(configured.name), directory), None
        except NoEligibleExportError:
            # Absent, or not a regular file. Handled as no-input downstream.
            return (directory / configured.name), None
        except (ExportPathError, UnsupportedExportError) as exc:
            return configured, str(exc)

    def _cycle(self) -> MonitorOutcome:
        started = time.perf_counter()
        path, refusal = self._validate_path()

        def finish(outcome: MonitorOutcome) -> MonitorOutcome:
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            resolved = MonitorOutcome(
                outcome=outcome.outcome,
                reason=outcome.reason,
                monitored_path=outcome.monitored_path,
                source_import_id=outcome.source_import_id,
                stage=outcome.stage,
                content_hash_prefix=outcome.content_hash_prefix,
                hashed=outcome.hashed,
                elapsed_ms=elapsed,
                counts=outcome.counts,
            )
            logger.info(
                "whatsapp_monitor_cycle",
                extra={
                    "component": COMPONENT,
                    "outcome": resolved.outcome,
                    "reason": resolved.reason,
                    # The *name*, never the absolute path: a log line should not
                    # disclose the deployment's directory layout.
                    "export_name": Path(resolved.monitored_path).name,
                    "source_import_id": resolved.source_import_id,
                    "stage": resolved.stage,
                    "content_hash_prefix": resolved.content_hash_prefix,
                    "hashed": resolved.hashed,
                    "elapsed_ms": resolved.elapsed_ms,
                    **resolved.counts,
                },
            )
            return resolved

        if refusal is not None:
            # A path that no longer resolves inside the canonical directory is
            # refused, loudly, and nothing about it is read - not its bytes, not
            # its size, not its hash. The recorded state is left exactly as it
            # was, so whatever was last legitimately imported stays authoritative.
            logger.warning(
                "whatsapp_monitor_path_refused",
                extra={"component": COMPONENT, "export_name": Path(path).name},
            )
            return finish(
                MonitorOutcome(
                    outcome=OUTCOME_FAILED,
                    reason=f"monitored path refused: {refusal}",
                    monitored_path=str(path),
                )
            )

        with self._sessions() as session:
            state = self._load_state(session, str(path))
            stat = self._stat(path)

            if stat is None:
                # Absent is not failure. The recorded stage and hash are left
                # alone: a file removed after a successful import does not
                # retract that import, and putting it back must not look new.
                state.signature_mtime_ns = None
                state.signature_size = None
                state.last_outcome = OUTCOME_NO_INPUT
                session.commit()
                return finish(
                    MonitorOutcome(
                        outcome=OUTCOME_NO_INPUT,
                        reason="no export at the monitored path",
                        monitored_path=str(path),
                        stage=state.stage,
                    )
                )

            try:
                selector.reject_unsupported(path)
            except UnsupportedExportError as exc:
                state.last_outcome = OUTCOME_FAILED
                session.commit()
                return finish(
                    MonitorOutcome(
                        outcome=OUTCOME_FAILED,
                        reason=str(exc),
                        monitored_path=str(path),
                        stage=state.stage,
                    )
                )

            semantics = current_semantics(
                date_order=self._config.date_order,
                timezone=self._config.timezone,
                conversation_gap_minutes=self._config.conversation_gap_minutes,
            )
            must_hash = self._must_hash(state, stat, semantics)
            # Recorded before any early return: the first cycle's obligation to
            # read the file is discharged by *this* cycle, whatever it decides.
            self._verified_this_process = True

            if not must_hash:
                # The cheap path, and the common one. Still not a free pass:
                # an owed stage is retried even though nothing on disk moved.
                if state.stage == MONITOR_STAGE_INDEXED:
                    state.last_outcome = OUTCOME_UNCHANGED
                    session.commit()
                    return finish(
                        MonitorOutcome(
                            outcome=OUTCOME_UNCHANGED,
                            reason="signature, hash age and semantics all current",
                            monitored_path=str(path),
                            source_import_id=state.source_import_id,
                            stage=state.stage,
                            content_hash_prefix=_prefix(state.content_hash),
                        )
                    )
                return finish(self._resume(session, state, path))

            export = self._describe_with_retry(path)
            if export is None:
                state.last_outcome = OUTCOME_DEFERRED
                session.commit()
                return finish(
                    MonitorOutcome(
                        outcome=OUTCOME_DEFERRED,
                        reason="the export changed while it was being read",
                        monitored_path=str(path),
                        stage=state.stage,
                        hashed=True,
                    )
                )

            unchanged_content = state.content_hash == export.sha256 and state.semantics == semantics
            if unchanged_content:
                # The signature moved (a touch, a re-copy of identical bytes) but
                # the content and the semantics did not. Record the new signature
                # so the next cycle is cheap again, and resume anything owed.
                state.signature_mtime_ns = export.mtime_ns
                state.signature_size = export.size
                state.verified_at = self._clock()
                if state.stage == MONITOR_STAGE_INDEXED:
                    state.last_outcome = OUTCOME_UNCHANGED
                    session.commit()
                    return finish(
                        MonitorOutcome(
                            outcome=OUTCOME_UNCHANGED,
                            reason="metadata changed but the bytes and semantics did not",
                            monitored_path=str(path),
                            source_import_id=state.source_import_id,
                            stage=state.stage,
                            content_hash_prefix=_prefix(state.content_hash),
                            hashed=True,
                        )
                    )
                session.commit()
                return finish(self._resume(session, state, path, hashed=True))

            return finish(self._ingest(session, state, export, semantics))

    # -- steps --------------------------------------------------------------

    @staticmethod
    def _load_state(session: Session, path: str) -> WhatsAppMonitorState:
        state = session.execute(
            select(WhatsAppMonitorState).where(WhatsAppMonitorState.monitored_path == path)
        ).scalar_one_or_none()
        if state is None:
            state = WhatsAppMonitorState(
                monitored_path=path,
                stage=MONITOR_STAGE_IMPORTED,
            )
            session.add(state)
            session.flush()
        return state

    @staticmethod
    def _stat(path: Path) -> Any:
        try:
            stat = path.stat()
        except (OSError, ValueError):
            return None
        if not path.is_file() or stat.st_size == 0:
            # An empty file is almost always an interrupted copy. Treated as no
            # input rather than as an empty conversation, which would import as
            # zero messages and mark itself successful.
            return None
        return stat

    def _must_hash(self, state: WhatsAppMonitorState, stat: Any, semantics: str) -> bool:
        """Whether this cycle has to read the file.

        Any of five reasons, and they are all "we cannot answer from the cheap
        signal alone": this process has not verified the file yet, nothing is
        recorded, the signature moved, the semantics moved, or the recorded hash
        is older than we are willing to trust.

        **The first-cycle rule is not an optimisation to remove.** A
        `(mtime_ns, size)` signature is a cheap proxy, not proof: a file can be
        replaced with different content of the same size in the same
        nanosecond-resolution window, and a restart is exactly when this process
        has no idea what happened while it was not running. Trusting a persisted
        signature written by a *previous* process would let a newly started
        monitor report `unchanged` for a file it has never actually read.
        """
        if not self._verified_this_process:
            return True
        if state.content_hash is None or state.verified_at is None:
            return True
        if state.semantics != semantics:
            return True
        if (state.signature_mtime_ns, state.signature_size) != (stat.st_mtime_ns, stat.st_size):
            return True
        return self._clock() - state.verified_at >= self._config.rehash_after

    def _describe_with_retry(self, path: Path) -> ExportFile | None:
        """Stat, hash, stat - retried briefly if the file moved underneath us.

        `selector.describe` is the accepted stability check and is reused rather
        than reimplemented. None means "still moving": the caller defers instead
        of importing a half-copied conversation as a complete one.
        """
        for attempt in range(COPY_RETRY_ATTEMPTS):
            try:
                return selector.describe(path)
            except ExportChangedError:
                if attempt + 1 < COPY_RETRY_ATTEMPTS:
                    time.sleep(COPY_RETRY_DELAY_SECONDS)
                continue
            except OSError:
                return None
        return None

    def _ingest(
        self,
        session: Session,
        state: WhatsAppMonitorState,
        export: ExportFile,
        semantics: str,
    ) -> MonitorOutcome:
        """Import new content, then publish it, then refresh the index.

        Nothing is recorded as reached until it is reached. A parse failure
        leaves the previous hash in place, so the next cycle retries this file
        rather than treating it as processed.
        """
        try:
            result = self._importer.import_export(export)
        except WhatsAppIngestionError as exc:
            state.last_outcome = OUTCOME_FAILED
            session.commit()
            return MonitorOutcome(
                outcome=OUTCOME_FAILED,
                reason=f"import failed: {type(exc).__name__}",
                monitored_path=state.monitored_path,
                stage=state.stage,
                hashed=True,
            )

        if not getattr(result, "succeeded", False):
            state.last_outcome = OUTCOME_FAILED
            session.commit()
            return MonitorOutcome(
                outcome=OUTCOME_FAILED,
                reason="import did not succeed",
                monitored_path=state.monitored_path,
                stage=state.stage,
                hashed=True,
            )

        # The import is real. Record it *and* the content that produced it
        # before publishing, so a crash between the two resumes at `projected`
        # rather than re-importing bytes already stored.
        state.source_import_id = getattr(result, "source_import_id", None)
        state.content_hash = export.sha256
        state.semantics = semantics
        state.signature_mtime_ns = export.mtime_ns
        state.signature_size = export.size
        state.verified_at = self._clock()
        state.stage = MONITOR_STAGE_IMPORTED
        state.last_outcome = OUTCOME_IMPORTED
        session.commit()

        counts = _import_counts(result)
        published = self._publish(session, state)
        counts.update(published)
        return MonitorOutcome(
            outcome=OUTCOME_IMPORTED,
            reason=(
                "already imported, projection resumed"
                if getattr(result, "already_imported", False)
                else "new content imported"
            ),
            monitored_path=state.monitored_path,
            source_import_id=state.source_import_id,
            stage=state.stage,
            content_hash_prefix=_prefix(state.content_hash),
            hashed=True,
            counts=counts,
        )

    def _resume(
        self,
        session: Session,
        state: WhatsAppMonitorState,
        path: Path,
        *,
        hashed: bool = False,
    ) -> MonitorOutcome:
        """Finish a stage that was owed from a previous cycle."""
        del path
        before = state.stage
        counts = self._publish(session, state)
        return MonitorOutcome(
            outcome=OUTCOME_RESUMED if state.stage != before else OUTCOME_UNCHANGED,
            reason=f"owed work resumed from stage {before!r}",
            monitored_path=state.monitored_path,
            source_import_id=state.source_import_id,
            stage=state.stage,
            content_hash_prefix=_prefix(state.content_hash),
            hashed=hashed,
            counts=counts,
        )

    def _publish(self, session: Session, state: WhatsAppMonitorState) -> dict[str, Any]:
        """Advance projection then index, recording each stage only once earned.

        **A stage is advanced on a judged result, never on the absence of an
        exception.** `DocumentIndexer` catches per-document failures and returns
        `RefreshOutcome(counters=IndexCounters(failed=1))` without raising, so a
        publication that failed for every document used to be recorded as
        `indexed` - after which unchanged bytes meant "nothing owed" and the work
        was never retried. See `stages.judge_publication`.

        The two calls keep separate failure handling. A projection failure leaves
        the stage at `imported` and the previous projection authoritative; a
        publication failure leaves it at `projected`, which is honest owed work
        rather than a broken state.
        """
        counts: dict[str, Any] = {}

        if state.stage == MONITOR_STAGE_IMPORTED:
            try:
                outcome = self._publisher.run(source_import_id=state.source_import_id)
            except Exception as exc:  # noqa: BLE001 - recorded, retried next cycle
                logger.warning(
                    "whatsapp_monitor_projection_failed",
                    extra={"component": COMPONENT, "error_type": type(exc).__name__},
                )
                state.last_outcome = OUTCOME_FAILED
                session.commit()
                return counts

            verdict = judge_projection(outcome)
            counts.update(verdict.detail)
            if not verdict.acknowledged:
                logger.warning(
                    "whatsapp_monitor_projection_not_acknowledged",
                    extra={"component": COMPONENT, **verdict.as_log_fields()},
                )
                state.last_outcome = OUTCOME_FAILED
                session.commit()
                return counts

            state.stage = MONITOR_STAGE_PROJECTED
            session.commit()

        if state.stage == MONITOR_STAGE_PROJECTED:
            if self._indexer is None:
                # Not a failure and not skipped-forever: reconciliation finds
                # these documents by asking the index what it is missing. The
                # stage stays `projected` so a later cycle with an indexer
                # configured still owes the publication.
                return counts
            try:
                published = self._indexer.refresh_whatsapp()
            except Exception as exc:  # noqa: BLE001 - recorded, retried next cycle
                logger.warning(
                    "whatsapp_monitor_index_refresh_failed",
                    extra={"component": COMPONENT, "error_type": type(exc).__name__},
                )
                state.last_outcome = OUTCOME_FAILED
                session.commit()
                return counts

            verdict = judge_publication(published)
            counts.update(verdict.detail)
            if not verdict.acknowledged:
                logger.warning(
                    "whatsapp_monitor_publication_not_acknowledged",
                    extra={"component": COMPONENT, **verdict.as_log_fields()},
                )
                # Deliberately NOT advanced, and deliberately recorded as a
                # failure: the next cycle - including one where the file has not
                # changed at all - still owes this publication.
                state.last_outcome = OUTCOME_FAILED
                session.commit()
                return counts

            state.stage = MONITOR_STAGE_INDEXED
            session.commit()

        return counts


def _prefix(digest: str | None) -> str | None:
    """Enough of a hash to correlate two log lines, and no more."""
    return digest[:12] if digest else None


def _import_counts(result: Any) -> dict[str, Any]:
    """Operator-facing counters from an import result. Never content."""
    stats = getattr(result, "stats", None)
    if stats is None:
        return {}
    return {
        "canonical_inserted": getattr(stats, "canonical_inserted", None),
        "canonical_reused": getattr(stats, "canonical_reused", None),
        "occurrences_inserted": getattr(stats, "occurrences_inserted", None),
    }


__all__ = [
    "COMPONENT",
    "COPY_RETRY_ATTEMPTS",
    "DEFAULT_REHASH_AFTER",
    "OUTCOME_BUSY",
    "OUTCOME_DEFERRED",
    "OUTCOME_FAILED",
    "OUTCOME_IMPORTED",
    "OUTCOME_NO_INPUT",
    "OUTCOME_RESUMED",
    "OUTCOME_UNCHANGED",
    "WHATSAPP_MONITOR_LOCK_KEY",
    "WHATSAPP_MONITOR_LOCK_NAME",
    "MonitorConfig",
    "MonitorOutcome",
    "WhatsAppExportMonitor",
    "current_semantics",
]
