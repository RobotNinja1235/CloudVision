"""The first answer to an Urgent ticket: one journal read, processed in memory.

**What can and cannot be had.** The first response of *every* ticket would need the earliest
customer-visible entry per ticket. The Table API cannot give that in one request: ``limit=1`` is one
row, not one per ticket, and an Aggregate ``MIN`` returns a moment and neither the author nor the
entry. The journal is far too large to keep locally. So the decision (written in the registry) is:

* the instance's own ``incident.u_first_response_at`` still wins, wherever the mirror has it;
* for **Urgent tickets still without an answer** this plan reads their journal **once per round**,
  in one request that names them, finds the earliest entry written by a person other than the
  caller, keeps only that result (``incident_first_responses``) and forgets the entries;
* nothing is said about any other ticket: a ticket without ``u_first_response_at`` that is not
  Urgent has no first-response measurement, and the chart says how many it measured out of how many.

**What counts as an answer.** The earliest ``comments`` entry (the customer-visible journal -
never a work note) of the ticket that was written *after the ticket opened*, by someone who is
**not the caller** and not one of the registry's automation authors. The caller's own user name
arrives with the incident read (``caller_id.user_name``, dot-walked - there is no ``sys_user``
mirror); a ticket whose caller's user name has not arrived yet is left out (``pending_caller``)
rather than decided on a guess: without it the customer's own comment cannot be told from an
answer. A ticket with no caller has nobody to exclude.

**Coverage.** A ticket's journal is read whole **once** - the first time it is asked about, or when
what was stored for it cannot be vouched for (another rule, no evidence) - so an answer found is the
first answer there is (``coverage = covered``). A ticket with none yet is recorded as *looked at,
nobody has answered* (a NULL time, and when), and asked about again next round - but only for what
was written **since that look**: the owner's rule is that every table is read for what changed on
ServiceNow's clock in the last hour and the overlap (2026-11-03). Everything before the look was
already seen and was not an answer, so the entries of the window are all that can be one. There
is no cursor and no baseline: the cohort comes from the mirror, and each ticket's own
``checked_at`` is its position.

**One request, two branches** (``^NQ``, each branch with its own whole condition), and no list of
every ticket there is (the owner's rule, 2026-11-06):

.. code-block:: text

    window   scope ^ sys_created_on >= <the oldest look - overlap> ^ sys_created_on <= T
    whole    scope ^ element_id IN <only the tickets never read whole>

The *window* branch names no ticket: it is the journal's own clock, every comment written since
the oldest look, whichever ticket it belongs to, and the plan keeps the ones that belong to the
cohort. The *whole* branch is the only place ids are written, and only for tickets that have not
had their first whole read (new to the cohort, or whose last look is older than the window may
reach - ``window_max_hours``), up to the registry's ``cohort_max_ids`` - the rest wait for the
next round and are never split into a second request. When no ticket is new the query is the
window alone; when every ticket is new it is the ids alone. An answer that may be cut off blocks
the plan (nothing is written); so does one without the keys that were asked for. A failure is
not repeated.

**The journal's clock is ``sys_created_on``, because it has no other.** ``sys_journal_field`` holds
``sys_id``, ``element``, ``element_id``, ``name``, ``value``, ``sys_created_by`` and
``sys_created_on``; its entries are written once and never edited, so there is no
``sys_updated_on``. A condition on a column a table does not have is not an error on the instance:
it is *ignored*, and the request returns the whole journal of every incident, every hour
(measured on the demonstration instance, 2026-11-07: ``sys_updated_on>=2099-01-01`` returned all 58
entries, ``sys_created_on>=2099-01-01`` none). From 2026-11-06 until the fix of 2026-11-07 the
window was written on ``sys_updated_on`` and was never applied.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import not_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.record_facts import IncidentFirstResponse
from app.models.servicenow import Incident
from app.models.sync import SyncRun
from app.services.record_facts.first_response_evidence import COVERED, trusted
from app.services.record_facts.source import in_clause
from app.services.servicenow import vocabulary
from app.services.servicenow.conversion import (
    format_servicenow_timestamp,
    parse_servicenow_datetime,
)
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.registry import SourceDef, get_registry
from app.services.sync import quiet
from app.services.sync.cursor import source_value
from app.services.sync.feeds import (
    GLOBAL_FAILURES,
    RoundContext,
    global_failure,
    table_failure,
)
from app.services.sync.plan_support import (
    CAPABILITY_MISSING,
    DISABLED,
    SLOT_CLAIMED,
    STATUS_SKIPPED,
    CapabilityMissing,
    CutOff,
    PlanTableResult,
    close_run,
    finish_in_session,
    open_run,
    refuse_incomplete,
)
from app.services.sync.quiet import QUIET_DEPENDENT
from app.services.sync.results import STATUS_FAILED, STATUS_SUCCEEDED

logger = get_logger(__name__)

SOURCE_KEY = "first_response"
RUN_TYPE = "first_response_sync"
COHORT = "urgent_incidents"

#: What each row of the answer must carry.
REQUIRED_KEYS: tuple[str, ...] = ("sys_id", "element_id", "sys_created_on", "sys_created_by")

#: The one clock a journal entry has (it is never edited, so there is no ``sys_updated_on``).
JOURNAL_CLOCK = "sys_created_on"

_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class CohortTicket:
    sys_id: str
    opened_at: datetime | None
    #: Lower-cased user name of the caller; None when the ticket has no caller.
    caller: str | None
    #: When the journal was last read whole-and-trusted for this ticket, with nobody having answered
    #: yet: what happened before it was seen and is not asked for again. None: the whole journal is
    #: owed (never read, or what was stored cannot be vouched for).
    checked_through: datetime | None = None
    #: The ticket's own ``sys_updated_on`` as the incident mirror holds it. A customer-visible
    #: comment is a field of the ticket, so adding one moves this: it is how the plan knows, without
    #: asking the journal, that nothing new was written to a ticket since its look.
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Answer:
    moment: datetime
    author: str | None
    entry_id: str


def select_cohort(
    session: Session,
    *,
    now: datetime,
    lookback_days: int,
    limit: int,
    window_max: timedelta | None = None,
) -> tuple[list[CohortTicket], dict[str, int]]:
    """The Urgent tickets that owe a read, and what was left out.

    Who owes one: a ticket the journal was never read for, one it was read for and nobody had
    answered (asked again every round), and one whose stored answer is not trusted - it predates
    the evidence that says what it rests on, or it was made under another rule - which is read
    again so that it is replaced by a result that can be counted. A ticket the instance has
    already answered (``u_first_response_at``), or that holds a trusted answer, is not in it.

    **Fairly.** The ``limit`` is on the tickets that need a *whole* read - their ids are written
    into the request, so they are what it can name. A ticket whose last look is recent enough for
    the window branch to reach (``window_max``) is read for what is new by the journal's own
    clock and costs nothing in the request's address, however many there are. When more tickets
    need a whole read than ``limit``, the ones looked at least recently go first (never-looked-at
    before all), and among equals the newest. Newest-first alone would name the same tickets
    every hour for as long as they stayed unanswered, and the rest would wait for ever. Left out,
    and counted: tickets whose caller's user name has not arrived (``pending_caller``) and
    tickets beyond the limit (``deferred``).
    """
    urgent = vocabulary.urgent_impact_values()
    counts = {"pending_caller": 0, "deferred": 0}
    if not urgent:
        return [], counts
    caller_name = Incident.attributes["caller_user_name"].astext
    cached = aliased(IncidentFirstResponse)
    candidates = (
        session.execute(
            select(
                Incident.sys_id,
                Incident.opened_at,
                Incident.caller_id,
                caller_name,
                # A look that can be vouched for is a position: only what came after it is owed.
                trusted(cached).label("vouched"),
                cached.checked_at,
                Incident.sys_updated_on,
            )
            .select_from(Incident)
            .outerjoin(cached, cached.incident_sys_id == Incident.sys_id)
            .where(
                Incident.impact.in_(urgent),
                Incident.opened_at >= now - timedelta(days=lookback_days),
                Incident.u_first_response_at.is_(None),
                or_(
                    cached.incident_sys_id.is_(None),
                    cached.first_response_at.is_(None),
                    not_(trusted(cached)),
                ),
            )
            .order_by(
                cached.checked_at.asc().nulls_first(),
                Incident.opened_at.desc(),
                Incident.sys_id,
            )
        )
        .tuples()
        .all()
    )
    cohort: list[CohortTicket] = []
    for sys_id, opened_at, caller_id, user_name, vouched, checked_at, updated_at in candidates:
        if not _ID.match(str(sys_id)):
            continue
        name = (user_name or "").strip().lower() or None
        if caller_id and name is None:
            counts["pending_caller"] += 1
            continue
        looked = checked_at if vouched and checked_at is not None else None
        if looked is not None and window_max is not None and now - looked > window_max:
            # Further back than the window may reach: what was written since is not all in it, so
            # this ticket needs its journal read whole again, like one never read.
            looked = None
        cohort.append(
            CohortTicket(
                sys_id=str(sys_id),
                opened_at=opened_at,
                caller=name,
                checked_through=looked,
                updated_at=updated_at,
            )
        )
    whole = [ticket for ticket in cohort if ticket.checked_through is None]
    if len(whole) > limit:
        counts["deferred"] = len(whole) - limit
        left_out = {ticket.sys_id for ticket in whole[limit:]}
        cohort = [ticket for ticket in cohort if ticket.sys_id not in left_out]
    return cohort, counts


_ORDER = ("ORDERBYsys_created_on", "ORDERBYsys_id")


def _branch(
    source: SourceDef,
    ids: Sequence[str] | None = None,
    *,
    lower: datetime | None = None,
    upper: datetime | None = None,
) -> list[str]:
    """The conditions of one branch: the registry's scope and EITHER the tickets (read whole) OR
    a window - its two ends on the journal row's own ``sys_created_on`` (the only clock the
    journal has: see the module docstring), naming no ticket."""
    scope = list(source.plan("scope", []))
    if ids is not None:
        return [*scope, in_clause("element_id", ids)]
    if lower is None or upper is None:  # pragma: no cover - a caller error
        raise ValueError("a window branch needs both of its ends")
    return [
        *scope,
        f"{JOURNAL_CLOCK}>={format_servicenow_timestamp(lower)}",
        f"{JOURNAL_CLOCK}<={format_servicenow_timestamp(upper)}",
    ]


def build_query(source: SourceDef, ids: Sequence[str]) -> str:
    """The whole journal of these tickets: one branch, no window."""
    return "^".join([*_branch(source, ids), *_ORDER])


def build_cohort_query(
    source: SourceDef,
    cohort: Sequence[CohortTicket],
    *,
    overlap: timedelta,
    window_to: datetime,
) -> tuple[str, datetime | None]:
    """The one query for the cohort, and the floor of its window (None when it has none).

    The tickets whose journal was read whole before are read for what was written since their oldest
    look, less the overlap, up to the round's moment - by the journal's own clock, naming no ticket;
    the tickets never read whole are read whole, by their ids. Each branch repeats the registry's
    scope (a condition on one branch of a ``^NQ`` union does not narrow the others). With no ticket
    of the first kind this is :func:`build_query`.
    """
    known = [ticket for ticket in cohort if ticket.checked_through is not None]
    pending = [ticket for ticket in cohort if ticket.checked_through is None]
    if not known:
        return build_query(source, [ticket.sys_id for ticket in pending]), None
    floor = min(ticket.checked_through for ticket in known if ticket.checked_through) - overlap
    floor = min(floor, window_to)  # a look dated after the round's moment is not a window's floor
    branches = ["^".join(_branch(source, lower=floor, upper=window_to))]
    if pending:
        branches.append("^".join(_branch(source, [ticket.sys_id for ticket in pending])))
    return "^NQ".join(branches) + "^" + "^".join(_ORDER), floor


def validate_shape(records: Sequence[Mapping[str, Any]]) -> None:
    for record in records:
        missing = [key for key in REQUIRED_KEYS if key not in record]
        if missing:
            raise CapabilityMissing(
                f"sys_journal_field: the answer lacks {', '.join(missing)}; nothing was written"
            )


def _text(payload: Any) -> str | None:
    value = source_value(payload)
    if value is None or str(value) == "":
        return None
    return str(value)


def first_answers(
    cohort: Sequence[CohortTicket],
    records: Sequence[Mapping[str, Any]],
    *,
    excluded_authors: frozenset[str],
) -> dict[str, Answer]:
    """For each ticket, the earliest entry that is a person other than the caller answering."""
    by_ticket = {ticket.sys_id: ticket for ticket in cohort}
    entries: dict[str, list[tuple[datetime, str, str]]] = defaultdict(list)
    for record in records:
        ticket = _text(record.get("element_id"))
        moment_text = _text(record.get("sys_created_on"))
        entry = _text(record.get("sys_id"))
        if ticket not in by_ticket or moment_text is None or entry is None:
            continue
        moment = parse_servicenow_datetime(moment_text)
        if moment is None:
            continue
        author = (_text(record.get("sys_created_by")) or "").strip()
        entries[ticket].append((moment, entry, author))

    found: dict[str, Answer] = {}
    for ticket_id, rows in entries.items():
        ticket = by_ticket[ticket_id]
        for moment, entry, author in sorted(rows, key=lambda item: (item[0], item[1])):
            if not author:
                continue  # an entry with no author cannot be told from the caller's
            # Compared without regard to case; stored as the instance spells it.
            if ticket.caller is not None and author.lower() == ticket.caller:
                continue
            if author.lower() in excluded_authors:
                continue
            if ticket.opened_at is not None and moment < ticket.opened_at:
                continue  # before the ticket opened: not an answer to it
            found[ticket_id] = Answer(moment=moment, author=author, entry_id=entry)
            break
    return found


def result_row(
    ticket_id: str,
    answer: Answer | None,
    *,
    checked_at: datetime,
    source: SourceDef,
) -> dict[str, Any]:
    """What is kept of one ticket's journal read: the answer found, or that nobody has answered."""
    return {
        "incident_sys_id": ticket_id,
        "first_response_at": answer.moment if answer else None,
        "responder": answer.author if answer else None,
        "checked_at": checked_at,
        "source_journal_id": answer.entry_id if answer else None,
        "evidence_level": source.plan("evidence_level"),
        "rule_version": source.plan("rule_version"),
        "coverage": COVERED,
        "cohort": COHORT,
    }


