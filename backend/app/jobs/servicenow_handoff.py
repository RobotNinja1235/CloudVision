"""Declare who may read the ServiceNow instance for this database, and from which slot (32.4).

    python -m app.jobs.servicenow_handoff --status
    python -m app.jobs.servicenow_handoff --plan --grid-anchor 2026-10-16T15:06:11+00:00
    python -m app.jobs.servicenow_handoff --declare --grid-anchor <ISO> --not-before <ISO> \
        --previous-reader "<who>" --previous-reader-stopped-at <ISO>

A database that runs with ``SERVICENOW_HANDOFF_REQUIRED=true`` sends nothing to ServiceNow until
the handoff is declared and ``--not-before`` has passed. The instance has one hourly budget per
table however many databases ask it, so a new database may begin only at a slot boundary of the
*same* grid the previous reader used, after that reader has stopped. ``--plan`` prints the next
such boundary and writes nothing; ``--declare`` records the act (once, never edited). Neither
makes a request.

Exit codes: ``0`` done; ``1`` refused; ``2`` bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.servicenow.config import configured_instance
from app.services.servicenow.sanitizer import sanitize_message
from app.services.sync import handoff
from app.services.sync.slots import read_anchor

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_handoff",
        description="Declare the handoff of the ServiceNow instance to this database.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true")
    action.add_argument("--plan", action="store_true")
    action.add_argument("--declare", action="store_true")
    parser.add_argument("--grid-anchor", help="ISO-8601 anchor of the shared hourly grid.")
    parser.add_argument("--previous-reader", help="Who read the instance before, exactly.")
    parser.add_argument("--previous-reader-stopped-at", help="ISO-8601 moment it stopped.")
    parser.add_argument("--not-before", help="ISO-8601 grid boundary this database may start at.")
    parser.add_argument("--note")
    return parser


def _moment(text: str | None, flag: str) -> datetime:
    if not text:
        raise SystemExit(f"{flag} is required")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise SystemExit(f"{flag} is not an ISO-8601 time") from exc
    if parsed.tzinfo is None:
        raise SystemExit(f"{flag} needs a timezone (for example +00:00)")
    return parsed.astimezone(UTC)


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    factory = get_session_factory()
    instance = configured_instance(settings)
    interval = timedelta(minutes=settings.servicenow_sync_interval_minutes)
    now = datetime.now(UTC)
    if args.status:
        state = handoff.verdict(factory, instance, now)
        with factory() as session:
            anchor = read_anchor(session)
        _print(
            {
                "instance": instance or None,
                "required_by_this_process": settings.servicenow_handoff_required,
                "state": state.state,
                "not_before": state.not_before,
                "previous_reader": state.previous_reader,
                "grid_anchor": anchor,
                "interval_seconds": int(interval.total_seconds()),
                "now": now,
            }
        )
        return EXIT_OK
    anchor_text = args.grid_anchor
    if args.plan:
        with factory() as session:
            anchor = read_anchor(session) or _moment(anchor_text, "--grid-anchor")
        _print(
            {
                "instance": instance or None,
                "grid_anchor": anchor,
                "interval_seconds": int(interval.total_seconds()),
                "now": now,
                "next_boundary_after_now": handoff.next_boundary(anchor, interval, now),
                "meaning": "stop the previous reader, then declare a boundary at or after the "
                "moment it stopped",
            }
        )
        return EXIT_OK
    try:
        row = handoff.declare(
            factory,
            instance=instance,
            not_before=_moment(args.not_before, "--not-before"),
            previous_reader=args.previous_reader or "",
            previous_reader_stopped_at=_moment(
                args.previous_reader_stopped_at, "--previous-reader-stopped-at"
            ),
            interval=interval,
            grid_anchor=_moment(anchor_text, "--grid-anchor") if anchor_text else None,
            note=args.note,
        )
    except handoff.HandoffError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        return EXIT_REFUSED
    _print(
        {
            "declared": True,
            "instance": row.source_instance,
            "not_before": row.not_before,
            "grid_anchor": row.grid_anchor,
            "previous_reader": row.previous_reader,
            "previous_reader_stopped_at": row.previous_reader_stopped_at,
        }
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
