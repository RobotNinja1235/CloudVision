"""Extracting record-like tokens from message text.

Extraction is deliberately generous and resolution deliberately strict. A
regex match is never evidence of anything: the only authority for "this is a
ServiceNow record" is an exact match against a local mirror row. So this
module produces *candidates*, and getting a candidate wrong costs one failed
lookup rather than one wrong correlation.

Nothing here hard-codes ``CHG`` / ``INC`` / ``PRB`` / ``RITM``. A production
instance can use different prefixes, and a prefix allow-list would silently
stop correlating the moment it did.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.whatsapp_correlation.types import SYS_ID_LENGTH

#: Runs of ASCII letters and digits. Record numbers and ``sys_id`` values are
#: both plain ASCII alphanumerics, so anything else is not a candidate.
_TOKEN = re.compile(r"[A-Za-z0-9]+")

_HEX = re.compile(r"\A[0-9a-f]+\Z")

#: Shortest and longest token worth a lookup. Below the floor almost every
#: word with a digit in it qualifies; above the ceiling nothing is a record
#: number. Neither bound is a semantic claim - both only bound the work.
MIN_NUMBER_LENGTH = 6
MAX_NUMBER_LENGTH = 40


@dataclass(frozen=True)
class Candidates:
    """Distinct tokens worth resolving, already normalised for lookup.

    Order is the order of first appearance, so a run's behaviour does not
    depend on set iteration order.
    """

    numbers: tuple[str, ...] = ()
    sys_ids: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.numbers or self.sys_ids)


def _is_boundary(character: str | None) -> bool:
    """Whether a neighbouring character ends a token.

    Unicode-aware on purpose. ``str.isalnum()`` is true for Hebrew letters, so
    ``שדרוגCHG0012345`` with no separator is *not* treated as a reference,
    while the ordinary Hebrew sentence ``שדרוג CHG0012345 הסתיים`` is. Being
    conservative here costs an occasional missed reference; being permissive
    would invent them.
    """
    if character is None:
        return True
    return not (character.isalnum() or character == "_")


def _has_letter_and_digit(token: str) -> bool:
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def extract_candidates(body: str) -> Candidates:
    """Pull record-number and ``sys_id`` candidates out of one message body.

    A token of exactly 32 hexadecimal characters is treated as a ``sys_id``
    candidate and *only* that: no ServiceNow record number has that shape,
    and trying it as a number would add a guaranteed miss to the unresolved
    count for every copied URL.
    """
    numbers: dict[str, None] = {}
    sys_ids: dict[str, None] = {}

    for match in _TOKEN.finditer(body):
        start, end = match.span()
        before = body[start - 1] if start > 0 else None
        after = body[end] if end < len(body) else None
        if not (_is_boundary(before) and _is_boundary(after)):
            continue

        token = match.group()
        lowered = token.lower()
        if len(token) == SYS_ID_LENGTH and _HEX.match(lowered):
            sys_ids.setdefault(lowered, None)
            continue

        if not MIN_NUMBER_LENGTH <= len(token) <= MAX_NUMBER_LENGTH:
            continue
        if not _has_letter_and_digit(token):
            continue
        # Case-insensitive exact matching: the token is uppercased here and
        # compared against `upper(number)` in the resolver.
        numbers.setdefault(token.upper(), None)

    return Candidates(numbers=tuple(numbers), sys_ids=tuple(sys_ids))


def merge(*groups: Candidates) -> Candidates:
    """Union several candidate sets, preserving first-appearance order."""
    numbers: dict[str, None] = {}
    sys_ids: dict[str, None] = {}
    for group in groups:
        for number in group.numbers:
            numbers.setdefault(number, None)
        for sys_id in group.sys_ids:
            sys_ids.setdefault(sys_id, None)
    return Candidates(numbers=tuple(numbers), sys_ids=tuple(sys_ids))


__all__ = [
    "MAX_NUMBER_LENGTH",
    "MIN_NUMBER_LENGTH",
    "Candidates",
    "extract_candidates",
    "merge",
]
