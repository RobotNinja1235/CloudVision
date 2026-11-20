"""Which journal-derived first answers may be counted as one.

``incident_first_responses`` holds the result of reading an Urgent ticket's journal: the moment of
the first entry by somebody other than the caller, and what that rests on - the evidence level, the
rule version and the coverage the read had. A row without them (written before they were kept), or
under another rule, or from a read that did not cover the whole journal, is a *candidate*: it may
be right, nothing says so, and it is not counted as a first answer. The ticket is read again
instead (see :func:`app.services.sync.first_response_plan.select_cohort`), and until it is, it is
"not measured" - never a zero and never a quiet pass.

The instance's own ``u_first_response_at`` is a different source and is not judged here, and neither
is the end of the first SLA cycle (``incident_sla_responses``, the company's source): it is the
first answer by definition, judged only by how soon after the ticket's opening its cycle began
(:data:`app.models.record_facts.SLA_FIRST_CYCLE_MAX_LAG`).

**What a ticket's history can say** (:func:`history_state`). "Nobody answered" and "I did not see
whether anybody answered" are different statements, and so are "the first answer" and "the earliest
answer I happened to see":

``known_first_response``
    The instance recorded it, or the journal was read whole and the first entry is that.
``no_response_with_complete_coverage``
    The journal was read whole under the current rule and has no answer: the ticket is unanswered.
``earliest_observed_only``
    An answer was seen, but the read did not cover the whole history (a partial read, an older
    rule): an earlier one may exist. It is a time to look at, not the first answer.
``unknown_history``
    Nothing is known: the journal was never read for this ticket, or what was stored cannot be
    vouched for. Never a zero, never "unanswered".
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, case

from app.models.record_facts import IncidentFirstResponse
from app.services.servicenow.registry import get_registry

#: The coverage a read had when it saw the whole journal of the ticket.
COVERED = "covered"

KNOWN_FIRST_RESPONSE = "known_first_response"
NO_RESPONSE_WITH_COMPLETE_COVERAGE = "no_response_with_complete_coverage"
EARLIEST_OBSERVED_ONLY = "earliest_observed_only"
UNKNOWN_HISTORY = "unknown_history"

HISTORY_STATES: tuple[str, ...] = (
    KNOWN_FIRST_RESPONSE,
    NO_RESPONSE_WITH_COMPLETE_COVERAGE,
    EARLIEST_OBSERVED_ONLY,
    UNKNOWN_HISTORY,
)


def verified_columns() -> dict[str, str]:
    """What a result carries when it can be counted: the plan's evidence, rule and full coverage.

    The one definition of it, so the read that writes a result and the questions that decide
    whether to count one cannot drift apart.
    """
    plan = get_registry().source("first_response")
    return {
        "evidence_level": str(plan.plan("evidence_level")),
        "rule_version": str(plan.plan("rule_version")),
        "coverage": COVERED,
    }


def trusted(table: Any = IncidentFirstResponse) -> Any:
    """SQL: the stored result was made under the plan's current rule and evidence, fully covered.

    ``table`` is the model (or an alias of it) the result is read from.
    """
    wanted = verified_columns()
    # `IS NOT DISTINCT FROM`, not `=`: a row written before the evidence was kept has NULLs, and
    # `NULL = 'x'` is not false but unknown - which `NOT` leaves unknown, and a filter drops. The
    # answer must be a plain yes or no for both the ticket to read again and the answer to count.
    return and_(
        *(getattr(table, column).is_not_distinct_from(value) for column, value in wanted.items())
    )


def history_state(
    instance_recorded: Any, table: Any = IncidentFirstResponse, sla_known: Any = None
) -> Any:
    """SQL: which of the four statements the stored facts of a ticket can make.

    ``instance_recorded`` is the ticket's own ``u_first_response_at`` column; ``table`` the model
    (or an alias) of ``incident_first_responses`` outer-joined to it. ``sla_known`` is, where the
    first answer is read from the ticket's SLA, the condition that the stored SLA cycle can be
    counted: the end of the first cycle *is* the first answer, so the history is known. Nothing
    about the absence of one is said: a cycle that has not completed is not a statement that nobody
    answered.
    """
    read = table.incident_sys_id.is_not(None)
    known_by_the_sla = [(sla_known, KNOWN_FIRST_RESPONSE)] if sla_known is not None else []
    return case(
        (instance_recorded.is_not(None), KNOWN_FIRST_RESPONSE),
        *known_by_the_sla,
        (and_(read, trusted(table), table.first_response_at.is_not(None)), KNOWN_FIRST_RESPONSE),
        (and_(read, trusted(table)), NO_RESPONSE_WITH_COMPLETE_COVERAGE),
        (and_(read, table.first_response_at.is_not(None)), EARLIEST_OBSERVED_ONLY),
        else_=UNKNOWN_HISTORY,
    )


__all__ = [
    "COVERED",
    "EARLIEST_OBSERVED_ONLY",
    "HISTORY_STATES",
    "KNOWN_FIRST_RESPONSE",
    "NO_RESPONSE_WITH_COMPLETE_COVERAGE",
    "UNKNOWN_HISTORY",
    "history_state",
    "trusted",
    "verified_columns",
]
