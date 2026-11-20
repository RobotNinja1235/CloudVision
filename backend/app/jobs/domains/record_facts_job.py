"""The record-facts domain job.

Four steps over four small services (:mod:`app.services.record_facts`), run one after the other
on the ServiceNow cycle's own cadence, a little behind it so they see what the cycle just
mirrored:

``feeds``                the one step that reads ServiceNow (the request variables, the Urgent
                         tickets' first answer, any switched-on staged feed), once per table;
``request_variables``    what each request's catalogue form said (reads ServiceNow, GET only);
``sla_matches``          which SLA definitions each ticket carries (reads ServiceNow, GET only);
``problem_nature``       what kind of fault each problem is (asks the classifier model);
``activity_nature``      what kind of activity each change is (asks the same model).

**One step failing does not stop the others.** They share nothing but the schedule: a ServiceNow
read that fails leaves the model step free to run, and a model that is down leaves the reads free.
The job is ``failed`` when any step failed - a partial run must not read as a clean one - and its
outcome says which.

A step that has no means - no ServiceNow instance, no classifier endpoint - is ``disabled``, and
reported as such rather than as a step that ran and found nothing to do.

Like every domain job it reports instead of raising, and carries counters and names only.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence
from typing import Any

from app.core.logging import get_logger
from app.jobs.domains.base import (
    DOMAIN_RECORD_FACTS,
    STATUS_FAILED,
    STATUS_OK,
    JobOutcome,
)
from app.services.record_facts.results import STEP_DISABLED, STEP_FAILED, StepResult
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

#: A step the job can run, by name. Built by the scheduler from what is configured.
Step = tuple[str, Callable[[], StepResult]]


class RecordFactsDomainJob:
    domain = DOMAIN_RECORD_FACTS
    #: An interval job.
    nightly = False

    def __init__(
        self,
        steps: Sequence[Step],
        *,
        disabled: Sequence[StepResult] = (),
        on_result: Callable[[StepResult], None] | None = None,
    ) -> None:
        self._steps = list(steps)
        self._disabled = list(disabled)
        #: Told how each step ended, so the outcome outlives the run (see ``record_fact_steps``).
        self._on_result = on_result

    @property
    def enabled(self) -> bool:
        return bool(self._steps)

    def restricted_to(self, names: Collection[str]) -> RecordFactsDomainJob:
        """The same job with only the named steps, for an operator who asked for those."""
        return RecordFactsDomainJob(
            [step for step in self._steps if step[0] in names], on_result=self._on_result
        )

    def run_once(self, *, trigger: str) -> JobOutcome:
        started = time.monotonic()
        results: list[StepResult] = list(self._disabled)
        for name, run in self._steps:
            try:
                results.append(run())
            except Exception as exc:  # noqa: BLE001 - one step must not stop the others
                logger.exception(
                    "record_facts_step_crashed",
                    extra={
                        "domain": self.domain,
                        "step": name,
                        "trigger": trigger,
                        "error": sanitize_message(exc),
                    },
                )
                results.append(StepResult(step=name, status=STEP_FAILED, reason="exception"))

        if self._on_result is not None:
            for result in results:
                try:
                    self._on_result(result)
                except Exception as exc:  # noqa: BLE001 - reporting must never fail the job
                    logger.warning(
                        "record_facts_outcome_not_recorded",
                        extra={"step": result.step, "error": sanitize_message(exc)},
                    )

        failed = [result.step for result in results if result.status == STEP_FAILED]
        detail: dict[str, Any] = {"steps": [result.as_dict() for result in results]}
        return JobOutcome(
            domain=self.domain,
            status=STATUS_FAILED if failed else STATUS_OK,
            reason=f"failed: {', '.join(failed)}" if failed else None,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            detail=detail,
        )


def disabled_step(step: str, reason: str) -> StepResult:
    """A step that cannot run here, reported as what it is."""
    return StepResult(step=step, status=STEP_DISABLED, reason=reason)


__all__ = ["RecordFactsDomainJob", "Step", "disabled_step"]
