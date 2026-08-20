"""The one place timing gets projected onto the database.

Both callers - the incremental sync page and the rebuild command - go
through :meth:`ChangeTimingService.project`. A second implementation would
be the obvious way for the live path and the backfill to drift apart on
exactly the rounding and NULL semantics that matter.

The service never opens its own transaction. It works inside the caller's
session, so the sync can commit the mirror row, its transition and its timing
together, and a failed projection rolls the whole page back rather than
leaving history that describes values nothing computed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.change_timing import repository
from app.services.change_timing.calculator import derive_change_timing
from app.services.change_timing.semantics import ChangeStateSemantics
from app.services.change_timing.types import (
    PROJECTION_COMPUTABLE,
    PROJECTION_INVALID,
    ChangeTimingInput,
    ChangeTimingResult,
)

logger = get_logger(__name__)


@dataclass
class ProjectionOutcome:
    """What one projection pass did, in two independent dimensions.

    **Persistence** - did the database move? ``changed`` + ``unchanged`` ==
    ``scanned``.

    **Projection status** - could the timing be derived at all?
    ``computable`` + ``not_computable`` + ``invalid`` == ``scanned``.

    The two are orthogonal, and conflating them hides the single most
    important fact about the current dataset. A change imported historically
    has no observed transitions, so its correct timing is NULL; it already
    stores NULL, so nothing is written. Reporting only ``unchanged: 75``
    reads as "everything is fine and up to date". It is simultaneously
    ``not_computable: 75``, which is what actually needs saying.
    """

    scanned: int = 0

    # -- persistence -------------------------------------------------------
    changed: int = 0
    unchanged: int = 0

    # -- projection status -------------------------------------------------
    computable: int = 0
    not_computable: int = 0
    invalid: int = 0

    #: reason code -> how many rows carried it, for the status breakdown.
    reasons: Counter[str] = field(default_factory=Counter)
    #: (change_sys_id, reason) for anomalies only. Identifiers and codes.
    warnings: list[tuple[str, str]] = field(default_factory=list)

    def __add__(self, other: ProjectionOutcome) -> ProjectionOutcome:
        return ProjectionOutcome(
            scanned=self.scanned + other.scanned,
            changed=self.changed + other.changed,
            unchanged=self.unchanged + other.unchanged,
            computable=self.computable + other.computable,
            not_computable=self.not_computable + other.not_computable,
            invalid=self.invalid + other.invalid,
            reasons=self.reasons + other.reasons,
            warnings=self.warnings + other.warnings,
        )

    def record_status(self, result: ChangeTimingResult) -> None:
        """Count one result against the projection-status dimension."""
        if result.status == PROJECTION_COMPUTABLE:
            self.computable += 1
        elif result.status == PROJECTION_INVALID:
            self.invalid += 1
        else:
            self.not_computable += 1
        if result.status_reason is not None:
            self.reasons[result.status_reason] += 1


class ChangeTimingService:
    """Derives and persists the six timing columns for a batch of changes."""

    def __init__(self, semantics: ChangeStateSemantics) -> None:
        self._semantics = semantics

    @property
    def semantics(self) -> ChangeStateSemantics:
        return self._semantics

    def derive(self, change: ChangeTimingInput) -> ChangeTimingResult:
        """Project one change, without touching the database."""
        return derive_change_timing(change, self._semantics)

    def project(
        self,
        session: Session,
        change_sys_ids: Sequence[str],
        *,
        dry_run: bool = False,
    ) -> ProjectionOutcome:
        """Recompute and persist timing for the given changes.

        Runs for every affected change, not only those with a new transition:
        an update that moves ``end_date`` changes the planned duration, and
        therefore the percentages and the delay, without any state change at
        all.
        """
        outcome = ProjectionOutcome()
        if not change_sys_ids:
            return outcome

        inputs, stored = repository.load_inputs(session, change_sys_ids)
        pending: list[tuple[str, ChangeTimingResult]] = []

        for change in inputs:
            outcome.scanned += 1
            result = derive_change_timing(change, self._semantics)
            outcome.record_status(result)

            if result.warnings:
                # Anomalies are logged; a routine `not_computable` is not.
                # Logging 75 lines every rebuild to say "the historical
                # import has no transitions" would bury the real problems.
                for reason in result.warnings:
                    outcome.warnings.append((change.change_sys_id, reason))
                    logger.warning(
                        "change_timing_non_computable",
                        extra={
                            "component": "change_timing",
                            # Stable identifiers only. No description, no
                            # implementation plan, no close notes.
                            "change_sys_id": change.change_sys_id,
                            "reason": reason,
                        },
                    )

            if repository.differs(stored.get(change.change_sys_id, {}), result):
                outcome.changed += 1
                pending.append((change.change_sys_id, result))
            else:
                outcome.unchanged += 1

        if pending and not dry_run:
            repository.apply_timing(session, pending)
        return outcome


__all__ = ["ChangeTimingService", "ProjectionOutcome"]
