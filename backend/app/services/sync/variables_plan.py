"""What each request's catalogue form said: one read, one local table.

A request item's variables are not columns of ``sc_req_item``. They live in three tables:
``sc_item_option_mtom`` (which request owns which answer), ``sc_item_option`` (the answer) and
``item_option_new`` (the question). Reading all three, and keeping a local copy of two of them -
``sc_item_option`` alone holds hundreds of thousands of rows on the owner's instance - is not what
CloudVision needs. It needs *the answers of the requests it shows, with the name of the question*.

**The plan.** One request to ``sc_item_option_mtom``, the ownership table, asking through
dot-walking for everything the dialog needs from the rows it points at:

.. code-block:: text

    sys_id, sys_created_on, sys_updated_on                         the ownership row
    request_item                                                   which request
    sc_item_option, .sys_created_on, .sys_updated_on, .value       the answer and its clock
    sc_item_option.item_option_new, .name (.order, .type)          the question

and keeping one row per ownership in ``request_variables``. There is no request to
``sc_item_option`` or ``item_option_new`` and no local copy of either.

**Three clocks, one window.** An answer is changed on ``sc_item_option`` (a box is ticked and the
ownership row does not move), a form is re-linked on the ownership row (the answer does not move),
and a question is renamed, re-ordered or retyped on ``item_option_new`` (neither of the other two
moves), so the window asks for rows where *any* moved: three branches of one ``^NQ`` query, each
carrying the whole scope and each bounded above by the round's moment. The ownership clock and the
answer's clock are kept in separate columns and have **separate positions**, and the question's has
one too; the minimum of the first two (``source_oldest_updated_on``) is a figure for a person to
read and is never a position to resume from - resuming from it would skip an answer changed after
the older of the two stopped moving.

**Positions.** The window starts at the position minus a small overlap (a row can be committed
after its own timestamp) and the lower bound is inclusive, so a row at exactly the boundary is
read again, never dropped. After a *complete* answer is written, both positions move to the
round's moment ``T`` - never to the time the round ended, and never to the newest row received.

**What is stored, and what is not.** A variable with content is stored; one that arrives empty is
stored only if it is already known (so that a cleared answer disappears from the dialog) - a
million empty placeholders are not kept. ``0``, ``false`` and ``"0"`` are answers. A variable
whose name says it is a secret is not stored (the row says it was masked), and the technical
payloads the registry names (``d_metadata``) are not even asked for.

**What it refuses.** An answer that may be cut off blocks the table; an answer whose rows lack the
dot-walked keys that were asked for (the company's REST API may not allow what its list view does -
this plan has not yet run against it) is ``capability_missing``. Both write nothing and move no
position. No second request is made to "get the rest" or to try another shape.

**Which requests.** Every request item whose answers moved in the window: the query carries no
floor on the request's own creation date (the owner removed the ``sys_created_on`` cut-off,
2026-11-06). The baseline still says where the coverage *starts* - the first round reads from it,
by the answers' own clocks - but a request that was created long ago and has an answer changed
in the window is read like any other.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.servicenow_feed import ServiceNowFeedBaseline
from app.models.servicenow_plans import RequestVariable
from app.models.sync import SyncRun
from app.services.servicenow.conversion import (
    format_servicenow_timestamp,
    parse_servicenow_datetime,
)
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.registry import SourceDef, get_registry, is_blank
from app.services.sync import watermark
from app.services.sync.cursor import SyncCursor, source_value
from app.services.sync.feeds import (
    FEED_SOURCE,
    GLOBAL_FAILURES,
    PLAN_CURSOR_TABLES,
    RoundContext,
    cursor_text,
    global_failure,
    table_failure,
)
from app.services.sync.plan_support import (
    BASELINE_MISSING,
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

SOURCE_KEY = "request_variables"
RUN_TYPE = "variables_sync"

#: The ``sync_state`` table names of the two logical positions.
OWNERSHIP_CURSOR, OPTION_CURSOR, DEFINITION_CURSOR = PLAN_CURSOR_TABLES["sc_item_option_mtom"]

#: What every row of the answer must carry, or the answer is not the shape asked for.
REQUIRED_KEYS: tuple[str, ...] = (
    "sys_id",
    "sys_updated_on",
    "request_item",
    "sc_item_option",
    "sc_item_option.sys_updated_on",
    "sc_item_option.value",
    "sc_item_option.item_option_new",
    "sc_item_option.item_option_new.name",
)

#: ServiceNow's own variable type codes (``item_option_new.type``) the dialog formats by. Anything
#: else - or no code at all - is text, and is shown as it was stored.
_KIND_BY_TYPE: dict[str, str] = {
    "1": "boolean",  # Yes / No
    "7": "boolean",  # CheckBox
    "4": "number",  # Numeric Scale
    "8": "reference",  # Reference
    "21": "reference",  # List Collector
    "30": "reference",  # Requested For
    "25": "masked",  # Masked
}

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]+$")


def kind_of(type_code: str | None, *, masked: bool) -> str:
    if masked:
        return "masked"
    return _KIND_BY_TYPE.get((type_code or "").strip(), "text")


def _contract_scope(source: SourceDef) -> list[str]:
    """The conditions that narrow the plan to the questions CloudVision shows.

    ``question_prefix``: only definitions whose text starts so ("Additional Amount of": the four
    budget questions of "Increase Your Budget"), instead of every variable of every request - the
    instance's ``sc_item_option`` holds hundreds of thousands of answers nobody here reads.
    ``catalog_item_binding``: the profile's own catalogue item (a local sys_id, never copied from
    the demonstration to the company); a profile that has not bound one is narrowed by the prefix
    alone.
    Neither value may carry the characters that start another condition or another query.
    """
    scope: list[str] = []
    prefix = str(source.plan("question_prefix", "") or "").strip()
    if prefix:
        _refuse_query_syntax("question_prefix", prefix)
        scope.append(f"sc_item_option.item_option_new.question_textSTARTSWITH{prefix}")
    binding = str(source.plan("catalog_item_binding", "") or "").strip()
    if binding:
        item = get_registry().binding(binding)
        if item:
            _refuse_query_syntax(binding, item)
            scope.append(f"request_item.cat_item={item}")
    return scope


def _refuse_query_syntax(label: str, value: str) -> None:
    if "^" in value or "\n" in value:
        raise CapabilityMissing(f"{label} holds a character that would start another condition")


def build_query(
    source: SourceDef,
    *,
    ownership_from: datetime,
    option_from: datetime,
    window_to: datetime,
    definition_from: datetime | None = None,
) -> str:
    """The one query: the scope, and any of the three clocks moving in ``[from, T]``.

    ``^NQ`` starts a new query and its result is the union of the branches; a condition written on
    one branch does not apply to the other. So the whole scope - and the upper bound - are written
    on **both**, and neither branch can return a row from after the round's moment or from outside
    the scope. The ordering is only for a stable answer: the position never depends on it.
    """
    scope = list(source.plan("scope", []))
    for name in source.plan("exclude_names", []):
        if not _IDENTIFIER.match(str(name)):
            raise CapabilityMissing(
                f"exclude_names holds a name that is not a field name: {name!r}"
            )
        scope.append(f"sc_item_option.item_option_new.name!={name}")
    scope.extend(_contract_scope(source))
    head = "^".join(scope)
    upper = format_servicenow_timestamp(window_to)
    ownership = (
        f"{head}^sys_updated_on>={format_servicenow_timestamp(ownership_from)}"
        f"^sys_updated_on<={upper}"
    )
    option = (
        f"{head}^sc_item_option.sys_updated_on>={format_servicenow_timestamp(option_from)}"
        f"^sc_item_option.sys_updated_on<={upper}"
    )
    branches = [ownership, option]
    if definition_from is not None:
        branches.append(
            f"{head}^sc_item_option.item_option_new.sys_updated_on>="
            f"{format_servicenow_timestamp(definition_from)}"
            f"^sc_item_option.item_option_new.sys_updated_on<={upper}"
        )
    return "^NQ".join(branches) + "^ORDERBYsys_updated_on^ORDERBYsys_id"


def requested_fields(source: SourceDef) -> list[str]:
    return list(
        dict.fromkeys(
            [*source.plan("request_fields", []), *source.plan("optional_request_fields", [])]
        )
    )


def validate_shape(records: Sequence[Mapping[str, Any]]) -> None:
    """Refuse an answer whose rows lack a key that was asked for. Nothing is stored from it."""
    for record in records:
        missing = [key for key in REQUIRED_KEYS if key not in record]
        if missing:
            raise CapabilityMissing(
                "sc_item_option_mtom: the answer lacks the dot-walked field(s) "
                f"{', '.join(missing)}: the account may not be allowed to read them, or the "
                "instance ignored them. Nothing was written and the position did not move."
            )


def _text(payload: Any) -> str | None:
    value = source_value(payload)
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _display(payload: Any) -> str | None:
    if isinstance(payload, Mapping) and "display_value" in payload:
        text = payload.get("display_value")
        return str(text) if text not in (None, "") else None
    return None


def _instant(payload: Any) -> datetime | None:
    text = _text(payload)
    return parse_servicenow_datetime(text) if text is not None else None


def parse_rows(
    source: SourceDef, records: Sequence[Mapping[str, Any]], run_id: int | None
) -> list[dict[str, Any]]:
    """One projection row per ownership of the answer, in the form the table keeps."""
    patterns = [str(item) for item in source.plan("masked_name_patterns", [])]
    masked_name = re.compile("|".join(re.escape(item) for item in patterns), re.IGNORECASE)
    never = {str(item).strip().lower() for item in source.plan("exclude_names", [])}
    rows: list[dict[str, Any]] = []
    for record in records:
        ownership = _text(record.get("sys_id"))
        request = _text(record.get("request_item"))
        name = (_text(record.get("sc_item_option.item_option_new.name")) or "").strip()
        updated = _instant(record.get("sys_updated_on"))
        if not ownership or not request or not name or updated is None:
            # Not an answer of a request, or not one this plan can place. Said, not guessed.
            continue
        if name.lower() in never:
            # The query already says `name!=...`; an instance that ignored the condition does not
            # get these technical payloads into the table.
            continue
        type_code = _text(record.get("sc_item_option.item_option_new.type"))
        secret = bool(patterns) and bool(masked_name.search(name)) or (type_code or "") == "25"
        raw = _text(record.get("sc_item_option.value"))
        empty = is_blank(raw)
        label_payload = record.get("sc_item_option.item_option_new")
        label = _display(label_payload)
        order_text = _text(record.get("sc_item_option.item_option_new.order"))
        rows.append(
            {
                "ownership_sys_id": ownership,
                "request_sys_id": request,
                "option_sys_id": _text(record.get("sc_item_option")),
                "definition_sys_id": _text(label_payload),
                "variable_name": name,
                "variable_label": label if label and label != name else None,
                "variable_type": type_code,
                "variable_order": int(order_text)
                if order_text and order_text.lstrip("-").isdigit()
                else None,
                "value_kind": kind_of(type_code, masked=secret),
                "value_text": None if (empty or secret) else raw,
                "is_empty": empty,
                "masked": secret and not empty,
                "ownership_created_on": _instant(record.get("sys_created_on")),
                "ownership_updated_on": updated,
                "option_created_on": _instant(record.get("sc_item_option.sys_created_on")),
                "option_updated_on": _instant(record.get("sc_item_option.sys_updated_on")),
                "run_id": run_id,
            }
        )
    return rows


def newest_per_ownership(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per ownership: the one whose clocks are newest, when an answer repeats one.

    A union of two branches should not repeat a row, but a statement that inserts the same key
    twice fails whole, and one row must not be able to take a window down. The order of the
    answer is kept for the rest.
    """
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in rows:
        key = row["ownership_sys_id"]
        held = best.get(key)
        if held is None:
            order.append(key)
            best[key] = row
        elif _clocks(row) >= _clocks(held):
            best[key] = row
    return [best[key] for key in order]


