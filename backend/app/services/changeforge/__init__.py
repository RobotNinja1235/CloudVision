"""ChangeForge - the ServiceNow Change lifecycle and intelligence amendment.

This package owns what the amendment added, and deliberately nothing else:

``duration``
    ``u_duration`` - the verified planned-duration source field - and its
    decode into ``db_duration``.
``calculations``
    The shared deterministic formulas: actual duration, the two percentages,
    delay, and the single canonical rounding boundary.
``lifecycle``
    The OLD-versus-NEW state machine and the binding one-pass precedence
    order.
``classification``
    Eligibility, and the atomic acceptance transaction that is the real fence
    against a stale model result.
``cutover``
    The controlled maintenance operation: the global lock, the persisted
    maintenance state, and restart-safe stages.

Change-only by construction. Nothing here touches Incident, Problem or Request
Item, and the one shared structure the amendment had to alter - the mirror base
class - was split rather than stripped, so the other three keep what they had.
"""

from __future__ import annotations

from app.services.changeforge.calculations import (
    actual_duration,
    canonical_percent,
    delay_duration,
    exceeded_percent,
    planned_duration,
    unused_percent,
)
from app.services.changeforge.duration import (
    decode_u_duration,
    planned_duration_from_source,
)
from app.services.changeforge.lifecycle import (
    CANCELED,
    CLOSED,
    IMPLEMENT,
    ChangeDerivation,
    ChangeDerived,
    ChangeFlags,
    ChangeSource,
    compute_flags,
    derive_change,
)

__all__ = [
    "CANCELED",
    "CLOSED",
    "IMPLEMENT",
    "ChangeDerivation",
    "ChangeDerived",
    "ChangeFlags",
    "ChangeSource",
    "actual_duration",
    "canonical_percent",
    "compute_flags",
    "decode_u_duration",
    "delay_duration",
    "derive_change",
    "exceeded_percent",
    "planned_duration",
    "planned_duration_from_source",
    "unused_percent",
]
