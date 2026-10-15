"""What the three dashboard route modules share: the Impact filter and the echoed range.

Kept out of ``deps.py`` because only these routes use it, and out of each route module because
three copies of "which impact values are valid" is how a page comes to accept one the others
reject.
"""

# No `from __future__ import annotations` here: the dependency below is built inside a function,
# and FastAPI cannot resolve a string annotation that names something local to it.
from typing import Annotated, Any

from fastapi import Depends, Query
from fastapi.exceptions import RequestValidationError

from app.schemas.analytics import AppliedRange
from app.schemas.time_range import TimeRange
from app.services.dashboards.vocabulary import KIND_ALL, REQUESTER_KINDS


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


__all__ = ["applied_range", "impacts_dependency", "requester_dependency"]