def _clocks(row: Mapping[str, Any]) -> tuple[datetime, datetime]:
    floor = datetime.min.replace(tzinfo=row["ownership_updated_on"].tzinfo)
    return row["ownership_updated_on"], row.get("option_updated_on") or floor


class RequestVariablesPlan:
    """The request-variables read: one table, one request, one projection."""

    table = "sc_item_option_mtom"

    def run(self, ctx: RoundContext) -> PlanTableResult:
        outcome = PlanTableResult(self.table, window_to=ctx.window_to)
        source = get_registry().source(SOURCE_KEY)
        if not source.enabled:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = DISABLED
            return outcome

        with ctx.session_factory() as session:
            baseline = session.get(ServiceNowFeedBaseline, self.table)
            ownership = self._position(session, OWNERSHIP_CURSOR)
            option = self._position(session, OPTION_CURSOR)
            definition = self._position(session, DEFINITION_CURSOR)
        if baseline is None or ownership is None or option is None:
            outcome.status = STATUS_FAILED
            outcome.blockage = BASELINE_MISSING
            outcome.error_summary = (
                f"{self.table}: no baseline. Run `python -m app.jobs.servicenow_feed --bootstrap "
                f"{self.table}` to say where the request variables' coverage starts; it is not "
                "read until then."
            )
            return outcome

        claim = ctx.claim(self.table)
        if claim is not None and not claim.granted:
            outcome.status = STATUS_SKIPPED
            outcome.blockage = SLOT_CLAIMED
            outcome.error_summary = (
                f"{self.table}: already requested in the slot starting {claim.slot.start}"
            )
            return outcome

        # A database that predates the question's clock has no third position: it starts from the
        # oldest the plan has already vouched for, which is the most it can honestly claim.
        if definition is None:
            definition = SyncCursor(updated_at=min(ownership.updated_at, option.updated_at))
        outcome.position_before = ownership
        outcome.window_from = (
            min(ownership.updated_at, option.updated_at, definition.updated_at) - ctx.overlap
        )
        query = build_query(
            source,
            ownership_from=ownership.updated_at - ctx.overlap,
            option_from=option.updated_at - ctx.overlap,
            window_to=ctx.window_to,
            definition_from=definition.updated_at - ctx.overlap,
        )
        outcome.run_id = open_run(
            ctx.session_factory,
            run_type=RUN_TYPE,
            table=self.table,
            window_from=outcome.window_from,
            window_to=ctx.window_to,
            metadata={
                "plan": source.plan("plan"),
                "capability": source.plan("capability"),
                "page_limit": ctx.limit,
                "strict_single_request": True,
                "ownership_from": (ownership.updated_at - ctx.overlap).isoformat(),
                "option_from": (option.updated_at - ctx.overlap).isoformat(),
                "definition_from": (definition.updated_at - ctx.overlap).isoformat(),
                "window_to": ctx.window_to.isoformat(),
                "baseline": baseline.baseline_at.isoformat(),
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
            rows = parse_rows(source, records, outcome.run_id)
            self._commit(ctx, outcome, rows)
        except GLOBAL_FAILURES as exc:
            aborted = global_failure(outcome, exc)
            self._fail(ctx, outcome, claim)
            raise aborted from exc
        except CutOff as exc:
            outcome.status = STATUS_FAILED
            outcome.blockage = exc.blockage
            outcome.error_summary = str(exc)
            self._fail(ctx, outcome, claim)
            logger.error(
                "servicenow_variables_blocked",
                extra={
                    "component": "servicenow_variables",
                    "blockage": exc.blockage,
                    "reason": exc.reason,
                    "page_limit": ctx.limit,
                    "records_received": outcome.received,
                },
            )
            return outcome
        except CapabilityMissing as exc:
            outcome.status = STATUS_FAILED
            outcome.blockage = CAPABILITY_MISSING
            outcome.error_summary = str(exc)
            self._fail(ctx, outcome, claim)
            logger.error(
                "servicenow_variables_capability_missing",
                extra={"component": "servicenow_variables", "error": str(exc)[:300]},
            )
            return outcome
        except (ServiceNowError, ValueError, SQLAlchemyError) as exc:
            table_failure(outcome, exc)
            self._fail(ctx, outcome, claim)
            logger.error(
                "servicenow_variables_failed",
                extra={"component": "servicenow_variables", "error": outcome.error_summary},
            )
            return outcome

        ctx.settle(self.table, claim, ok=True, run_id=outcome.run_id)
        logger.info(
            "servicenow_variables_completed",
            extra={
                "component": "servicenow_variables",
                "run_id": outcome.run_id,
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                **{key: value for key, value in outcome.detail.items() if isinstance(value, int)},
            },
        )
        return outcome

    # -- persistence -------------------------------------------------------------

    @staticmethod
    def _position(session: Session, table: str) -> SyncCursor | None:
        try:
            return watermark.require_cursor(session, source_table=table, source_name=FEED_SOURCE)
        except watermark.SyncWatermarkMissingError:
            return None

    def _fail(self, ctx: RoundContext, outcome: PlanTableResult, claim: Any) -> None:
        close_run(
            ctx.session_factory,
            outcome.run_id or 0,
            STATUS_FAILED,
            extra={
                "http_requests": outcome.requests,
                "records_received": outcome.received,
                "blockage": outcome.blockage,
                "position_before": cursor_text(outcome.position_before),
            },
            error_summary=outcome.error_summary,
            seen=outcome.received,
        )
        ctx.settle(self.table, claim, ok=False, run_id=outcome.run_id)

    def _commit(
        self, ctx: RoundContext, outcome: PlanTableResult, rows: list[dict[str, Any]]
    ) -> None:
        """The rows, both positions and the run record, in one transaction.

        A failure anywhere in it leaves none of the three: a position never describes rows that are
        not there, and the window is read again next round.
        """
        moment = ctx.window_to
        rows = newest_per_ownership(rows)
        with ctx.session_factory() as session, session.begin():
            known = self._known(session, [row["ownership_sys_id"] for row in rows])
            keep: list[dict[str, Any]] = []
            ignored = 0
            for row in rows:
                if row["ownership_sys_id"] in known:
                    keep.append(row)
                elif row["is_empty"]:
                    # Never stored, and nothing to clear: an empty placeholder is not kept.
                    ignored += 1
                else:
                    keep.append(row)
            written: set[str] = set()
            for start in range(0, len(keep), 500):
                written |= self._upsert(session, keep[start : start + 500])
            # What the database *did*, not what was offered: a copy the stored version outranks
            # (an older ownership, or an older copy of the same answer) is discarded, said so, and
            # not counted as a write.
            inserted = updated = cleared = discarded = 0
            for row in keep:
                if row["ownership_sys_id"] not in written:
                    discarded += 1
                elif row["ownership_sys_id"] not in known:
                    inserted += 1
                elif row["is_empty"]:
                    cleared += 1
                else:
                    updated += 1
            for table in (OWNERSHIP_CURSOR, OPTION_CURSOR, DEFINITION_CURSOR):
                watermark.set_cursor(
                    session,
                    source_table=table,
                    cursor=SyncCursor(updated_at=moment, sys_id=None),
                    run_id=outcome.run_id,
                    source_name=FEED_SOURCE,
                )
            outcome.position_after = SyncCursor(updated_at=moment, sys_id=None)
            outcome.written = inserted + updated + cleared
            outcome.detail.update(
                {
                    "inserted": inserted,
                    "updated": updated,
                    "cleared": cleared,
                    "ignored_empty_unknown": ignored,
                    "discarded": discarded,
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
                    "position_before": cursor_text(outcome.position_before),
                    "position_after": cursor_text(outcome.position_after),
                    **outcome.detail,
                },
                seen=outcome.received,
                inserted=inserted,
                updated=updated + cleared,
            )

    @staticmethod
    def _known(session: Session, ids: Sequence[str]) -> set[str]:
        if not ids:
            return set()
        found = session.execute(
            select(RequestVariable.ownership_sys_id).where(
                RequestVariable.ownership_sys_id.in_(list(ids))
            )
        ).scalars()
        return set(found)

    @staticmethod
    def _upsert(session: Session, rows: list[dict[str, Any]]) -> set[str]:
        """Write the rows the stored versions do not outrank; the ownerships actually written."""
        if not rows:
            return set()
        statement = pg_insert(RequestVariable).values(rows)
        excluded = statement.excluded
        columns = [
            "request_sys_id",
            "option_sys_id",
            "definition_sys_id",
            "variable_name",
            "variable_label",
            "variable_type",
            "variable_order",
            "value_kind",
            "value_text",
            "is_empty",
            "masked",
            "ownership_created_on",
            "ownership_updated_on",
            "option_created_on",
            "option_updated_on",
            "run_id",
        ]
        result = session.execute(
            statement.on_conflict_do_update(
                index_elements=[RequestVariable.ownership_sys_id],
                set_={name: excluded[name] for name in columns} | {"fetched_at": _now()},
                # An older copy never replaces a newer one. The ownership row *is* the
                # relationship, so its own clock decides whether the relationship is newer. The
                # answer's clock orders only that answer: it is compared when the ownership still
                # points at the same answer (a row that arrives without the answer's clock cannot
                # show it is newer, so it does not replace one that has it), and not when the
                # ownership was re-linked to another answer - a newer ownership pointing at an
                # answer last touched long ago is still the newer relationship.
                where=and_(
                    RequestVariable.ownership_updated_on <= excluded.ownership_updated_on,
                    or_(
                        RequestVariable.option_sys_id.is_distinct_from(excluded.option_sys_id),
                        RequestVariable.option_updated_on.is_(None),
                        RequestVariable.option_updated_on <= excluded.option_updated_on,
                    ),
                ),
            ).returning(RequestVariable.ownership_sys_id)
        )
        return {str(ownership) for ownership in result.scalars()}


def _now() -> Any:
    from sqlalchemy import func

    return func.now()


def _shape(query: str) -> str:
    from app.services.servicenow.client import query_shape

    return query_shape(query) or ""


__all__ = [
    "DEFINITION_CURSOR",
    "OPTION_CURSOR",
    "OWNERSHIP_CURSOR",
    "REQUIRED_KEYS",
    "RUN_TYPE",
    "SOURCE_KEY",
    "RequestVariablesPlan",
    "build_query",
    "kind_of",
    "newest_per_ownership",
    "parse_rows",
    "requested_fields",
    "validate_shape",
]
