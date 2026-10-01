"""Run one Grafana DCI synchronisation, or inspect the source without writing.

    python -m app.jobs.sync_grafana_dci --dry-run
        Read Grafana, map and validate the inventory, print what would be
        published. Writes nothing - no run record, no observation.

    python -m app.jobs.sync_grafana_dci --confirm
        Run exactly what the scheduler runs, once, and print the outcome.

The scheduler is the normal path; this exists for source discovery, live
acceptance and operator recovery. Output is counts, keys and labels - never a
credential.

Exit codes: 0 published / dry run valid, 1 failed or rejected, 2 not
configured, 3 another run holds the lock, 4 not confirmed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.dci.config import DciConfigurationError, DciSourceConfig
from app.services.dci.grafana import GrafanaClient, GrafanaSourceError, redact
from app.services.dci.ingest import OUTCOME_BUSY, OUTCOME_PUBLISHED
from app.services.dci.mapping import Rejection, build_candidate
from app.services.dci.source import read_inventory

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NOT_CONFIGURED = 2
EXIT_BUSY = 3
EXIT_NOT_CONFIRMED = 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.sync_grafana_dci",
        description="Read the Grafana DCI inventory once.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="read and validate; write nothing")
    mode.add_argument("--confirm", action="store_true", help="run and publish once")
    return parser


def dry_run(config: DciSourceConfig) -> int:
    try:
        with GrafanaClient(config) as client:
            inventory = read_inventory(client, config)
    except GrafanaSourceError as exc:
        print(json.dumps({"status": "failed", "error_kind": exc.kind, "error": redact(exc)}))
        return EXIT_FAILED
    candidate = build_candidate(inventory, config)
    if isinstance(candidate, Rejection):
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "error_kind": candidate.kind,
                    "detail": candidate.detail,
                    "rows": candidate.rows_seen,
                    "diagnostics": candidate.diagnostics,
                },
                ensure_ascii=False,
            )
        )
        return EXIT_FAILED
    pairs = []
    for (site_a, site_b), links in sorted(candidate.pairs.items()):
        families = Counter(link.family for link in links)
        statuses = Counter(link.status for link in links)
        pairs.append(
            {
                "sites": [site_a, site_b],
                "lines": len(links),
                "DATA": families["DATA"],
                "OOB": families["OOB"],
                "status": dict(statuses),
                "line_labels": sorted(link.line for link in links),
            }
        )
    connected = {site for pair in candidate.pairs for site in pair}
    possible = [
        [a, b]
        for index, a in enumerate(candidate.sites)
        for b in candidate.sites[index + 1 :]
        if (a, b) not in candidate.pairs
    ]
    print(
        json.dumps(
            {
                "status": "valid",
                "queried_at": candidate.queried_at.isoformat(),
                "dashboard_version": inventory.dashboard_version,
                "panel_ids": list(inventory.panel_ids),
                "rows": candidate.rows_seen,
                "sites": list(candidate.sites),
                "sites_without_lines": sorted(set(candidate.sites) - connected),
                "links": len(candidate.links),
                "pairs": pairs,
                "site_pairs_without_lines": possible,
                "diagnostics": candidate.diagnostics,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return EXIT_OK


def run_once(config: DciSourceConfig) -> int:
    from app.services.dci.runtime import build_ingestion_service

    outcome = build_ingestion_service(config).run(trigger="manual")
    print(
        json.dumps(
            {
                "outcome": outcome.outcome,
                "reason": outcome.reason,
                "run_id": outcome.run_id,
                **outcome.detail,
            },
            ensure_ascii=False,
        )
    )
    if outcome.outcome == OUTCOME_PUBLISHED:
        return EXIT_OK
    if outcome.outcome == OUTCOME_BUSY:
        return EXIT_BUSY
    return EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    try:
        config = DciSourceConfig.from_settings(settings)
    except DciConfigurationError as exc:
        print(redact(exc), file=sys.stderr)
        return EXIT_NOT_CONFIGURED
    if args.dry_run:
        return dry_run(config)
    if not args.confirm:
        print("Pass --dry-run to inspect the source, or --confirm to run and publish once.")
        return EXIT_NOT_CONFIRMED
    return run_once(config)


if __name__ == "__main__":
    raise SystemExit(main())
