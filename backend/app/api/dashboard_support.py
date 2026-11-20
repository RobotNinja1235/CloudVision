"""What the three dashboard route modules share: the Impact filter and the echoed range.

Kept out of ``deps.py`` because only these routes use it, and out of each route module because
three copies of "which impact values are valid" is how a page comes to accept one the others
reject.
"""

# No `from __future__ import annotations` here: the dependency below is built inside a function,
# and FastAPI cannot resolve a string annotation that names something local to it.
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Depends, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError

from app.schemas.analytics import AppliedRange
from app.schemas.time_range import TimeRange
from app.services.dashboards import search_filters
from app.services.dashboards.vocabulary import KIND_ALL, REQUESTER_KINDS

SearchText = Annotated[
    str,
    Query(
        max_length=200,
        description="Words to find in a record (all of them): its number, title, team, status...",
    ),
]
SearchOffset = Annotated[int, Query(ge=0, description="Rows to skip, a multiple of the page size")]
SearchLimit = Annotated[int, Query(ge=1, le=50, description="Rows in the page")]
SearchFilters = Annotated[
    str | None,
    Query(
        max_length=8000,
        description=(
            "Conditions on the list's fields: a JSON list of {field, operator, values, join}, as "
            "the page's search-fields describes them. `join` is how a condition joins the one "
            "before it, as in a ServiceNow filter: `and` (the default), `or` (an alternative of "
            "the condition before it) or `new` (a new set of criteria)."
        ),
    ),
]
SearchMatch = Annotated[
    Literal["all", "any"],
    Query(
        description=(
            "How conditions that name no `join` combine: every one must hold (all), or at least "
            "one of them (any)"
        )
    ),
]
SearchSort = Annotated[
    str | None,
    Query(max_length=80, description="The column to order by: `field:asc` or `field:desc`"),
]


@dataclass(frozen=True)
class SearchSpec:
    """What a search list is asked beyond its words: conditions, how they combine, the order."""

    conditions: tuple[search_filters.Condition, ...] = ()
    match: str = "all"
    sort: search_filters.Sort | None = None


def search_spec(
    filters: SearchFilters = None, match: SearchMatch = "all", sort: SearchSort = None
) -> SearchSpec:
    """Read the filter and the sort of a request: what is not a filter is a 422, not "no filter"."""
    try:
        return SearchSpec(
            conditions=search_filters.parse_conditions(filters),
            match=match,
            sort=search_filters.parse_sort(sort),
        )
    except search_filters.FilterError as exc:
        raise search_error(exc) from exc


def search_error(exc: search_filters.FilterError) -> HTTPException:
    """A filter the list cannot do, said to the person who asked."""
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


SearchSpecDep = Annotated[SearchSpec, Depends(search_spec)]


def applied_range(window: TimeRange) -> AppliedRange:
    """Echo the window the server actually used. A dashboard that does not state its range
    invites the reader to assume one."""
    return AppliedRange(
        start=window.start.isoformat(), end=window.end.isoformat(), timezone=window.timezone
    )


def impacts_dependency(levels: tuple[str, ...]) -> Any:
    """A ``Depends`` that reads the repeated ``impact`` query parameter for one page.

    Absent means every level, and so does selecting every level: one spelling of the default
    would be a second one that could disagree with it, so the response reports the selection
    as given and the query treats "all of them" as "no restriction".

    A value outside the page's own levels is a rejected request, not a quietly ignored one: a
    filter that silently matched nothing would draw an empty page that looks like a quiet
    period.
    """

    def read(
        impact: Annotated[
            list[str] | None,
            Query(description=f"Narrow to these impact levels: {', '.join(levels)}. Repeatable."),
        ] = None,
    ) -> tuple[str, ...]:
        chosen = tuple(dict.fromkeys(value.strip().lower() for value in (impact or []) if value))
        unknown = [value for value in chosen if value not in levels]
        if unknown:
            raise RequestValidationError(
                [
                    {
                        "type": "enum",
                        "loc": ("query", "impact"),
                        "msg": f"unknown impact level; expected one of {', '.join(levels)}",
                    }
                ]
            )
        return chosen

    return Depends(read)


def requester_dependency() -> Any:
    """A ``Depends`` that reads the Requests page's type-of-requester narrowing.

    ``all`` (or nothing) is no narrowing. An unknown word is a rejected request: a filter that
    quietly matched nothing would draw an empty page that looks like a quiet period.
    """

    def read(
        requester: Annotated[
            str,
            Query(
                description=f"Narrow to one kind of requester: {', '.join(REQUESTER_KINDS)}.",
            ),
        ] = KIND_ALL,
    ) -> str:
        chosen = requester.strip().lower() or KIND_ALL
        if chosen not in REQUESTER_KINDS:
            raise RequestValidationError(
                [
                    {
                        "type": "enum",
                        "loc": ("query", "requester"),
                        "msg": (
                            "unknown requester kind; expected one of " + ", ".join(REQUESTER_KINDS)
                        ),
                    }
                ]
            )
        return chosen

    return Depends(read)


#: A cluster's name is text the mirror holds; a request to narrow to one is bounded as any value is.
MAX_CLUSTER_CHARS = 200


def cluster_dependency() -> Any:
    """A ``Depends`` that reads the Requests page's cluster narrowing.

    Nothing (or blank) is no narrowing. Any other text is a cluster's name as the page's list
    offered it: a name no request carries narrows to nothing, which the page says as an empty list -
    it is not a rejected request, because a cluster is data, not a closed vocabulary.
    """

    def read(
        cluster: Annotated[
            str | None,
            Query(
                max_length=MAX_CLUSTER_CHARS,
                description="Narrow to the requests of one cluster, by the name the list offers.",
            ),
        ] = None,
    ) -> str | None:
        chosen = (cluster or "").strip()
        return chosen or None

    return Depends(read)


__all__ = [
    "SearchSpec",
    "SearchSpecDep",
    "applied_range",
    "cluster_dependency",
    "impacts_dependency",
    "requester_dependency",
    "search_error",
]
