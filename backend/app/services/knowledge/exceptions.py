"""Failures a knowledge import can have.

One class, because there is one outcome: the pack is not importable and nothing
was written. Distinguishing "malformed manifest" from "missing file" in the type
would suggest a caller might handle them differently, and no caller should - both
mean somebody has to fix the pack.

Messages name the document key or the manifest field at fault. They never
include an absolute path: an operator error surfaces in a log or a terminal, and
the directory layout of the machine that ran the import is nobody else's
business.
"""

from __future__ import annotations


class KnowledgePackError(Exception):
    """The pack could not be read, validated, or imported."""


__all__ = ["KnowledgePackError"]
