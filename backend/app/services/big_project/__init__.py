"""Big Project membership, activity list and direct WhatsApp messages.

Three modules, split by the question each answers:

* `terms` - what the project is called (`CANONICAL_PHRASE`), how a phrase is
  compared, and the one whitespace contract both Python and PostgreSQL match
  under;
* `membership` - which ServiceNow Changes belong to it;
* `messages` - which WhatsApp messages name it, each shown once in the source's
  own words, and which of those Phase 09 correlates to exactly one qualifying
  Change.

`messages` replaced `timeline` in Phase 17.1. The old module built synthesised
progress events out of Phase 09 conversation groups, with a generated excerpt
and the whole group attached as evidence; the page now shows the messages
themselves, which is both what a reader wants and what makes the heavy work
bounded by the requested page.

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
    count_undated_activities,
    list_activities,
    list_dimensions,
)
from app.services.big_project.messages import (
    ProjectMessage,
    count_project_messages,
    is_routine,
    list_project_messages,
)
from app.services.big_project.terms import (
    CANONICAL_PHRASE,
    normalize_term,
    parse_terms,
    resolve_terms,
)

__all__ = [
    "CANONICAL_PHRASE",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "ProjectActivity",
    "ProjectMessage",
    "activity_sys_ids",
    "count_activities",
    "count_project_messages",
    "count_undated_activities",
    "is_routine",
    "list_activities",
    "list_dimensions",
    "list_project_messages",
    "normalize_term",
    "parse_terms",
    "resolve_terms",
]
