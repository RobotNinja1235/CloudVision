"""The tables CloudVision pulls from ServiceNow, and the exact request last sent for each.

Read from what the database already recorded - nothing here contacts the instance, so the window
that shows these stays available when the instance does not, which is when someone opens it.

**What a row says.** The address that left (``servicenow_last_requests``), when, how it ended and
how many rows the answer held. A person who suspects a window of coming back empty copies the
address, runs it by hand and compares; ``result_rows == 0`` is the answer ``{"result": []}``.

**Which tables.** Those of the regular pull (see :data:`app.services.servicenow.access
.REGULAR_PURPOSES`), whichever execution sent them - and not one the registry has switched off
(``sys_user`` since 2026-11-06): the last address stored for it would otherwise stay in the
window for ever and read as a table that is still pulled. A table that was asked in the last
three days but has no stored address yet - the hourly round after an upgrade has not run - is
listed without one rather than left out, so the list is complete from the moment it can be
opened; it carries what the evidence table knows of its last request (when, the status, who) and
says no more. A table that has not been asked for three days is not part of the pull any more
(the owner switched ``contract_sla`` off) and is not listed.

**What it does not show.** A tool's one-off read (schema discovery, a comparison) is not part of
the pull and never takes a table's place here; and a table that nothing has asked is not listed.
"""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.record_facts import RecordFactStep
from app.models.servicenow_plans import (
    PHASE_HOURLY,
    ServiceNowDispatch,
    ServiceNowLastRequest,
)
from app.models.sync import SyncRun
from app.services.activity_children.mapping import SOURCE_NAME as CHILDREN_SOURCE
from app.services.record_facts.service_names import STEP as SERVICE_NAMES_STEP
from app.services.record_facts.team_names import STEP as TEAM_NAMES_STEP
from app.services.servicenow import access, registry
from app.services.servicenow.registry import get_registry
from app.services.servicenow.request_url import readable_url
from app.services.sync import quiet, slots

#: How far back a table asked without a stored address still counts as part of the pull. The pull
#: is hourly, so a table that has not been asked for three days is no longer in it.
RECENT_DAYS = 3

#: The order tables are listed in: the delta scans of the mirror first, then the plans, then the
#: files. A purpose not named here (a new one) goes after them, by table name.
_PURPOSE_ORDER: tuple[str, ...] = (
    access.PURPOSE_DELTA_SCAN,
    access.PURPOSE_FEEDS,
    access.PURPOSE_FIRST_RESPONSE,
    access.PURPOSE_REQUEST_VARIABLES,
    access.PURPOSE_SLA_MATCHES,
    access.PURPOSE_PARENT_REFRESH,
    access.PURPOSE_VERSION_REVALIDATION,
    access.PURPOSE_FILES_WINDOW,
)

#: The run type of one activity cycle: its ``extra`` holds the decisions (``children_decisions``).
CHILDREN_RUN_TYPE = "activity_children_sync"

#: Why a read hangs on another table, said as a key the window words (see ``Lineage.link``).
LINK_FILES = "files"
LINK_RELATED_ROWS = "related_rows"
LINK_JOURNAL = "journal"
LINK_SLA = "sla"
#: The company's read of ``task_sla``: the end of each ticket's first SLA cycle, which waits for its
#: tickets as the journal does (the demonstration's staged SLA feed is :data:`LINK_SLA`).
LINK_SLA_ANSWERS = "sla_answers"
LINK_SLA_DEFINITIONS = "sla_definitions"
LINK_VARIABLES = "variables"

#: How a table is read, as the window says it: a request in every round, one now and then (the
#: service catalogue, weekly) or none at all - its content comes from the records of other tables
#: (the group names, since 2026-11-07).
CADENCE_HOURLY = "hourly"
CADENCE_PERIODIC = "periodic"
CADENCE_DERIVED = "derived"

#: The roles a table can have in the window.
ROLE_PARENT = "parent"
ROLE_DEPENDENT = "dependent"
ROLE_REFERENCE = "reference"
ROLE_INDEPENDENT = "independent"

#: The family of the name dictionaries: read for every record table, hanging on none of them.
FAMILY_REFERENCE = "reference"

#: Tables that only give names to the records of the other tables (a group, a service).
_REFERENCE_TABLES = frozenset({"cmdb_ci_service", "sys_user_group", "sys_user", "kb_category"})

