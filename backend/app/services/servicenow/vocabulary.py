"""The words the registry's choice lists give the rest of CloudVision, as plain lookups.

Everything here is derived from ``config/servicenow_schema.toml`` for the live profile; nothing is
declared a second time. The dashboards, the assistant, the search builders and the sync plans ask
these functions instead of keeping their own copy of "what is impact 4" or "which request states
are not shown", which is how two layers once came to disagree about it.

**The raw value is the authority.** A label is display; a ``key`` ties a stored value to the
dashboards' own vocabulary (``urgent``, ``production``, ``investigating``). A value the registry
does not list has no label and no key - it is shown as its number and matches nothing - and is
never guessed into one.
"""

from __future__ import annotations

from app.core.config import get_settings
from app.services.servicenow.registry import ChoiceSet, get_registry

INCIDENT = "incident"
PROBLEM = "problem"
REQUEST_ITEM = "request_item"

#: The key of the impact level that is Urgent, and of the environment that is production.
URGENT = "urgent"
PRODUCTION = "production"
INVESTIGATING = "investigating"


def choice_set(name: str) -> ChoiceSet:
    return get_registry().choice_set(name)


def _integer_values(choices: ChoiceSet) -> dict[int, str]:
    return {int(value): value for value in choices.values if value.lstrip("-").isdigit()}


# --- incident impact ----------------------------------------------------------------------------


def incident_impact_values() -> dict[int, str]:
    """``incident.impact`` stored value -> the dashboards' impact key (``low`` ... ``urgent``).

    From the registry's ``incident_impact`` set. ``INCIDENT_IMPACT_URGENT_VALUE`` is still honoured
    as an *explicit* operator override, and only fills a gap: it never replaces what the profile
    says. (In the company profile Urgent is ``4``, so nothing has to be configured.)
    """
    choices = choice_set("incident_impact")
    values = {
        number: (choices.get(raw).key or choices.get(raw).label.lower())  # type: ignore[union-attr]
        for number, raw in _integer_values(choices).items()
    }
    override = get_settings().incident_impact_urgent_value
    if override is not None:
        values.setdefault(override, URGENT)
    return values


def urgent_impact_values() -> tuple[int, ...]:
    """The stored values that mean Urgent in this deployment (empty when none is defined)."""
    return tuple(sorted(value for value, key in incident_impact_values().items() if key == URGENT))


def incident_impact_rank(value: int | None) -> int | None:
    """Severity order, 1 = most severe. The stored number is not an order."""
    if value is None:
        return None
    return choice_set("incident_impact").rank(str(value))


# --- incident environment ------------------------------------------------------------------------


def environment_key(code: object) -> str | None:
    """``production`` / ``pre_production`` / ``non_production`` / ``unknown`` for a stored code.

    ``None`` for a missing, unlisted or unreadable code: that is *unknown to CloudVision*, which is
    not the same as the instance's own "I don't know / Not relevant" (``unknown``).
    """
    if code is None or str(code).strip() == "":
        return None
    return choice_set("incident_environment").key(str(code).strip())


def environment_label(code: object) -> str | None:
    if code is None or str(code).strip() == "":
        return None
    return choice_set("incident_environment").label(str(code).strip())


def production_environment_values() -> tuple[str, ...]:
    return tuple(choice_set("incident_environment").values_for_key(PRODUCTION))


def environment_is_known(code: object) -> bool:
    """Whether the code is one the profile lists (so "not production" can be said of it)."""
    return environment_key(code) is not None


# --- the text of a problem ------------------------------------------------------------------------


def problem_description_column() -> str:
    """The mirror column every consumer reads a problem's description from.

    The company keeps it in ``u_internal_info`` ("Internal info"), not in the standard
    ``description``; the development instance has only ``description``. The registry's
    ``problem_description`` binding says which, and **nothing reads either column by name**
    outside this: the dialog, the search document, the assistant's snippets, the nature
    classification and the lists all ask here. The other column is not a fallback - a company
    problem whose ``u_internal_info`` is empty has no description, and is not shown the
    standard field's text as if it were one.
    """
    return get_registry().source(PROBLEM).field("problem_description").store_name


def problem_description_of(row: object) -> str | None:
    """A problem row's description, from the bound column (None when it is empty)."""
    value = getattr(row, problem_description_column(), None)
    return value if isinstance(value, str) and value.strip() else None


# --- state ladders --------------------------------------------------------------------------------


def state_labels(choice_name: str, *, hebrew: bool) -> dict[int, str]:
    return {
        number: (choice_set(choice_name).label(raw, hebrew=hebrew) or raw)
        for number, raw in _integer_values(choice_set(choice_name)).items()
    }


