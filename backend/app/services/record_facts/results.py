"""What one step of the record-facts job reports. Counters and names only - no record content."""

from __future__ import annotations

from dataclasses import dataclass, field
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


__all__ = ["STEP_DISABLED", "STEP_FAILED", "STEP_OK", "StepResult"]
