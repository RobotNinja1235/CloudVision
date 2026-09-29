"""The activity coordination API surface.

Contract level: the session and the source reads are substituted. The SQL is
executed against PostgreSQL in ``tests/schema/``, and the ServiceNow reads
against an in-memory instance in ``tests/services/activity_coordination/``.
What is pinned here is what the browser may ask for and what it can get back -
in particular that it names a window, a record and a section key, and never a
table, a field list or a query.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination.detail import LiveForm, MirrorSummary

PREFIX = "/api/activity-coordination"
SYS_ID = "d" * 32


class _Session:
    def rollback(self) -> None:
        pass

    def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - guard
        raise AssertionError("a contract test reached the database")


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: Settings(
        servicenow_url=None, activity_coordination_excluded_states="4, -2"
    )
    app.dependency_overrides[get_db] = lambda: _Session()
    return TestClient(app)


def _summary() -> MirrorSummary:
    return MirrorSummary(
        sys_id=SYS_ID,
        number="CHG0030061",
        title="Upgrade",
        team="Software",
        service="OpenShift",
        planned_start=datetime(2026, 9, 18, 5, tzinfo=UTC),
        planned_end=datetime(2026, 9, 18, 8, tzinfo=UTC),
        u_state=-5,
        state_label="נפתח",
        u_type=0,
        type_label="תיאום פעילות יחידתי",
        planned_duration_seconds=10800,
        actual_start=None,
        actual_end=None,
        change_type=None,
    )


class TestTheWindow:
    def test_the_board_answers_for_the_window_it_was_asked(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def fake(session: object, window: schedule.DateWindow, *, excluded_states: set[int]):
            seen["window"], seen["excluded"] = window, excluded_states
            return schedule.WindowActivities([], 0, "complete", [], 0, None)

        monkeypatch.setattr(schedule, "list_window", fake)
        response = client.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Asia/Jerusalem",
            },
        )
        body = response.json()

        assert response.status_code == 200
        assert body["window"]["start"] == "2026-10-03T21:00:00+00:00"
        assert body["window"]["end"] == "2026-10-10T21:00:00+00:00"
        # The configured cancellation rule, parsed and reported.
        assert seen["excluded"] == frozenset({4, -2})
        assert body["excluded_states"] == [-2, 4]
        assert (body["total"], body["coverage"], body["as_of"]) == (0, "complete", None)

    @pytest.mark.parametrize(
        "params",
        [
            {
                "start_date": "2026-10-11",
                "end_date_exclusive": "2026-10-04",
                "timezone": "Asia/Jerusalem",
            },
            {
                "start_date": "2026-01-01",
                "end_date_exclusive": "2026-06-01",
                "timezone": "Asia/Jerusalem",
            },
            {
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Mars/Olympus",
            },
            {
                "start_date": "2026-02-30",
                "end_date_exclusive": "2026-03-02",
                "timezone": "Asia/Jerusalem",
            },
        ],
    )
    def test_an_unanswerable_window_is_refused(
        self, client: TestClient, params: dict[str, str]
    ) -> None:
        assert client.get(f"{PREFIX}/activities", params=params).status_code == 422


class TestOneActivity:
    def test_an_unknown_or_malformed_identity_is_the_same_404(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: None)
        assert client.get(f"{PREFIX}/activities/{SYS_ID}").status_code == 404
        assert client.get(f"{PREFIX}/activities/not-an-id").status_code == 404
        assert client.get(f"{PREFIX}/activities/{'Z' * 32}").status_code == 404

    def test_an_unconfigured_instance_still_opens_with_the_mirror_summary(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["summary"]["number"] == "CHG0030061"
        assert body["form"]["state"] == "not_configured"
        assert [s["key"] for s in body["related_sections"]] == [
            "participants",
            "preparations",
            "execution",
            "rollback",
            "rollback_total",
            "risk",
        ]

    def test_the_live_form_is_passed_through_with_its_exclusions(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            detail_rules,
            "read_detail_form",
            lambda settings, sys_id, summary: LiveForm(
                state="loaded", excluded=[("work_notes", "activity_stream")], schedule_changed=True
            ),
        )
        form = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["form"]
        assert form["state"] == "loaded"
        assert form["excluded"] == [{"name": "work_notes", "reason": "activity_stream"}]
        assert form["schedule_changed"] is True


class TestRelatedSections:
    def test_only_a_catalogued_key_is_accepted(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        assert client.get(f"{PREFIX}/activities/{SYS_ID}/related/sys_user").status_code == 404
        assert (
            client.get(f"{PREFIX}/activities/{SYS_ID}/related/u_perform_change").status_code == 404
        )

    def test_an_unconfigured_instance_is_its_own_state(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        body = client.get(f"{PREFIX}/activities/{SYS_ID}/related/execution").json()
        assert (body["state"], body["reason"], body["rows"]) == (
            "not_configured",
            "servicenow_not_configured",
            [],
        )
        assert body["table"] == "u_perform_change"

    def test_paging_is_bounded(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        too_many = related_rules.MAX_PAGE_SIZE + 1
        response = client.get(
            f"{PREFIX}/activities/{SYS_ID}/related/risk", params={"limit": too_many}
        )
        assert response.status_code == 422