def upsert_results(session: Session, rows: Sequence[dict[str, Any]]) -> None:
    """Write the results in the caller's transaction (the hourly read and the general sync share
    it)."""
    if not rows:
        return
    statement = pg_insert(IncidentFirstResponse).values(list(rows))
    excluded = statement.excluded
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[IncidentFirstResponse.incident_sys_id],
            set_={
                name: excluded[name]
                for name in (
                    "first_response_at",
                    "responder",
                    "checked_at",
                    "source_journal_id",
                    "evidence_level",
                    "rule_version",
                    "coverage",
                    "cohort",
                )
            },
            # A recorded answer is never replaced by "nobody answered" - unless the recorded one
            # was made under other evidence, another rule or less coverage: that one was not
            # counted, and the read just made supersedes it, whatever it found.
            where=or_(
                IncidentFirstResponse.first_response_at.is_(None),
                excluded.first_response_at.is_not(None),
                IncidentFirstResponse.evidence_level.is_distinct_from(excluded.evidence_level),
                IncidentFirstResponse.rule_version.is_distinct_from(excluded.rule_version),
                IncidentFirstResponse.coverage.is_distinct_from(excluded.coverage),
            ),
        )
    )


def quiet_decision(
    cohort: Sequence[CohortTicket],
    *,
    overlap: timedelta,
    last_failed: bool = False,
) -> quiet.Decision:
    """Whether the journal is worth asking for this hour (see :mod:`app.services.sync.quiet`).

    The journal is the one dependent for which the parent is a proof and not a hint: a comment is a
    field of its ticket, so writing one moves the ticket's own ``sys_updated_on``, and the incident
    mirror has read every ticket that moved. So the read is skipped when no ticket of the cohort was
    touched since its look and none is owed a whole read - the owner's rule: no output from the
    parent, no request, however long that lasts. ``DEPENDENT_QUIET_ENABLED=false`` asks every hour.
    """
    policy = quiet.policy_from(get_settings())
    looks: list[tuple[datetime, datetime | None]] = []
    for ticket in cohort:
        if ticket.checked_through is None:
            # A ticket owed its whole journal is always asked for.
            return quiet.Decision(False, quiet.READ_NEVER)
        looks.append((ticket.checked_through, ticket.updated_at))
    if not looks:
        return quiet.Decision(False, quiet.READ_NEVER)
    oldest = min(looked for looked, _ in looks)
    # A ticket whose own update time is unknown is taken as touched: the doubt reads.
    moved = any(updated is None or updated > looked - overlap for looked, updated in looks)
    return quiet.decide(
        policy,
        position=oldest,
        parent_moved=moved,
        has_read=True,
        last_failed=last_failed,
    )


