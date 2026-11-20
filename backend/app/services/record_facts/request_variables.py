"""What did each request's catalogue form say?

A request item's *variables* - the answers on the form the requester filled in - are not columns
of ``sc_req_item``, but the request's own read can ask for them BY NAME: ``variables.requested_cpu``
is a field of the one ``sc_req_item`` request like any other (the owner, 2026-11-07, replacing the
second request to ``sc_item_option_mtom`` and its three clocks). The registry's attribute fields of
the ``request_item`` source whose source is ``variables.<name>`` are exactly the variables
CloudVision asks for; the mirror keeps each answer, as the text it arrived as, under
``sc_req_item.attributes``. Changing a variable moves the request's own ``sys_updated_on`` (the
owner checked it on the instance), so the request's window sees every change. This step joins
nothing else: it reads those attributes and turns the answers into the facts the dashboards read.

**It does not ask ServiceNow.** It reads PostgreSQL and nothing else.

What the form said is turned into facts by :mod:`app.services.record_facts.forms` and stored in
``request_item_variables`` along with the variables they were read from, as the evidence - and only
those: a form can carry anything its owners thought to ask, and what is kept is the evidence for the
facts, not a copy of the form.

**What an attribute can say.** A key the request's attributes carry with a value is an answer; a key
carried *empty* is an answer that was cleared (the fact it fed goes with it); a key the request does
not carry says nothing - the instance did not return it (a catalogue item without that variable, a
request read before the field was added), so what the fact stored is kept. ``0`` and ``false`` are
answers. A request whose form has no variables at all is still read: its title and description may
carry the project and an explicit block of resources.

The urgent flag is the product's own definition: the catalogue variable
``is_an_urgent_production_issue``, a *checkbox* - checked is Urgent, unchecked is Normal. The
Requests dashboard reads it from the request's own column (``urgent_production_issue_raw``, kept by
the same read); this step only adds the answer when a registry attribute carries it, and a form
that does not is stored as unanswered, which the dashboard treats as unclassified and never as
normal. A missing answer is not read as "unchecked": nothing on the instance proves the form would
have stored one.

**When a request is decided again.** A request with no row yet; one that moved since (its
``sys_updated_on`` is newer than the one the row was decided at); and one whose attributes carry a
variable name the row has not been decided with - a name appeared (a re-read after the registry
gained a field). Nothing else: an attribute is never removed from a request (a cleared answer is
carried as empty), so a name the attributes do not carry says nothing, and what a row stored from an
earlier source - the old projection of ``sc_item_option_mtom``, the title, the description - is kept
until a carried answer replaces it. That is what makes the switch from the old plan safe in any
order: a row decided before the attributes were re-read is not wiped by the step running first.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.models.record_facts import RequestItemVariables
from app.services.record_facts.forms import RESOURCES, FormMapping, read_form
from app.services.record_facts.results import STEP_DISABLED, StepResult
from app.services.servicenow.registry import get_registry

logger = get_logger(__name__)

STEP = "request_variables"

#: The registry source whose attribute fields name the variables read.
SOURCE_KEY = "request_item"

#: Why the step did nothing: the registry asks for no variable by name.
REASON_NO_VARIABLE_FIELDS = "no_variable_fields"

#: The most request items one run decides. Local work, so this only bounds a first fill.
MAX_PER_RUN = 5000

_CHUNK = 500


def held_answers(attributes: object, fields: Mapping[str, str]) -> dict[str, str | None]:
    """``lower-cased variable name -> text, or None when cleared`` the attributes hold.

    ``fields`` maps an attribute key to the variable it carries. A key the attributes do not hold
    is absent from the result (it says nothing); a key held empty maps to ``None`` (cleared).
    """
    if not isinstance(attributes, Mapping):
        return {}
    found: dict[str, str | None] = {}
    for key, name in fields.items():
        if key not in attributes:
            continue
        value = attributes[key]
        if isinstance(value, Mapping):  # a value kept as text and flagged unreadable
            value = value.get("value")
        found[name] = None if value is None or not str(value).strip() else str(value)
    return found


class RequestVariablesService:
    """Decides the catalogue form of each request the mirror holds, and stores it."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        mapping: FormMapping,
        lookback_days: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session_factory = session_factory
        self._mapping = mapping
        self._lookback = timedelta(days=lookback_days)
        self._clock = clock

    # -- what is owed ---------------------------------------------------------

    def _candidates(self, session: Session, now: datetime, fields: Mapping[str, str]) -> list[Any]:
        """The requests whose form may now be decided or corrected.

        Three kinds, and nothing else: a request with **no row yet**; a request **that moved**
        since its row was decided; and one whose attributes carry a **name** the row was not decided
        with - a variable that appeared (a re-read after the registry gained the field).
        """
        return list(
            session.execute(
                text(
                    """
                    SELECT r.sys_id, r.short_description, r.description, r.sys_updated_on,
                           r.attributes, v.variables, v.projection_names,
                           (v.request_item_sys_id IS NOT NULL) AS has_row
                    FROM sc_req_item r
                    LEFT JOIN request_item_variables v ON v.request_item_sys_id = r.sys_id
                    CROSS JOIN LATERAL (
                        -- The variable names this request's attributes carry now.
                        SELECT COALESCE(array_agg(m.name ORDER BY m.name), '{}'::text[]) AS names
                        FROM unnest(CAST(:keys AS text[]), CAST(:names AS text[])) AS m(key, name)
                        WHERE r.attributes ? m.key
                    ) p
                    WHERE r.opened_at >= :since
                      AND (
                        v.request_item_sys_id IS NULL
                        OR v.source_updated_at < r.sys_updated_on
                        -- A name the attributes carry and the row was not decided with. (A name
                        -- the attributes do not carry says nothing: attributes are never removed.)
                        OR NOT (p.names <@ v.projection_names)
                      )
                    ORDER BY r.opened_at DESC, r.sys_id
                    LIMIT :limit
                    """
                ),
                {
                    "since": now - self._lookback,
                    "keys": list(fields),
                    "names": list(fields.values()),
                    "limit": MAX_PER_RUN,
                },
            ).all()
        )

    # -- the step -------------------------------------------------------------

    def run(self) -> StepResult:
        result = StepResult(step=STEP)
        now = self._clock()
        fields = get_registry().source(SOURCE_KEY).variable_attributes()
        if not fields:
            result.status = STEP_DISABLED
            result.reason = REASON_NO_VARIABLE_FIELDS
            return result
        with self._session_factory() as session:
            candidates = self._candidates(session, now, fields)
        result.considered = len(candidates)
        for start in range(0, len(candidates), _CHUNK):
            self._decide(candidates[start : start + _CHUNK], fields, now, result)
        return result

    def _decide(
        self, batch: list[Any], fields: Mapping[str, str], now: datetime, result: StepResult
    ) -> None:
        rows = []
        for item in batch:
            # What a request already stored is kept; the attributes' answers replace it by name,
            # and a name they hold as cleared is removed, so an answer cleared on the instance is
            # gone and not remembered.
            variables: dict[str, str] = dict(item.variables or {}) if item.has_row else {}
            current = held_answers(item.attributes, fields)
            # Only what the attributes carry changes the stored variables: a name they hold empty is
            # removed, a name they hold with a value replaces the stored one. A name they do not
            # carry - from an earlier source, the title, the description - is not touched.
            for name, value in current.items():
                if value is None:
                    variables.pop(name, None)
                else:
                    variables[name] = value
            names = sorted({*(item.projection_names or ()), *current})
            rows.append(self._row(item, variables, now, projection_names=names))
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

    def _row(
        self,
        item: Any,
        variables: dict[str, str],
        now: datetime,
        *,
        projection_names: list[str],
    ) -> dict[str, Any]:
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
            # Every name the attributes have held for this request, answered or cleared, so the
            # next decision notices only a name that is new.
            "projection_names": projection_names,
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
    "MAX_PER_RUN",
    "REASON_NO_VARIABLE_FIELDS",
    "SOURCE_KEY",
    "STEP",
    "RequestVariablesService",
    "held_answers",
]
