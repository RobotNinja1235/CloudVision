"""Finishing what an upload starts, and never polling for one.

The owner supplies a new export through the Knowledge Sources page. That upload
validates it, replaces `input-export/_chat.txt` atomically, imports what is new
and records what it did - so by the time this module runs, the arrival has
already announced itself.

What is left for the scheduler is the part an HTTP request should not hold open:
the search publication, and any stage a previous cycle left owed. This module is
what the ordinary ten-minute scheduler calls to find that out. It is
deliberately not a second scheduler, not a watcher thread and not a FastAPI
startup hook: one process already runs on a cadence with a cross-process lock,
and adding another would mean two things racing for the same import identity.

Three ideas carry the weight.

**An idle cycle reads nothing.** Source arrival is an *upload* - the owner
supplies a new export through the Knowledge Sources page, and that upload
validates, imports and records what it did. So a cycle with no upload and
nothing owed has nothing to discover, and it discovers it from two database
rows rather than from the file.

This module has now held all three positions, and the third is the one that
matches how exports actually arrive:

1. a `(mtime_ns, size)` signature decided whether to hash. Cheap, and holed: a
   replacement preserving the timestamp and length was invisible, so the trust
   had to be bounded by a six-hour re-hash timer;
2. every cycle hashed. Correct, and wrong at this scale - re-reading a
   million-message export every ten minutes to rediscover that nothing had
   happened is the entire cost of the job, paid for nothing;
3. neither. The upload is the event. Nothing polls the file.

**Owed work is found in the database, not on disk.** Two rows say whether this
deployment still owes something, and neither requires reading the export:
`whatsapp_monitor_state.stage` (did this path's pipeline reach `indexed`?) and
the ingestion watermark against `search_acked_source_key` (is the index behind
the messages that are committed?). The second is what makes an upload whose
indexing never happened - a crash, a restart, an embedding service that was
down - rediscoverable at all.

**The file is read only when it can matter**, which after this phase is exactly
once: when nothing has ever been imported for this path. See `_needs_the_file`.

A change to the *interpretation* - `date_order`, timezone, conversation gap,
parser, message or noise version - is detected and **reported rather than
acted on**, because reinterpreting an export under a watermark would store the
new reading beside the old one instead of replacing it. See
`_semantics_drifted`.

What this costs is that a file dropped into `input-export/` by hand is no longer
discovered automatically. That is deliberate: the manual import command still
exists for it, and paying a full read every cycle to support a workflow the
upload flow replaced is the trade this module just stopped making.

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
from datetime import UTC, datetime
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
from app.services.whatsapp import selector, sync_state
from app.services.whatsapp.exceptions import (
    ExportChangedError,
    ExportPathError,
    NoEligibleExportError,
    UnsupportedExportError,
    WhatsAppIngestionError,
)
from app.services.whatsapp.semantics import (
    current_semantics,
    semantics_difference,
    semantics_drifted,
)
from app.services.whatsapp.source_key import EMPTY_WATERMARK
from app.services.whatsapp.stages import judge_projection, judge_publication
from app.services.whatsapp.types import ExportFile

logger = get_logger(__name__)

COMPONENT = "whatsapp_monitor"

#: Its own lock, not the correlation one. The monitor holds this for a whole
#: cycle - state, publish, index - and the correlation service takes its
#: own lock inside that. Sharing one key would deadlock the nested call.
WHATSAPP_MONITOR_LOCK_NAME = "cloudvision:whatsapp:export_monitor"
WHATSAPP_MONITOR_LOCK_KEY = advisory_lock_key(WHATSAPP_MONITOR_LOCK_NAME)

# `DEFAULT_REHASH_AFTER` was here - six hours, the window an unchanged
# filesystem signature was believed for before the file was hashed anyway.
# Neither it nor the signature survives: an idle cycle does not read the export
# at all, so there is no trust about the file left to bound.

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
#: The stored projection was produced under different semantics, and putting
#: that right is an operator's decision rather than a scheduler's. See
#: `_semantics_drifted`.
OUTCOME_SEMANTICS_DRIFT = "semantics_drift"
#: An operator's `--reinterpret` is in flight: the previous reading has been
#: deleted and the new one is being written. Recorded *before* the deletion and
#: cleared only once the projection is republished, so an interrupted
#: reinterpretation is a state somebody can see rather than an empty corpus that
#: looks like a fresh deployment.
#:
#: Written by `app.jobs.ingest_whatsapp_export`, never by a monitor cycle. The
#: mechanism that actually recovers it is the absent `content_hash`, which is
#: the one condition under which a cycle reads the export; this value is the
#: explanation beside it.
OUTCOME_REINTERPRETING = "reinterpreting"


# `current_semantics` used to be defined here, with seven fields, while the
# importer kept a three-field version of its own next to the watermark. An
# independent review found that the two disagreed, and that the shorter one was
# the one actually stamped on the ingestion boundary - so a timezone or
# date-order change was invisible to the comparison that matters most. There is
# now one definition, in `app.services.whatsapp.semantics`, which every
# entrypoint builds from settings through `semantics_from_settings`. It is
# imported above and re-exported here so this module's callers and tests keep
# the name they already use.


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
    """One cycle of "is anything owed, and can it be finished now".

    Not "has the export changed": that question is answered by the upload that
    changed it, and an idle cycle reads no file. See the module docstring for
    the two positions this held before and why each was wrong.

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
            semantics = current_semantics(
                date_order=self._config.date_order,
                timezone=self._config.timezone,
                conversation_gap_minutes=self._config.conversation_gap_minutes,
            )

            # --- the durable question, asked first and answered without the file
            #
            # An ordinary cycle must not read the export at all. Source arrival
            # is an *upload*, which records its own state, so a cycle with no
            # upload and nothing owed has nothing to discover - and reading a
            # million-message file to rediscover that would be the whole cost of
            # this job, paid every ten minutes, for nothing.
            #
            # Two things can make a cycle non-idle, and both are rows:
            #   * `state.stage` - this path's pipeline did not reach `indexed`;
            #   * the ingestion watermark is ahead of what search acknowledged,
            #     which is how an upload that committed rows but whose indexing
            #     never happened is rediscovered, even across a restart.
            if self._semantics_drifted(state, semantics):
                # Reported, never acted on automatically. See the method.
                #
                # Which fields moved, not just that something did: "the stored
                # projection used different rules" is not actionable, while
                # "timezone was UTC and is now Asia/Jerusalem" tells an operator
                # exactly what they changed and what it implies.
                differences = semantics_difference(state.semantics, semantics)
                logger.warning(
                    "whatsapp_monitor_semantics_drift",
                    extra={
                        "component": COMPONENT,
                        "recorded": state.semantics,
                        "current": semantics,
                        "changed": ",".join(sorted(differences)),
                    },
                )
                state.last_outcome = OUTCOME_SEMANTICS_DRIFT
                session.commit()
                return finish(
                    MonitorOutcome(
                        outcome=OUTCOME_SEMANTICS_DRIFT,
                        reason=(
                            "the stored projection was produced under different "
                            "semantics; reconcile deliberately with "
                            "`ingest_whatsapp_export --confirm --reinterpret`, "
                            "which explains what it costs before it does anything"
                        ),
                        monitored_path=str(path),
                        source_import_id=state.source_import_id,
                        stage=state.stage,
                        content_hash_prefix=_prefix(state.content_hash),
                    )
                )

            if state.semantics is not None and state.semantics != semantics:
                # Not a drift - that was refused above - so the record is simply
                # in an older, less specific format. Upgrading it in place means
                # the next cycle compares exactly rather than re-deriving that
                # the difference was only ever about which fields were tracked.
                state.semantics = semantics

            if not self._needs_the_file(state, semantics):
                # **Which stage is owed, in order.** The two questions are asked
                # separately and the projection one is asked first, because a
                # crash between ingestion and grouping must leave *projection*
                # owed and not indexing. Going straight from "messages were
                # committed" to "refresh the index" would index a projection
                # that does not cover them, then acknowledge a boundary nothing
                # had grouped - which is the ordering an independent review
                # required to be impossible rather than merely unlikely.
                watermark = sync_state.current(session)
                if state.stage == MONITOR_STAGE_INDEXED and watermark.projection_owes_work:
                    # Messages have been committed that nothing has grouped.
                    # Back to `imported`, so `_publish` runs the projection
                    # stage and only then the index stage.
                    state.stage = MONITOR_STAGE_IMPORTED
                elif state.stage == MONITOR_STAGE_INDEXED and watermark.search_owes_work:
                    # The projection is sound and only the index is behind - an
                    # upload whose own state write was lost, a restart, or an
                    # embedding service that was down. The stage goes back
                    # exactly one step; rolling it to `imported` would re-run a
                    # grouping that is already correct.
                    state.stage = MONITOR_STAGE_PROJECTED

                owed = state.stage != MONITOR_STAGE_INDEXED
                if not owed:
                    state.last_outcome = OUTCOME_UNCHANGED
                    session.commit()
                    return finish(
                        MonitorOutcome(
                            outcome=OUTCOME_UNCHANGED,
                            reason="no upload since the last cycle and nothing owed",
                            monitored_path=str(path),
                            source_import_id=state.source_import_id,
                            stage=state.stage,
                            content_hash_prefix=_prefix(state.content_hash),
                        )
                    )
                session.commit()
                return finish(self._resume(session, state, path))

            # --- from here the file genuinely matters
            #
            # Either nothing has ever been imported for this path, or the
            # interpretation changed underneath what was. Both are rare and both
            # require reading the export.
            stat = self._stat(path)

            if stat is None:
                # Absent is not failure. The recorded stage and hash are left
                # alone: a file removed after a successful import does not
                # retract that import, and putting it back must not look new.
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
                # Same bytes, same semantics - a touch, or a re-copy of identical
                # content. Not a free pass: anything an earlier cycle left owed
                # is still owed, and is resumed below.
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
    def _semantics_drifted(state: WhatsAppMonitorState, semantics: str) -> bool:
        """Whether the stored projection was produced under different rules.

        The comparison itself lives in
        :func:`app.services.whatsapp.semantics.semantics_drifted`, because the
        upload path has to reach exactly the same verdict and a second copy of
        this reasoning is a second copy that can disagree. What is documented
        here is what the monitor *does* about it.

        **Reported, never repaired automatically**, and the reason is the
        watermark. Reinterpreting an export is not "import it again": under a
        corrected `date_order` the same lines land on different days, so they
        get different `source_key` values and would be stored *alongside* the
        rows written under the old reading rather than replacing them. A cycle
        that did that unattended would silently double the corpus.

        Deciding what becomes of the existing rows - reprocess from zero, or
        archive them first - is a migration decision, the same class of thing
        the old fingerprint-scheme gate refused to make on an operator's behalf.
        So this says so, loudly and on every cycle, and waits. The command that
        resolves it is `ingest_whatsapp_export --reinterpret`, which is an
        operator action and never a scheduled one.

        The other direction is equally deliberate: a silent no-op. Before this,
        a drift made the cycle re-read the export, skip every message as already
        held, and then record the new semantics - so the reinterpretation never
        happened *and* the evidence that it was owed was erased.
        """
        return semantics_drifted(state.semantics, semantics)

    @staticmethod
    def _needs_the_file(state: WhatsAppMonitorState, semantics: str) -> bool:
        """Whether this cycle has any reason to read the export.

        Exactly one, and it happens once: **nothing has ever been imported for
        this path**. A deployment given an export before anything ran needs one
        cycle that finds it, and that ends as soon as a hash is recorded.

        Everything else - including "has the owner supplied a new export" - is
        answered elsewhere. Source arrival is an upload, and an upload records
        what it did; a semantics drift is refused above rather than acted on.
        """
        del semantics
        return state.content_hash is None

    @staticmethod
    def _search_owes_work(session: Session) -> bool:
        """Whether the index is behind the **published projection**.

        One row, no file. This is what makes an upload whose indexing never
        happened rediscoverable: publishing a projection advances
        `published_source_key`, and `search_acked_source_key` only moves when
        the index refresh is actually acknowledged. A crash, a restart, or an
        embedding service that was down in between all leave the two apart, and
        the next cycle picks the work up from that fact alone.

        Against the *published* boundary rather than the ingested one, which is
        half of the ordering guarantee: there is nothing to index until there is
        a projection, so an ingestion that has not been grouped must not present
        itself here as owed indexing. The other half is in the cycle above,
        which asks whether a projection is owed first.
        """
        return sync_state.current(session).search_owes_work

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

    # `_must_hash` was here, and with it the whole cheap-signal machinery: a
    # persisted `(mtime_ns, size)` signature, a `rehash_after` window bounding
    # how long it was believed, and a per-process "have I read this file yet"
    # flag so a restart could not trust a signature written by someone else.
    #
    # Every cycle hashes now, so there is nothing left to decide. See the module
    # docstring for why the optimisation was not worth the window it left open.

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

            # **Captured before the work, not read after it.** This is the exact
            # boundary this refresh is responsible for, and it is the value that
            # will be acknowledged. An independent review reproduced what
            # reading it afterwards costs: a refresh covering projection 100
            # finished while a concurrent upload had taken ingestion to 120,
            # read the *current* watermark, and acknowledged 120 - so twenty
            # messages were never indexed and, the acknowledgement having passed
            # them, never owed again.
            target = sync_state.current(session).published_source_key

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
            # The index is now level with the projection this refresh was given,
            # so say exactly that on the watermark - `target`, captured above,
            # never a fresh read. This is what clears `search_owes_work` and
            # therefore what stops the next cycle picking the work up again, and
            # it is written only here, after a *judged* successful publication,
            # so a refresh that failed for every document leaves the debt
            # standing.
            #
            # Anything that arrived after `target` was never covered by this
            # refresh and stays owed, which is the point: `published` may
            # already be ahead, and the next cycle will index the difference.
            if target > EMPTY_WATERMARK:
                sync_state.acknowledge_search(session, to_source_key=target)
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
    "OUTCOME_BUSY",
    "OUTCOME_DEFERRED",
    "OUTCOME_FAILED",
    "OUTCOME_IMPORTED",
    "OUTCOME_NO_INPUT",
    "OUTCOME_RESUMED",
    "OUTCOME_REINTERPRETING",
    "OUTCOME_SEMANTICS_DRIFT",
    "OUTCOME_UNCHANGED",
    "WHATSAPP_MONITOR_LOCK_KEY",
    "WHATSAPP_MONITOR_LOCK_NAME",
    "MonitorConfig",
    "MonitorOutcome",
    "WhatsAppExportMonitor",
    "current_semantics",
]
