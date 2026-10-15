"""What did each request's catalogue form say?

A request item's *variables* - the answers on the form the requester filled in - are not columns
of ``sc_req_item`` and are not in an ordinary Table API read of it. They live in three tables:
``sc_item_option_mtom`` links a request item to its answers, ``sc_item_option`` holds each
answer's value, and ``item_option_new`` names the question. Variables that belong to a variable
set are stored the same way and linked the same way, so reading those three covers them too.

This step reads them, in batches and never one request at a time, for the request items that need
it: those with no row yet, those the instance changed after the form was last read, and open ones
once a day (a variable is edited on the item, not always on the record the mirror watches),
and those whose urgent answer itself changed after the form was last read - an answer is its own
record with its own ``sys_updated_on``, which moves when the box is ticked or cleared even though
the request's does not. What
the form said is turned into facts by :mod:`app.services.record_facts.forms` and stored in
``request_item_variables`` along with the variables they were read from, as the evidence - and
only those: a form can carry anything its owners thought to ask, and what is kept is the evidence
for the facts, not a copy of the form.

The urgent flag is the product's own definition: the catalogue variable
``is_an_urgent_production_issue``, a *checkbox* - checked is Urgent, unchecked is Normal. A form
that does not carry it - a request of a catalogue item that has no such variable, or one created
without the form, which stores no answers at all - or whose answer is not a checkbox's, is stored
as unanswered, which the dashboard treats as unclassified and never as normal. A missing answer is
not read as "unchecked": nothing on the instance proves the form would have stored one. A
request whose form has no variables at all is still read: its title and description may
carry the project and an explicit block of resources.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, false, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.record_facts import RequestItemVariables
from app.models.servicenow import RequestItem
from app.services.record_facts.forms import RESOURCES, FormMapping, read_form
from app.services.record_facts.results import STEP_FAILED, StepResult
from app.services.record_facts.source import (
    PAGE_SIZE,
    chunked,
    in_clause,
    reference_value,
    text_value,
)
from app.services.servicenow import access
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import parse_servicenow_datetime
from app.services.servicenow.exceptions import ServiceNowError
from app.services.servicenow.sanitizer import sanitize_message

logger = get_logger(__name__)

STEP = "request_variables"

#: An item that is not closed is read again after this long, whether or not the mirror moved.
RECHECK_OPEN_AFTER = timedelta(days=1)

#: The most request items one run reads.
MAX_PER_RUN = 500

#: How far back an *answer's* own change is looked for, every run. A cycle that missed a few runs
#: still finds a box ticked in the days it was away; beyond that, the daily recheck of open items
#: is what catches up.
ANSWER_CHANGE_WINDOW = timedelta(days=3)

#: How long the identity of the urgent question is remembered. It changes when the catalogue is
#: edited, which is rare, and one read of it a day is plenty.
DEFINITION_CACHE = timedelta(days=1)

#: Every answer of one form is one row; this bounds how many a single page holds.
_OPTION_BATCH = 100


class RequestVariablesService:
    """Reads the catalogue form of each request item that needs it, and stores what it said."""

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        *,
        mapping: FormMapping,
        lookback_days: int,
        batch_size: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._session_factory = session_factory
        self._mapping = mapping
        self._lookback = timedelta(days=lookback_days)
        self._batch_size = batch_size
        self._clock = clock
        #: Question definitions already read this run: ``item_option_new.sys_id -> name``.
        self._question_names: dict[str, str] = {}
        #: The urgent question's definition ids, and when they were read.
        self._urgent_definitions: tuple[datetime, list[str]] | None = None

    # -- what is owed ---------------------------------------------------------

    def _candidates(
        self, session: Session, now: datetime, changed_answers: frozenset[str] = frozenset()
    ) -> list[Any]:
        owed = or_(
            RequestItemVariables.request_item_sys_id.is_(None),
            RequestItemVariables.source_updated_at < RequestItem.sys_updated_on,
            and_(
                RequestItem.u_new_status.is_distinct_from("closed"),
                RequestItemVariables.checked_at < now - RECHECK_OPEN_AFTER,
            ),
            # The urgent answer changed after the form was last read (see `changed_answers`).
            RequestItem.sys_id.in_(changed_answers) if changed_answers else false(),
        )
        return list(
            session.execute(
                select(
                    RequestItem.sys_id,
                    RequestItem.short_description,
                    RequestItem.description,
                    RequestItem.sys_updated_on,
                )
                .select_from(RequestItem.__table__)
                .outerjoin(
                    RequestItemVariables.__table__,
                    RequestItemVariables.request_item_sys_id == RequestItem.sys_id,
                )
                .where(RequestItem.opened_at >= now - self._lookback, owed)
                .order_by(RequestItem.opened_at.desc(), RequestItem.sys_id)
                .limit(MAX_PER_RUN)
            ).all()
        )

    # -- reading ServiceNow ---------------------------------------------------

    def read_variables(self, item_ids: list[str]) -> dict[str, dict[str, str]]:
        """``request item sys_id -> {lower-cased variable name: value}`` for a batch.

        Three reads, each over the whole batch: the links, then the answers they point at, then
        the names of the questions those answers belong to (cached for the run - a catalogue has
        far fewer questions than answers).
        """
        links: dict[str, list[str]] = {}
        for record in self._client.iter_records(
            "sc_item_option_mtom",
            query=f"{in_clause('request_item', item_ids)}^ORDERBYsys_id",
            fields=["request_item", "sc_item_option"],
            page_size=PAGE_SIZE,
        ):
            item = reference_value(record.get("request_item"))
            option = reference_value(record.get("sc_item_option"))
            if item and option:
                links.setdefault(item, []).append(option)

        option_ids = sorted({option for options in links.values() for option in options})
        answers: dict[str, tuple[str | None, str]] = {}
        for chunk in chunked(option_ids, _OPTION_BATCH):
            for record in self._client.iter_records(
                "sc_item_option",
                query=f"{in_clause('sys_id', chunk)}^ORDERBYsys_id",
                fields=["sys_id", "item_option_new", "value"],
                page_size=PAGE_SIZE,
            ):
                identity = reference_value(record.get("sys_id"))
                if identity:
                    answers[identity] = (
                        reference_value(record.get("item_option_new")),
                        text_value(record.get("value")) or "",
                    )

        self._learn_questions({question for question, _ in answers.values() if question})

        found: dict[str, dict[str, str]] = {item: {} for item in item_ids}
        for item, options in links.items():
            variables = found.setdefault(item, {})
            for option in options:
                question, value = answers.get(option, (None, ""))
                name = self._question_names.get(question or "")
                # The first non-empty answer to a name wins; a second, empty one never erases it.
                if name and value.strip() and name not in variables:
                    variables[name] = value
        return found

    def _learn_questions(self, question_ids: set[str]) -> None:
        unknown = sorted(question_ids - self._question_names.keys())
        for chunk in chunked(unknown, _OPTION_BATCH):
            for record in self._client.iter_records(
                "item_option_new",
                query=f"{in_clause('sys_id', chunk)}^ORDERBYsys_id",
                fields=["sys_id", "name"],
                page_size=PAGE_SIZE,
            ):
                identity = reference_value(record.get("sys_id"))
                name = (text_value(record.get("name")) or "").strip().lower()
                if identity:
                    # An unnamed question (a label, a container) is remembered as such, so it
                    # is not asked about again.
                    self._question_names[identity] = name

    def urgent_definition_ids(self, now: datetime) -> list[str]:
        """The ids of the urgent question's definitions - usually one - from the catalogue."""
        if self._urgent_definitions and now - self._urgent_definitions[0] < DEFINITION_CACHE:
            return self._urgent_definitions[1]
        names = [name for name in self._mapping.urgent if name.replace("_", "").isalnum()]
        if not names:
            return []
        query = "^OR".join(f"name={name}" for name in names)
        ids = sorted(
            {
                identity
                for record in self._client.iter_records(
                    "item_option_new",
                    query=f"{query}^ORDERBYsys_id",
                    fields=["sys_id", "name"],
                    page_size=PAGE_SIZE,
                )
                if (identity := reference_value(record.get("sys_id")))
            }
        )
        self._urgent_definitions = (now, ids)
        return ids

    def changed_answers(self, now: datetime) -> dict[str, datetime]:
        """``request item sys_id -> when its urgent answer last changed``, for recent changes.

        A form's answers are records of their own, with their own ``sys_updated_on``; the request
        item's does not move when somebody ticks or clears the box afterwards, so the mirror alone
        cannot say the stored facts went stale. Two small reads - the answers to the urgent
        question changed in the window, then the requests they belong to - and nothing at all when
        none changed.
        """
        definitions = self.urgent_definition_ids(now)
        if not definitions:
            return {}
        since = (now - ANSWER_CHANGE_WINDOW).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
        updated: dict[str, datetime] = {}
        for record in self._client.iter_records(
            "sc_item_option",
            query=(
                f"{in_clause('item_option_new', definitions)}^sys_updated_on>={since}^ORDERBYsys_id"
            ),
            fields=["sys_id", "sys_updated_on"],
            page_size=PAGE_SIZE,
        ):
            identity = reference_value(record.get("sys_id"))
            changed = parse_servicenow_datetime(text_value(record.get("sys_updated_on")))
            if identity and changed:
                updated[identity] = changed
        if not updated:
            return {}

        owners: dict[str, datetime] = {}
        for chunk in chunked(sorted(updated), _OPTION_BATCH):
            for record in self._client.iter_records(
                "sc_item_option_mtom",
                query=f"{in_clause('sc_item_option', chunk)}^ORDERBYsys_id",
                fields=["request_item", "sc_item_option"],
                page_size=PAGE_SIZE,
            ):
                item = reference_value(record.get("request_item"))
                option = reference_value(record.get("sc_item_option"))
                if item and option and option in updated:
                    owners[item] = max(updated[option], owners.get(item, updated[option]))
        return owners

    def _stale_by_answer(self, session: Session, changes: dict[str, datetime]) -> frozenset[str]:
        """The requests among ``changes`` whose stored facts were read before the change."""
        if not changes:
            return frozenset()
        rows = session.execute(
            select(RequestItemVariables.request_item_sys_id, RequestItemVariables.checked_at).where(
                RequestItemVariables.request_item_sys_id.in_(list(changes))
            )
        ).all()
        return frozenset(row[0] for row in rows if row[1] < changes[row[0]])

    # -- the step -------------------------------------------------------------

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        now = self._clock()
        try:
            with access.purpose(access.PURPOSE_REQUEST_VARIABLES):
                changes = self.changed_answers(now)
        except ServiceNowError as exc:
            # The recheck of open items still catches up; this run just reads without it.
            changes = {}
            logger.warning(
                "record_facts_answer_changes_unavailable",
                extra={"component": "record_facts", "error": sanitize_message(exc)},
            )
        with self._session_factory() as session:
            stale = self._stale_by_answer(session, changes)
            candidates = self._candidates(session, now, stale)
        result.considered = len(candidates)
        result.detail["answers_changed"] = len(stale)
        if not candidates:
            return result

        try:
            with access.purpose(access.PURPOSE_REQUEST_VARIABLES):
                for batch in chunked(candidates, self._batch_size):
                    self._read_batch(list(batch), now, result)
        except ServiceNowError as exc:
            result.status = STEP_FAILED
            result.reason = "servicenow_unavailable"
            logger.warning(
                "record_facts_request_variables_failed",
                extra={"component": "record_facts", "error": sanitize_message(exc)},
            )
        return result

    def _read_batch(self, batch: list[Any], now: datetime, result: StepResult) -> None:
        by_item = self.read_variables([row.sys_id for row in batch])
        rows = [self._row(row, by_item.get(row.sys_id, {}), now) for row in batch]
        with self._session_factory() as session, session.begin():
            statement = pg_insert(RequestItemVariables).values(rows)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[RequestItemVariables.request_item_sys_id],
                    set_={
                        column: getattr(statement.excluded, column)
                        for column in rows[0]
                        if column != "request_item_sys_id"
                    },
                )
            )
        result.written += len(rows)

    def _row(self, item: Any, variables: dict[str, str], now: datetime) -> dict[str, Any]:
        facts = read_form(
            variables,
            title=item.short_description,
            description=item.description,
            mapping=self._mapping,
        )
        return {
            "request_item_sys_id": item.sys_id,
            "urgent_production_issue": facts.urgent,
            "project": facts.project,
            "project_source": facts.project_source,
            **{f"{key}_{unit}": facts.resources.get(key) for key, unit in _COLUMNS.items()},
            "resources_source": facts.resources_source,
            "planned_date": facts.planned_date,
            # The evidence for the columns above, and nothing else the form said.
            "variables": {k: v for k, v in variables.items() if k in self._mapping.names()},
            "source_updated_at": item.sys_updated_on,
            "checked_at": now,
        }


#: The resource and the unit suffix of the column that holds it.
_COLUMNS: dict[str, str] = {
    "object_storage": "tb",
    "block_storage": "tb",
    "memory": "gb",
    "cpu": "gb",
}
assert set(_COLUMNS) == set(RESOURCES)

__all__ = [
    "ANSWER_CHANGE_WINDOW",
    "MAX_PER_RUN",
    "RECHECK_OPEN_AFTER",
    "STEP",
    "RequestVariablesService",
]
