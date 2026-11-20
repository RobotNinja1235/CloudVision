"""Exact ServiceNow references, extracted before anything expensive happens.

A question that names ``CHG0012345`` has already told us which record it means.
Sending that to a planner model, or resolving it by vector similarity, replaces
a certainty with a guess - and similarity is very good at finding a *different*
change that reads almost the same. So exact identifiers are pulled out first,
resolved against the mirror, and used as filters.

Two forms are recognised:

* **record numbers** - ``CHG0012345``, ``INC0009876`` and the other supported
  prefixes;
* **sys_ids** - 32 hex characters, including the common case of a ServiceNow
  URL pasted into chat, where the id is a query parameter rather than a word.

Both are resolved **locally**, against CloudVision's own mirror. An identifier
that looks right but names nothing is not a record, and inventing one would be
the assistant's worst failure mode.

This is not Phase 09 correlation and must not become it. Phase 09 owns
extracting references from WhatsApp text under a versioned, deterministic
contract that this module does not touch, share code with, or influence. The
resemblance is superficial: this reads one question the user just typed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
)
from app.services.assistant.plans import RecordRef

# Phase 10 already maps table names to mirror models. Reused rather than
# rebuilt: two mappings that must agree are one mapping too many.
from app.services.search.sources import SERVICENOW_MODELS
from app.services.servicenow.visibility import request_state_is_visible

#: Record-number prefixes and the table each belongs to. ServiceNow's defaults,
#: kept in one place because a company instance can differ - Phase 25 validates
#: them against the real instance rather than trusting this.
NUMBER_PREFIXES: dict[str, str] = {
    "CHG": CHANGE_TABLE,
    "INC": INCIDENT_TABLE,
    "PRB": PROBLEM_TABLE,
    "RITM": REQUEST_ITEM_TABLE,
}

#: Longest prefix first, so ``RITM`` is not read as ``RI`` + digits.
_NUMBER_PATTERN = re.compile(
    r"\b(" + "|".join(sorted(NUMBER_PREFIXES, key=len, reverse=True)) + r")(\d{4,})\b",
    re.IGNORECASE,
)

#: A sys_id is 32 hex characters. The lookarounds keep it from matching the
#: middle of a longer token, while still finding one inside a pasted URL such
#: as ``.../change_request.do?sys_id=abc...`` where the neighbours are
#: punctuation rather than spaces.
_SYS_ID_PATTERN = re.compile(r"(?<![0-9a-zA-Z])([0-9a-f]{32})(?![0-9a-zA-Z])", re.IGNORECASE)


@dataclass(frozen=True)
class ExtractedIdentifiers:
    """What the question named, before any of it was checked against the mirror."""

    numbers: tuple[tuple[str, str], ...] = ()
    sys_ids: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not self.numbers and not self.sys_ids


def extract(question: str) -> ExtractedIdentifiers:
    """Find candidate references. Pure text work - no database, no model."""
    numbers: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in _NUMBER_PATTERN.finditer(question):
        prefix = match.group(1).upper()
        number = f"{prefix}{match.group(2)}"
        if number not in seen:
            seen.add(number)
            numbers.append((NUMBER_PREFIXES[prefix], number))

    sys_ids: list[str] = []
    for match in _SYS_ID_PATTERN.finditer(question):
        candidate = match.group(1).lower()
        if candidate not in sys_ids:
            sys_ids.append(candidate)

    return ExtractedIdentifiers(numbers=tuple(numbers), sys_ids=tuple(sys_ids))


def resolve(session: Session, extracted: ExtractedIdentifiers) -> tuple[RecordRef, ...]:
    """Keep only the references that name a record CloudVision actually holds.

    A number with the right shape and no matching row is dropped rather than
    passed along. The assistant can say it found nothing; it must not describe
    a record that does not exist because the identifier parsed cleanly.

    A sys_id carries no table, so every mirror is asked. That is four indexed
    primary-key lookups, and it happens once per turn.
    """
    resolved: list[RecordRef] = []

    for table, number in extracted.numbers:
        model = SERVICENOW_MODELS[table]
        row = session.execute(
            select(model.sys_id).where(model.number == number)
        ).scalar_one_or_none()
        if row is not None and not _is_hidden(session, table, row):
            resolved.append(RecordRef(table=table, number=number, sys_id=row))

    for sys_id in extracted.sys_ids:
        for table, model in SERVICENOW_MODELS.items():
            row = session.execute(
                select(model.number).where(model.sys_id == sys_id)
            ).scalar_one_or_none()
            if row is not None or session.get(model, sys_id) is not None:
                if not _is_hidden(session, table, sys_id):
                    resolved.append(RecordRef(table=table, number=row, sys_id=sys_id))
                break

    return tuple(_deduplicate(resolved))


def _is_hidden(session: Session, table: str, sys_id: str) -> bool:
    """Whether the record is a request in a state shown nowhere (Closed Incomplete, On Hold).

    A hidden request is not held, as far as an answer is concerned: naming it outright must not
    make it a subject, an exact record, or a thing the assistant can describe. The mirror's current
    state decides - the same rule the lists, counts and dialogs apply.
    """
    if table != REQUEST_ITEM_TABLE:
        return False
    state = session.execute(
        select(SERVICENOW_MODELS[table].state).where(SERVICENOW_MODELS[table].sys_id == sys_id)
    ).scalar_one_or_none()
    return not request_state_is_visible(state)


def _deduplicate(refs: list[RecordRef]) -> list[RecordRef]:
    """One reference per record, however many ways the question named it."""
    seen: set[tuple[str, str | None]] = set()
    unique: list[RecordRef] = []
    for ref in refs:
        key = (ref.table, ref.sys_id)
        if key not in seen:
            seen.add(key)
            unique.append(ref)
    return unique


__all__ = ["NUMBER_PREFIXES", "ExtractedIdentifiers", "extract", "resolve"]
