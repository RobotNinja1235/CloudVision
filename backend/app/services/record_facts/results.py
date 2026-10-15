"""What one step of the record-facts job reports. Counters and names only - no record content."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

STEP_OK = "ok"
STEP_DISABLED = "disabled"
STEP_FAILED = "failed"


@dataclass
class StepResult:
    step: str
    status: str = STEP_OK
    #: Why, in a few machine-readable words, when the step did not run or did not finish.
    reason: str | None = None
    #: Records the step looked at, and records it wrote a row for.
    considered: int = 0
    written: int = 0
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "step": self.step,
            "status": self.status,
            "considered": self.considered,
            "written": self.written,
        }
        if self.reason is not None:
            out["reason"] = self.reason
        out.update(self.detail)
        return out


def record_step_outcome(session_factory: Any, result: StepResult, now: datetime) -> None:
    """Remember how a step ended, for the cards that need to say why they have no figure.

    One row per step, replaced each run. Imported inside: the result type is used by services that
    must not import the models at load time.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.record_facts import RecordFactStep

    values = {
        "step": result.step,
        "status": result.status,
        "reason": result.reason,
        "finished_at": now,
    }
    with session_factory() as session, session.begin():
        statement = pg_insert(RecordFactStep).values(values)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[RecordFactStep.step],
                set_={key: getattr(statement.excluded, key) for key in values if key != "step"},
            )
        )


__all__ = ["STEP_DISABLED", "STEP_FAILED", "STEP_OK", "StepResult", "record_step_outcome"]
