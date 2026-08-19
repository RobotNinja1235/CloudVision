"""Which raw state code means Implement, Closed and Canceled.

Resolved from the verified discovery artifact rather than written into the
code. Two reasons:

* The codes are instance data. The development PDI says ``-1``/``3``/``4``;
  a customised production instance may not, and a hard-coded ``-1`` would
  then silently derive wrong actual-start timestamps on every change.
* Scattering ``if state == -1`` through unrelated modules makes the one
  decision that matters invisible.

The lookup goes through the display label because that is what discovery
records against each raw value. An operator who does not trust the labels can
pin the raw codes directly in ``config/servicenow_source_overrides.toml``,
which wins over discovery.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.change_timing.exceptions import ChangeStateSemanticsError
from app.services.servicenow.source_schema import ResolvedTable

#: Display labels that identify each state, lower-cased. Both spellings of
#: "cancel" are accepted: the instance writes "Canceled", the project
#: documents "Cancelled", and neither is worth a failed deployment.
IMPLEMENT_LABELS = ("implement",)
CLOSED_LABELS = ("closed",)
CANCELED_LABELS = ("canceled", "cancelled")


@dataclass(frozen=True)
class ChangeStateSemantics:
    """The three raw state codes Phase 06 reasons about.

    ``canceled`` is resolved and carried but drives no timing rule. The
    project defines no automatic actual-end for a cancelled change, and
    inventing one would put a fabricated end timestamp on every abandoned
    activity. It is here so a later phase has one place to add the rule.
    """

    implement: int
    closed: int
    canceled: int | None = None

    def is_implement(self, state: int | None) -> bool:
        return state is not None and state == self.implement

    def is_closed(self, state: int | None) -> bool:
        return state is not None and state == self.closed


def _match(state_values: dict[str, str], labels: tuple[str, ...]) -> int | None:
    """Find the raw code whose discovered label matches, or None."""
    for raw_value, display in state_values.items():
        if display and display.strip().lower() in labels:
            try:
                return int(raw_value)
            except (TypeError, ValueError):
                # A non-integer state code cannot be compared against the
                # mirror's INTEGER `state` column; skip rather than crash.
                continue
    return None


def resolve_change_state_semantics(table: ResolvedTable) -> ChangeStateSemantics:
    """Resolve Implement / Closed / Canceled for the change table.

    Raises when either timing-critical code is missing. Defaulting would
    produce plausible-looking but wrong metrics across the whole dataset,
    which is far worse than refusing to start.
    """
    state_values = table.state_values or {}
    implement = _match(state_values, IMPLEMENT_LABELS)
    closed = _match(state_values, CLOSED_LABELS)
    canceled = _match(state_values, CANCELED_LABELS)

    missing = [
        name for name, value in (("Implement", implement), ("Closed", closed)) if value is None
    ]
    if missing:
        known = ", ".join(f"{raw}={label}" for raw, label in sorted(state_values.items()))
        raise ChangeStateSemanticsError(
            f"Cannot resolve the {' and '.join(missing)} state code for "
            f"{table.internal_name!r}. Discovered choices: {known or '(none)'}. "
            "Re-run `python -m app.jobs.servicenow_discover`, or pin the codes "
            "in config/servicenow_source_overrides.toml under "
            "[changes.state_values]."
        )

    assert implement is not None and closed is not None  # noqa: S101 - narrowed above
    return ChangeStateSemantics(implement=implement, closed=closed, canceled=canceled)


__all__ = [
    "CANCELED_LABELS",
    "CLOSED_LABELS",
    "IMPLEMENT_LABELS",
    "ChangeStateSemantics",
    "resolve_change_state_semantics",
]
