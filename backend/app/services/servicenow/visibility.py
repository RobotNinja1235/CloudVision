"""What is *shown*, kept apart from what is *read*.

The registry says which request states are not shown anywhere (the company's Closed Incomplete,
``4``, and On Hold, ``5``). The synchronisation still reads and stores those requests - a request
that moves in or out of them has to be followed, or the mirror would keep showing the last state
it saw - so visibility is a rule applied where records are **listed, counted, searched, opened or
exported**, never a condition of the query that fetches them.

Every place that lists requests asks here, instead of writing ``state NOT IN (4, 5)`` itself:

* a state that is empty is shown (a request nobody has given a state is not a hidden one);
* a state the registry does not list is shown (nothing is hidden by a guess);
* the hidden values come from the live profile, so a deployment whose registry hides none hides
  none.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_

from app.services.servicenow import vocabulary


def visible_requests(state_column: Any) -> list[Any]:
    """The predicate(s) that keep only the requests whose state may be shown (empty = all)."""
    hidden = vocabulary.hidden_request_states()
    if not hidden:
        return []
    return [or_(state_column.is_(None), state_column.not_in(hidden))]


def visible_records(source_key: str, state_column: Any) -> list[Any]:
    """The same rule for any source: keep the records whose ``state`` the registry does not hide."""
    hidden = vocabulary.hidden_states(source_key)
    if not hidden:
        return []
    return [or_(state_column.is_(None), state_column.not_in(hidden))]


def record_state_is_visible(source_key: str, state: object) -> bool:
    """Whether a record of this source in this stored state may be shown."""
    if state is None or str(state).strip() == "":
        return True
    try:
        number = int(str(state).strip().split(".")[0])
    except ValueError:
        return True
    return number not in vocabulary.hidden_states(source_key)


def request_state_is_visible(state: object) -> bool:
    """Whether a request in this stored state may be shown (``4``, ``"4"`` and ``4.0`` alike)."""
    if state is None or str(state).strip() == "":
        return True
    try:
        number = int(str(state).strip().split(".")[0])
    except ValueError:
        return True
    return number not in vocabulary.hidden_request_states()


__all__ = [
    "record_state_is_visible",
    "request_state_is_visible",
    "visible_records",
    "visible_requests",
]
