"""The evidence payload on a correlation link.

One link, many signals. A WhatsApp message and a change may be connected by
an explicit change number *and* an explicit ``sys_id`` *and* the conversation
they sit in - three reasons to believe one relationship, not three
relationships. Writing a row per signal would inflate every analytic that
counts operational events, which is exactly the double-counting the project
forbids, so signals accumulate inside one JSONB payload.

Two properties make a rebuild safe:

**Deterministic identity.** A signal is identified by what it means - owner,
algorithm version, kind, which occurrence produced it, and the token that
justified it. No wall-clock timestamp takes part, so recomputing the same
conclusion produces byte-identical JSON rather than an endlessly growing list.

**Ownership.** Phase 09 replaces only signals it wrote. A manual review
decision, or a signal a later phase adds, survives a recompute untouched -
being rebuildable must not mean being destructive.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.services.whatsapp_correlation.types import (
    CORRELATION_VERSION,
    EVIDENCE_OWNER,
    EVIDENCE_SCHEMA_VERSION,
)

SCHEMA_KEY = "schema_version"
SIGNALS_KEY = "signals"


@dataclass(frozen=True)
class EvidenceSignal:
    """One reason to believe a message refers to a source record."""

    kind: str
    source_import_id: int
    source_message_index: int
    #: The token that justified the signal, or the conversation key for a
    #: context signal. Never message text - an export is customer
    #: conversation, and evidence is read in dashboards and tickets.
    value: str
    owner: str = EVIDENCE_OWNER
    algorithm_version: str = CORRELATION_VERSION

    def to_json(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "algorithm_version": self.algorithm_version,
            "kind": self.kind,
            "source_import_id": self.source_import_id,
            "source_message_index": self.source_message_index,
            "value": self.value,
        }


def _sort_key(entry: dict[str, Any]) -> tuple[str, str, str, str, str, str, str]:
    """Total order over signals of any shape.

    The named fields come first so the payload reads sensibly, and the
    serialised form breaks any remaining tie so that two runs cannot disagree
    about the order of signals this phase does not own.
    """
    return (
        str(entry.get("owner", "")),
        str(entry.get("algorithm_version", "")),
        str(entry.get("kind", "")),
        f"{entry.get('source_import_id', 0):020}"
        if isinstance(entry.get("source_import_id"), int)
        else str(entry.get("source_import_id", "")),
        f"{entry.get('source_message_index', 0):020}"
        if isinstance(entry.get("source_message_index"), int)
        else str(entry.get("source_message_index", "")),
        str(entry.get("value", "")),
        json.dumps(entry, sort_keys=True, ensure_ascii=False),
    )


def _canonicalise(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate and order a signal list deterministically."""
    unique: dict[str, dict[str, Any]] = {}
    for entry in entries:
        unique.setdefault(json.dumps(entry, sort_keys=True, ensure_ascii=False), entry)
    return sorted(unique.values(), key=_sort_key)


def existing_signals(evidence: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Signal entries already present, ignoring anything malformed."""
    if not evidence:
        return []
    raw = evidence.get(SIGNALS_KEY)
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]


def build_evidence(signals: list[EvidenceSignal]) -> dict[str, Any]:
    """A fresh payload holding exactly these signals."""
    return {
        SCHEMA_KEY: EVIDENCE_SCHEMA_VERSION,
        SIGNALS_KEY: _canonicalise([signal.to_json() for signal in signals]),
    }


@dataclass(frozen=True)
class MergeResult:
    payload: dict[str, Any]
    added: int
    removed: int

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def replace_owned_signals(
    existing: dict[str, Any] | None,
    new_signals: list[EvidenceSignal],
    *,
    owner: str = EVIDENCE_OWNER,
) -> MergeResult:
    """Swap this owner's signals for a freshly computed set.

    Everything else is carried through verbatim: signals belonging to another
    owner, and any top-level key this phase does not define. A rebuild that
    blindly overwrote the whole JSONB would quietly destroy work it never
    produced.
    """
    previous = existing_signals(existing)
    kept = [entry for entry in previous if entry.get("owner") != owner]
    owned_before = {
        json.dumps(entry, sort_keys=True, ensure_ascii=False)
        for entry in previous
        if entry.get("owner") == owner
    }
    owned_now = {
        json.dumps(signal.to_json(), sort_keys=True, ensure_ascii=False) for signal in new_signals
    }

    payload: dict[str, Any] = {
        key: value
        for key, value in (existing or {}).items()
        if key not in (SCHEMA_KEY, SIGNALS_KEY)
    }
    payload[SCHEMA_KEY] = EVIDENCE_SCHEMA_VERSION
    payload[SIGNALS_KEY] = _canonicalise(kept + [signal.to_json() for signal in new_signals])
    return MergeResult(
        payload=payload,
        added=len(owned_now - owned_before),
        removed=len(owned_before - owned_now),
    )


def has_evidence(payload: dict[str, Any]) -> bool:
    """Whether anything is left worth keeping a link for.

    A payload carrying only its schema marker is empty; one carrying a
    foreign top-level key is not, because something else put it there.
    """
    if payload.get(SIGNALS_KEY):
        return True
    return any(key not in (SCHEMA_KEY, SIGNALS_KEY) for key in payload)


__all__ = [
    "SCHEMA_KEY",
    "SIGNALS_KEY",
    "EvidenceSignal",
    "MergeResult",
    "build_evidence",
    "existing_signals",
    "has_evidence",
    "replace_owned_signals",
]
