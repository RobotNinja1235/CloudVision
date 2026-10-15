"""Run the record-facts steps once, by hand.

    python -m app.jobs.refresh_record_facts                    # every step this deployment can run
    python -m app.jobs.refresh_record_facts --only problem_nature
    python -m app.jobs.refresh_record_facts --only first_response --only request_variables

The scheduler runs the same steps every cycle; this is for a backfill after the new status field
arrives, after a classifier or taxonomy change, or to see what a step makes of the instance right
now. ServiceNow is read through the one GET-only client, inside the ``manual`` context the access
policy defines for exactly this; nothing is written to it. The steps read only what is missing or
changed, so running it twice in a row asks ServiceNow, and the model, for nothing the second time.

Exit codes:

* ``0`` - every step that ran finished
* ``1`` - a step failed (ServiceNow unreachable, or it crashed); the others still ran
* ``2`` - nothing can run here: no ServiceNow instance and no classifier endpoint configured
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.jobs.cloudvision_scheduler import build_record_facts_job
from app.jobs.domains.base import STATUS_DISABLED, STATUS_FAILED
from app.jobs.domains.record_facts_job import RecordFactsDomainJob
from app.services.servicenow import access

EXIT_OK = 0
EXIT_STEP_FAILED = 1
EXIT_NOTHING_TO_RUN = 2

STEPS = ("first_response", "request_variables", "sla_matches", "problem_nature")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.refresh_record_facts",
        description="Run the record-facts steps once.",
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=STEPS,
        help="Run only this step. Repeatable. Default: every step this deployment can run.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)

    with contextlib.ExitStack() as stack:
        job = build_record_facts_job(stack, settings)
        if not isinstance(job, RecordFactsDomainJob) or not job.enabled:
            print(
                "Nothing can run: no ServiceNow instance and no classifier configured.",
                file=sys.stderr,
            )
            return EXIT_NOTHING_TO_RUN
        if args.only:
            job = job.restricted_to(set(args.only))
        with access.synchronization(access.CONTEXT_MANUAL):
            outcome = job.run_once(trigger="manual")

    print(json.dumps(outcome.as_log_fields(), ensure_ascii=False, indent=2, default=str))
    if outcome.status == STATUS_FAILED:
        return EXIT_STEP_FAILED
    if outcome.status == STATUS_DISABLED:
        return EXIT_NOTHING_TO_RUN
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
