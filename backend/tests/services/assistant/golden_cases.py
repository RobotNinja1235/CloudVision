"""The facts behind the golden answers, built from fixed data and the company's registry.

``test_answer_golden.py`` renders each of these and compares the text, character for character,
with the file of the same name in ``golden/``. The facts here are synthetic: the numbers
(``INC0000001``) and titles are made up, and nothing in them is a company record.

To change a golden file on purpose - because the owner wants the answer worded or laid out
differently - run ``python -m tests.services.assistant.golden_cases --write`` from ``backend/``,
read the diff, and commit it with the change that caused it. A golden file that changes by
accident is exactly what the test exists to catch.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.services.assistant import query_ir
from app.services.assistant.plans import (
    GroupDimension,
    Lifecycle,
    NameMatch,
    NameMode,
    PlanFilters,
    StructuredOperation,
    TimeAxis,
    TimeRange,
)
from app.services.assistant.rendering import render_facts
from app.services.assistant.structured_queries import StructuredFact
from app.services.servicenow import registry

TZ = "Asia/Jerusalem"
GOLDEN = Path(__file__).resolve().parent / "golden"
PLATFORM = "פלטפורמה"
PLATFORM_ID = "a" * 32

#: 16 October 2026, a Friday: week = Sunday the 11th to Sunday the 18th.
WEEK = TimeRange(
    datetime(2026, 10, 10, 21, 0, tzinfo=UTC),  # 11 Oct 00:00 in Israel
    datetime(2026, 10, 17, 21, 0, tzinfo=UTC),  # 18 Oct 00:00 in Israel
    TimeAxis.CREATED,
    label="השבוע הקודם",
)


def _fact(
    operation: StructuredOperation,
    table: str,
    value: object,
    *,
    filters: PlanFilters | None = None,
    window: TimeRange | None = None,
    contributing: int = 0,
    offset: int = 0,
    unit: str | None = None,
) -> StructuredFact:
    return StructuredFact(
        evidence_id="Q1",
        operation=operation,
        table=table,
        value=value,
        unit=unit,
        time_range=window,
        filters=filters or PlanFilters(),
        contributing_count=contributing,
        offset=offset,
    )


def _incident(number: int, title: str, state: int, opened: datetime, service: str = "") -> dict:
    return {
        "number": f"INC{number:07d}",
        "short_description": title,
        "state": state,
        "opened_at": opened.isoformat(),
        "service": service,
    }


def _request(number: int, title: str, state: int, opened: datetime) -> dict:
    return {
        "number": f"RITM{number:07d}",
        "short_description": title,
        "state": state,
        "opened_at": opened.isoformat(),
    }


def _change(
    number: int, title: str, state: int, planned: datetime, actual: datetime | None = None
) -> dict:
    return {
        "number": f"CHG{number:07d}",
        "short_description": title,
        "state": state,
        "planned_start": planned.isoformat(),
        "actual_start": actual.isoformat() if actual else None,
        "service": "Redis",
    }


def open_incidents_of_a_team() -> list[StructuredFact]:
    rows = [
        _incident(
            1, "Checkout returns 500", 2, datetime(2026, 10, 14, 7, 5, tzinfo=UTC), "Payments"
        ),
        _incident(2, "Slow login", 1, datetime(2026, 10, 13, 12, 30, tzinfo=UTC), "SSO"),
        _incident(3, "Disk 90% full on db-3", 3, datetime(2026, 10, 12, 9, 0, tzinfo=UTC)),
    ]
    return [
        _fact(
            StructuredOperation.LIST_RECORDS,
            "incident",
            rows,
            filters=PlanFilters(teams=(PLATFORM_ID, PLATFORM), lifecycle=Lifecycle.OPEN),
            window=WEEK,
            contributing=21,
        )
    ]


def closed_requests_second_page() -> list[StructuredFact]:
    rows = [
        _request(31, "Compute increase", 3, datetime(2026, 10, 1, 8, 0, tzinfo=UTC)),
        _request(32, "New project", 3, datetime(2026, 10, 2, 9, 15, tzinfo=UTC)),
    ]
    return [
        _fact(
            StructuredOperation.LIST_RECORDS,
            "sc_req_item",
            rows,
            filters=PlanFilters(lifecycle=Lifecycle.CLOSED),
            contributing=12,
            offset=10,
        )
    ]


def activities_with_plan_and_actual() -> list[StructuredFact]:
    rows = [
        _change(
            7,
            "החלפת צומת Redis",
            -1,
            datetime(2026, 10, 15, 22, 0, tzinfo=UTC),
            datetime(2026, 10, 15, 22, 10, tzinfo=UTC),
        ),
        _change(8, "שדרוג גרסה", -5, datetime(2026, 10, 18, 5, 0, tzinfo=UTC)),
    ]
    return [
        _fact(
            StructuredOperation.LIST_RECORDS,
            "change_request",
            rows,
            filters=PlanFilters(services=("b" * 32, "Redis")),
            contributing=2,
        )
    ]


def an_urgent_count_with_the_level_said() -> list[StructuredFact]:
    where = (query_ir.Predicate("impact", query_ir.Operator.EQUALS, "urgent"),)
    return [
        _fact(
            StructuredOperation.COUNT_RECORDS,
            "incident",
            3,
            filters=PlanFilters(where=where),
            window=WEEK,
            contributing=3,
            unit="records",
        )
    ]


def nothing_found() -> list[StructuredFact]:
    where = (
        query_ir.Predicate("impact", query_ir.Operator.EQUALS, "urgent"),
        query_ir.Predicate("environment", query_ir.Operator.EQUALS, "production"),
    )
    return [
        _fact(
            StructuredOperation.LIST_RECORDS,
            "incident",
            [],
            filters=PlanFilters(where=where),
            window=WEEK,
            contributing=0,
        )
    ]


def names_with_or_and_and() -> list[StructuredFact]:
    names = (
        NameMatch(NameMode.STARTS, "alpha"),
        NameMatch(NameMode.STARTS, "beta", or_previous=True),
        NameMatch(NameMode.CONTAINS, "two"),
        NameMatch(NameMode.STARTS, "RITM", field="number"),
    )
    return [
        _fact(
            StructuredOperation.COUNT_RECORDS,
            "sc_req_item",
            2,
            filters=PlanFilters(names=names),
            contributing=2,
            unit="records",
        )
    ]


def a_breakdown_by_state() -> list[StructuredFact]:
    return [
        _fact(
            StructuredOperation.GROUP_COUNT,
            "problem",
            {"101": 4, "102": 3, "107": 9},
            filters=PlanFilters(),
            window=WEEK,
            contributing=16,
            unit=str(GroupDimension.STATE),
        )
    ]


def a_window_of_what_was_active() -> list[StructuredFact]:
    window = TimeRange(
        datetime(2026, 10, 16, 21, 0, tzinfo=UTC),
        datetime(2026, 10, 17, 21, 0, tzinfo=UTC),
        TimeAxis.OVERLAP,
        label="מחר",
    )
    return [
        _fact(
            StructuredOperation.COUNT_RECORDS,
            "change_request",
            5,
            window=window,
            contributing=5,
            unit="records",
        )
    ]


def hours_of_a_day() -> list[StructuredFact]:
    window = TimeRange(
        datetime(2026, 10, 17, 5, 0, tzinfo=UTC),
        datetime(2026, 10, 17, 7, 0, tzinfo=UTC),
        TimeAxis.ACTIVITY_START,
        label="מחר 08:00–10:00",
    )
    return [
        _fact(
            StructuredOperation.COUNT_RECORDS,
            "change_request",
            1,
            window=window,
            contributing=1,
            unit="records",
        )
    ]


CASES: dict[str, Callable[[], list[StructuredFact]]] = {
    "open_incidents_of_a_team": open_incidents_of_a_team,
    "closed_requests_second_page": closed_requests_second_page,
    "activities_with_plan_and_actual": activities_with_plan_and_actual,
    "an_urgent_count_with_the_level_said": an_urgent_count_with_the_level_said,
    "nothing_found": nothing_found,
    "names_with_or_and_and": names_with_or_and_and,
    "a_breakdown_by_state": a_breakdown_by_state,
    "a_window_of_what_was_active": a_window_of_what_was_active,
    "hours_of_a_day": hours_of_a_day,
}


def render(name: str) -> str:
    """The case, said by the renderer under the company's registry, with a closing newline."""
    with registry.use_registry(registry.load_registry(profile=registry.PROFILE_COMPANY)):
        return render_facts(CASES[name](), timezone=TZ) + "\n"


def main(argv: list[str]) -> int:
    if "--write" not in argv:
        for name in CASES:
            sys.stdout.buffer.write(f"=== {name}\n{render(name)}\n".encode())
        return 0
    GOLDEN.mkdir(exist_ok=True)
    for name in CASES:
        (GOLDEN / f"{name}.txt").write_bytes(render(name).encode("utf-8"))
        print(f"wrote golden/{name}.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