#: What a table's read hangs on, by table: ``(the parent table, why)``. The related ``u_*`` tables
#: are not listed one by one - every table the activity children read is a dependent of the Change
#: mirror (see :func:`dependency_of`).
_DEPENDS_ON: dict[str, tuple[str, str]] = {
    "sys_attachment": ("change_request", LINK_FILES),
    "sys_journal_field": ("incident", LINK_JOURNAL),
    "task_sla": ("incident", LINK_SLA),
    "contract_sla": ("task_sla", LINK_SLA_DEFINITIONS),
    "sc_item_option_mtom": ("sc_req_item", LINK_VARIABLES),
}

#: The order the families are listed in: the four record tables, then the name dictionaries; a table
#: that belongs to none of them (a new one) goes after them, by name.
_FAMILY_ORDER: tuple[str, ...] = (
    "change_request",
    "incident",
    "problem",
    "sc_req_item",
    FAMILY_REFERENCE,
)


def dependency_of(table: str) -> tuple[str, str] | None:
    """The table this table's read hangs on and why, or None for a table that hangs on none.

    A read *hangs on* another when it is sent because of it, or can be left unsent because of it:
    the related tables and the files list on the Change mirror, the journal and the SLA reads on
    the incident mirror, the answers of a request's form on the request mirror. The window shows
    this so a person can see which table's reading depends on which (2026-11-07).

    ``task_sla`` hangs on the incident table in two ways. Where the first answers are read from it
    (the company, with the SLA definitions named) the read waits for its tickets and says so
    (:data:`LINK_SLA_ANSWERS`); the demonstration's staged feed is asked every round
    (:data:`LINK_SLA`).
    """
    if table.startswith("u_"):
        return "change_request", LINK_RELATED_ROWS
    if table == "task_sla":
        from app.services.sync import sla_response

        if sla_response.wanted() and not sla_response.combined():
            return "incident", LINK_SLA_ANSWERS
    return _DEPENDS_ON.get(table)


@dataclass(frozen=True)
class Lineage:
    """Where a table stands among the others: what it hangs on, and what shares its colour."""

    #: The table this one's read hangs on; None for a table that hangs on none.
    depends_on: str | None
    #: Why, as a key (``files``, ``related_rows``, ``journal`` ...); None when it hangs on none.
    link: str | None
    #: The root of the chain: every table of one family is drawn in one colour.
    family: str
    #: ``parent`` (other tables hang on it), ``dependent``, ``reference`` (a name dictionary) or
    #: ``independent``.
    role: str
    #: 0 for a parent or an independent table, 1 for what hangs on it, 2 for what hangs on that.
    depth: int


def lineage_of(table: str, present: Collection[str]) -> Lineage:
    """The place of ``table`` among the tables that are listed (``present``)."""
    if table in _REFERENCE_TABLES:
        return Lineage(None, None, FAMILY_REFERENCE, ROLE_REFERENCE, 0)
    found = dependency_of(table)
    if found is None:
        parents = {above[0] for other in present if (above := dependency_of(other)) is not None}
        return Lineage(None, None, table, ROLE_PARENT if table in parents else ROLE_INDEPENDENT, 0)
    parent, link = found
    depth, root = 1, parent
    while (above := dependency_of(root)) is not None and depth < 4:
        root, depth = above[0], depth + 1
    return Lineage(parent, link, root, ROLE_DEPENDENT, depth)


def _family_rank(family: str) -> tuple[int, str]:
    try:
        return _FAMILY_ORDER.index(family), family
    except ValueError:
        return len(_FAMILY_ORDER), family


@dataclass(frozen=True)
class TableQuery:
    """One table of the pull, and its last request."""

    table: str
    #: The address in its readable form; None while no request has been stored for the table.
    url: str | None = None
    requested_at: datetime | None = None
    status_code: int | None = None
    #: 0 is an answer of ``{"result": []}``; None: no answer was read (it failed, or is in flight).
    result_rows: int | None = None
    purpose: str | None = None
    context: str | None = None
    #: The class of the error that ended the request, when it ended without an HTTP status.
    error: str | None = None
    #: The answer was kept: the output can be shown (see :func:`output_of`).
    has_output: bool = False
    #: How long the request took, from the moment it left to the moment it ended (None: not ended).
    duration_ms: int | None = None
    #: What the table's read hangs on and where it stands among the others (see :class:`Lineage`).
    depends_on: str | None = None
    link: str | None = None
    family: str = ""
    role: str = ROLE_INDEPENDENT
    depth: int = 0
    #: What the last cycle decided about this read, for the tables a cycle decides about (the
    #: activity children and the files list): ``sent`` or ``skipped``, and the word that says why
    #: (``parent_moved``, ``quiet`` ...). None for a table nothing decides about.
    decision: str | None = None
    decision_reason: str | None = None
    #: How the table is read (``hourly``, ``periodic`` or ``derived``) and, for a periodic one, how
    #: often in hours; for a derived one, the tables whose records give it its content and when the
    #: step that fills it last ran.
    cadence: str = CADENCE_HOURLY
    every_hours: float | None = None
    derived_from: tuple[str, ...] = ()
    derived_at: datetime | None = None


