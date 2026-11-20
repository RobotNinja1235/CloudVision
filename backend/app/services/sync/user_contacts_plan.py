"""The people a record shows: one narrow ``sys_user`` read, for the users the local records name.

A name and a phone that travel with an incident or a request are snapshots of the moment that
record was read; a user whose phone changes while their tickets do not is never sent again. This
plan gives the person their own clock, without turning ``sys_user`` into a mirror.

**What it reads.** ``sys_id,name,mobile_phone,sys_updated_on`` - nothing else - of the users the
local database points at: an incident's caller and a request's requester (an activity's participants
are named by text, not by a user: the table has no `u_user` since 2026-11-07).
It is **one** request in the round, with the same slot budget, completeness rule and capability
check as every other plan; nothing is split into more requests, and a user who does not fit waits
for a later round.

**Two branches of one query** (``^NQ``; each carries its own whole condition), and no list of
every user there is (the owner's rule, 2026-11-06):

.. code-block:: text

    refresh   sys_updated_on>=<the oldest check - overlap>^sys_updated_on<=T      (names nobody)
    resolve   sys_idIN<users new to the database>

*refresh* is the user table's own clock: every user ServiceNow edited since the oldest check, and
the plan keeps the ones the local records point at - so the size of the request does not grow with
the number of people the system knows. A user who is new here may have been last edited years ago,
so a clock alone would never return them: *resolve* names them (the only ids in the request, at
most ``max_pending``). A known user last checked longer ago than the window may reach
(``window_max_hours``) is resolved by id again rather than widening the window for everybody.

**The user's own clock** is ``checked_through``: the moment up to which the row was confirmed
against the source. A round whose window covered a user and did not return them (unchanged since
their check) moves that user's ``checked_through`` to ``T``. The window's lower bound is the
oldest ``checked_through`` among the known users it covers, so nobody is skipped by a clock that
moved past them. There is no global position and no baseline: the plan reads what is referenced,
from the moment it is switched on.

**What it will not do.** It does not read all users; it does not look a user up by name or phone;
a user the instance did not return becomes ``not_found`` (kept, and asked for again only after
``retry_not_found_days``), not an invented person; a phone that was not returned at all (access
rules may omit it) leaves the stored one standing and says nothing new, while one returned empty
clears it - nothing older is shown in its place.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.servicenow_plans import (
    PHONE_EMPTY,
    PHONE_KNOWN,
    USER_NOT_FOUND,
    USER_RESOLVED,
    ServiceNowUser,
)
from app.models.sync import SyncRun
from app.services.servicenow.conversion import (
    format_servicenow_timestamp,
    parse_servicenow_datetime,
)
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.registry import SourceDef, get_registry
from app.services.sync.cursor import source_value
from app.services.sync.feeds import GLOBAL_FAILURES, RoundContext, global_failure, table_failure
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
from app.services.sync.results import STATUS_FAILED, STATUS_SUCCEEDED

logger = get_logger(__name__)

SOURCE_KEY = "sys_user"
TABLE = "sys_user"
RUN_TYPE = "user_contacts_sync"

#: Nobody the local records point at: nothing to ask, so nothing is asked (and no slot is spent).
NOTHING_TO_RESOLVE = "nothing_to_resolve"

REQUIRED_KEYS: tuple[str, ...] = ("sys_id", "sys_updated_on", "name")

_ID = re.compile(r"^[0-9a-f]{32}$")

#: The users the local records name, from every place a person is referenced. The requester of a
#: request is read from the registry attribute (every profile) and from the PDI's own column.
RELEVANT_IDS_SQL = """
SELECT DISTINCT uid FROM (
    SELECT caller_id AS uid FROM incident WHERE caller_id IS NOT NULL
    UNION
    SELECT requested_for FROM sc_req_item WHERE requested_for IS NOT NULL
    UNION
    SELECT attributes -> 'requester_id' ->> 'value' FROM sc_req_item
        WHERE attributes ? 'requester_id'
) AS referenced
WHERE uid IS NOT NULL
"""


@dataclass(frozen=True)
class Selection:
    """Who this round asks about."""

    pending: tuple[str, ...]
    known: tuple[str, ...]
    #: The oldest ``checked_through`` among ``known`` (the refresh window starts there).
    oldest_check: datetime | None
    #: Referenced users that did not fit one request this round.
    deferred: int


def relevant_ids(session: Session) -> set[str]:
    """Every user the local records name (well-formed ids only)."""
    return {
        str(uid) for uid in session.execute(text(RELEVANT_IDS_SQL)).scalars() if _ID.match(str(uid))
    }


def choose(
    session: Session, source: SourceDef, now: datetime, relevant: set[str] | None = None
) -> Selection:
    """Who this round asks about: the new users by id, every other known user by the window.

    ``pending`` (named in the request, at most ``max_pending``): users never read, users not found
    that are due another look, and known users whose last check is older than the window may
    reach. ``known`` (named nowhere - the window covers them): every other resolved user the local
    records point at.
    """
    wanted = relevant_ids(session) if relevant is None else relevant
    max_pending = int(source.plan("max_pending", 50))
    retry = timedelta(days=float(source.plan("retry_not_found_days", 7)))
    reach = timedelta(hours=float(source.plan("window_max_hours", 72)))
    rows = (
        session.execute(
            select(
                ServiceNowUser.sys_id, ServiceNowUser.resolution, ServiceNowUser.checked_through
            ).where(ServiceNowUser.sys_id.in_(sorted(wanted)))
        ).all()
        if wanted
        else []
    )
    held = {row.sys_id: row for row in rows}
    # Never read, or not found so long ago that asking again is fair.
    owed = sorted(
        uid
        for uid in wanted
        if uid not in held
        or (held[uid].resolution == USER_NOT_FOUND and now - held[uid].checked_through >= retry)
    )
    resolved = [row for row in held.values() if row.resolution == USER_RESOLVED]
    known = sorted(
        (row for row in resolved if now - row.checked_through <= reach),
        key=lambda row: (row.checked_through, row.sys_id),
    )
    stale = sorted(
        (row for row in resolved if now - row.checked_through > reach),
        key=lambda row: (row.checked_through, row.sys_id),
    )
    owed = [*owed, *(row.sys_id for row in stale)]
    pending = owed[:max_pending]
    return Selection(
        pending=tuple(pending),
        known=tuple(row.sys_id for row in known),
        oldest_check=known[0].checked_through if known else None,
        deferred=len(owed) - len(pending),
    )


def build_query(selection: Selection, *, overlap: timedelta, window_to: datetime) -> str:
    """The one query: users edited since the oldest check (naming nobody); the new ones by id."""
    branches: list[str] = []
    if selection.known and selection.oldest_check is not None:
        lower = format_servicenow_timestamp(selection.oldest_check - overlap)
        upper = format_servicenow_timestamp(window_to)
        branches.append(f"sys_updated_on>={lower}^sys_updated_on<={upper}")
    if selection.pending:
        branches.append(f"sys_idIN{','.join(selection.pending)}")
    return "^NQ".join(branches) + "^ORDERBYsys_id"


def requested_fields(source: SourceDef) -> list[str]:
    return list(source.plan("request_fields", ["sys_id", "name", "mobile_phone", "sys_updated_on"]))


def validate_shape(records: Sequence[Mapping[str, Any]]) -> None:
    """Refuse an answer whose rows lack a key that was asked for. Nothing is stored from it."""
    for record in records:
        missing = [key for key in REQUIRED_KEYS if key not in record]
        if missing:
            raise CapabilityMissing(
                f"sys_user: the answer lacks {', '.join(missing)}: the account may not be allowed "
                "to read them. Nothing was written."
            )


def _text(payload: Any) -> str | None:
    value = source_value(payload)
    if value is None:
        return None
    cleaned = str(value)
    return cleaned if cleaned != "" else None


def parse_rows(
    records: Sequence[Mapping[str, Any]],
    run_id: int | None,
    moment: datetime,
    keep: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """One row per user the answer carries, in the form the table keeps.

    The window names nobody, so it also returns users no local record points at; ``keep`` is
    who is stored (everybody, when it is None). This is not a mirror of ``sys_user``.
    """
    rows: dict[str, dict[str, Any]] = {}
    for record in records:
        uid = _text(record.get("sys_id"))
        if not uid or not _ID.match(uid):
            continue
        if keep is not None and uid not in keep:
            continue
        row: dict[str, Any] = {
            "sys_id": uid,
            "name": _text(record.get("name")),
            "resolution": USER_RESOLVED,
            "source_updated_at": parse_servicenow_datetime(_text(record.get("sys_updated_on"))),
            "checked_through": moment,
            "run_id": run_id,
        }
        if "mobile_phone" in record:
            phone = _text(record.get("mobile_phone"))
            row["mobile_phone"] = phone
            row["phone_state"] = PHONE_KNOWN if phone is not None else PHONE_EMPTY
        rows[uid] = row
    return list(rows.values())


class UserContactsPlan:
    """The ``sys_user`` read: the referenced users, one request, one small table."""

    table = TABLE

    def run(self, ctx: RoundContext) -> PlanTableResult:
        outcome = PlanTableResult(self.table, window_to=ctx.window_to)
        source = get_registry().source(SOURCE_KEY)
        if not source.enabled:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = DISABLED
            return outcome

        with ctx.session_factory() as session:
            selection = choose(session, source, ctx.window_to)
        outcome.detail.update(
            {
                "asked_new": len(selection.pending),
                "asked_known": len(selection.known),
                "deferred": selection.deferred,
            }
        )
        if not selection.pending and not selection.known:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = NOTHING_TO_RESOLVE
            return outcome

        claim = ctx.claim(self.table)
        if claim is not None and not claim.granted:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = SLOT_CLAIMED
            outcome.error_summary = (
                f"{self.table}: already requested in the slot starting {claim.slot.start}"
            )
            return outcome

        query = build_query(selection, overlap=ctx.overlap, window_to=ctx.window_to)
        outcome.window_from = (
            (selection.oldest_check - ctx.overlap) if selection.oldest_check else None
        )
        outcome.run_id = open_run(
            ctx.session_factory,
            run_type=RUN_TYPE,
            table=self.table,
            window_from=outcome.window_from,
            window_to=ctx.window_to,
            metadata={
                "plan": source.plan("plan"),
                "page_limit": ctx.limit,
                "strict_single_request": True,
                "window_to": ctx.window_to.isoformat(),
                "asked_new": len(selection.pending),
                "asked_known": len(selection.known),
                "deferred": selection.deferred,
                "query_shape": _shape(query),
            },
        )
        before = ctx.attempts(self.table)
        try:
            try:
                page = ctx.client.get_records_envelope(
                    self.table,
                    query=query,
                    fields=requested_fields(source),
                    limit=None,
                    display_value="all",
                )
            finally:
                outcome.requests = ctx.attempts(self.table) - before
            records = page.rows
            outcome.received = len(records)
            refuse_incomplete(self.table, page, ctx.limit, require_total=ctx.require_total)
            validate_shape(records)
            rows = parse_rows(
                records,
                outcome.run_id,
                ctx.window_to,
                keep={*selection.known, *selection.pending},
            )
            self._commit(ctx, outcome, selection, rows)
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
                "servicenow_user_contacts_failed",
                extra={"component": "servicenow_user_contacts", "error": outcome.error_summary},
            )
            return outcome

        ctx.settle(self.table, claim, ok=True, run_id=outcome.run_id)
        logger.info(
            "servicenow_user_contacts_completed",
            extra={
                "component": "servicenow_user_contacts",
                "run_id": outcome.run_id,
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                **{key: value for key, value in outcome.detail.items() if isinstance(value, int)},
            },
        )
        return outcome

    def _fail(self, ctx: RoundContext, outcome: PlanTableResult, claim: Any) -> None:
        close_run(
            ctx.session_factory,
            outcome.run_id or 0,
            STATUS_FAILED,
            extra={
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "blockage": outcome.blockage,
            },
            error_summary=outcome.error_summary,
            seen=outcome.received,
        )
        ctx.settle(self.table, claim, ok=False, run_id=outcome.run_id)

    def _commit(
        self,
        ctx: RoundContext,
        outcome: PlanTableResult,
        selection: Selection,
        rows: list[dict[str, Any]],
    ) -> None:
        """The users, their clocks and the run record, in one transaction.

        A user the answer carried is written (an older copy never replaces a newer one); a user
        asked for who did not come back is confirmed *unchanged through T* (a known user) or kept as
        ``not_found`` (a new one). A failure anywhere leaves none of it, and the next round asks
        again.
        """
        moment = ctx.window_to
        returned = {row["sys_id"] for row in rows}
        with ctx.session_factory() as session, session.begin():
            inserted = updated = discarded = 0
            held = {
                uid
                for uid in session.execute(
                    select(ServiceNowUser.sys_id).where(
                        ServiceNowUser.sys_id.in_(sorted(returned | set(selection.pending)))
                    )
                ).scalars()
            }
            for row in rows:
                statement = pg_insert(ServiceNowUser).values(
                    {"phone_state": "unknown", "mobile_phone": None, **row}
                )
                excluded = statement.excluded
                changed = {
                    "name": excluded.name,
                    "resolution": excluded.resolution,
                    "source_updated_at": excluded.source_updated_at,
                    "checked_through": excluded.checked_through,
                    "run_id": excluded.run_id,
                    "fetched_at": _now(),
                }
                if "mobile_phone" in row:
                    changed["mobile_phone"] = excluded.mobile_phone
                    changed["phone_state"] = excluded.phone_state
                result = session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[ServiceNowUser.sys_id],
                        set_=changed,
                        # An older copy of the user never replaces a newer one.
                        where=or_(
                            ServiceNowUser.source_updated_at.is_(None),
                            ServiceNowUser.source_updated_at <= excluded.source_updated_at,
                        ),
                    ).returning(ServiceNowUser.sys_id)
                )
                if result.first() is None:
                    discarded += 1
                elif row["sys_id"] in held:
                    updated += 1
                else:
                    inserted += 1
            # Asked for and not returned: a known user is unchanged through T.
            silent_known = [uid for uid in selection.known if uid not in returned]
            for first in range(0, len(silent_known), 1000):
                session.execute(
                    update(ServiceNowUser)
                    .where(
                        and_(
                            ServiceNowUser.sys_id.in_(silent_known[first : first + 1000]),
                            ServiceNowUser.checked_through < moment,
                        )
                    )
                    .values(checked_through=moment)
                )
            # A new user the instance did not return: kept, so the same identity is not asked for
            # every hour (and shown as unresolved, not invented).
            missing_new = [uid for uid in selection.pending if uid not in returned]
            for uid in missing_new:
                statement = pg_insert(ServiceNowUser).values(
                    sys_id=uid,
                    resolution=USER_NOT_FOUND,
                    phone_state="unknown",
                    checked_through=moment,
                    run_id=outcome.run_id,
                )
                session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[ServiceNowUser.sys_id],
                        set_={
                            "checked_through": moment,
                            "run_id": outcome.run_id,
                            "fetched_at": _now(),
                        },
                        where=ServiceNowUser.resolution == USER_NOT_FOUND,
                    )
                )
            outcome.written = inserted + updated
            outcome.detail.update(
                {
                    "inserted": inserted,
                    "updated": updated,
                    "discarded": discarded,
                    "confirmed_unchanged": len(silent_known),
                    "not_found": len(missing_new),
                }
            )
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
                inserted=inserted,
                updated=updated,
            )


def _now() -> Any:
    from sqlalchemy import func

    return func.now()


def _shape(query: str) -> str:
    from app.services.servicenow.client import query_shape

    return query_shape(query) or ""


__all__ = [
    "NOTHING_TO_RESOLVE",
    "REQUIRED_KEYS",
    "RUN_TYPE",
    "SOURCE_KEY",
    "TABLE",
    "Selection",
    "UserContactsPlan",
    "build_query",
    "choose",
    "parse_rows",
    "relevant_ids",
    "requested_fields",
    "validate_shape",
]