class UrgentJournalPlan:
    """The Urgent tickets' journal: one request, the result kept, the entries forgotten."""

    table = "sys_journal_field"

    def run(self, ctx: RoundContext) -> PlanTableResult:
        outcome = PlanTableResult(self.table, window_to=ctx.window_to)
        source = get_registry().source(SOURCE_KEY)
        if not source.enabled:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = DISABLED
            return outcome

        with ctx.session_factory() as session:
            cohort, left_out = select_cohort(
                session,
                now=ctx.window_to,
                lookback_days=int(source.plan("lookback_days", 90)),
                limit=int(source.plan("cohort_max_ids", 120)),
                window_max=timedelta(hours=float(source.plan("window_max_hours", 48))),
            )
        whole = sum(1 for ticket in cohort if ticket.checked_through is None)
        outcome.detail.update(
            {
                "cohort_size": len(cohort),
                # How many are read whole (their first look) and how many only for what is new.
                "read_whole": whole,
                "read_since": len(cohort) - whole,
                **left_out,
            }
        )
        if not cohort:
            # Nothing is owed, so nothing is asked: zero requests is the cheapest request.
            return outcome

        with ctx.session_factory() as session:
            # The latest run of this plan: one that did not succeed (failed, cut off, or crashed
            # while running) is tried again at the next slot, whatever the tickets say.
            last_status = session.execute(
                select(SyncRun.status)
                .where(SyncRun.run_type == RUN_TYPE)
                .order_by(SyncRun.id.desc())
                .limit(1)
            ).scalar_one_or_none()
        decision = quiet_decision(
            cohort,
            overlap=ctx.overlap,
            last_failed=last_status is not None and last_status != STATUS_SUCCEEDED,
        )
        outcome.detail["decision"] = decision.reason
        if decision.skip:
            # No ticket of the cohort was touched since its look, so no comment was written to one
            # (a comment moves its ticket): nothing to ask. No claim is spent and no position
            # moves - the next read that is sent asks for everything since the oldest look.
            outcome.status = STATUS_SKIPPED
            outcome.blockage = QUIET_DEPENDENT
            return outcome

        claim = ctx.claim(self.table)
        if claim is not None and not claim.granted:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = SLOT_CLAIMED
            outcome.error_summary = (
                f"{self.table}: already requested in the slot starting {claim.slot.start}"
            )
            return outcome

        query, floor = build_cohort_query(
            source, cohort, overlap=ctx.overlap, window_to=ctx.window_to
        )
        outcome.run_id = open_run(
            ctx.session_factory,
            run_type=RUN_TYPE,
            table=self.table,
            # What the window of the tickets read before reaches back to; None: all read whole.
            window_from=floor,
            window_to=ctx.window_to,
            metadata={
                "plan": source.plan("plan"),
                "cohort": COHORT,
                "cohort_size": len(cohort),
                "page_limit": ctx.limit,
                "strict_single_request": True,
                "rule_version": source.plan("rule_version"),
                "query_shape": _shape(query),
            },
        )
        before = ctx.attempts(self.table)
        try:
            try:
                page = ctx.client.get_records_envelope(
                    self.table,
                    query=query,
                    fields=["sys_id", "element_id", "sys_created_on", "sys_created_by"],
                    limit=None,
                    display_value="false",
                )
            finally:
                outcome.requests = ctx.attempts(self.table) - before
            records = page.rows
            outcome.received = len(records)
            refuse_incomplete(self.table, page, ctx.limit, require_total=ctx.require_total)
            validate_shape(records)
            answers = first_answers(
                cohort,
                records,
                excluded_authors=frozenset(
                    str(item).lower() for item in source.plan("exclude_authors", [])
                ),
            )
            self._commit(ctx, outcome, source, cohort, answers)
        except GLOBAL_FAILURES as exc:
            aborted = global_failure(outcome, exc)
            self._fail(ctx, outcome, claim)
            raise aborted from exc
        except CutOff as exc:
            outcome.status = STATUS_FAILED
            outcome.blockage = exc.blockage
            outcome.error_summary = str(exc)
            self._fail(ctx, outcome, claim)
            return outcome
        except CapabilityMissing as exc:
            outcome.status = STATUS_FAILED
            outcome.blockage = CAPABILITY_MISSING
            outcome.error_summary = str(exc)
            self._fail(ctx, outcome, claim)
            return outcome
        except (ServiceNowError, ValueError, SQLAlchemyError) as exc:
            table_failure(outcome, exc)
            self._fail(ctx, outcome, claim)
            logger.error(
                "servicenow_first_response_failed",
                extra={"component": "servicenow_first_response", "error": outcome.error_summary},
            )
            return outcome

        ctx.settle(self.table, claim, ok=True, run_id=outcome.run_id)
        logger.info(
            "servicenow_first_response_completed",
            extra={
                "component": "servicenow_first_response",
                "run_id": outcome.run_id,
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                **{key: value for key, value in outcome.detail.items() if isinstance(value, int)},
            },
        )
        return outcome

    # -- persistence -------------------------------------------------------------

    def _fail(self, ctx: RoundContext, outcome: PlanTableResult, claim: Any) -> None:
        close_run(
            ctx.session_factory,
            outcome.run_id or 0,
            STATUS_FAILED,
            extra={
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "blockage": outcome.blockage,
                **outcome.detail,
            },
            error_summary=outcome.error_summary,
            seen=outcome.received,
        )
        ctx.settle(self.table, claim, ok=False, run_id=outcome.run_id)

    def _commit(
        self,
        ctx: RoundContext,
        outcome: PlanTableResult,
        source: SourceDef,
        cohort: Sequence[CohortTicket],
        answers: Mapping[str, Answer],
    ) -> None:
        """The result of every ticket asked about, and the run record, in one transaction."""
        checked_at = ctx.clock()
        rows = [
            result_row(
                ticket.sys_id, answers.get(ticket.sys_id), checked_at=checked_at, source=source
            )
            for ticket in cohort
        ]
        with ctx.session_factory() as session, session.begin():
            upsert_results(session, rows)
            answered = len(answers)
            outcome.written = len(rows)
            outcome.detail.update({"answered": answered, "unanswered": len(rows) - answered})
            run = session.execute(select(SyncRun).where(SyncRun.id == outcome.run_id)).scalar_one()
            finish_in_session(
                run,
                STATUS_SUCCEEDED,
                extra={
                    "http_requests": outcome.requests,
                    "records_received": outcome.received,
                    "blockage": None,
                    **outcome.detail,
                },
                seen=outcome.received,
                inserted=len(rows),
            )


def _shape(query: str) -> str:
    from app.services.servicenow.client import query_shape

    return query_shape(query) or ""


__all__ = [
    "COHORT",
    "JOURNAL_CLOCK",
    "REQUIRED_KEYS",
    "RUN_TYPE",
    "SOURCE_KEY",
    "Answer",
    "CohortTicket",
    "UrgentJournalPlan",
    "build_cohort_query",
    "build_query",
    "first_answers",
    "result_row",
    "select_cohort",
    "upsert_results",
    "validate_shape",
]