@dataclass(frozen=True)
class TableOutput:
    """The answer to a table's last request, as much of it as was kept."""

    table: str
    requested_at: datetime
    result_rows: int | None
    #: The answer as JSON text; None when it was not kept.
    text: str | None
    #: Its size in bytes, as kept.
    size: int | None
    #: How many records of the answer are not in ``text``; 0 when it is whole.
    omitted: int


def _rank(item: TableQuery) -> tuple[int, str]:
    try:
        position = _PURPOSE_ORDER.index(item.purpose or "")
    except ValueError:
        position = len(_PURPOSE_ORDER)
    return position, item.table


#: The reads the quiet rule can make wait: what hangs on the activity table (the six related tables
#: and the files list), the journal and, since 2026-11-19, the company's first-answer read of
#: ``task_sla`` (an SLA row completes because its ticket changed, and a changed ticket moves its own
#: ``sys_updated_on``). The demonstration's staged SLA reads hang on the incident table in the
#: window's drawing but are not skipped by the rule - a longer window there is a missed round.
_WAITING_LINKS = frozenset({LINK_RELATED_ROWS, LINK_FILES, LINK_JOURNAL, LINK_SLA_ANSWERS})


def waiting_bound_minutes(settings: Any, table: TableQuery) -> float | None:
    """The longest window ``table`` may ask for after the quiet rule made it wait (None: never).

    The owner's rule has no longest age: a read that hangs on the activity table (the six related
    tables, the files list) or on the incident table (the journal, the company's first-answer SLA
    read) waits for as long as its parent gives no output, and then asks the whole gap from its
    position. So a longer window is a deliberate wait, whatever its width (infinity); a read the
    rule does not cover (the record tables) has no such excuse, and with the rule off nothing waits.
    """
    if not quiet.policy_from(settings).active or table.link not in _WAITING_LINKS:
        return None
    return math.inf


def switched_off_tables() -> frozenset[str]:
    """The tables the registry does not read: every source that reads them is off."""
    sources = get_registry().sources.values()
    on = {item.table for item in sources if item.enabled}
    return frozenset(item.table for item in sources if not item.enabled and item.table not in on)


def _duration_ms(started: datetime | None, ended: datetime | None) -> int | None:
    """Milliseconds between the request leaving and ending; None while either is unknown."""
    if started is None or ended is None or ended < started:
        return None
    return round((ended - started).total_seconds() * 1000)


