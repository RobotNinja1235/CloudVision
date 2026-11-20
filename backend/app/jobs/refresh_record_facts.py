"""Run the record-facts steps once, by hand.

    python -m app.jobs.refresh_record_facts                    # every step this deployment can run
    python -m app.jobs.refresh_record_facts --only problem_nature
    python -m app.jobs.refresh_record_facts --only problem_nature --drain   # until none is owed
    python -m app.jobs.refresh_record_facts --only activity_nature --drain  # same, activities
    python -m app.jobs.refresh_record_facts --only feeds --only request_variables

The scheduler runs the same steps every cycle; this is for a backfill after the new status field
arrives, after a classifier or taxonomy change, or to see what a step makes of the instance right
now. ServiceNow is read through the one GET-only client, inside the ``manual`` context the access
policy defines for exactly this; nothing is written to it. The steps read only what is missing or
changed, so running it twice in a row asks ServiceNow, and the model, for nothing the second time.

``--drain`` is for the first connection of the classifier model: one pass asks about at most
two hundred problems (or activities: ``--only activity_nature``), and a drain repeats the pass
until none is owed an answer - every problem inside ``RECORD_FACTS_LOOKBACK_DAYS`` has its
nature (or its recorded "could not tell") afterwards, and every activity its type.
It stops early, and says why, when the model answers nothing usable in a pass: another pass would
only spend the next two hundred problems on the same silence.

Exit codes:

* ``0`` - every step that ran finished (with ``--drain``: nothing is owed any more)
* ``1`` - a step failed (ServiceNow unreachable, or it crashed); the others still ran. With
  ``--drain`` also: the model gave nothing usable, or the pass limit was reached - run it again
* ``2`` - nothing can run here: no ServiceNow instance and no classifier endpoint configured, or
  the step named by ``--only`` is not configured
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.jobs.cloudvision_scheduler import build_record_facts_job
from app.jobs.domains.base import STATUS_DISABLED, STATUS_FAILED, JobOutcome
from app.jobs.domains.record_facts_job import RecordFactsDomainJob
from app.jobs.manual_context import manual_context

EXIT_OK = 0
EXIT_STEP_FAILED = 1
EXIT_NOTHING_TO_RUN = 2

STEPS = (
    "feeds",
    "request_variables",
    "sla_matches",
    "problem_nature",
    "activity_nature",
    "team_names",
    "service_names",
)

#: The steps ``--drain`` can repeat: the nature of a problem, and of an activity.
NATURE_STEP = "problem_nature"
NATURE_STEPS = (NATURE_STEP, "activity_nature")

#: A pass asks about at most two hundred problems (``problem_nature.MAX_PER_RUN``), so this is a
#: hundred thousand: far above any instance. It only stops a loop that, by a defect, never ends.
MAX_DRAIN_PASSES = 500

#: Why a drain stopped. Only the first is a finished fill.
DRAINED = "nothing_owed"
STOPPED_SILENT_MODEL = "model_gave_nothing_usable"
STOPPED_PASS_LIMIT = "pass_limit"
STOPPED_STEP_FAILED = "step_failed"

#: What a pass can come to when the model did not really answer: it could not be reached, or it
#: answered something that is not an answer. A pass made only of these asked in vain.
_NO_ANSWER = frozenset({"model_unavailable", "invalid_response"})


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
    parser.add_argument(
        "--drain",
        action="store_true",
        help=(
            f"With --only {NATURE_STEP} or --only activity_nature: repeat the step until none is "
            "owed an answer (the first fill after the classifier model is connected)."
        ),
    )
    return parser


_STOPPED_MESSAGES = {
    STOPPED_SILENT_MODEL: (
        "The model answered nothing usable in the last pass (unreachable, or not an answer). "
        "Check the gateway and the model alias, then run it again: problems it could not be "
        "reached for are asked again after thirty minutes."
    ),
    STOPPED_PASS_LIMIT: f"Stopped after {MAX_DRAIN_PASSES} passes. Run it again to go on.",
}


def _step_of(outcome: JobOutcome, name: str) -> dict[str, Any]:
    for step in outcome.detail.get("steps", []):
        if step.get("step") == name:
            return dict(step)
    return {}


def drain(
    job: RecordFactsDomainJob, step_name: str = NATURE_STEP
) -> tuple[JobOutcome, dict[str, Any]]:
    """Run a nature step again and again until no record is owed an answer.

    Every pass leaves a row for everything it asked about, which is what makes the next pass ask
    about something else: the owed set shrinks by the size of the pass, and the loop ends at the
    first pass that asked about nothing. A pass in which the model answered nothing usable (it was
    unreachable, or answered what is not an answer) ends it too - the rows it wrote are asked
    again after half an hour when the model was unreachable, and not at all when it answered
    badly, so the next two hundred are not spent on the same silence.
    """
    totals: dict[str, int] = {}
    passes = 0
    asked_in_all = 0
    stopped = STOPPED_PASS_LIMIT
    outcome = job.run_once(trigger="manual")
    while True:
        passes += 1
        step = _step_of(outcome, step_name)
        asked = int(step.get("written", 0))
        counts: dict[str, int] = step.get("outcomes", {})
        asked_in_all += asked
        for status, count in counts.items():
            totals[status] = totals.get(status, 0) + int(count)
        if outcome.status == STATUS_FAILED:
            stopped = STOPPED_STEP_FAILED
            break
        if asked == 0:
            stopped = DRAINED
            break
        if set(counts) <= _NO_ANSWER:
            stopped = STOPPED_SILENT_MODEL
            break
        if passes >= MAX_DRAIN_PASSES:
            break
        outcome = job.run_once(trigger="manual")
    return outcome, {
        "passes": passes,
        "asked": asked_in_all,
        "outcomes": dict(sorted(totals.items())),
        "stopped": stopped,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.drain and not (args.only and len(args.only) == 1 and args.only[0] in NATURE_STEPS):
        parser.error("--drain works only with --only problem_nature or --only activity_nature")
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
            if not job.enabled:
                print(
                    f"Nothing can run: {', '.join(args.only)} is not configured here "
                    "(a classifier endpoint is what problem_nature needs).",
                    file=sys.stderr,
                )
                return EXIT_NOTHING_TO_RUN
        drained: dict[str, Any] | None = None
        with manual_context("refresh_record_facts", unbudgeted=False):
            if args.drain:
                outcome, drained = drain(job, args.only[0])
            else:
                outcome = job.run_once(trigger="manual")

    fields = outcome.as_log_fields()
    if drained is not None:
        fields["drain"] = drained
    print(json.dumps(fields, ensure_ascii=False, indent=2, default=str))
    if outcome.status == STATUS_FAILED:
        return EXIT_STEP_FAILED
    if outcome.status == STATUS_DISABLED:
        return EXIT_NOTHING_TO_RUN
    if drained is not None and drained["stopped"] != DRAINED:
        print(_STOPPED_MESSAGES.get(drained["stopped"], drained["stopped"]), file=sys.stderr)
        return EXIT_STEP_FAILED
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
