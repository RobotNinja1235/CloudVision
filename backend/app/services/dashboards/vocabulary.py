"""The words the three dashboards speak, and the source values behind them.

Two vocabularies, each read from the instance's own fields and neither stored here.

**Status** - the stage a record is drawn at in the rail at the top of each page. It is read from
one field, the native ``state`` (the owner decided so on 2026-10-20; the old custom ``u_new_status``
is not read, asked for or stored any more). Its values mean something different on each table, so
each page has its own ladder in the registry (``config/servicenow_schema.toml``: the ``key`` of a
state is the stage it is drawn at) and a stage is one or more stored states and its words.

A record falls in exactly one place:

* a **stage** - its ``state`` is one the page's ladder gives a stage;
* **unclassified** - it has no ``state``;
* **unsupported** - it has a state this page does not know, kept as stored so it can be reported;
* **not shown** - its state is one the registry hides (a request On Hold or Closed Incomplete, a
  ticket On Hold or Canceled): it is in no count, list or dialog.

Nothing is dropped and nothing is guessed: the three counts always add up to the population.

**Impact** - what the filter and the pills call ``Low / Normal / High`` on Tickets and
``Normal / Urgent`` on Requests. The two pages take it from two different places, because the
instance holds them in two different places:

* Tickets: the incident's own ``impact`` choice, read directly, with the live profile's
  choices (``config/servicenow_schema.toml``, :mod:`app.services.servicenow.vocabulary`). The
  company's are ``3`` Low, ``2`` Normal, ``1`` High and ``4`` **Urgent**; the development
  instance defines no Urgent, so there nothing is Urgent and choosing only Urgent matches nothing.
  It is never inferred: not from ``priority``, not from ``urgency``, not from a matrix. The
  stored number is not an order of severity - ``rank`` in the registry says which is worse -
  and ``"4"``, ``4`` and ``{"value": "4"}`` are one value by the time they reach here.
* Requests: the catalogue variable ``is_an_urgent_production_issue`` - true is ``Urgent``, false
  is ``Normal``. A form without the variable, or with a value that is neither, is
  *unclassified*, not ``Normal``.

Problems have no Impact filter: nothing on a problem says one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import false, or_

from app.services.servicenow import vocabulary as servicenow_vocabulary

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


def ticket_impact_values() -> dict[int, str]:
    """The stored values this deployment knows an impact for, from the live profile's registry.

    A value outside them has no impact on this page, and is excluded when the filter is narrowed.
    """
    return servicenow_vocabulary.incident_impact_values()


def ticket_impact_rank(value: int | None) -> int | None:
    """The severity rank of a stored impact (1 = most severe), which is not the number."""
    return servicenow_vocabulary.incident_impact_rank(value)


#: Where an impact that has no severity sits in a table laid out by its SLA column: after every
#: ranked one.
SLA_UNRANKED = 99


def ticket_impact_sla_order(value: int | None) -> int:
    """The place of a ticket in a table laid out by its SLA column: Urgent, High, Normal, Low, none.

    The SLA column of the tickets is the impact (the page calls it SLA), and the tables under the
    charts put the most severe first (2026-11-20), then the longest within each level.
    """
    rank = ticket_impact_rank(value)
    return SLA_UNRANKED if rank is None else rank


def request_impact_sla_order(urgent: bool | None) -> int:
    """The same for a request: Urgent or Normal (Normal is everything that is not Urgent)."""
    return 1 if urgent else 2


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
    """One stage of a rail: its key (the registry's ``key`` of the states in it) and its words.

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


#: The registry's state ladder of each page: which stored ``state`` values are which stage.
LADDER_TICKET = "incident_state"
LADDER_REQUEST = "request_state"
LADDER_PROBLEM = "problem_state"


def stage_key(ladder: str, state: object) -> str | None:
    """The stage key of a stored ``state``, or None when the page's ladder gives it none."""
    return servicenow_vocabulary.stage_key_of(ladder, state)


def stage_clause(column: Any, ladder: str, key: str) -> Any:
    """The predicate for the records in one stage: their ``state`` is one the ladder keys so.

    A stage the instance has no state for matches nothing (``false()``), never everything.
    """
    states = servicenow_vocabulary.stage_states(ladder, key)
    return column.in_(states) if states else false()


def stage_of(stages: tuple[Stage, ...], value: str | None) -> Stage | None:
    """The stage with this key, or None. ``value`` is a stage key, as :func:`stage_key` gives it."""
    if value is None:
        return None
    for stage in stages:
        if stage.key == value:
            return stage
    return None


__all__ = [
    "LADDER_PROBLEM",
    "LADDER_REQUEST",
    "LADDER_TICKET",
    "stage_clause",
    "stage_key",
    "KIND_ALL",
    "KIND_CUSTOMERS",
    "KIND_SUPPORTERS",
    "REQUESTER_KINDS",
    "IMPACT_HIGH",
    "IMPACT_LABELS",
    "IMPACT_LOW",
    "IMPACT_NORMAL",
    "IMPACT_URGENT",
    "SLA_UNRANKED",
    "PROBLEM_INVESTIGATING",
    "PROBLEM_RESOLVED",
    "PROBLEM_STAGES",
    "REQUEST_CLOSED",
    "REQUEST_IMPACTS",
    "REQUEST_STAGES",
    "TICKET_CLOSED",
    "TICKET_IMPACTS",
    "TICKET_STAGES",
    "Stage",
    "request_impact",
    "request_impact_sla_order",
    "request_impact_filter",
    "stage_of",
    "ticket_impact",
    "ticket_impact_sla_order",
    "ticket_impact_filter",
    "ticket_impact_rank",
    "ticket_impact_values",
]
