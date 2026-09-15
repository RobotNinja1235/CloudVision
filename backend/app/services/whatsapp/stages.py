"""Whether a downstream stage may be acknowledged.

The defect this module exists to remove: the monitor advanced its durable stage
whenever a call **did not raise**. That is not the same as the call having
succeeded. `DocumentIndexer` catches per-document failures and returns

    RefreshOutcome(counters=IndexCounters(failed=1))

perfectly calmly, so a publication that failed for every document still looked
exactly like one that worked, and the monitor recorded `stage = indexed`. The
export then counted as fully processed: unchanged bytes on the next cycle meant
"nothing owed", and the owed work was never retried. A silent, permanent gap in
the index, produced by a green log line.

So acknowledgement is a **judgement about the returned result**, made here, and
the rule is uniform: absence of an exception proves nothing, absence of a result
proves less, and a result carrying failures is a failure.

`reconciliation is None` is treated as a failure too, deliberately. The
automatic path must run the *reverse* pass as well as the forward one — a
forward-only refresh indexes the new projection and leaves the superseded one
retrievable, which is how a conversation from a replaced export stayed live in
the index. Requiring the reverse counters to be present is what stops a caller
quietly wiring `refresh()` back in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: The durable stages, in the order they are earned.
STAGE_IMPORT = "import"
STAGE_PROJECTION = "projection"
STAGE_PUBLICATION = "publication"

REASON_OK = "ok"
REASON_NO_RESULT = "no_result"
REASON_FAILED_DOCUMENTS = "failed_documents"
REASON_NO_REVERSE_PASS = "reverse_pass_missing"
REASON_DRY_RUN = "dry_run"
REASON_EXCEPTION = "exception"


@dataclass(frozen=True)
class StageVerdict:
    """Whether one stage may be recorded as done, and why."""

    stage: str
    acknowledged: bool
    reason: str = REASON_OK
    detail: dict[str, Any] = field(default_factory=dict)

    def as_log_fields(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "acknowledged": self.acknowledged,
            "reason": self.reason,
            **self.detail,
        }


def _counter(source: Any, name: str) -> int | None:
    value = getattr(source, name, None)
    return int(value) if isinstance(value, int) else None


def judge_projection(outcome: Any) -> StageVerdict:
    """Whether a grouping/correlation run may be recorded as published.

    A missing result is not success. A dry run is not success either: it
    computed what *would* happen and wrote nothing, so a stage advanced on one
    would claim a projection that does not exist.
    """
    if outcome is None:
        return StageVerdict(STAGE_PROJECTION, False, REASON_NO_RESULT)

    if getattr(outcome, "dry_run", False):
        return StageVerdict(STAGE_PROJECTION, False, REASON_DRY_RUN)

    detail: dict[str, Any] = {}
    for name in ("groups_created", "groups_deleted"):
        value = _counter(outcome, name)
        if value is not None:
            detail[name] = value

    # Some publishers carry an explicit status; honour it when present rather
    # than inferring success from the object existing.
    status = getattr(outcome, "status", None)
    if isinstance(status, str) and status.lower() in {"failed", "error"}:
        return StageVerdict(STAGE_PROJECTION, False, REASON_EXCEPTION, detail)

    return StageVerdict(STAGE_PROJECTION, True, REASON_OK, detail)


def judge_publication(outcome: Any) -> StageVerdict:
    """Whether a search publication may be recorded as current.

    Three ways to fail, all of which previously read as success:

    * no result at all - an indexer that returned ``None``;
    * ``counters.failed`` above zero - the non-throwing failure;
    * no reverse-pass counters - a forward-only refresh, which cannot have
      retired the projection this one supersedes.
    """
    if outcome is None:
        return StageVerdict(STAGE_PUBLICATION, False, REASON_NO_RESULT)

    if getattr(outcome, "dry_run", False):
        return StageVerdict(STAGE_PUBLICATION, False, REASON_DRY_RUN)

    counters = getattr(outcome, "counters", None)
    reconciliation = getattr(outcome, "reconciliation", None)

    detail: dict[str, Any] = {}
    if counters is not None:
        for name in ("scanned", "indexed", "replaced", "skipped_unchanged", "failed", "superseded"):
            value = _counter(counters, name)
            if value is not None:
                detail[name] = value
    if reconciliation is not None:
        retired = _counter(reconciliation, "retired")
        if retired is not None:
            detail["retired"] = retired

    failed = _counter(counters, "failed") if counters is not None else None
    if failed is None:
        # A result with no counters cannot be judged, and an unjudgeable result
        # is not an acknowledged one.
        return StageVerdict(STAGE_PUBLICATION, False, REASON_NO_RESULT, detail)
    if failed > 0:
        return StageVerdict(STAGE_PUBLICATION, False, REASON_FAILED_DOCUMENTS, detail)

    if reconciliation is None:
        return StageVerdict(STAGE_PUBLICATION, False, REASON_NO_REVERSE_PASS, detail)

    return StageVerdict(STAGE_PUBLICATION, True, REASON_OK, detail)


__all__ = [
    "REASON_DRY_RUN",
    "REASON_EXCEPTION",
    "REASON_FAILED_DOCUMENTS",
    "REASON_NO_RESULT",
    "REASON_NO_REVERSE_PASS",
    "REASON_OK",
    "STAGE_IMPORT",
    "STAGE_PROJECTION",
    "STAGE_PUBLICATION",
    "StageVerdict",
    "judge_projection",
    "judge_publication",
]