def read(session: Session, *, instance: str, now: datetime | None = None) -> list[TableQuery]:
    """Every table of the regular pull for ``instance``, with the address last sent for it."""
    if not instance:
        return []
    stored = {
        row.source_table: TableQuery(
            table=row.source_table,
            url=readable_url(row.request_url),
            requested_at=row.requested_at,
            status_code=row.status_code,
            result_rows=row.result_rows,
            purpose=row.purpose,
            context=row.context,
            error=row.error,
            duration_ms=_duration_ms(row.requested_at, row.finished_at),
            # Only an answer that is the answer of THIS request (see the model's note).
            has_output=row.output_bytes is not None and row.output_dispatch_id == row.dispatch_id,
        )
        for row in session.execute(
            select(ServiceNowLastRequest).where(
                ServiceNowLastRequest.source_instance == instance,
                # The general sync's last request of a table is a row of its own: it is listed in
                # its own category (:mod:`app.services.sync.general_sync_view`), never in this one.
                ServiceNowLastRequest.phase == PHASE_HOURLY,
            )
        ).scalars()
    }

    since = (now or datetime.now(UTC)) - timedelta(days=RECENT_DAYS)
    # The newest admitted request of each table asked lately: DISTINCT ON the table, newest first.
    asked = session.execute(
        select(
            ServiceNowDispatch.source_table,
            ServiceNowDispatch.purpose,
            ServiceNowDispatch.context,
            ServiceNowDispatch.dispatched_at,
            ServiceNowDispatch.status_code,
            ServiceNowDispatch.error,
        )
        .where(
            ServiceNowDispatch.source_instance == instance,
            ServiceNowDispatch.resource == "table",
            ServiceNowDispatch.admitted.is_(True),
            ServiceNowDispatch.dispatched_at >= since,
            ServiceNowDispatch.purpose.in_(sorted(access.REGULAR_PURPOSES)),
        )
        .distinct(ServiceNowDispatch.source_table)
        .order_by(ServiceNowDispatch.source_table, ServiceNowDispatch.dispatched_at.desc())
    ).all()
    for table, purpose, context, when, status_code, error in asked:
        stored.setdefault(
            table,
            TableQuery(
                table=table,
                purpose=purpose,
                context=context,
                requested_at=when,
                status_code=status_code,
                error=error,
            ),
        )

    off = switched_off_tables()
    listed = [item for item in stored.values() if item.table not in off]
    # A table that is not read but filled from the records of others (the group names) is listed as
    # what it is - with no address, because no request is sent for it - and not hidden, so the
    # window still says where its content comes from. The address it was last asked at is not
    # shown: the window lists what the pull does now.
    derived = {table: sources for table in sorted(off) if (sources := registry.derived_from(table))}
    present = {item.table for item in listed} | set(derived)
    decided = children_decisions(session)
    placed = []
    for item in listed:
        lineage = lineage_of(item.table, present)
        decision, reason = decided.get(item.table, (None, None))
        every = registry.refresh_every_hours(item.table)
        placed.append(
            replace(
                item,
                depends_on=lineage.depends_on,
                link=lineage.link,
                family=lineage.family,
                role=lineage.role,
                depth=lineage.depth,
                decision=decision,
                decision_reason=reason,
                cadence=CADENCE_HOURLY if every is None else CADENCE_PERIODIC,
                every_hours=every,
            )
        )
    if derived:
        for table, sources in derived.items():
            lineage = lineage_of(table, present)
            placed.append(
                TableQuery(
                    table=table,
                    depends_on=lineage.depends_on,
                    link=lineage.link,
                    family=lineage.family,
                    role=lineage.role,
                    depth=lineage.depth,
                    cadence=CADENCE_DERIVED,
                    derived_from=sources,
                    derived_at=derived_at(session, table),
                )
            )
    return ordered(placed)


def ordered(items: Collection[TableQuery]) -> list[TableQuery]:
    """The order the window lists tables in: the four record tables with what hangs on each, then
    the name dictionaries; inside a family the parent first (the general sync's category shares
    it)."""
    return sorted(items, key=lambda item: (_family_rank(item.family), item.depth, _rank(item)))


#: The record-facts step that fills each table the registry does not read.
_FILLED_BY = {"sys_user_group": TEAM_NAMES_STEP, "cmdb_ci_service": SERVICE_NAMES_STEP}


def derived_at(session: Session, table: str = "sys_user_group") -> datetime | None:
    """When the record-facts step that fills ``table`` last finished (None: it never has)."""
    step = _FILLED_BY.get(table)
    if step is None:
        return None
    return session.execute(
        select(RecordFactStep.finished_at).where(RecordFactStep.step == step)
    ).scalar_one_or_none()


#: The two words a cycle's decision about one read is given in.
DECISION_SENT = "sent"
DECISION_SKIPPED = "skipped"


