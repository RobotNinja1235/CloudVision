"""The first answer to a ticket, from the first completed cycle of its Priority SLA.

The company has no ``incident.u_first_response_at``, and its journal cannot say who answered (the
first entry may be a bot or the customer). It has ``task_sla``: for each priority an SLA definition
(``Priority Low``, ``Priority Moderate``, ``Priority High - Iron Swords``, ``Priority Critical -
Iron Swords``) whose row **starts** when a ticket opens - or when the customer answers - and
**stops** when the support team moves the ticket on. The owner's definition of an answer is that
stop (2026-11-19).

**One value per ticket, nothing else kept.** A ticket gets a row per cycle, about four on average
(67,280 rows for 17,631 tickets in twelve months). Only the first cycle matters, so every row is
read, judged in memory and forgotten; ``incident_sla_responses`` keeps three moments per ticket.

**The rule** (:func:`fold`, a pure function of the stored cycle and one more row):

* A *cycle* is the rows that start in the same second or overlap in time. Changing a ticket's
  priority stops the old definition on the spot (not an answer) and starts the new one *from the
  opening*, so the two overlap and the answer is the end of the later one (INC0084455: ``Priority
  High`` stopped at 14:10:09, ``Priority Low`` ran from the same start to 14:15:32).
* The answer is the end of the **first** cycle: the latest stop among its rows. A row that starts
  after that end is a later cycle (the customer answered again) and is ignored.
* A row that ends before the stored cycle began is an earlier cycle: it replaces it. That only
  happens when pages come in another order than time; it makes the result independent of it.

**What the request asks for** is ``slaIN<the definitions' ids>^stage=completed``: no definition the
owner did not name, and no running SLA (a running row is re-written by the SLA engine all day and
says nothing yet). A row that completes is *updated*, so the hourly window by ``sys_updated_on``
brings it. No request names a ticket (the owner's rule), so rows of tickets already answered come
back too and are ignored here.

**The first cycle must have been seen.** The rule picks the earliest cycle *of the rows it was
given*; if the real first one was never read (a ticket opened before the first sync's window and
woken since) the answer would be a later cycle's. The readers therefore use a stored answer only
when its cycle began within a day of the ticket's opening (``FIRST_CYCLE_MAX_LAG``): otherwise the
ticket is *not measured*, never guessed.

**The demonstration reads both at once.** Its False Urgent card stands on the rows of its own
definition in ``task_sla`` (every stage: a ticket not yet answered carries its SLA all the
same), and a table is asked once a round. With the card's source on in the registry and the
four ids named (:func:`combined`) the request is therefore one: the definitions of both, no
stage condition, no quiet rule (a new SLA does not move its ticket); every row is then used
for what it is - a completed row of the four is judged into a first answer, a row of the
card's definitions is staged for the card (:func:`routes`). The company has no such card, and
its request stays the completed rows of the four.

**Known limit.** Three rows that overlap in a chain (A with B, B with C, A not with C) and arrive
in the order A, C, B put C's end out of the answer. The company's definitions give at most two
overlapping rows to a ticket (an old priority and its replacement), so it does not arise.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.record_facts import SLA_FIRST_CYCLE_MAX_LAG, IncidentSlaResponse
from app.models.servicenow import Incident
from app.models.sync import SyncRun
from app.services.servicenow.conversion import parse_servicenow_datetime
from app.services.servicenow.registry import Registry, get_registry
from app.services.sync import quiet, sla_scope
from app.services.sync.cursor import SyncCursor, source_value
from app.services.sync.feeds import (
    RUN_TYPE_FEED,
    FeedPlan,
    FeedSpec,
    RoundContext,
    staged_row,
    upsert_staged,
)
from app.services.sync.plan_support import PlanTableResult
from app.services.sync.results import STATUS_SUCCEEDED
from app.services.sync.sla_scope import DEFINITION_FIELD

#: The registry's name for this read (the table it reads is :data:`TABLE`).
SOURCE_KEY = "sla_response"
TABLE = "task_sla"
#: What a row must carry, beside the three the position is taken from.
FIELDS: tuple[str, ...] = ("task", DEFINITION_FIELD, "start_time", "end_time")
#: The ``stage`` an SLA has when its stop condition was met (a cancelled one is not an answer).
STAGE_COMPLETED = "completed"

#: How long after a ticket opened its first SLA cycle may begin and still be taken for the first.
#: Kept beside the model, where the readers can reach it without this module's imports.
FIRST_CYCLE_MAX_LAG = SLA_FIRST_CYCLE_MAX_LAG

#: What happened to one row.
OPENED = "opened"
EXTENDED = "extended"
REPEATED = "repeated"
LATER_CYCLE = "later_cycle"
REPLACED_EARLIER = "replaced_earlier"

#: Why a row was not used.
SKIP_NO_TICKET = "skipped_no_ticket"
SKIP_NO_TIME = "skipped_no_time"
SKIP_REVERSED = "skipped_reversed"

_ID = re.compile(r"^[0-9a-f]{32}$")
_CHUNK = 500


@dataclass(frozen=True)
class SlaRow:
    """One completed SLA row of a ticket, reduced to what the rule needs."""

    incident: str
    definition: str | None
    started: datetime
    ended: datetime
    updated: datetime


@dataclass(frozen=True)
class Cycle:
    """A ticket's first SLA cycle as kept: when it began, when it ended, the newest row's clock."""

    started: datetime
    ended: datetime
    updated: datetime


# --- the request ---------------------------------------------------------------------------------


def ids_given(settings: Settings | None = None) -> bool:
    """Whether the definitions are named: without them the read is not built (it would ask for
    every SLA of the instance)."""
    return bool((settings or get_settings()).first_response_sla_ids)


def scope(settings: Settings | None = None) -> str:
    """The condition that narrows ``task_sla`` to the named definitions' completed rows.

    In the combined read (:func:`combined`) it is the definitions of the first answers and of the
    False Urgent card together, every stage.
    """
    chosen = settings or get_settings()
    ids = chosen.first_response_sla_ids
    if not ids:
        raise ValueError(
            "FIRST_RESPONSE_SLA_SYS_IDS names no SLA definition: the request would ask for every "
            "SLA of the instance"
        )
    if combined(settings=chosen):
        pairs = sla_scope.definitions(chosen)
        every = list(dict.fromkeys([*ids, *(sys_id for sys_id, _ in pairs if sys_id)]))
        # A definition whose id is not given is asked for by name: an alternative to the
        # condition before it, so the window in front of the scope still holds.
        named = "".join(
            f"^OR{DEFINITION_FIELD}.name={name}" for sys_id, name in pairs if not sys_id
        )
        return f"{DEFINITION_FIELD}IN{','.join(every)}{named}"
    return f"{DEFINITION_FIELD}IN{','.join(ids)}^stage={STAGE_COMPLETED}"


def unexpected(records: Iterable[Mapping[str, Any]], settings: Settings | None = None) -> list[str]:
    """The definitions in an answer that are none of the named ones.

    An instance that does not understand a condition ignores it and answers with the whole table;
    a non-empty result refuses the answer (nothing is written, the position stays).
    """
    chosen = settings or get_settings()
    wanted = set(chosen.first_response_sla_ids)
    if not wanted:
        return []
    if combined(settings=chosen):
        if not sla_scope.all_ids_known(chosen):
            return []  # a definition asked for by name cannot be recognised by its id
        wanted |= set(sla_scope.known_ids(chosen))
    found: set[str] = set()
    for record in records:
        value = source_value(record.get(DEFINITION_FIELD))
        if value in (None, ""):
            continue
        if str(value) not in wanted:
            found.add(str(value))
    return sorted(found)


def response_spec() -> FeedSpec:
    """The one read of ``task_sla`` this module owns: the fields, the scope, the safety check."""
    return FeedSpec(
        TABLE,
        (*FIELDS, "stage") if combined() else FIELDS,
        consumers=(),
        scope_of=scope,
        unexpected_of=unexpected,
    )


def wanted(registry: Registry | None = None, settings: Settings | None = None) -> bool:
    """Whether this deployment reads the first response from ``task_sla``: the registry has the
    source on for its profile and the definitions are named."""
    chosen = registry or get_registry()
    try:
        source = chosen.source(SOURCE_KEY)
    except KeyError:
        return False
    return bool(source.enabled) and ids_given(settings)


def combined(registry: Registry | None = None, settings: Settings | None = None) -> bool:
    """The read that serves the first answers *and* the False Urgent card (the demonstration).

    On when the first answers are read from the SLAs (:func:`wanted`) and the registry also has
    the card's own source of ``task_sla`` on for this profile: the table is then asked once, for
    both. The company's profile has that source off, so its read is only the first answers.
    """
    chosen = registry or get_registry()
    if not wanted(chosen, settings):
        return False
    try:
        return bool(chosen.source(TABLE).enabled)
    except KeyError:
        return False


def routes(
    records: Iterable[Mapping[str, Any]], settings: Settings | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(first-answer rows, rows for the card)`` of an answer to the combined read.

    A completed row of the named definitions is judged into a first answer (a cancelled row has a
    stop too, and is not one). A row of the card's definitions - or of one the card asked for by
    name, whose id is not known - is staged for it, whatever its stage. A row can be both.
    """
    chosen = settings or get_settings()
    answers_of = set(chosen.first_response_sla_ids)
    card_ids = set(sla_scope.known_ids(chosen))
    answers: list[dict[str, Any]] = []
    staged: list[dict[str, Any]] = []
    for record in records:
        definition = _text(record.get(DEFINITION_FIELD))
        if definition in answers_of and _text(record.get("stage")) == STAGE_COMPLETED:
            answers.append(dict(record))
        if definition not in answers_of or definition in card_ids:
            staged.append(dict(record))
    return answers, staged


