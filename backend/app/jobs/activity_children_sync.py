"""The activity record's related data and files: the operator's command.

    python -m app.jobs.activity_children_sync --discover
    python -m app.jobs.activity_children_sync --discover --accept
    python -m app.jobs.activity_children_sync --cycle
    python -m app.jobs.activity_children_sync --reconcile [--force]
    python -m app.jobs.activity_children_sync --attachments
    python -m app.jobs.activity_children_sync --status
    python -m app.jobs.activity_children_sync --compare 20 [--content]

What each does, and when:

``--discover``
    Reads the instance's metadata and *proposes* the mapping of the six related
    tables (parent column, columns kept). Prints what it found and what needs a
    decision; changes only what nothing was decided about. ``--accept`` adopts the
    instance's present answer for a mapping that moved - or that was verified against
    another instance - the one step that is a person's decision.
``--cycle``
    One synchronisation cycle (detect what changed, refresh the activities that wait,
    fetch the bytes of the files whose current version is not stored), the same code the
    scheduler runs, under the same lock.
``--reconcile``
    The nightly comparison, now. Without ``--force`` it obeys the same rules as the
    night: one a day, the early-morning window, a few attempts.
``--attachments``
    Only the files' bytes: the backfill of files that have metadata and no bytes yet, and
    the repair of files whose stored version is older than the observed one. Resumable
    and idempotent - what is complete is not fetched again - with the nightly
    comparison's larger budget. It makes no discovery and moves no watermark.
``--status``
    How much of the scope is published, what is waiting, the mapping per section, how
    current the copy is, and where the files stand (stored, outdated, pending, failed,
    too large, removed; the oldest outstanding work; removals awaiting confirmation).
    Reads PostgreSQL only - **never** ServiceNow.
``--compare N``
    The source check: N activities read from the copy *and* from ServiceNow, and the
    differences between them. Reads ServiceNow (GET) for those N activities.
    ``--activity CHG0030071`` (repeatable) adds named activities to the sample - the
    N newest alone may not contain the one that matters; ``--compare 0 --activity ...``
    compares only the named ones. ``--content`` also downloads each of their files from
    the source and compares its size and SHA-256 with the bytes PostgreSQL holds.

ServiceNow is contacted by exactly these commands, by the scheduled startup/10-minute
cycle and by the nightly comparison - never by a request a user makes. Everything toward
ServiceNow is a GET, through the client whose transport refuses every other verb. Output
is counters, identifiers and digests - never a record's or a file's content.

Exit codes: 0 done (or another runner held the lock); 1 failed or partial; 3 differences
found by ``--compare``; 4 not configured.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from sqlalchemy import func, or_, select

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import get_engine, get_session_factory
from app.jobs.manual_context import manual_context
from app.models.activity_children import KEY_FILES, ActivityChildState
from app.models.servicenow import ChangeRequest
from app.models.sync import SyncRun
from app.services.activity_children import compare as compare_rules
from app.services.activity_children import content, freshness
from app.services.activity_children.mapping import (
    SOURCE_NAME,
    foreign_sections,
    load_mappings,
    required_version,
)
from app.services.activity_children.service import (
    STATUS_ALREADY_RUNNING,
    STATUS_DISABLED,
    STATUS_NOT_DUE,
    ActivityChildrenSyncService,
)
from app.services.activity_coordination import detail, record, record_db
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig, configured_instance
from app.services.servicenow.exceptions import ServiceNowConfigurationError

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_DIFFERENCES = 3
EXIT_NOT_CONFIGURED = 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.activity_children_sync",
        description=__doc__.split("\n\n")[0] if __doc__ else None,
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--discover", action="store_true", help="propose the mapping")
    action.add_argument("--cycle", action="store_true", help="run one synchronisation cycle")
    action.add_argument("--reconcile", action="store_true", help="run the nightly comparison now")
    action.add_argument(
        "--attachments", action="store_true", help="fetch the bytes of files not stored yet"
    )
    action.add_argument("--status", action="store_true", help="report coverage and freshness")
    action.add_argument("--compare", type=int, metavar="N", help="compare N activities both ways")
    parser.add_argument("--accept", action="store_true", help="with --discover: adopt a moved map")
    parser.add_argument(
        "--activity",
        action="append",
        default=[],
        metavar="NUMBER_OR_SYS_ID",
        help="with --compare: also compare this activity (repeatable); a Change number or sys_id",
    )
    parser.add_argument(
        "--content",
        action="store_true",
        help="with --compare: also compare each file's bytes (size and SHA-256) with the source",
    )
    parser.add_argument("--force", action="store_true", help="with --reconcile: ignore the window")
    return parser


def _outcome_line(outcome: content.ContentOutcome | None) -> str:
    if outcome is None:
        return "files: not run"
    return (
        f"files: new={outcome.downloaded_new} updated={outcome.downloaded_updated} "
        f"identical={outcome.identical_versions} failed={outcome.failed} "
        f"unchanged_skipped={outcome.unchanged_skipped} "
        f"too_large={outcome.oversize} changed_meanwhile={outcome.changed_during_download} "
        f"bytes={outcome.bytes_downloaded} downloads={outcome.download_requests} "
        f"revalidations={outcome.revalidation_requests} remaining={outcome.remaining} "
        f"stopped_by={outcome.stopped_by or '-'}"
    )


def _print_status(settings: Settings) -> int:
    """Everything here is a PostgreSQL read: this command never contacts ServiceNow."""
    session_factory = get_session_factory()
    instance = configured_instance(settings)
    now = datetime.now(UTC)
    with session_factory() as session:
        mappings = load_mappings(session)
        scope = int(session.execute(select(func.count()).select_from(ChangeRequest)).scalar_one())
        published = int(
            session.execute(
                select(func.count())
                .select_from(ActivityChildState)
                .where(ActivityChildState.synced_at.is_not(None))
            ).scalar_one()
        )
        waiting_states = session.execute(
            select(ActivityChildState.pending_removals).where(
                or_(
                    ActivityChildState.dirty_since.is_not(None),
                    ActivityChildState.pending_removals != {},
                )
            )
        ).all()
        waiting = len(waiting_states)
        removals = [pending or {} for (pending,) in waiting_states]
        current = freshness.read_freshness(session, settings)
        last_run = session.execute(
            select(SyncRun)
            .where(SyncRun.source_name == SOURCE_NAME, SyncRun.run_type == "activity_children_sync")
            .order_by(SyncRun.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        last_summary = (
            None
            if last_run is None
            else (last_run.status, last_run.finished_at, (last_run.extra or {}).get("attachments"))
        )
        session.commit()
    counts = content.content_counts(session_factory, instance)
    outstanding, oldest = content.backlog(session_factory, instance, now)

    print(f"record source          {settings.activity_record_source}")
    print(f"instance               {instance or '(not configured)'}")
    print(f"activities in scope    {scope}")
    print(f"published              {published}")
    print(f"waiting for a refresh  {waiting}")
    print(f"mapping version        {required_version(mappings)}")
    for key, mapping in sorted(mappings.items()):
        extra = f" parent={mapping.parent_field}" if mapping.parent_field else ""
        reason = f" ({mapping.reason})" if mapping.reason else ""
        print(f"  {key:<16} {mapping.state}{extra}{reason}")
    foreign = foreign_sections(mappings, instance) if instance else []
    if foreign:
        print(
            "  ! verified against another instance: "
            + ", ".join(foreign)
            + " - run --discover --accept before the next cycle"
        )
    print(f"freshness              {current.state}")
    print(f"  mirror checked       {current.mirror_checked_at}")
    print(f"  children checked     {current.children_checked_at}")
    print(f"  reconciled           {current.reconciled_at}")
    if current.last_error:
        print(f"  last problem         {current.last_error}")
    print("files")
    print(f"  stored (current)     {counts.available}")
    print(f"  outdated             {counts.outdated}")
    print(f"  pending              {counts.pending}")
    print(f"  failed (retrying)    {counts.failed}")
    print(f"  too large            {counts.oversize}")
    print(f"  removed (tombstone)  {counts.removed}")
    print(f"  stored bytes         {counts.stored_bytes}")
    print(
        f"  waiting for bytes    {outstanding}"
        + (f" (oldest {oldest} s)" if oldest is not None else "")
    )
    print(
        "  removals awaiting confirmation  "
        f"{sum(1 for pending in removals for key in pending if key == KEY_FILES)} activities"
        f" with files, {sum(1 for pending in removals if pending)} in all"
    )
    if last_summary is not None:
        status, finished, files = last_summary
        print(f"last cycle             {status} at {finished}")
        if isinstance(files, dict):
            print(
                "  files: "
                + " ".join(
                    f"{name}={files.get(name)}"
                    for name in (
                        "downloaded_new",
                        "downloaded_updated",
                        "identical_versions",
                        "failed",
                        "oversize",
                        "bytes_downloaded",
                        "remaining",
                    )
                )
            )
    return EXIT_OK


def _main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    if arguments.status:
        return _print_status(settings)

    try:
        config = ServiceNowConfig.from_settings(settings)
    except ServiceNowConfigurationError as error:
        print(f"ServiceNow is not configured: {error}", file=sys.stderr)
        return EXIT_NOT_CONFIGURED

    with ServiceNowClient(config) as client:
        service = ActivityChildrenSyncService(
            client, get_session_factory(), settings, engine=get_engine()
        )

        if arguments.discover:
            report = service.discover(accept=arguments.accept)
            for result in report.results:
                detail_text = f" - {result.detail}" if result.detail else ""
                print(f"{result.key:<16} {result.action:<14} {result.state}{detail_text}")
            if report.needs_review:
                print(
                    "\nSome sections need a decision. Review them, then run with --accept.",
                    file=sys.stderr,
                )
            return EXIT_OK

        if arguments.cycle:
            cycle = service.run_cycle(trigger="manual")
            print(
                f"status={cycle.status} refreshed={cycle.refreshed} failed={cycle.failed} "
                f"remaining={cycle.remaining} elapsed_ms={cycle.elapsed_ms}"
            )
            print(_outcome_line(cycle.attachments))
            if cycle.status in (STATUS_ALREADY_RUNNING, STATUS_DISABLED):
                return EXIT_OK
            return EXIT_OK if cycle.status == "succeeded" else EXIT_FAILED

        if arguments.attachments:
            run = service.run_attachments(trigger="manual")
            print(f"status={run.status} elapsed_ms={run.elapsed_ms}")
            print(_outcome_line(run.attachments))
            if run.status in (STATUS_ALREADY_RUNNING, STATUS_DISABLED):
                return EXIT_OK
            return EXIT_OK if run.status == "succeeded" else EXIT_FAILED

        if arguments.reconcile:
            result = service.run_reconcile(trigger="manual", force=arguments.force)
            print(
                f"status={result.status} reason={result.reason} refreshed={result.refreshed} "
                f"local_date={result.local_date}"
            )
            for stream in result.comparison.streams if result.comparison else []:
                print(
                    f"  {stream.stream:<36} {stream.verdict:<10} missing={stream.missing} "
                    f"added={stream.added} changed={stream.changed}"
                )
            print(_outcome_line(result.attachments))
            if result.status in (STATUS_ALREADY_RUNNING, STATUS_DISABLED, STATUS_NOT_DUE):
                return EXIT_OK
            return EXIT_OK if result.status == "succeeded" else EXIT_FAILED

        # --compare N
        session_factory = get_session_factory()
        with session_factory() as session:
            ids = list(
                session.execute(
                    select(ActivityChildState.activity_sys_id)
                    .where(ActivityChildState.synced_at.is_not(None))
                    .order_by(ActivityChildState.synced_at.desc())
                    .limit(arguments.compare)
                ).scalars()
            )
            for named in arguments.activity:
                sys_id = session.execute(
                    select(ChangeRequest.sys_id).where(
                        (ChangeRequest.number == named) | (ChangeRequest.sys_id == named)
                    )
                ).scalar_one_or_none()
                if sys_id is None:
                    print(f"{named}: not in the mirror", file=sys.stderr)
                    return EXIT_FAILED
                if sys_id not in ids:
                    ids.append(sys_id)
            summaries = detail.read_summaries(session, ids)
            copy = record_db.read_records_db(session, summaries, instance=service.instance)
            session.commit()
        live = record.read_records(settings, summaries)
        comparison = compare_rules.compare_records(copy, live)
        print(f"compared {comparison.compared} activities")
        for difference in comparison.differences:
            print(f"  {difference.kind:<8} {difference.activity} {difference.piece}")
        exit_code = EXIT_OK if not comparison.content_differences else EXIT_DIFFERENCES

        if arguments.content:
            files = compare_rules.compare_content(
                client, session_factory, instance=service.instance, activities=list(ids)
            )
            print(f"compared {len(files.files)} files' bytes")
            for item in files.files:
                print(
                    f"  {item.verdict:<14} {item.sys_id} activity={item.activity} "
                    f"local={item.local_bytes}/{item.local_sha256} "
                    f"source={item.source_bytes}/{item.source_sha256}"
                )
            if files.differing:
                exit_code = EXIT_DIFFERENCES
        return exit_code


def main(argv: list[str] | None = None) -> int:
    """Run the command. Whatever it reads from ServiceNow, it reads as a *manual* execution."""
    arguments = build_parser().parse_args(argv)
    # Discovery and the comparison only look at an instance (they may look at one this database
    # does not belong to); the cycle, the bytes and the nightly comparison write what they read.
    explores = bool(arguments.discover or arguments.compare is not None)
    # A tool, not a sync: it reads outside the hourly budget and every request is recorded as such.
    with manual_context("activity_children_sync", unbudgeted=True, explores=explores):
        return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
