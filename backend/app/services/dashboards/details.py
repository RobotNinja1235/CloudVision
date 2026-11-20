"""One record, in full, for the dialog a table row opens.

The dashboards' tables say who and when; this says everything the mirror holds about one ticket,
request or problem, from the same columns the charts read - so the dialog and the number it was
opened from cannot disagree. Read by ``sys_id`` (an identity, never a number or a name), in one
statement per record plus one small lookup for the service's name.

Nothing here is inferred. A time the instance did not record is ``None``; a resource the request
did not ask for is ``None`` and one it asked for with zero is ``0``; an urgent-production-issue
answer that is missing or unreadable is ``None`` (shown as *unknown*), never ``False``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.record_facts import RecordClassification, RequestItemVariables
from app.models.record_taxonomy import PROBLEM_NATURES, TASK_PROBLEM_NATURE
from app.models.servicenow import PROBLEM_TABLE, Incident, Problem, RequestItem
from app.models.servicenow_plans import RequestVariable
from app.services.analytics.common import team_resolution
from app.services.dashboards import common, contacts, first_response_sla, similar_problems, tickets
from app.services.dashboards.request_items import RESOURCES, URGENT
from app.services.dashboards.variables_coverage import variables_coverage
from app.services.dashboards.vocabulary import (
    IMPACT_LABELS,
    LADDER_PROBLEM,
    LADDER_REQUEST,
    LADDER_TICKET,
    PROBLEM_STAGES,
    REQUEST_STAGES,
    TICKET_STAGES,
    request_impact,
    stage_key,
    stage_of,
    ticket_impact,
)
from app.services.record_facts import forms
from app.services.servicenow import presentation, registry, vocabulary
from app.services.servicenow.request_names import request_name
from app.services.servicenow.visibility import record_state_is_visible, request_state_is_visible


def _declared_shown(source_key: str, field_key: str) -> bool:
    """False only for a field the registry *declares* and has stopped showing or fetching.

    The dialog carries a few fields in code (the text, the project). The registry says that
    removing one - ``fetch = false`` / ``show = false`` - means the old value "is no longer shown
    or exposed": that holds here too, not only in the registry-driven part. A field the registry
    does not declare is the code's to show.
    """
    for item in registry.get_registry().source(source_key).fields:
        if item.key == field_key:
            return bool(item.show and item.fetch and item.resolved)
    return True


def _declared_fetched(source_key: str, field_key: str) -> bool:
    """False only for a field the registry declares and no longer fetches.

    The texts that follow a ticket's description are declared ``show = false`` (they are not rows of
    the field list - they are part of the text), so only ``fetch`` decides whether one is still
    exposed there.
    """
    for item in registry.get_registry().source(source_key).fields:
        if item.key == field_key:
            return bool(item.fetch and item.resolved)
    return True


def _project_shown(source_key: str) -> bool:
    return _declared_shown(source_key, "u_project")


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


#: The fields the dialog draws itself (the core above the registry's) and the registry key each
#: one is read from; a key is looked up in the registry and falls back to itself when the registry
#: does not declare it. The status is the one field every table reads as ``state``.
_CORE_KEYS: dict[str, dict[str, str]] = {
    vocabulary.INCIDENT: {
        "number": "number",
        "short_description": "short_description",
        "description": "description",
        "status": "state",
        "team": "assignment_group",
        "impact": "impact",
        "project": "u_project",
        "service": "business_service",
        "opened_at": "opened_at",
        "first_response": "u_first_response_at",
        "closed_at": "closed_at",
    },
    vocabulary.PROBLEM: {
        "number": "number",
        "short_description": "short_description",
        "description": "description",
        "status": "state",
        "team": "assignment_group",
        "service": "service",
        "opened_at": "work_start",
        "resolved_at": "work_end",
    },
    vocabulary.REQUEST_ITEM: {
        "number": "number",
        "short_description": "short_description",
        "description": "description",
        "status": "state",
        "team": "assignment_group",
        "project": "u_project",
        "service": "business_service",
        "opened_at": "opened_at",
        "closed_at": "closed_at",
    },
}


#: The registry key of the person's name and of the person's phone, by the dialog's own key, for the
#: kinds of record that name one (a ticket its caller, a request its requester).
_CONTACT_KEYS: dict[str, dict[str, str]] = {
    vocabulary.INCIDENT: {"contact_name": "caller_name", "contact_phone": "caller_phone"},
    vocabulary.REQUEST_ITEM: {"contact_name": "requester_name", "contact_phone": "requester_phone"},
}


def _core_names(source_key: str) -> dict[str, str]:
    """The ServiceNow name of each field the dialog draws itself, for the field-names checkbox."""
    declared = {
        item.key: item.source
        for item in registry.get_registry().source(source_key).fields
        if item.source
    }
    names = {
        ui_key: declared.get(registry_key) or registry_key
        for ui_key, registry_key in _CORE_KEYS[source_key].items()
    }
    # The person's name and phone are read from the user the record points to (a dot-walked path);
    # the registry says which: `caller_id.name` / `caller_id.mobile_phone` on a ticket.
    for ui_key, registry_key in _CONTACT_KEYS.get(source_key, {}).items():
        if declared.get(registry_key):
            names[ui_key] = declared[registry_key]
    if source_key == vocabulary.REQUEST_ITEM:
        # A request's own answers are catalogue variables, named by the deployment mapping.
        mapping = forms.load_mapping()
        if mapping.urgent:
            names["urgent"] = f"variables.{mapping.urgent[0]}"
            # A request has no impact field: its Impact is read from the urgent answer.
            names["impact"] = names["urgent"]
        for resource, variable in mapping.resources.items():
            if variable:
                names[resource] = f"variables.{variable[0]}"
        # The cluster is the registry's field of that key (`variables.cluster`).
        if declared.get("cluster"):
            names["cluster"] = declared["cluster"]
    return names


def _registry_view(source_key: str, row: Any) -> dict[str, Any]:
    """The registry-driven part of a dialog: the fields with content and the ones not bound."""
    return {
        "fields": presentation.fields_as_dicts(presentation.shown_fields(source_key, row)),
        "unbound": presentation.unbound_fields(source_key),
        "names": _core_names(source_key),
    }


def _stage(stages: Any, ladder: str, state: object) -> dict[str, Any]:
    """The stage a stored ``state`` is drawn at, and the state itself, so an unknown one shows."""
    stage = stage_of(stages, stage_key(ladder, state))
    return {
        "status_key": stage.key if stage else None,
        "status_label": stage.label if stage else None,
        "status_value": None if state is None else str(state),
    }


def _attribute(row: Any, key: str) -> Any:
    held = getattr(row, "attributes", None) or {}
    return held.get(key)


def _reference_id(value: Any) -> str | None:
    """The identity a reference attribute holds (``{"value": id, "label": name}``), or None."""
    if isinstance(value, dict):
        value = value.get("value")
    text = str(value).strip() if value is not None else ""
    return text or None


def incident_contacts(session: Session, row: Incident) -> list[dict[str, Any]]:
    return [
        contacts.contact(
            session,
            role="caller",
            user_id=row.caller_id,
            snapshot_name=_attribute(row, "caller_name"),
            snapshot_phone=_attribute(row, "caller_phone"),
            snapshot_as_of=row.sys_updated_on,
        ).as_dict()
    ]


def request_contacts(session: Session, item: RequestItem) -> list[dict[str, Any]]:
    return [
        contacts.contact(
            session,
            role="requester",
            user_id=_reference_id(_attribute(item, "requester_id")) or item.requested_for,
            snapshot_name=_attribute(item, "requester_name"),
            snapshot_phone=_attribute(item, "requester_phone"),
            snapshot_as_of=item.sys_updated_on,
        ).as_dict()
    ]


#: What joins one text of an incident's body to the next, two lines down.
_BODY_JOIN = "\n\n"

#: The texts that follow the description, in the order they are drawn under it (the owner,
#: 2026-10-22): the business impact, the affected resource and the two custom variables.
_BODY_PARTS = ("business_impact", "affected_resource", "custom_variable_2", "custom_variable_3")


def _body_texts(row: Incident) -> list[tuple[str, str]]:
    """The non-empty texts that follow the description, each with its key (empty ones left out)."""
    found: list[tuple[str, str]] = []
    for key in _BODY_PARTS:
        if not _declared_fetched(vocabulary.INCIDENT, key):
            continue
        raw = _attribute(row, key)
        if isinstance(raw, dict):
            raw = raw.get("value")
        text = presentation.plain_text(str(raw)) if raw not in (None, "") else ""
        if text:
            found.append((key, text))
    return found


def _reference_names(raw: Any) -> list[str]:
    """The display names a reference (or a list of them) holds, in order, as text.

    A stored reference is ``{"value": identity, "label": name}``; a list of them may arrive as a
    ``values`` list, a ``label`` of comma-separated names, a plain list or one string. Only names
    are taken - an identity is never shown as one.
    """
    if raw in (None, ""):
        return []
    if isinstance(raw, dict):
        labels = raw.get("labels")
        if isinstance(labels, list):
            return [name for item in labels for name in _reference_names(item)]
        raw = raw.get("label") if raw.get("label") not in (None, "") else raw.get("display_value")
        if raw in (None, ""):
            return []
    if isinstance(raw, list):
        return [name for item in raw for name in _reference_names(item)]
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _incident_team_names(row: Incident, resolution: dict[str, Any]) -> list[str]:
    """Every team the ticket was sent to: its assignment group, then the groups it is shared with.

    The same team named twice is named once (compared without regard to case), the assignment group
    first. A shared group that arrives with no name is not a name.
    """
    names: list[str] = []
    assigned = common.team_fields(row.assignment_group, resolution).get("team_name")
    for name in [assigned, *_reference_names(_attribute(row, "shared_group"))]:
        if name and name.strip().casefold() not in {item.casefold() for item in names}:
            names.append(name.strip())
    return names


def incident(session: Session, sys_id: str) -> dict[str, Any] | None:
    found = session.execute(
        select(
            Incident,
            tickets.FIRST_RESPONSE.label("first_response"),
            tickets.HISTORY_STATE.label("first_response_history"),
        )
        .select_from(tickets.WITH_LEGACY_RESPONSE)
        .where(Incident.sys_id == sys_id)
    ).one_or_none()
    if found is None:
        return None
    row, first_response = found.Incident, found.first_response
    resolution = team_resolution(session)
    # The body is the description with each of the texts that follow it two lines under the one
    # before, the empty ones left out; the field names say which were joined (2026-10-22).
    description = row.description if _declared_shown(vocabulary.INCIDENT, "description") else None
    parts = _body_texts(row)
    body = _BODY_JOIN.join([*([description] if description else []), *(text for _, text in parts)])
    view = _registry_view(vocabulary.INCIDENT, row)
    # The team card is the assignment group and the groups the ticket is shared with, as a list.
    shared = registry.get_registry().source(vocabulary.INCIDENT).field("shared_group").source
    view["names"] = {**view["names"], "team": f"assignment_group + {shared}"}
    if parts:
        live = registry.get_registry().source(vocabulary.INCIDENT)
        sources = [live.field(key).source for key, _ in parts]
        joined = " + ".join(["description", *sources] if description else sources)
        view["names"] = {**view["names"], "description": joined}
    body = body or None
    if not record_state_is_visible(vocabulary.INCIDENT, row.state):
        # A ticket On Hold or Canceled is not shown - not even by a link to it.
        return None
    impact = ticket_impact(row.impact)
    minutes = None
    if first_response is not None and row.opened_at is not None:
        seconds = (first_response - row.opened_at).total_seconds()
        # Zero is a response; a negative interval is a fault in the source and is not a duration.
        minutes = seconds / 60 if seconds >= 0 else None
    services = common.service_names(session, [row.business_service])
    return {
        "kind": "incident",
        **common.team_fields(row.assignment_group, resolution),
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "description": body,
        **_stage(TICKET_STAGES, LADDER_TICKET, row.state),
        "impact": impact,
        "impact_label": IMPACT_LABELS[impact] if impact else None,
        "service": services.get(row.business_service),
        "project": row.u_project_name if _project_shown(vocabulary.INCIDENT) else None,
        "project_id": row.u_project if _project_shown(vocabulary.INCIDENT) else None,
        "opened_at": _iso(row.opened_at),
        "closed_at": _iso(row.closed_at),
        "first_response_at": _iso(first_response),
        # Which of four statements the stored facts can make about the first answer (known /
        # unanswered with the whole journal read / the earliest seen / nothing known).
        "first_response_history": found.first_response_history,
        "first_response_state": first_response_sla.first_response_state(
            impact, row.opened_at, first_response
        ),
        "first_response_minutes": minutes,
        **view,
        "team_names": _incident_team_names(row, resolution),
        "contacts": incident_contacts(session, row),
        "created_at": _iso(row.sys_created_on),
        "updated_at": _iso(row.sys_updated_on),
    }


def request_item(session: Session, sys_id: str) -> dict[str, Any] | None:
    row = session.execute(
        select(
            RequestItem,
            URGENT.label("urgent"),
            *(expression.label(f"res_{key}") for key, (expression, _) in RESOURCES.items()),
        )
        .select_from(
            RequestItem.__table__.outerjoin(
                RequestItemVariables.__table__,
                RequestItemVariables.request_item_sys_id == RequestItem.sys_id,
            )
        )
        .where(RequestItem.sys_id == sys_id)
    ).one_or_none()
    if row is None or not request_state_is_visible(row.RequestItem.state):
        # A request in Closed Incomplete or On Hold is not shown - not even by a link to it.
        return None
    item, urgent = row.RequestItem, row.urgent
    impact = request_impact(urgent)
    return {
        "kind": "request",
        **common.team_fields(item.assignment_group, team_resolution(session)),
        "sys_id": item.sys_id,
        "number": item.number,
        "short_description": request_name(item),
        "description": item.description
        if _declared_shown(vocabulary.REQUEST_ITEM, "description")
        else None,
        **_stage(REQUEST_STAGES, LADDER_REQUEST, item.state),
        "impact": impact,
        "impact_label": IMPACT_LABELS[impact],
        "urgent": urgent,
        "project": item.u_project_name if _project_shown(vocabulary.REQUEST_ITEM) else None,
        "project_id": item.u_project if _project_shown(vocabulary.REQUEST_ITEM) else None,
        # The request's catalogue variable `cluster`: the dialog draws it beside the project.
        "cluster": item.cluster if _declared_shown(vocabulary.REQUEST_ITEM, "cluster") else None,
        "service": common.service_names(session, [item.business_service]).get(
            item.business_service
        ),
        "opened_at": _iso(item.opened_at),
        "closed_at": _iso(item.closed_at),
        "resources": [
            {
                "key": key,
                "unit": unit,
                "value": None
                if getattr(row, f"res_{key}") is None
                else float(getattr(row, f"res_{key}")),
            }
            for key, (_, unit) in RESOURCES.items()
        ],
        **_registry_view(vocabulary.REQUEST_ITEM, item),
        "contacts": request_contacts(session, item),
        # The form's own answers: only those with content, in the form's order. Read from the one
        # projection the hourly plan keeps - a dialog never reaches ServiceNow. With the plan off
        # (the variables are asked for by name in the request's own read) the projection is old
        # data, and it is not shown as the form's answers.
        "variables": presentation.variable_views(
            session.execute(
                select(RequestVariable).where(RequestVariable.request_sys_id == item.sys_id)
            ).scalars()
            if registry.get_registry().source("request_variables").enabled
            else ()
        ),
        # Whether an empty (or short) form is the request's or just not read: the dialog says so
        # instead of showing the same nothing for both. None when there is no plan to doubt.
        "variables_coverage": variables_coverage(session, opened_at=item.opened_at),
        "created_at": _iso(item.sys_created_on),
        "updated_at": _iso(item.sys_updated_on),
    }


#: The texts of a problem's form that make up its description, after the description itself, in
#: the order the owner named them (2026-10-27): the operational significance, the details of the
#: reason and the company's "Internal info". Where the company's text *is* the description (the
#: registry's ``problem_description`` binding), it takes the last place and is not said twice.
_PROBLEM_BODY_PARTS = ("operational_significance", "reason_details")


def _problem_texts(row: Problem) -> list[tuple[str, str]]:
    """The non-empty texts of a problem's description, each with its ServiceNow name, in order.

    The standard description comes first - where the profile binds the description to it (the
    development instance; the company's is ``u_internal_info``, which is never replaced by the
    standard one) - then the operational significance, the details of the reason, and
    ``u_internal_info``. Each is plain text; an empty one leaves no gap and no name. A text the
    registry no longer fetches is no longer exposed, here too.
    """
    live = registry.get_registry().source(vocabulary.PROBLEM)
    values = presentation.record_values(live, row)
    bound = vocabulary.problem_description_column()
    description_shown = _declared_shown(vocabulary.PROBLEM, "problem_description")
    found: list[tuple[str, str]] = []

    def add(key: str, raw: Any) -> None:
        if isinstance(raw, dict):
            raw = raw.get("value")
        text = presentation.plain_text(str(raw)) if raw not in (None, "") else ""
        if text:
            found.append((live.field(key).source or key, text))

    if bound != "u_internal_info" and description_shown:
        add("problem_description", getattr(row, bound, None))
    for key in _PROBLEM_BODY_PARTS:
        if _declared_fetched(vocabulary.PROBLEM, key):
            add(key, values.get(key))
    internal_wanted = (
        description_shown
        if bound == "u_internal_info"
        else _declared_fetched(vocabulary.PROBLEM, "internal_info")
    )
    if internal_wanted:
        add("internal_info", row.u_internal_info)
    return found


def _shown_text(fields: list[dict[str, Any]], key: str) -> str | None:
    """What the registry's field ``key`` says for this record, or None when it is not shown."""
    for item in fields:
        if item["key"] == key:
            return item["value"]["text"]
    return None