# --- the rule ----------------------------------------------------------------------------------


def _text(value: Any) -> str | None:
    found = source_value(value)
    if found is None or str(found) == "":
        return None
    return str(found)


def read_row(record: Mapping[str, Any]) -> tuple[SlaRow | None, str | None]:
    """One answer record as a row, or the reason it cannot be used (never both)."""
    ticket = _text(record.get("task"))
    if ticket is None or not _ID.match(ticket):
        return None, SKIP_NO_TICKET
    try:
        started = parse_servicenow_datetime(_text(record.get("start_time")))
        ended = parse_servicenow_datetime(_text(record.get("end_time")))
        updated = parse_servicenow_datetime(_text(record.get("sys_updated_on")))
    except ValueError:
        return None, SKIP_NO_TIME
    if started is None or ended is None:
        # A completed SLA has both. A row without a stop is a running one the condition let in.
        return None, SKIP_NO_TIME
    if ended < started:
        return None, SKIP_REVERSED
    return SlaRow(
        ticket, _text(record.get(DEFINITION_FIELD)), started, ended, updated or ended
    ), None


def fold(cycle: Cycle | None, row: SlaRow) -> tuple[Cycle, str]:
    """The ticket's first cycle after one more row, and what the row did.

    ``cycle`` is what is stored (None: nothing yet). Pure: the same cycle and row always give the
    same answer, and nothing here looks at the ticket.
    """
    if cycle is None:
        return Cycle(row.started, row.ended, row.updated), OPENED
    if row.started < cycle.started and row.ended <= cycle.started:
        # Wholly before the stored cycle: that one was a later cycle, this is the first.
        return Cycle(row.started, row.ended, row.updated), REPLACED_EARLIER
    if row.started <= cycle.started or row.started < cycle.ended:
        joined = Cycle(
            min(cycle.started, row.started),
            max(cycle.ended, row.ended),
            max(cycle.updated, row.updated),
        )
        moved = (joined.started, joined.ended) != (cycle.started, cycle.ended)
        return joined, EXTENDED if moved else REPEATED
    return cycle, LATER_CYCLE


