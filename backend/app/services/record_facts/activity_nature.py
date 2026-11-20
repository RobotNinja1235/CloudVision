"""What kind of activity is this change? (``מהות הפעילות``)

Asked of the model for every change that is owed an answer: the same arrangement as
:mod:`.problem_nature` has for faults. A model reads the activity's own text and chooses one
value of a closed list (``ChangeType``), the choice is kept next to the model that made it, and
it is never written to ServiceNow. The classifier is the one that already existed (the Change
classification service, with its acceptance guard, its fingerprints and its decision memory);
what this module adds is the *asking*: a step of the record-facts job that goes over the
changes and asks the model about every one that is owed an answer, so that

* a database built from empty - the first sync loads every activity with the default type and
  nothing more - has the nature of each activity a few minutes later, exactly as it has the nature
  of each problem, with no command to remember; and
* an activity whose text changes, or a classifier whose version changes, is asked again on the next
  round - and one that is already answered at the same text, prompt and classifier is not.

A pass asks about at most :data:`MAX_PER_RUN` activities, so a first fill is several passes (the
schedule makes one every hour; ``refresh_record_facts --only activity_nature --drain`` makes them
back to back). A change that has no classification row at all - the retained baseline of a cutover -
is still the operator's decision (``classify_changes --include-baseline``): nothing here decides it.

It asks nobody but the configured classifier endpoint, reads and writes PostgreSQL, and never
contacts ServiceNow.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.services.change_classification import repository
from app.services.change_classification.service import ChangeClassificationService
from app.services.change_classification.types import ClassificationOutcome
from app.services.record_facts.results import StepResult

logger = get_logger(__name__)

STEP = "activity_nature"

#: Activities that may be sent to the model in one run. A first fill is several runs.
MAX_PER_RUN = 200

#: Changes the service looks at together. Small, so that a wave of them is a short wait.
BATCH_SIZE = 10


class ActivityNatureService:
    """One pass of asking the classifier about the activities that are owed an answer."""

    def __init__(
        self,
        classification: ChangeClassificationService,
        session_factory: sessionmaker[Session],
        *,
        concurrency: int = 4,
        max_per_run: int = MAX_PER_RUN,
        batch_size: int = BATCH_SIZE,
    ) -> None:
        self._classification = classification
        self._session_factory = session_factory
        self._concurrency = max(1, concurrency)
        self._max_per_run = max(1, max_per_run)
        self._batch_size = max(1, batch_size)

    def _change_ids(self) -> list[str]:
        found: list[str] = []
        cursor: str | None = None
        while True:
            with self._session_factory() as session:
                page = repository.iter_change_batches(session, batch_size=1000, after=cursor)
                session.rollback()
            if not page:
                return found
            found.extend(page)
            cursor = page[-1]

    def _classify(self, ids: list[str]) -> ClassificationOutcome:
        return self._classification.classify_batch(self._session_factory, ids)

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        ids = self._change_ids()
        batches = [ids[i : i + self._batch_size] for i in range(0, len(ids), self._batch_size)]
        total = ClassificationOutcome()
        position = 0
        with ThreadPoolExecutor(max_workers=self._concurrency) as pool:
            # A wave at a time: the owed ones are known only once a batch has been looked at, so the
            # cap is checked between waves and a pass may overshoot it by less than one wave.
            while position < len(batches) and total.eligible < self._max_per_run:
                wave = batches[position : position + self._concurrency]
                position += len(wave)
                for outcome in pool.map(self._classify, wave):
                    total = total + outcome

        outcomes = {
            "accepted": total.accepted,
            "low_confidence": total.low_confidence,
            "invalid_response": total.invalid_response,
            # The word the drain loop knows for "the model could not be reached".
            "model_unavailable": total.failed_transport,
            "empty_input": total.empty_input,
            "superseded": total.superseded,
        }
        result.considered = total.scanned
        result.written = total.eligible
        result.detail["outcomes"] = {key: value for key, value in outcomes.items() if value}
        result.detail["from_memory"] = total.from_memory
        result.detail["skipped_current"] = total.skipped_current
        result.detail["skipped_ineligible"] = total.skipped_ineligible
        logger.info(
            "activity_nature_pass",
            extra={
                "component": "activity_nature",
                "scanned": total.scanned,
                "asked": total.eligible,
                "accepted": total.accepted,
                "from_memory": total.from_memory,
                "failed_transport": total.failed_transport,
            },
        )
        return result


__all__ = ["BATCH_SIZE", "MAX_PER_RUN", "STEP", "ActivityNatureService"]