def problem(session: Session, sys_id: str) -> dict[str, Any] | None:
    row = session.execute(select(Problem).where(Problem.sys_id == sys_id)).scalar_one_or_none()
    if row is None:
        return None
    nature = session.execute(
        select(RecordClassification.label).where(
            RecordClassification.source_table == PROBLEM_TABLE,
            RecordClassification.source_sys_id == row.sys_id,
            RecordClassification.task == TASK_PROBLEM_NATURE,
            RecordClassification.status == "accepted",
        )
    ).scalar_one_or_none()
    natures = {value.key: value.label for value in PROBLEM_NATURES}
    view = _registry_view(vocabulary.PROBLEM, row)
    # The description is the form's texts one under the other, two lines apart; the field names say
    # which were joined (2026-10-27).
    texts = _problem_texts(row)
    if texts:
        view["names"] = {**view["names"], "description": " + ".join(name for name, _ in texts)}
    # The service is the form's own (``cmdb_ci``, kept with the record and read by the registry);
    # the column an older mapping filled is only what is left when the form has none.
    service = _shown_text(view["fields"], "service") or common.service_names(
        session, [row.business_service]
    ).get(row.business_service)
    started = row.work_start or row.opened_at
    return {
        "kind": "problem",
        "nature_label": natures.get(nature) if nature is not None else None,
        **common.team_fields(row.assignment_group, team_resolution(session)),
        "sys_id": row.sys_id,
        "number": row.number,
        "short_description": row.short_description,
        "description": _BODY_JOIN.join(text for _, text in texts) or None,
        **_stage(PROBLEM_STAGES, LADDER_PROBLEM, row.state),
        "service": service,
        # A problem is opened when its fault began and closed when its work ended
        # (``work_start`` / ``work_end``), not at the record's own ``opened_at`` / ``resolved_at``.
        # With no such date the record's own is used, exactly as the page does.
        "opened_at": _iso(row.work_start or row.opened_at),
        "resolved_at": _iso(row.work_end or row.resolved_at),
        **view,
        # Were there problems like this one lately: the same service, the same nature.
        "similar": similar_problems.read_similar(
            session,
            problem_id=row.sys_id,
            service_id=similar_problems.service_id_of(row),
            nature=nature,
            started=started,
        ),
        # A problem names no person: the dialog says so instead of leaving the place empty.
        "contacts": [contacts.contact(session, role="contact", user_id=None).as_dict()],
        "created_at": _iso(row.sys_created_on),
        "updated_at": _iso(row.sys_updated_on),
    }


__all__ = ["incident", "problem", "request_item"]