def first_cycle(
    rows: Iterable[SlaRow], stored: Cycle | None = None
) -> tuple[Cycle | None, list[tuple[SlaRow, str]]]:
    """The first cycle of one ticket's rows (on top of what is stored), row by row.

    The rows are taken in time order - earliest start, then earliest end - so the answer does not
    depend on the order they arrived in.
    """
    cycle = stored
    steps: list[tuple[SlaRow, str]] = []
    for row in sorted(rows, key=lambda item: (item.started, item.ended)):
        cycle, outcome = fold(cycle, row)
        steps.append((row, outcome))
    return cycle, steps


# --- the store -----------------------------------------------------------------------------------


def load_cycles(session: Session, incidents: Sequence[str]) -> dict[str, Cycle]:
    """The stored first cycle of each of these tickets that has one."""
    found: dict[str, Cycle] = {}
    for start in range(0, len(incidents), _CHUNK):
        chunk = list(incidents[start : start + _CHUNK])
        for row in session.execute(
            select(
                IncidentSlaResponse.incident_sys_id,
                IncidentSlaResponse.cycle_started_at,
                IncidentSlaResponse.first_response_at,
                IncidentSlaResponse.sla_updated_on,
            ).where(IncidentSlaResponse.incident_sys_id.in_(chunk))
        ):
            found[row.incident_sys_id] = Cycle(
                row.cycle_started_at, row.first_response_at, row.sla_updated_on
            )
    return found


