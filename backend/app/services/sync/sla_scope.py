"""Which SLA rows the ``task_sla`` request asks for: the two definitions an incident is given.

An incident gets exactly one SLA definition when it is opened (the owner, 2026-11-10):

* opened as **Urgent**: ``Priority Critical - Iron Swords`` - the definition that watches what later
  turns out to be a false Urgent;
* opened as anything else (High, Normal, Low): ``Resolved Incident``.

The request for ``task_sla`` therefore carries one more condition than the window: the rows whose
``sla`` is one of those two definitions, and no other SLA of the instance (a response SLA, a
priority-1 resolution SLA ... are rows CloudVision never uses and the instance holds in far greater
numbers). The condition is put on both branches of the window's ``^NQ`` union, as every scope is
(see :func:`app.services.sync.cursor.build_single_query`).

**By identity when it is known, by name when it is not.** A definition's ``sys_id`` is per instance
(the development, pre-production and production instances each have their own), so the owner writes
it in ``FALSE_URGENT_SLA_SYS_ID`` and ``RESOLVED_INCIDENT_SLA_SYS_ID``. With both given the
condition is one ``IN`` over two ids - exact, and the same on every instance that has them. A
definition whose id is not given is asked for by its name through the reference (``sla.name=...``):
it works, but a name can be edited or shared, and a dot-walked condition depends on the integration
user's right to read the definition table, so the id is what the owner is asked to write.

**Checked on the way back.** An instance that does not understand a condition ignores it and answers
with the whole table. When both ids are known the rows that come back are checked against them
(:func:`unexpected_definitions`): a row of another definition means the condition was not applied,
and the answer is refused rather than written down as if it were the narrowed one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.core.config import Settings, get_settings
from app.services.sync.cursor import source_value

#: The field of ``task_sla`` that points at the definition (``contract_sla``).
DEFINITION_FIELD = "sla"


def definitions(settings: Settings | None = None) -> tuple[tuple[str | None, str], ...]:
    """``(sys_id or None, name)`` of the two definitions: the Urgent one first."""
    chosen = settings or get_settings()
    return (
        (chosen.false_urgent_sla_sys_id, chosen.false_urgent_sla_name),
        (chosen.resolved_incident_sla_sys_id, chosen.resolved_incident_sla_name),
    )


def known_ids(settings: Settings | None = None) -> dict[str, str]:
    """``{sys_id: name}`` of the definitions whose id the owner gave."""
    return {sys_id: name for sys_id, name in definitions(settings) if sys_id}


def all_ids_known(settings: Settings | None = None) -> bool:
    """Both definitions are named by identity: the instance is asked by id alone."""
    return all(sys_id for sys_id, _ in definitions(settings))


def task_sla_scope(settings: Settings | None = None) -> str:
    """The condition that narrows ``task_sla`` to the two definitions (no leading ``^``)."""
    pairs = definitions(settings)
    if all(sys_id for sys_id, _ in pairs):
        ids = ",".join(str(sys_id) for sys_id, _ in pairs)
        return f"{DEFINITION_FIELD}IN{ids}"
    # An alternative to the one condition before it: `a^b^ORc` is `a AND (b OR c)`, so the window
    # in front of the scope still holds (probed on the demonstration instance, 2026-11-10).
    terms = [
        f"{DEFINITION_FIELD}={sys_id}" if sys_id else f"{DEFINITION_FIELD}.name={name}"
        for sys_id, name in pairs
    ]
    return "^OR".join(terms)


def unexpected_definitions(
    records: Iterable[Mapping[str, Any]], settings: Settings | None = None
) -> list[str]:
    """The definitions in an answer that are none of the two, when both are known by id.

    Empty when the answer is what was asked for - or when the ids are not both known, because a
    definition asked for by name cannot be recognised by its id.
    """
    if not all_ids_known(settings):
        return []
    wanted = set(known_ids(settings))
    found: set[str] = set()
    for record in records:
        value = source_value(record.get(DEFINITION_FIELD))
        if value in (None, ""):
            continue
        if str(value) not in wanted:
            found.add(str(value))
    return sorted(found)


__all__ = [
    "DEFINITION_FIELD",
    "all_ids_known",
    "definitions",
    "known_ids",
    "task_sla_scope",
    "unexpected_definitions",
]
