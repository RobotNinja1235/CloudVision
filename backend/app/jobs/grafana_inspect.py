"""Read what Grafana holds, once, and keep every answer so that it can be read.

    python -m app.jobs.grafana_inspect
        Ask Grafana what it is (``/api/health``), which dashboards the token can see
        (``/api/search``), which datasources it lists, and - for the configured dashboard - its
        panels and what each panel's own queries return. Every answer is kept; the "Grafana"
        category of the window beside the sources (the database icon in the header) shows them.

    python -m app.jobs.grafana_inspect --dashboard <uid>
        The same for another dashboard than ``GRAFANA_DCI_DASHBOARD_UID``: how an operator who does
        not yet know the dashboard finds it (the search lists them, with their uids).

    python -m app.jobs.grafana_inspect --max-panels 10
        Ask for at most this many panels.

It needs only ``GRAFANA_URL`` and ``GRAFANA_SERVICE_ACCOUNT_TOKEN``; the dashboard is optional. It
is read-only - the client lets nothing but a ``GET`` and the query API's ``POST`` (which runs a
query and changes nothing) leave the process - and bounded: a number of panels, a time budget, and a
stop after repeated failures. The scheduler does the same once a day when the DCI source is
configured (``GRAFANA_INSPECTION_INTERVAL_HOURS``); this is for the first look, and for after a
change.

Output is counts and words - never a credential and never an answer.

Exit codes: 0 read (some requests may have failed: the window says which), 1 nothing could be read,
2 Grafana is not configured.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.dci.config import DciConfigurationError, GrafanaAccess
from app.services.dci.grafana import redact
from app.services.dci.inspection import STATUS_FAILED, GrafanaInspector

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIGURED = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.grafana_inspect",
        description="Read what Grafana holds, once, and keep every answer.",
    )
    parser.add_argument(
        "--dashboard",
        metavar="UID",
        help="the dashboard to read (default: GRAFANA_DCI_DASHBOARD_UID)",
    )
    parser.add_argument(
        "--max-panels",
        type=int,
        metavar="N",
        help="ask for at most this many panels (default: GRAFANA_INSPECTION_MAX_PANELS)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    try:
        access = GrafanaAccess.from_settings(settings)
    except DciConfigurationError as exc:
        print(redact(exc), file=sys.stderr)
        return EXIT_NOT_CONFIGURED

    inspector = GrafanaInspector(
        access,
        dashboard_uid=args.dashboard or settings.grafana_dci_dashboard_uid,
        sessions=get_session_factory(),
        keep_bytes=settings.grafana_last_answer_bytes,
        max_panels=args.max_panels or settings.grafana_inspection_max_panels,
        interval_hours=settings.grafana_inspection_interval_hours,
    )
    outcome = inspector.run(force=True)
    print(
        json.dumps(
            {
                "host": access.host,
                **outcome.as_detail(),
                "reason": outcome.reason,
                "elapsed_ms": outcome.elapsed_ms,
                "where_to_look": (
                    "the database icon in the header, then the Grafana button of the Grafana card"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return EXIT_FAILED if outcome.status == STATUS_FAILED else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
