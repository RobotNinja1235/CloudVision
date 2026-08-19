"""Timing derivation errors."""

from __future__ import annotations


class ChangeTimingError(RuntimeError):
    """Base class for every timing derivation failure."""


class ChangeStateSemanticsError(ChangeTimingError):
    """The Implement / Closed state codes could not be resolved.

    Raised rather than defaulted. Guessing that ``-1`` means Implement on an
    instance that never said so would silently produce wrong actual-start
    timestamps on every change, and nothing downstream would look broken.
    """


__all__ = ["ChangeStateSemanticsError", "ChangeTimingError"]
