"""The words the three dashboards speak, and the source values behind them.

Two vocabularies, each read from the instance's own fields and neither stored here.

**Status** - the stage a record is drawn at in the rail at the top of each page. It is read from
one field, ``u_new_status``, the custom choice the product owner added to ``incident``,
``problem`` and ``sc_req_item`` for exactly this. The native ``state`` is never consulted and
never translated into it: its values mean something different on each table and, on this
instance, do not move when the new status does. The three tables share the column name and not
the choices, so each page has its own stages; a stage is one stored value and its words.

A record falls in exactly one place:

* a **stage** - its ``u_new_status`` is one of the page's values;
* **unclassified** - it has no ``u_new_status`` yet (every record that predates the field);
* **unsupported** - it has a value this page does not know, kept verbatim so it can be reported.

Nothing is dropped and nothing is guessed: the three counts always add up to the population.

**Impact** - what the filter and the pills call ``Low / Normal / High`` on Tickets and
``Normal / Urgent`` on Requests. The two pages take it from two different places, because the
instance holds them in two different places:

* Tickets: the incident's own ``impact`` choice, read directly. ServiceNow's choices for it are
  ``1 - High``, ``2 - Medium`` and ``3 - Low``; the design's words for them are ``High``,
  ``Normal`` and ``Low``. There is **no native value for ``Urgent``**, so Tickets offers none and
  nothing is mapped to it - not from ``priority``, not from ``urgency``, not from a matrix.
* Requests: the catalogue variable ``is_an_urgent_production_issue`` - true is ``Urgent``, false
  is ``Normal``. A form without the variable, or with a value that is neither, is
  *unclassified*, not ``Normal``.

Problems have no Impact filter: nothing on a problem says one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_

# --- impact ---------------------------------------------------------------

IMPACT_LOW = "low"
IMPACT_NORMAL = "normal"
IMPACT_HIGH = "high"
IMPACT_URGENT = "urgent"

#: What Tickets offers, lowest first, as the design lists them. No ``urgent``: see the module
#: docstring.
TICKET_IMPACTS: tuple[str, ...] = (IMPACT_LOW, IMPACT_NORMAL, IMPACT_HIGH)
REQUEST_IMPACTS: tuple[str, ...] = (IMPACT_NORMAL, IMPACT_URGENT)

IMPACT_LABELS: dict[str, str] = {
    IMPACT_LOW: "Low",
    IMPACT_NORMAL: "Normal",
    IMPACT_HIGH: "High",
    IMPACT_URGENT: "Urgent",
}

#: ``incident.impact`` as the instance defines it: 1 - High, 2 - Medium, 3 - Low. A value outside
#: these has no impact on this page, and is excluded when the filter is narrowed.
TICKET_IMPACT_BY_VALUE: dict[int, str] = {1: IMPACT_HIGH, 2: IMPACT_NORMAL, 3: IMPACT_LOW}


def ticket_impact(value: int | None) -> str | None:
    """The impact key for an incident's ``impact`` value, or None when it has no mapping."""
    return TICKET_IMPACT_BY_VALUE.get(value) if value is not None else None


def request_impact(urgent: bool | None) -> str | None:
    """The impact key for a request's urgent-production-issue answer, or None when unanswered."""
    if urgent is None:
        return None
    return IMPACT_URGENT if urgent else IMPACT_NORMAL


def ticket_impact_filter(column: Any, selected: tuple[str, ...]) -> list[Any]:
    """The predicate that narrows incidents to the selected impacts, or none.

    Empty - or every level offered - means no restriction, which also keeps an incident whose
    impact is empty or unmapped in the population when nobody asked to narrow it. Anything
    narrower excludes it: it has no impact to match.
    """
    chosen = tuple(level for level in TICKET_IMPACTS if level in selected)
    if not chosen or len(chosen) == len(TICKET_IMPACTS):
        return []
    values = [value for value, level in TICKET_IMPACT_BY_VALUE.items() if level in chosen]
    return [or_(*(column == value for value in values))]


def request_impact_filter(column: Any, selected: tuple[str, ...]) -> list[Any]:
    """The predicate that narrows requests to the selected impacts, or none.

    ``column`` is the boolean answer. Selecting both levels is no restriction and keeps the
    unanswered requests; selecting one excludes them, because an unanswered form is neither.
    """
    chosen = tuple(level for level in REQUEST_IMPACTS if level in selected)
    if not chosen or len(chosen) == len(REQUEST_IMPACTS):
        return []
    return [column.is_(chosen[0] == IMPACT_URGENT)]


# --- status ---------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    """One stage of a rail: the stored ``u_new_status`` value and the words it is shown as."""

    key: str
    label: str


#: Stored values, exactly as the instance's choice lists define them.
TICKET_STAGES: tuple[Stage, ...] = (
    Stage("new", "חדש"),
    Stage("awaiting_caller", "ממתין לפונה"),
    Stage("in_progress", "בטיפול"),
    Stage("closed", "נסגר"),
)

REQUEST_STAGES: tuple[Stage, ...] = (
    Stage("open", "נפתחה"),
    Stage("awaiting_caller", "ממתין לפונה"),
    Stage("in_progress", "בטיפול"),
    Stage("closed", "נסגרה"),
)

PROBLEM_STAGES: tuple[Stage, ...] = (
    Stage("investigating", "בתחקור"),
    Stage("resolved", "נפתר"),
)

TICKET_CLOSED = "closed"
REQUEST_CLOSED = "closed"
PROBLEM_INVESTIGATING = "investigating"
PROBLEM_RESOLVED = "resolved"


def stage_of(stages: tuple[Stage, ...], value: str | None) -> Stage | None:
    """The stage a stored ``u_new_status`` value belongs to, or None when it is in none."""
    if value is None:
        return None
    for stage in stages:
        if stage.key == value:
            return stage
    return None


__all__ = [
    "IMPACT_HIGH",
    "IMPACT_LABELS",
    "IMPACT_LOW",
    "IMPACT_NORMAL",
    "IMPACT_URGENT",
    "PROBLEM_INVESTIGATING",
    "PROBLEM_RESOLVED",
    "PROBLEM_STAGES",
    "REQUEST_CLOSED",
    "REQUEST_IMPACTS",
    "REQUEST_STAGES",
    "TICKET_CLOSED",
    "TICKET_IMPACTS",
    "TICKET_IMPACT_BY_VALUE",
    "TICKET_STAGES",
    "Stage",
    "request_impact",
    "request_impact_filter",
    "stage_of",
    "ticket_impact",
    "ticket_impact_filter",
]
