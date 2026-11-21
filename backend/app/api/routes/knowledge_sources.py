"""What CloudVision knows, how current each source is, and how to refresh one.

Two routes. `GET /knowledge/sources` reports freshness; it contacts nothing,
because every answer comes from what the database already recorded - imports,
synchronisation runs, observations - so a ServiceNow outage does not also take
down the endpoint that would tell somebody the mirror has stopped moving. That
is the same reasoning the sync status route was built on, and it matters more
here: this is the surface a person opens *because* something looks wrong.

Testing connectivity is deliberately not attempted, and not only for latency. A
liveness probe against ServiceNow from an unauthenticated endpoint would let
anyone who can reach CloudVision drive traffic at the instance, and CloudVision
is strictly GET-only against ServiceNow - a rule that is easiest to keep when no
code path here reaches out at all.

`POST /knowledge/whatsapp/import` is the one write, and it writes to exactly one
place: the canonical export file the rest of the pipeline reads. It exists
because the alternative was the owner opening a file manager on the server.
Everything about how it refuses bad input lives in `services.whatsapp.upload`;
what this module adds is the ingestion and publication that follow a successful
replacement, so a person who uploads an export sees the result rather than being
told to wait ten minutes for a scheduler they cannot see.

That is also why nothing polls the file any more. This request *is* the arrival,
and it records what it did, so the scheduler's job is the part an HTTP request
should not hold open - the search publication - plus any stage a previous cycle
left owed.

**The upload is a replacement, and ingestion after it is incremental.** The new
file contains the whole conversation again; the watermark means only what is
genuinely new is read. That is why this endpoint is cheap enough to be
synchronous even when the export is large.

It is **not** ServiceNow-adjacent in any way, and it reaches no network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import SessionDep, SessionFactoryDep, SettingsDep
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.paths import resolve_export_directory
from app.models.whatsapp import (
    MONITOR_STAGE_IMPORTED,
    MONITOR_STAGE_PROJECTED,
    WhatsAppMonitorState,
)
from app.schemas.knowledge_sources import (
    GrafanaDciSourceResponse,
    KnowledgeSourcesResponse,
    PostgresSourceResponse,
    ServiceNowSourceResponse,
    WhatsAppImportResponse,
    WhatsAppSourceResponse,
    WhatsAppValidationResponse,
)
from app.services.dci.config import DciConfigurationError, GrafanaAccess
from app.services.sync import knowledge_sources
from app.services.sync.locking import (
    WHATSAPP_CORRELATION_LOCK_KEY,
    advisory_lock,
    try_whatsapp_writer_lock,
)
from app.services.whatsapp import repository, selector, sync_state, upload
from app.services.whatsapp.exceptions import WhatsAppIngestionError
from app.services.whatsapp.importer import WhatsAppExportImporter
from app.services.whatsapp.monitor import OUTCOME_IMPORTED
from app.services.whatsapp.parser import WhatsAppExportParser
from app.services.whatsapp.semantics import (
    semantics_difference,
    semantics_drifted,
    semantics_from_settings,
)
from app.services.whatsapp.source_key import OrdinalAssigner
from app.services.whatsapp.types import MESSAGE_VERSION, PARSER_VERSION
from app.services.whatsapp_correlation.service import WhatsAppCorrelationService
from app.services.whatsapp_correlation.types import GROUPING_VERSION, GroupingConfig

logger = get_logger(__name__)

COMPONENT = "knowledge_sources"

router = APIRouter(prefix="/knowledge")


@router.get(
    "/sources",
    response_model=KnowledgeSourcesResponse,
    status_code=status.HTTP_200_OK,
    summary="Freshness of the sources CloudVision answers from",
)
def read_knowledge_sources(
    session: SessionDep,
    settings: SettingsDep,
) -> KnowledgeSourcesResponse:
    """The three knowledge sources, as they actually are.

    Always ``200``. "Nothing has been imported" and "this is not connected" are
    answers, not faults, and returning an error status for them would make a
    correctly configured deployment that simply has no WhatsApp export look
    broken to anything watching this path.

    Only ``servicenow_is_configured`` crosses from settings into this handler -
    a boolean, computed by the settings object from values this module never
    sees. The URL, the username and the password stay where they are.
    """
    report = knowledge_sources.build_status(
        session,
        servicenow_configured=settings.servicenow_is_configured,
    )
    return KnowledgeSourcesResponse(
        generated_at=report.generated_at,
        whatsapp=WhatsAppSourceResponse(
            status=report.whatsapp.status,  # type: ignore[arg-type]
            export_contains_through=report.whatsapp.export_contains_through,
            imported_at=report.whatsapp.imported_at,
        ),
        servicenow=ServiceNowSourceResponse(
            status=report.servicenow.status,  # type: ignore[arg-type]
            last_successful_sync_at=report.servicenow.last_successful_sync_at,
        ),
        grafana_dci=GrafanaDciSourceResponse(
            status=report.grafana_dci.status,  # type: ignore[arg-type]
            last_successful_sync_at=report.grafana_dci.last_successful_sync_at,
            configured=_grafana_reachable_in_principle(settings),
        ),
        postgres=PostgresSourceResponse(
            status=report.postgres.status,  # type: ignore[arg-type]
            database=report.postgres.database,
            server_version=report.postgres.server_version,
            size_bytes=report.postgres.size_bytes,
            tables=report.postgres.tables,
            rows_estimate=report.postgres.rows_estimate,
        ),
    )


def _grafana_reachable_in_principle(settings: Settings) -> bool:
    """Whether Grafana has an address and a token - a boolean; neither value leaves."""
    try:
        GrafanaAccess.from_settings(settings)
    except DciConfigurationError:
        return False
    return True


@router.post(
    "/whatsapp/validate",
    response_model=WhatsAppValidationResponse,
    status_code=status.HTTP_200_OK,
    summary="Stage a candidate export and report what importing it would do",
)
async def validate_whatsapp_export(
    request: Request,
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
) -> WhatsAppValidationResponse:
    """Step one of two. **Nothing in the system changes.**

    The bytes are streamed into `input-export/.staging/`, parsed, checked for
    source order, and counted against the stored watermark. The canonical export
    is not touched, no row is written, and no projection moves. What comes back
    is what a commit *would* do, which is exactly the thing an operator needs in
    front of them before they replace a year of history.

    An independent review found the previous single-call endpoint importing on
    selection, with no confirmation step at all: choosing the wrong file in a
    file picker replaced the live export immediately.

    **The body is the file itself**, not a multipart form. A browser can send a
    `File` straight through `fetch(url, {method: "POST", body: file})`, so the
    form encoding would add a dependency and a parsing step to wrap bytes this
    endpoint streams straight to disk anyway.

    There is no filename parameter. The destination is computed from
    configuration and is always the canonical export, and every path written to
    is resolved and proved to lie inside the configured export root.
    """
    export_dir = resolve_export_directory(settings.whatsapp_export_dir)

    try:
        candidate = await upload.stage(
            request.stream(),
            export_dir=export_dir,
            date_order=settings.whatsapp_export_date_order,
            timezone=settings.whatsapp_timezone,
        )
    except upload.UploadRejected as exc:
        # 400, not 500: the request was understood and refused. The message is
        # written for the person who chose the file, and says explicitly that
        # nothing changed - which is now true, because staging never touches the
        # canonical export.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None
    except upload.UploadPathError as exc:
        logger.error(
            "whatsapp_upload_path_refused",
            extra={"component": COMPONENT, "reason": type(exc).__name__},
        )
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from None

    with session_factory() as session:
        watermark = sync_state.current(session)
        existing = repository.find_import(
            session,
            candidate.sha256,
            parser_version=PARSER_VERSION,
            message_version=MESSAGE_VERSION,
        )

    current = semantics_from_settings(settings)
    drifted = semantics_drifted(watermark.semantics, current)
    differences = semantics_difference(watermark.semantics, current)

    # How many of the file's messages are above the watermark. Counted from the
    # file rather than guessed, and without writing anything.
    would_add = _count_new(candidate.path, settings, watermark.last_source_key)

    return WhatsAppValidationResponse(
        token=candidate.sha256,
        valid=True,
        file_bytes=candidate.size,
        messages_in_file=candidate.logical_messages,
        messages_new=would_add,
        already_imported=(existing is not None and existing.status == repository.STATUS_SUCCEEDED),
        semantics_drift=drifted,
        semantics_changed_fields=sorted(differences),
    )


@router.post(
    "/whatsapp/import",
    response_model=WhatsAppImportResponse,
    status_code=status.HTTP_200_OK,
    summary="Confirm a staged export: ingest it, publish it, and make it canonical",
)
def import_whatsapp_export(
    token: str,
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
) -> WhatsAppImportResponse:
    """Step two of two: the operator has seen the candidate and said yes.

    ``token`` is the digest the validate call returned. It is not decoration: a
    commit whose token does not match the staged candidate is refused, so a
    confirmation can only ever apply to the bytes the operator was actually
    shown.

    **The order is the fix for F04.** The canonical export used to be replaced
    before ingestion was attempted, so a file that parsed but failed to import
    destroyed the previous known-good export and left an unusable one in its
    place - while the error message said nothing had changed. Now:

        take the writer lock
          -> verify the interpretation has not drifted
          -> ingest the candidate delta (from the staging directory)
          -> group and publish the projection
          -> promote the candidate to `_chat.txt`
          -> record what was done

    Every failure before the promotion leaves `_chat.txt` exactly as it was, and
    says so truthfully in `canonical_replaced`.

    **One writer.** The advisory lock spans the whole transition, filesystem
    promotion included, so two uploads cannot interleave their database work and
    their file replacement. It is taken with a wait rather than non-blocking:
    the operator pressed a button and is waiting for an answer, and "somebody
    else is uploading" is not an answer they can act on.
    """
    export_dir = resolve_export_directory(settings.whatsapp_export_dir)

    # **By token, not "whatever is staged".** The candidate is addressed by the
    # digest of its own bytes, so a confirmation reaches exactly the file the
    # operator was shown even if other validations happened in between. An
    # independent review reproduced the alternative: stage A, stage B, confirm
    # A, and A's token promoted B's bytes, because there was one staging path
    # and B had overwritten it.
    candidate = upload.load_candidate(export_dir, token)
    if candidate is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "That export is no longer staged, so there is nothing to confirm. "
                "Nothing was changed. Choose the file again: a candidate is held "
                "between validation and confirmation, not indefinitely."
            ),
        )

    with session_factory() as probe:
        engine = probe.get_bind()

    # **The re-entrant helper, not the generic one.** This used to call
    # `advisory_lock(engine, WHATSAPP_WRITER_LOCK_KEY, ...)`, which takes the
    # key without setting the context variable the importer's own acquisition
    # checks. So the importer inside `_commit_candidate` asked PostgreSQL for a
    # key this request was already holding on a different pooled connection and
    # waited for itself: every confirmed upload stalled for two minutes and then
    # failed with a lock timeout. Taking it here means the inner acquire is a
    # no-op, which is what re-entrancy is for.
    with try_whatsapp_writer_lock(engine, component=COMPONENT) as acquired:
        if not acquired:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=(
                    "Another WhatsApp import is in progress. Nothing was changed; "
                    "try again in a moment."
                ),
            )
        return _commit_candidate(session_factory, settings, candidate, export_dir)


def _commit_candidate(
    session_factory: sessionmaker[Session],
    settings: Settings,
    candidate: upload.StagedCandidate,
    export_dir: Path,
) -> WhatsAppImportResponse:
    """Ingest, publish and promote one confirmed candidate. Holds the writer lock."""
    current = semantics_from_settings(settings)
    with session_factory() as session:
        watermark = sync_state.current(session)

    # **Checked before anything is mutated, and never overwritten.** The upload
    # path used to write the current settings straight over the recorded
    # identity, which turned the drift detector into a drift eraser: the one
    # record that could have said "these rows were produced under different
    # rules" was replaced by the new rules.
    if semantics_drifted(watermark.semantics, current):
        differences = semantics_difference(watermark.semantics, current)
        logger.warning(
            "whatsapp_upload_semantics_drift",
            extra={"component": COMPONENT, "changed": ",".join(sorted(differences))},
        )
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=(
                "The stored messages were produced under a different interpretation ("
                + ", ".join(f"{k}: {a} then, {b} now" for k, (a, b) in sorted(differences.items()))
                + "). Importing now would store the new reading beside the old one "
                "rather than replacing it. Nothing was changed. Reconcile deliberately "
                "with `ingest_whatsapp_export --reinterpret`."
            ),
        )

    importer = WhatsAppExportImporter(
        session_factory,
        date_order=settings.whatsapp_export_date_order,
        timezone=settings.whatsapp_timezone,
        conversation_gap_minutes=settings.whatsapp_conversation_gap_minutes,
    )
    try:
        # Ingested **from the staging directory**. The canonical export is still
        # the previous one at this point, and stays so until the promotion below.
        # No watermark argument: the stored boundary is the default, which is
        # what makes this incremental without the endpoint having to know how.
        result = importer.import_export(selector.describe(candidate.path))
    except WhatsAppIngestionError as exc:
        logger.warning(
            "whatsapp_upload_ingestion_failed",
            extra={"component": COMPONENT, "reason": type(exc).__name__},
        )
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "The export could not be imported. The previous export is still in "
                "place and unchanged; the candidate has been kept and can be retried."
            ),
        ) from None

    projected = _reproject(session_factory, settings)
    if not projected:
        # Ingested but not published. The canonical file is deliberately left
        # alone: promoting it would claim a replacement whose projection the
        # readers cannot see yet, and the previous projection is still current.
        _record_monitor_state(
            session_factory,
            settings,
            path=candidate.target,
            content_hash=candidate.sha256,
            source_import_id=result.source_import_id,
            projected=False,
        )
        return WhatsAppImportResponse(
            accepted=True,
            file_bytes=candidate.size,
            messages_in_file=candidate.logical_messages,
            messages_new=result.stats.canonical_inserted,
            messages_skipped=result.stats.skipped_historical,
            already_imported=result.already_imported,
            ingest_batch_id=result.ingest_batch_id,
            source_import_id=result.source_import_id,
            projected=False,
            stage="ingested",
            canonical_replaced=False,
        )

    # Published. Only now does the candidate become the canonical export.
    try:
        upload.promote(export_dir, candidate)
    except (upload.UploadPathError, OSError) as exc:
        # Ingested, grouped and published - and the file swap failed. Reported
        # as the partial state it is, naming both halves, because the one thing
        # this must never do is claim success or claim that nothing happened.
        # An independent review found the previous version printing "the
        # previous file is unchanged" in cases where the replacement had
        # already occurred; the mirror-image lie would be just as bad.
        #
        # Recoverable without loss: the messages are stored and published, the
        # candidate is still staged under its durable name, and the canonical
        # export is still the previous one - which is a consistent, readable
        # system, not a broken one.
        logger.error(
            "whatsapp_upload_promotion_failed",
            extra={"component": COMPONENT, "reason": type(exc).__name__},
        )
        _record_monitor_state(
            session_factory,
            settings,
            path=candidate.target,
            content_hash=candidate.sha256,
            source_import_id=result.source_import_id,
            projected=True,
        )
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "The export was imported and its conversations were published, but "
                "replacing the canonical file failed, so the previous file is still "
                "the one on disk. No messages were lost and nothing needs re-uploading; "
                "the candidate has been kept. Check the export directory for a symbolic "
                "link or a permissions problem."
            ),
        ) from None

    _record_monitor_state(
        session_factory,
        settings,
        path=candidate.target,
        content_hash=candidate.sha256,
        source_import_id=result.source_import_id,
        projected=True,
    )

    return WhatsAppImportResponse(
        accepted=True,
        file_bytes=candidate.size,
        messages_in_file=candidate.logical_messages,
        messages_new=result.stats.canonical_inserted,
        messages_skipped=result.stats.skipped_historical,
        already_imported=result.already_imported,
        ingest_batch_id=result.ingest_batch_id,
        source_import_id=result.source_import_id,
        projected=True,
        stage="promoted",
        canonical_replaced=True,
    )


def _count_new(path: Path, settings: Settings, watermark: int) -> int:
    """How many of this file's messages are above the stored boundary.

    Parsed, not guessed, and without writing anything - this is the number the
    operator is shown before they confirm, so it has to be the number the
    commit will actually produce.
    """
    parser = WhatsAppExportParser(
        date_order=settings.whatsapp_export_date_order, timezone=settings.whatsapp_timezone
    )
    assigner = OrdinalAssigner()
    new = 0
    with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as handle:
        for parsed in parser.parse(handle):
            if assigner.assign(parsed.timestamp) > watermark:
                new += 1
    return new


def _record_monitor_state(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    path: Path,
    content_hash: str,
    source_import_id: int | None,
    projected: bool,
) -> None:
    """Tell the scheduler what this upload already did, and what it still owes.

    The monitor no longer reads the export to discover that something arrived -
    an upload *is* the arrival, so the upload has to leave the record. Without
    this the scheduler would see its previous state, conclude nothing happened,
    and the new messages would never reach the search index.

    The stage recorded is the truth about how far this request got: `projected`
    when grouping succeeded, so the next cycle owes only the index refresh;
    `imported` when it did not, so the next cycle owes the projection too.

    **The recorded interpretation is written only when there is none.** It used
    to be overwritten on every upload with the current settings, which erased
    the very evidence a drift check depends on. A drift is refused before
    reaching this function, so by the time it runs the stored identity and the
    current one already agree - and where one was never recorded, recording it
    is the bootstrap rather than an overwrite.

    Written on its own session, after the work, and deliberately not fatal: the
    export is imported and durable either way, and the watermark still says the
    index is behind - so even if this write is lost, the next cycle rediscovers
    the owed publication from `search_acked_source_key`.
    """
    try:
        with session_factory() as session:
            state = session.execute(
                select(WhatsAppMonitorState).where(WhatsAppMonitorState.monitored_path == str(path))
            ).scalar_one_or_none()
            if state is None:
                state = WhatsAppMonitorState(monitored_path=str(path))
                session.add(state)

            state.content_hash = content_hash
            if state.semantics is None:
                state.semantics = semantics_from_settings(settings)
            state.source_import_id = source_import_id
            state.stage = MONITOR_STAGE_PROJECTED if projected else MONITOR_STAGE_IMPORTED
            state.verified_at = datetime.now(UTC)
            state.last_outcome = OUTCOME_IMPORTED
            session.commit()
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not fail the upload
        logger.warning(
            "whatsapp_upload_monitor_state_not_recorded",
            extra={"component": COMPONENT, "reason": type(exc).__name__},
        )


def _reproject(session_factory: sessionmaker[Session], settings: Settings) -> bool:
    """Group what is new and publish it, so the page is correct when this returns.

    **Not an optimisation.** Until a projection is published, the new messages
    are ingested and invisible: every reader resolves the published boundary,
    and it has not moved. The scheduler would publish within ten minutes, which
    is exactly the window in which somebody who has just uploaded a year of
    conversation opens the page and finds their history missing.

    Grouping and correlation are database-only - no embedding call, no network -
    and since this phase they are *incremental*, so this is bounded by what the
    upload added rather than by the size of the corpus. Search indexing is
    deliberately not done here: it needs the embedding service, and the
    monitor's stage machine resumes an owed indexing stage on its next cycle.

    **Under the correlation lock, inside the writer lock the caller already
    holds.** The two are different keys on purpose: the writer lock serialises
    uploads against each other, and the correlation lock serialises this run
    against the scheduler's and the CLI's. Taken with a wait rather than
    non-blocking - the caller is a person waiting for an answer, and the
    projection is what makes the answer true.

    A failure is reported to the caller rather than raised: the export is
    ingested and durable, the previous projection is still current and still
    correct, and the next scheduler cycle retries the publication.
    """
    try:
        service = WhatsAppCorrelationService(
            session_factory,
            config=GroupingConfig(
                gap=timedelta(minutes=settings.whatsapp_conversation_gap_minutes),
                grouping_version=GROUPING_VERSION,
            ),
        )
        # The engine the injected factory is bound to, not the global one: the
        # lock and the work it guards must be on the same database, and a test
        # that substitutes the factory would otherwise lock a different one.
        with session_factory() as probe:
            engine = probe.get_bind()

        with advisory_lock(engine, WHATSAPP_CORRELATION_LOCK_KEY, component=COMPONENT) as acquired:
            if not acquired:
                return False
            outcome = service.run()
    except Exception as exc:  # noqa: BLE001 - derived work must not fail the upload
        logger.warning(
            "whatsapp_upload_projection_deferred",
            extra={"component": COMPONENT, "reason": type(exc).__name__},
        )
        return False
    # A no-op run is a success: there was nothing owed, so the published
    # projection already covers this upload.
    return outcome.no_op or outcome.published_source_key is not None


__all__ = ["router"]
