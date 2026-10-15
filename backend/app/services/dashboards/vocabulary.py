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

* Tickets: the incident's own ``impact`` choice, read directly. ServiceNow's standard choices
  for it are ``1 - High``, ``2 - Medium`` and ``3 - Low``; the design's words for them are
  ``High``, ``Normal`` and ``Low``. ``Urgent`` is offered, and is the stored value the instance
  defines for it - ``INCIDENT_IMPACT_URGENT_VALUE`` - when it defines one. The development
  instance defines none, so there nothing is Urgent and choosing only Urgent matches nothing.
  It is never inferred: not from ``priority``, not from ``urgency``, not from a matrix.
* Requests: the catalogue variable ``is_an_urgent_production_issue`` - true is ``Urgent``, false
  is ``Normal``. A form without the variable, or with a value that is neither, is
  *unclassified*, not ``Normal``.

Problems have no Impact filter: nothing on a problem says one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import false, or_

from app.core.config import get_settings

# --- impact ---------------------------------------------------------------

IMPACT_LOW = "low"
IMPACT_NORMAL = "normal"
IMPACT_HIGH = "high"
IMPACT_URGENT = "urgent"

#: What Tickets offers, lowest first, as the design lists them.
TICKET_IMPACTS: tuple[str, ...] = (IMPACT_LOW, IMPACT_NORMAL, IMPACT_HIGH, IMPACT_URGENT)
REQUEST_IMPACTS: tuple[str, ...] = (IMPACT_NORMAL, IMPACT_URGENT)

IMPACT_LABELS: dict[str, str] = {
    IMPACT_LOW: "Low",
    IMPACT_NORMAL: "Normal",
    IMPACT_HIGH: "High",
    IMPACT_URGENT: "Urgent",
}

#: ``incident.impact`` as the instance's standard choices define it: 1 - High, 2 - Medium,
#: 3 - Low. A value outside these has no impact on this page, and is excluded when the filter is
#: narrowed.
TICKET_IMPACT_BY_VALUE: dict[int, str] = {1: IMPACT_HIGH, 2: IMPACT_NORMAL, 3: IMPACT_LOW}


def ticket_impact_values() -> dict[int, str]:
    """The stored values this deployment knows an impact for: the standard three, and Urgent
    when the instance's own choice list defines a value for it."""
    values = dict(TICKET_IMPACT_BY_VALUE)
    urgent = get_settings().incident_impact_urgent_value
    if urgent is not None:
        values[urgent] = IMPACT_URGENT
    return values


def ticket_impact(value: int | None) -> str | None:
    """The impact key for an incident's ``impact`` value, or None when it has no mapping."""
    return ticket_impact_values().get(value) if value is not None else None


def request_impact(urgent: bool | None) -> str:
    """The impact key of a request: Urgent when the answer is true, and Normal for everything else.

    A request is Urgent or it is Normal. An answer of false, an answer that is missing and one
    nobody could read are all "not Urgent", so none of them is shown as having no impact - the same
    rule the Normal filter applies. (The answer itself is still kept as it came, and the record's
    own dialog still says *unknown* where it is.)
    """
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
    values = [value for value, level in ticket_impact_values().items() if level in chosen]
    if not values:
        # Only levels the instance has no value for (Urgent, on an instance without one): nothing
        # can match, and an empty list must not be read as "no restriction".
        return [false()]
    return [or_(*(column == value for value in values))]


def request_impact_filter(column: Any, selected: tuple[str, ...]) -> list[Any]:
    """The predicate that narrows requests to the selected impacts, or none.

    ``column`` is the boolean answer. Selecting both levels is no restriction. **Urgent** is a
    request whose answer is true; **Normal** is every request that is not Urgent - an answer of
    false and an answer that is missing or unknown alike - so Normal never comes back empty merely
    because the form was not read.
    """
    chosen = tuple(level for level in REQUEST_IMPACTS if level in selected)
    if not chosen or len(chosen) == len(REQUEST_IMPACTS):
        return []
    if chosen[0] == IMPACT_URGENT:
        return [column.is_(True)]
    return [column.is_distinct_from(True)]


# --- who a request is for ---------------------------------------------------

KIND_ALL = "all"
KIND_CUSTOMERS = "customers"
KIND_SUPPORTERS = "supporters"

#: The Requests dashboard's "type of requester" filter. A request is a *supporter's* when its
#: assignment group sits directly under the configured support group, and a *customer's* when its
#: group sits anywhere else. A request with no group is neither: it appears under "all" only.
REQUESTER_KINDS: tuple[str, ...] = (KIND_ALL, KIND_CUSTOMERS, KIND_SUPPORTERS)

# --- status ---------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    """One stage of a rail: the stored ``u_new_status`` value and the words it is shown as.

    ``label`` names the stage of *one* record (a status pill on a row: "נפתחה", "נסגרה");
    ``plural`` names the stage as a *group* - the shape on the rail and the title of the list it
    opens ("נפתחו", "נסגרו"). Where a stage has no separate group name the two are the same.
    """

    key: str
    label: str
    plural: str = ""

    @property
    def heading(self) -> str:
        return self.plural or self.label


#: Stored values, exactly as the instance's choice lists define them.
TICKET_STAGES: tuple[Stage, ...] = (
    Stage("new", "חדש"),
    Stage("awaiting_caller", "ממתין לפונה"),
    Stage("in_progress", "בטיפול"),
    Stage("closed", "נסגר"),
)

REQUEST_STAGES: tuple[Stage, ...] = (
    Stage("open", "נפתחה", "נפתחו"),
    Stage("awaiting_caller", "ממתין לפונה"),
    Stage("in_progress", "בטיפול"),
    Stage("closed", "נסגרה", "נסגרו"),
)

PROBLEM_STAGES: tuple[Stage, ...] = (
    Stage("investigating", "בתחקור", "עדיין בתחקור"),
    Stage("resolved", "נפתר", 'סה"כ נפתרו'),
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
    "KIND_ALL",
    "KIND_CUSTOMERS",
    "KIND_SUPPORTERS",
    "REQUESTER_KINDS",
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
    "ticket_impact_values",
    "ticket_impact_filter",
]
