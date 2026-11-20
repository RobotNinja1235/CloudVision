"""Manual ServiceNow schema discovery command.

    python -m app.jobs.servicenow_discover

Read-only and manual by design. It performs a handful of tiny metadata and
sample reads; it never imports historical data, never runs on application
startup, and is never scheduled.

Exit codes:

* ``0`` - discovery completed (warnings may still be present)
* ``1`` - connection or authentication failure; no artifact was overwritten
* ``2`` - ServiceNow is not configured
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.paths import REPO_ROOT
from app.jobs.manual_context import manual_context
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.config import ServiceNowConfig
from app.services.servicenow.discovery import DiscoveryEngine
from app.services.servicenow.exceptions import (
    ServiceNowAuthenticationError,
    ServiceNowConfigurationError,
    ServiceNowError,
)
from app.services.servicenow.models import LogicalDataset, ServiceNowDiscoveryResult
from app.services.servicenow.report import write_reports
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs" / "servicenow"

EXIT_OK = 0
EXIT_CONNECTION_FAILED = 1
EXIT_NOT_CONFIGURED = 2

_DATASET_LABELS = {
    LogicalDataset.PROBLEMS: "Problems",
    LogicalDataset.CHANGES: "Change activities",
    LogicalDataset.INCIDENTS: "Incidents",
    LogicalDataset.REQUEST_ITEMS: "Request items",
    LogicalDataset.SERVICES: "Cloud services",
    LogicalDataset.USER_GROUPS: "Assignment groups",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.servicenow_discover",
        description="Read-only ServiceNow schema discovery for CloudVision.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory for discovery artifacts (default: {DEFAULT_OUTPUT_DIR})",
    )
    return parser


def print_summary(result: ServiceNowDiscoveryResult, paths: tuple[Path, Path]) -> None:
    """Print the operator-facing summary. Never prints credentials."""
    print("CloudVision ServiceNow Schema Discovery")
    print()
    print(f"Instance:   {result.instance_host}")
    print("Connection: OK")
    print()
    for dataset, table in result.tables.items():
        label = _DATASET_LABELS.get(dataset, dataset.value)
        target = table.internal_name or "unresolved"
        print(f"{label + ':':<20} {table.status:<13} {target}")
    print()
    if result.warnings:
        print(f"Warnings ({len(result.warnings)}):")
        for warning in result.warnings:
            print(f"  - {warning}")
        print()
    print("Report written to:")
    for path in paths:
        print(f"  {path}")


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    try:
        config = ServiceNowConfig.from_settings(settings)
    except ServiceNowConfigurationError as exc:
        print(sanitize_message(exc), file=sys.stderr)
        print(
            "\nSet SERVICENOW_URL, SERVICENOW_USERNAME and SERVICENOW_PASSWORD "
            "in the repository-root .env, then re-run.",
            file=sys.stderr,
        )
        return EXIT_NOT_CONFIGURED

    logger.info(
        "servicenow_discovery_started",
        extra={"component": "servicenow", "operation": "discover", "sn_host": config.host},
    )

    try:
        with ServiceNowClient(config) as client:
            result = DiscoveryEngine(client).run()
    except ServiceNowAuthenticationError as exc:
        # Do not overwrite a previous good report with a failed run.
        print(f"ServiceNow authentication failed: {sanitize_message(exc)}", file=sys.stderr)
        logger.error(
            "servicenow_discovery_failed",
            extra={"component": "servicenow", "reason": "authentication_failed"},
        )
        return EXIT_CONNECTION_FAILED
    except ServiceNowError as exc:
        print(f"ServiceNow discovery failed: {sanitize_message(exc)}", file=sys.stderr)
        logger.error(
            "servicenow_discovery_failed",
            extra={"component": "servicenow", "reason": type(exc).__name__},
        )
        return EXIT_CONNECTION_FAILED

    paths = write_reports(result, args.output_dir)
    print_summary(result, paths)
    logger.info(
        "servicenow_discovery_completed",
        extra={
            "component": "servicenow",
            "operation": "discover",
            "warning_count": len(result.warnings),
            "ready_for_schema": result.is_ready_for_schema_generation,
        },
    )
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the command. Whatever it reads from ServiceNow, it reads as a *manual* execution."""
    # A tool, not a sync: it reads outside the hourly budget and every request is recorded as such.
    with manual_context("servicenow_discover", unbudgeted=True, explores=True):
        return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