def children_decisions(session: Session) -> dict[str, tuple[str, str]]:
    """What the last activity cycle decided about each of its reads: ``{table: (word, reason)}``.

    Written by the cycle on its own run record (:mod:`app.services.activity_children.dependents`):
    each detection stream says whether its request was sent or skipped and why, and the files list
    says the same under ``files_decision``. Nothing is asked of the instance. A table the cycle made
    no decision about (the explicit catch-up, an older cycle) is absent.
    """
    extra = session.execute(
        select(SyncRun.extra)
        .where(SyncRun.source_name == CHILDREN_SOURCE, SyncRun.run_type == CHILDREN_RUN_TYPE)
        .order_by(SyncRun.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if not isinstance(extra, dict):
        return {}
    found: dict[str, tuple[str, str]] = {}
    for entry in extra.get("streams") or []:
        if isinstance(entry, dict) and entry.get("stream") and entry.get("decision"):
            word = DECISION_SKIPPED if entry.get("status") == "skipped" else DECISION_SENT
            found[str(entry["stream"])] = (word, str(entry["decision"]))
    files = extra.get("files_decision")
    if isinstance(files, str) and files:
        found["sys_attachment"] = (DECISION_SKIPPED if files == "quiet" else DECISION_SENT, files)
    return found


def output_of(
    session: Session, *, instance: str, table: str, phase: str = PHASE_HOURLY
) -> TableOutput | None:
    """The answer kept for ``table``'s last request, or None when the table has no stored request.

    ``phase`` says whose last request: the hourly pull's (the default) or the general sync's.

    Asked for by name, one table at a time: the list never loads an answer (a table can hold up to
    ``SERVICENOW_LAST_ANSWER_BYTES`` of it), and a person looks at one at a time.
    """
    row = session.execute(
        select(
            ServiceNowLastRequest.source_table,
            ServiceNowLastRequest.requested_at,
            ServiceNowLastRequest.result_rows,
            ServiceNowLastRequest.output_json,
            ServiceNowLastRequest.output_bytes,
            ServiceNowLastRequest.output_omitted,
            ServiceNowLastRequest.output_dispatch_id,
            ServiceNowLastRequest.dispatch_id,
        ).where(
            ServiceNowLastRequest.source_instance == instance,
            ServiceNowLastRequest.source_table == table,
            ServiceNowLastRequest.phase == phase,
        )
    ).first()
    if row is None:
        return None
    # An answer left behind by an older writer is not this request's: shown as not kept.
    mine = row.output_dispatch_id is not None and row.output_dispatch_id == row.dispatch_id
    return TableOutput(
        table=row.source_table,
        requested_at=row.requested_at,
        result_rows=row.result_rows,
        text=row.output_json if mine else None,
        size=row.output_bytes if mine else None,
        omitted=(row.output_omitted or 0) if mine else 0,
    )


def kept_answers(session: Session, *, instance: str) -> list[tuple[str, str, str]]:
    """``(table, readable address, answer)`` of every table whose last answer was kept.

    What :mod:`app.services.servicenow.time_evidence` reads: the answers the hourly rounds already
    received, so looking at the clocks of the two systems asks the instance nothing.
    """
    rows = session.execute(
        select(
            ServiceNowLastRequest.source_table,
            ServiceNowLastRequest.request_url,
            ServiceNowLastRequest.output_json,
            ServiceNowLastRequest.output_dispatch_id,
            ServiceNowLastRequest.dispatch_id,
        )
        .where(
            ServiceNowLastRequest.source_instance == instance,
            ServiceNowLastRequest.phase == PHASE_HOURLY,
            ServiceNowLastRequest.output_json.is_not(None),
        )
        .order_by(ServiceNowLastRequest.source_table)
    ).all()
    return [
        (row.source_table, readable_url(row.request_url), row.output_json)
        for row in rows
        if row.output_dispatch_id is not None and row.output_dispatch_id == row.dispatch_id
    ]


def next_round_at(
    session: Session, *, interval_minutes: int, now: datetime | None = None
) -> datetime | None:
    """When the next hourly round starts: the next point of the schedule's grid, or None.

    The grid is ``anchor + k * interval`` (:mod:`app.services.sync.slots`), written once by the
    first scheduler; the mirror's request, the children's and the feeds' all leave in the slot that
    starts there, a few minutes apart. None before any scheduler has written the anchor.
    """
    anchor = slots.read_anchor(session)
    if anchor is None:
        return None
    return slots.next_slot_start(
        now or datetime.now(UTC), anchor, timedelta(minutes=interval_minutes)
    )


__all__ = [
    "waiting_bound_minutes",
    "CADENCE_DERIVED",
    "CADENCE_HOURLY",
    "CADENCE_PERIODIC",
    "DECISION_SENT",
    "DECISION_SKIPPED",
    "FAMILY_REFERENCE",
    "LINK_FILES",
    "LINK_JOURNAL",
    "LINK_RELATED_ROWS",
    "LINK_SLA",
    "LINK_SLA_ANSWERS",
    "LINK_SLA_DEFINITIONS",
    "LINK_VARIABLES",
    "RECENT_DAYS",
    "ROLE_DEPENDENT",
    "ROLE_INDEPENDENT",
    "ROLE_PARENT",
    "ROLE_REFERENCE",
    "Lineage",
    "TableOutput",
    "TableQuery",
    "children_decisions",
    "dependency_of",
    "derived_at",
    "kept_answers",
    "lineage_of",
    "next_round_at",
    "ordered",
    "output_of",
    "read",
]
