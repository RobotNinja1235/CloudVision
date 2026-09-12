"""Big Project membership, activity list and progress timeline (Phase 17).

Three modules, split by the question each answers:

* `terms` - what the project is called (`CANONICAL_PHRASE`), and how a phrase
  is compared;
* `membership` - which ServiceNow Changes belong to it;
* `timeline` - which WhatsApp discussions are progress on it, and which of
  those are evidence for a Change rather than events of their own.

Read-only throughout. Nothing here writes to ServiceNow, to the mirror, or to
the Phase 09 projection it reads.
"""

from __future__ import annotations

from app.services.big_project.membership import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    ProjectActivity,
    activity_sys_ids,
    count_activities,
    list_activities,
    list_dimensions,
)
from app.services.big_project.terms import (
    CANONICAL_PHRASE,
    normalize_term,
    parse_terms,
    resolve_terms,
)
from app.services.big_project.timeline import TimelineEvent, build_timeline

__all__ = [
    "CANONICAL_PHRASE",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "ProjectActivity",
    "TimelineEvent",
    "activity_sys_ids",
    "build_timeline",
    "count_activities",
    "list_activities",
    "list_dimensions",
    "normalize_term",
    "parse_terms",
    "resolve_terms",
]