def write_cycles(session: Session, cycles: Mapping[str, Cycle]) -> None:
    """Write the cycles that changed, by ticket, in the caller's transaction."""
    items = sorted(cycles.items())
    for start in range(0, len(items), _CHUNK):
        chunk = [
            {
                "incident_sys_id": incident,
                "cycle_started_at": cycle.started,
                "first_response_at": cycle.ended,
                "sla_updated_on": cycle.updated,
            }
            for incident, cycle in items[start : start + _CHUNK]
        ]
        statement = pg_insert(IncidentSlaResponse).values(chunk)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[IncidentSlaResponse.incident_sys_id],
                set_={
                    "cycle_started_at": statement.excluded.cycle_started_at,
                    "first_response_at": statement.excluded.first_response_at,
                    "sla_updated_on": statement.excluded.sla_updated_on,
                },
            )
        )


def apply_rows(session: Session, records: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Judge a batch of ``task_sla`` records and keep what changed a ticket's first cycle.

    Reads the stored cycle of every ticket in the batch, folds the batch's rows into it and writes
    the tickets whose cycle moved - in the caller's transaction, so the position and the rows commit
    together. Returns what happened, to be kept in the run's ``extra``.
    """
    counts: Counter[str] = Counter()
    by_ticket: dict[str, list[SlaRow]] = defaultdict(list)
    for record in records:
        row, skipped = read_row(record)
        if row is None:
            counts[str(skipped)] += 1
            continue
        by_ticket[row.incident].append(row)
    counts["skipped_invalid"] = (
        counts[SKIP_NO_TICKET] + counts[SKIP_NO_TIME] + counts[SKIP_REVERSED]
    )
    counts["rows"] = sum(len(rows) for rows in by_ticket.values())
    counts["incidents"] = len(by_ticket)

    stored = load_cycles(session, sorted(by_ticket))
    changed: dict[str, Cycle] = {}
    for ticket, rows in by_ticket.items():
        before = stored.get(ticket)
        cycle, steps = first_cycle(rows, before)
        joined: set[str | None] = set()
        for row, outcome in steps:
            counts[outcome] += 1
            if outcome == REPLACED_EARLIER:
                joined = {row.definition}
            elif outcome != LATER_CYCLE:
                joined.add(row.definition)
        if len(joined) > 1:
            # Two definitions in one cycle: a ticket whose priority was changed.
            counts["multi_definition_cycles"] += 1
        if cycle is not None and cycle != before:
            changed[ticket] = cycle
    write_cycles(session, changed)
    counts["stored"] = len(changed)
    keys = (
        "rows",
        "incidents",
        "stored",
        OPENED,
        EXTENDED,
        REPEATED,
        LATER_CYCLE,
        REPLACED_EARLIER,
        "multi_definition_cycles",
        "skipped_invalid",
        SKIP_NO_TICKET,
        SKIP_NO_TIME,
        SKIP_REVERSED,
    )
    return {key: int(counts[key]) for key in keys}


# --- the quiet rule ------------------------------------------------------------------------------


def incident_moved(session: Session, since: datetime, overlap: timedelta) -> bool:
    """Whether the incident mirror holds a ticket that moved after ``since`` (less the overlap).

    A task SLA completes because its ticket changed state, and a changed ticket moves its own
    ``sys_updated_on``: while no ticket moved, no SLA row can have completed.
    """
    return bool(
        session.execute(
            select(exists().where(Incident.sys_updated_on > since - overlap))
        ).scalar_one()
    )


# --- the plans -----------------------------------------------------------------------------------


class SlaResponsePlan(FeedPlan):
    """``task_sla`` read as the first answer of each ticket: the window plan, a different sink."""

    def __init__(self) -> None:
        super().__init__(response_spec())
        self._combined = combined()

    def _quiet_decision(self, ctx: RoundContext, position: SyncCursor) -> quiet.Decision | None:
        """The read hangs on the incident mirror (the owner's rule, 2026-11-07): no ticket moved,
        no request. Only ever by waiting - the next read asks for everything since the position.
        Not in the combined read: a new SLA row does not move its ticket, and the card needs it."""
        if self._combined or not ctx.honour_cadence:
            return None  # a person's own run reads whenever it is run
        policy = quiet.policy_from(get_settings())
        with ctx.session_factory() as session:
            moved = incident_moved(session, position.updated_at, ctx.overlap)
            last = session.execute(
                select(SyncRun.status)
                .where(SyncRun.run_type == RUN_TYPE_FEED, SyncRun.source_table == self.table)
                .order_by(SyncRun.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            has_read = session.execute(
                select(
                    exists().where(
                        SyncRun.run_type == RUN_TYPE_FEED,
                        SyncRun.source_table == self.table,
                        SyncRun.status == STATUS_SUCCEEDED,
                    )
                )
            ).scalar_one()
        return quiet.decide(
            policy,
            position=position,
            parent_moved=moved,
            has_read=bool(has_read),
            last_failed=last is not None and last != STATUS_SUCCEEDED,
        )

    def _prepare(self, record: dict[str, Any], sys_id: str) -> dict[str, Any]:
        return dict(record)

    def _store(
        self,
        session: Session,
        ctx: RoundContext,
        outcome: PlanTableResult,
        rows: list[dict[str, Any]],
    ) -> int:
        if not self._combined:
            counts = apply_rows(session, rows)
            outcome.detail.update(counts)
            return counts["stored"]
        answers, staged = routes(rows)
        counts = apply_rows(session, answers)
        upsert_staged(
            session, [staged_row(self._spec, record) for record in staged], run_id=outcome.run_id
        )
        outcome.detail.update(counts)
        outcome.detail["staged"] = len(staged)
        return counts["stored"] + len(staged)


__all__ = [
    "EXTENDED",
    "FIELDS",
    "FIRST_CYCLE_MAX_LAG",
    "LATER_CYCLE",
    "OPENED",
    "REPEATED",
    "REPLACED_EARLIER",
    "SOURCE_KEY",
    "STAGE_COMPLETED",
    "TABLE",
    "Cycle",
    "SlaResponsePlan",
    "combined",
    "routes",
    "SlaRow",
    "apply_rows",
    "first_cycle",
    "fold",
    "ids_given",
    "incident_moved",
    "load_cycles",
    "read_row",
    "response_spec",
    "scope",
    "unexpected",
    "wanted",
    "write_cycles",
]