#: Which registry choice set is the state ladder of a mirror table. A change has its own
#: ``u_state`` ladder, kept in code (it is a contract, not a profile choice).
STATE_CHOICES_BY_TABLE: dict[str, str] = {
    "incident": "incident_state",
    "problem": "problem_state",
    "sc_req_item": "request_state",
}


def state_ladder(table: str, *, hebrew: bool) -> dict[int, str]:
    """The live profile's state words for a table, ``{}`` when the registry has none for it.

    Two states may share a word (the company's Problem 101 *Open* and 102 *Investigating* are
    both "בתחקור"); the stored number is what tells them apart, so the raw state stays whatever
    the instance holds and only the label is shared.
    """
    name = STATE_CHOICES_BY_TABLE.get(table)
    return state_labels(name, hebrew=hebrew) if name else {}


def state_label(table: str, state: object, *, hebrew: bool = True) -> str | None:
    """One state's word, or None when the profile does not list it (never a guess)."""
    if state is None or str(state).strip() == "":
        return None
    try:
        number = int(str(state).strip().split(".")[0])
    except ValueError:
        return None
    return state_ladder(table, hebrew=hebrew).get(number)


def states_with_label(table: str, word: str) -> tuple[int, ...]:
    """Every stored state of a table whose Hebrew or source label is this word (case-folded).

    "בתחקור" is two states in the company's problem ladder; a question about it must filter on
    both, not on the first one it meets.
    """
    wanted = word.strip().casefold()
    found = {
        number
        for hebrew in (True, False)
        for number, label in state_ladder(table, hebrew=hebrew).items()
        if label.casefold() == wanted
    }
    return tuple(sorted(found))


def incident_state_labels(*, hebrew: bool) -> dict[int, str]:
    return state_labels("incident_state", hebrew=hebrew)


def problem_state_labels(*, hebrew: bool) -> dict[int, str]:
    return state_labels("problem_state", hebrew=hebrew)


def request_state_labels(*, hebrew: bool) -> dict[int, str]:
    return state_labels("request_state", hebrew=hebrew)


def problem_investigating_states() -> tuple[int, ...]:
    """The problem states that mean "in investigation" (company: 101 Open and 102 Investigating)."""
    choices = choice_set("problem_state")
    return tuple(
        sorted(int(v) for v in choices.values_for_key(INVESTIGATING) if v.lstrip("-").isdigit())
    )


def hidden_states(source_key: str) -> tuple[int, ...]:
    """The states of a source that are not shown (the registry's ``visibility.exclude_states``).

    They are still read and stored, so a record that moves in or out of them is followed.
    """
    source = get_registry().source(source_key)
    return tuple(sorted(int(value) for value in source.hidden_state_values() if value.isdigit()))


def hidden_request_states() -> tuple[int, ...]:
    """The request states that are not shown anywhere (company: 4 Closed Incomplete, 5 On Hold)."""
    return hidden_states(_REQUEST_SOURCE)


# --- the stage a record is drawn at ---------------------------------------------------------


def stage_states(choice_name: str, stage_key: str) -> tuple[int, ...]:
    """The stored ``state`` values the dashboards draw at one stage of a rail.

    The stage is the ``key`` the registry's state ladder gives a value; two values may share one
    (Resolved and Closed are both the last shape of the Tickets rail). No value is the empty tuple:
    a stage the instance has no state for (a ticket "Awaiting Caller") has no records.
    """
    choices = choice_set(choice_name)
    return tuple(
        sorted(
            int(value) for value in choices.values_for_key(stage_key) if value.lstrip("-").isdigit()
        )
    )


def stage_key_of(choice_name: str, state: object) -> str | None:
    """The stage key of a stored ``state`` (``4``, ``"4"``, ``4.0``), None when it has none."""
    if state is None or str(state).strip() == "":
        return None
    try:
        number = str(int(str(state).strip().split(".")[0]))
    except ValueError:
        return None
    return choice_set(choice_name).key(number)


_REQUEST_SOURCE = "request_item"


__all__ = [
    "INCIDENT",
    "INVESTIGATING",
    "PRODUCTION",
    "PROBLEM",
    "REQUEST_ITEM",
    "URGENT",
    "choice_set",
    "environment_is_known",
    "environment_key",
    "environment_label",
    "hidden_request_states",
    "hidden_states",
    "incident_impact_rank",
    "incident_impact_values",
    "incident_state_labels",
    "problem_description_column",
    "problem_description_of",
    "problem_investigating_states",
    "problem_state_labels",
    "stage_key_of",
    "stage_states",
    "STATE_CHOICES_BY_TABLE",
    "state_label",
    "state_ladder",
    "states_with_label",
    "production_environment_values",
    "request_state_labels",
    "state_labels",
    "urgent_impact_values",
]
