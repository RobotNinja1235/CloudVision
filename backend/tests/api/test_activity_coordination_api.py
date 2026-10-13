"""The activity coordination API surface.

Contract level: the session and the readers are substituted. The SQL is executed
against PostgreSQL in ``tests/schema/`` - including serving a file's stored bytes, in
``tests/schema/test_activity_record_db_only_api.py`` - and nothing here, or anywhere in
the application's request handling, reads ServiceNow. What is pinned here is what the
browser may ask for and what it can get back - in particular that it names a window, a
record and a section key, and never a table, a field list or a query.

The one thing the browser may *write* is the meeting's approval of an activity.
It is CloudVision's own record, so what is pinned for it is the opposite of what
is pinned for the reads: that the request names only the activity, that the plan
an approval is given for is the server's and never the caller's, and that
nothing reaches ServiceNow.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.activity_children import freshness as freshness_rules
from app.services.activity_children import window_files as window_files_rules
from app.services.activity_coordination import approvals as approval_rules
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import nature as nature_rules
from app.services.activity_coordination import record as record_rules
from app.services.activity_coordination import record_db as record_db_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import schedule
from app.services.activity_coordination import similar as similar_rules
from app.services.activity_coordination.detail import MirrorSummary
from app.services.activity_coordination.metadata import FieldMeta
from app.services.activity_coordination.values import FieldValue

PREFIX = "/api/activity-coordination"
SYS_ID = "d" * 32


class _Session:
    def __init__(self) -> None:
        self.commits = 0

    def rollback(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1

    def execute(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - guard
        raise AssertionError("a contract test reached the database")


@pytest.fixture
def session() -> _Session:
    return _Session()


@pytest.fixture
def client(app: FastAPI, session: _Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: Settings(
        servicenow_url=None, activity_coordination_excluded_states="4, -2"
    )
    app.dependency_overrides[get_db] = lambda: session
    # Nobody has approved anything, unless a test says otherwise: the approval
    # lookup is a database read, and the session here refuses to be one.
    monkeypatch.setattr(approval_rules, "current_approvals", lambda session, plans: {})
    # Which instance's copy is served is a database question (``served_instance``); no URL here.
    monkeypatch.setattr(record_db_rules, "served_instance", lambda session, settings: "")
    # Likewise the two questions the mirror answers about an activity: SQL, executed
    # against PostgreSQL in `tests/schema/`.
    monkeypatch.setattr(nature_rules, "read_natures", _no_nature)
    monkeypatch.setattr(similar_rules, "read_similar", _no_similar)
    # And the record itself: PostgreSQL's - the shape the assembly returns, unless a test
    # says otherwise.
    monkeypatch.setattr(
        record_db_rules,
        "read_records_db",
        lambda session, summaries, **kw: {sys_id: _record(sys_id) for sys_id in summaries},
    )
    monkeypatch.setattr(
        record_db_rules,
        "publications",
        lambda session, ids: {
            sys_id: record_db_rules.Publication(
                datetime(2026, 10, 1, 9, 0, tzinfo=UTC), False, False
            )
            for sys_id in ids
        },
    )
    monkeypatch.setattr(
        freshness_rules,
        "read_freshness",
        lambda session, settings, **kw: freshness_rules.Freshness(
            state="fresh",
            mirror_checked_at=datetime(2026, 10, 1, 9, 0, tzinfo=UTC),
            children_checked_at=datetime(2026, 10, 1, 9, 0, tzinfo=UTC),
            reconciled_at=None,
            stale_after_minutes=15,
            last_error=None,
        ),
    )
    return TestClient(app)


def _no_nature(session: object, summaries: dict[str, MirrorSummary]):
    return {
        sys_id: nature_rules.Nature(value=summary.change_type or "תחזוקה", source="default")
        for sys_id, summary in summaries.items()
    }


def _no_similar(session: object, summaries: dict[str, MirrorSummary], **kwargs: Any):
    return {sys_id: similar_rules.Similar(state="none", total=0) for sys_id in summaries}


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

    def test_an_activity_never_synchronised_opens_with_the_mirror_summary_and_says_so(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            record_db_rules,
            "read_records_db",
            lambda session, summaries, **kw: {
                sys_id: record_rules.ActivityRecord(
                    summary=summary,
                    form=record_rules.RecordForm(state="loaded", fields=[]),
                    attachments=record_rules.RecordAttachments(state="not_synced"),
                    sections=[
                        record_rules.RecordSection(spec, "not_synced", None)
                        for spec in related_rules.SECTIONS
                    ],
                )
                for sys_id, summary in summaries.items()
            },
        )
        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["summary"]["number"] == "CHG0030061"
        # The form is the mirror's own; the related tables and the files are what is waiting.
        assert body["form"]["state"] == "loaded"
        assert body["form"]["fields"] == []
        assert body["attachments"]["state"] == "not_synced"
        assert [s["key"] for s in body["sections"]] == [
            "participants",
            "preparations",
            "execution",
            "rollback",
            "rollback_total",
            "risk",
        ]
        assert {s["state"] for s in body["sections"]} == {"not_synced"}

    def test_the_record_carries_the_named_fields_the_files_and_the_tables(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["form"]["state"] == "loaded"
        assert [(f["name"], f["label"], f["display"]) for f in body["form"]["fields"]] == [
            ("number", "Number", "CHG0030061"),
            ("u_state", "סטטוס פעילות", "הסתיים"),
        ]
        assert body["form"]["schedule_changed"] is True
        groups = body["attachments"]["groups"]
        assert [(g["field"], g["label"], len(g["files"])) for g in groups] == [
            ("u_previous_a", "תחקירים קודמים", 1),
            (None, "קבצים מצורפים", 1),
        ]
        # A picture may be shown in place; a text file is only ever downloaded.
        assert [f["is_image"] for g in groups for f in g["files"]] == [False, True]
        # What is stored locally for each, and the version that would be served.
        files = [f for g in groups for f in g["files"]]
        assert [f["content_state"] for f in files] == ["available", "outdated"]
        assert files[1]["update_state"] == "failed"
        assert files[0]["version"] == "1790000000-abcdef012345"
        assert files[1]["stored_updated_at"] != files[1]["source_updated_at"]
        section = body["sections"][0]
        assert (section["key"], section["state"], section["has_more"]) == (
            "participants",
            "loaded",
            True,
        )
        assert [c["name"] for c in section["columns"]] == ["u_name"]
        assert section["rows"][0]["cells"][0]["display"] == "דנה"

    def test_the_form_fields_are_the_servers_list_and_the_request_cannot_change_it(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        seen: dict[str, Any] = {}

        def fake(session: object, summaries: dict[str, MirrorSummary], **kwargs: Any):
            seen["summaries"] = summaries
            seen["kwargs"] = sorted(kwargs)
            return {SYS_ID: _record()}

        monkeypatch.setattr(record_db_rules, "read_records_db", fake)

        client.get(
            f"{PREFIX}/activities/{SYS_ID}",
            params={"fields": "sys_id,password", "table": "sys_user", "query": "1=1"},
        )

        # The browser names one activity. Which fields are read is the server's, and so is
        # the instance the files belong to.
        assert list(seen["summaries"]) == [SYS_ID]
        assert seen["kwargs"] == ["fetched_at", "instance"]
        assert "sys_user" not in str(seen)
        assert record_rules.RECORD_FIELDS == (
            "number",
            "assignment_group",
            "business_service",
            "short_description",
            "description",
            "u_state",
            "u_type",
            "start_date",
            "u_duration",
            "end_date",
        )


class TestWhatTheMirrorAddsToTheRecord:
    """The nature and the similar activities: asked of PostgreSQL, never of ServiceNow."""

    SIMILAR = similar_rules.Similar(
        state="found",
        window_start=datetime(2026, 7, 18, 5, tzinfo=UTC),
        window_end=datetime(2026, 9, 18, 5, tzinfo=UTC),
        total=3,
        items=[
            similar_rules.SimilarActivity(
                sys_id="1" * 32,
                number="CHG0030001",
                title="Earlier upgrade",
                team="Software",
                planned_start=datetime(2026, 9, 1, 5, tzinfo=UTC),
                planned_end=datetime(2026, 9, 1, 8, tzinfo=UTC),
                u_state=3,
                state_label="הסתיים",
            )
        ],
    )

    def test_the_record_says_what_the_nature_is_and_that_a_model_decided_it(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            nature_rules,
            "read_natures",
            lambda session, summaries: {
                SYS_ID: nature_rules.Nature(
                    value="שדרוג",
                    source="ai",
                    confidence=0.91,
                    classified_at=datetime(2026, 9, 10, 8, tzinfo=UTC),
                    model="qwen",
                )
            },
        )

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["nature"] == {
            "value": "שדרוג",
            "source": "ai",
            "confidence": 0.91,
            "classified_at": "2026-09-10T08:00:00+00:00",
            "model": "qwen",
        }

    def test_a_default_is_reported_as_a_default_not_as_a_decision(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            nature_rules,
            "read_natures",
            lambda session, summaries: {
                SYS_ID: nature_rules.Nature(value="תחזוקה", source="default")
            },
        )

        nature = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["nature"]

        assert (nature["value"], nature["source"]) == ("תחזוקה", "default")
        assert (nature["confidence"], nature["classified_at"], nature["model"]) == (None,) * 3

    def test_the_record_lists_the_similar_activities_it_found(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            similar_rules, "read_similar", lambda session, summaries, **kw: {SYS_ID: self.SIMILAR}
        )

        similar = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["similar"]

        assert (similar["state"], similar["total"], similar["reason"]) == ("found", 3, None)
        assert similar["window_start"] == "2026-07-18T05:00:00+00:00"
        assert similar["window_end"] == "2026-09-18T05:00:00+00:00"
        assert similar["items"] == [
            {
                "sys_id": "1" * 32,
                "number": "CHG0030001",
                "title": "Earlier upgrade",
                "team": "Software",
                "planned_start": "2026-09-01T05:00:00+00:00",
                "planned_end": "2026-09-01T08:00:00+00:00",
                "u_state": 3,
                "state_label": "הסתיים",
            }
        ]

    def test_an_activity_that_cannot_be_compared_says_why_instead_of_saying_no(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            similar_rules,
            "read_similar",
            lambda session, summaries, **kw: {
                SYS_ID: similar_rules.Similar(state="unknown", reason="no_service")
            },
        )

        similar = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["similar"]

        assert (similar["state"], similar["reason"], similar["items"]) == (
            "unknown",
            "no_service",
            [],
        )
        assert similar["window_start"] is None

    def test_no_similar_activities_is_an_answer_with_the_window_it_searched(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())

        similar = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["similar"]

        assert (similar["state"], similar["total"], similar["items"]) == ("none", 0, [])

    def test_the_question_is_asked_in_the_servers_zone_and_with_the_servers_exclusions(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        seen: dict[str, Any] = {}

        def fake(session: object, summaries: dict[str, MirrorSummary], **kwargs: Any):
            seen["summaries"] = list(summaries)
            seen.update(kwargs)
            return _no_similar(session, summaries)

        monkeypatch.setattr(similar_rules, "read_similar", fake)

        client.get(
            f"{PREFIX}/activities/{SYS_ID}",
            params={"zone": "America/Los_Angeles", "excluded_states": "", "months": "24"},
        )

        # What "lately" means and what a cancelled activity is are the server's.
        assert seen["summaries"] == [SYS_ID]
        assert seen["zone"] == ZoneInfo("Asia/Jerusalem")
        assert set(seen["excluded_states"]) == {4, -2}
        assert set(seen) == {"summaries", "zone", "excluded_states"}

    def test_a_batch_asks_once_for_every_known_activity_and_for_nothing_else(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        known = ["1" * 32, "2" * 32]
        monkeypatch.setattr(
            detail_rules,
            "read_summaries",
            lambda session, ids: {
                sys_id: MirrorSummary(**{**_summary().__dict__, "sys_id": sys_id})
                for sys_id in ids
                if sys_id in known
            },
        )
        asked: list[list[str]] = []
        natures: list[list[str]] = []

        def similar(session: object, summaries: dict[str, MirrorSummary], **kwargs: Any):
            asked.append(list(summaries))
            return _no_similar(session, summaries)

        def nature(session: object, summaries: dict[str, MirrorSummary]):
            natures.append(list(summaries))
            return _no_nature(session, summaries)

        monkeypatch.setattr(similar_rules, "read_similar", similar)
        monkeypatch.setattr(nature_rules, "read_natures", nature)

        body = client.get(f"{PREFIX}/records", params={"ids": ",".join([*known, "3" * 32])}).json()

        # One statement each for the whole batch - not one per card - and never for
        # an identity the mirror does not know.
        assert asked == [known]
        assert natures == [known]
        assert [r["similar"]["state"] for r in body["records"]] == ["none", "none"]
        assert [r["nature"]["source"] for r in body["records"]] == ["default", "default"]


class TestRelatedSections:
    def test_only_a_catalogued_key_is_accepted(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        assert client.get(f"{PREFIX}/activities/{SYS_ID}/related/sys_user").status_code == 404
        assert (
            client.get(f"{PREFIX}/activities/{SYS_ID}/related/u_perform_change").status_code == 404
        )

    def test_a_section_not_synchronised_yet_says_so_and_names_its_table(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            record_db_rules,
            "read_section_db",
            lambda session, spec, sys_id, *, offset, limit: related_rules.SectionResult(
                spec, "not_synced", offset=offset, limit=limit
            ),
        )
        body = client.get(f"{PREFIX}/activities/{SYS_ID}/related/execution").json()
        assert (body["state"], body["rows"]) == ("not_synced", [])
        assert body["table"] == "u_perform_change"

    def test_paging_is_bounded(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        too_many = related_rules.MAX_PAGE_SIZE + 1
        response = client.get(
            f"{PREFIX}/activities/{SYS_ID}/related/risk", params={"limit": too_many}
        )
        assert response.status_code == 422


def _record(sys_id: str = SYS_ID) -> record_rules.ActivityRecord:
    """A record as the assembly returns it: two fields, two groups of files, a table."""
    summary = _summary()
    column = FieldMeta("u_name", "שם", "string", None)
    spec = related_rules.SECTIONS[0]
    return record_rules.ActivityRecord(
        summary=MirrorSummary(**{**summary.__dict__, "sys_id": sys_id}),
        form=record_rules.RecordForm(
            state="loaded",
            fields=[
                FieldValue("number", "Number", "text", "CHG0030061", "CHG0030061"),
                FieldValue("u_state", "סטטוס פעילות", "number", "3", "הסתיים"),
            ],
            schedule_changed=True,
            fetched_at=datetime(2026, 10, 1, 9, 0, tzinfo=UTC),
        ),
        attachments=record_rules.RecordAttachments(
            state="loaded",
            groups=[
                record_rules.AttachmentGroup(
                    field="u_previous_a",
                    label="תחקירים קודמים",
                    files=[
                        record_rules.AttachmentFile(
                            "a" * 32,
                            "perfect.txt",
                            "text/plain",
                            12,
                            None,
                            "harel",
                            version="1790000000-abcdef012345",
                            source_updated_at=datetime(2026, 10, 2, 8, 15, tzinfo=UTC),
                            stored_updated_at=datetime(2026, 10, 2, 8, 15, tzinfo=UTC),
                        )
                    ],
                ),
                record_rules.AttachmentGroup(
                    field=None,
                    label=record_rules.GENERAL_FILES_LABEL,
                    files=[
                        record_rules.AttachmentFile(
                            "b" * 32,
                            "diagram.png",
                            "image/png",
                            2048,
                            None,
                            None,
                            content_state="outdated",
                            update_state="failed",
                            version="1790000100-0123456789ab",
                            source_updated_at=datetime(2026, 10, 5, 9, 30, tzinfo=UTC),
                            stored_updated_at=datetime(2026, 10, 2, 8, 15, tzinfo=UTC),
                        )
                    ],
                ),
            ],
        ),
        sections=[
            record_rules.RecordSection(
                spec,
                "loaded",
                columns=[column],
                rows=[
                    related_rules.RelatedRow(
                        "r1", [FieldValue("u_name", "שם", "text", "דנה", "דנה")]
                    )
                ],
                total=None,
                has_more=True,
            )
        ],
    )


def _approval() -> approval_rules.Approval:
    return approval_rules.Approval(approved_at=datetime(2026, 10, 1, 9, 30, tzinfo=UTC))


class TestApprovalOnTheBoardAndInTheRecord:
    def test_the_board_carries_each_activitys_approval(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake(session: object, window: schedule.DateWindow, *, excluded_states: set[int]):
            one = schedule.ActivitySummary(
                sys_id="1" * 32,
                number="CHG1",
                title="approved one",
                team="Data",
                service=None,
                planned_start=datetime(2026, 10, 5, 6, tzinfo=UTC),
                planned_end=datetime(2026, 10, 5, 8, tzinfo=UTC),
                u_state=-5,
                u_type=0,
                change_type=None,
                updated_at=None,
            )
            two = schedule.ActivitySummary(
                **{**one.__dict__, "sys_id": "2" * 32, "number": "CHG2", "title": "not yet"}
            )
            return schedule.WindowActivities([one, two], 2, "complete", [], 0, None)

        asked: list[list[str]] = []

        def approvals(session: object, sys_ids: list[str]):
            asked.append(list(sys_ids))
            return {"1" * 32: _approval()}

        monkeypatch.setattr(schedule, "list_window", fake)
        monkeypatch.setattr(approval_rules, "current_approvals", approvals)

        body = client.get(
            f"{PREFIX}/activities",
            params={
                "start_date": "2026-10-04",
                "end_date_exclusive": "2026-10-11",
                "timezone": "Asia/Jerusalem",
            },
        ).json()

        by_number = {item["number"]: item for item in body["items"]}
        # The approval says when it was given and nothing about the schedule.
        assert by_number["CHG1"]["approval"] == {"approved_at": "2026-10-01T09:30:00+00:00"}
        assert by_number["CHG2"]["approval"] is None
        # One lookup for the whole window, over exactly the activities on it - not
        # one lookup per card.
        assert len(asked) == 1
        assert set(asked[0]) == {"1" * 32, "2" * 32}

    def test_the_record_carries_its_approval(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(
            approval_rules, "current_approvals", lambda session, sys_ids: {SYS_ID: _approval()}
        )

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["approval"] == {"approved_at": "2026-10-01T09:30:00+00:00"}

    def test_the_record_asks_for_its_own_approval_only(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[list[str]] = []

        def fake(session: object, sys_ids: list[str]):
            seen.append(list(sys_ids))
            return {}

        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())
        monkeypatch.setattr(approval_rules, "current_approvals", fake)

        client.get(f"{PREFIX}/activities/{SYS_ID}")

        assert seen == [[SYS_ID]]

    def test_an_activity_nobody_approved_says_so_with_null(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())

        assert client.get(f"{PREFIX}/activities/{SYS_ID}").json()["approval"] is None


class TestWhenTheStatusWasEntered:
    def test_the_record_carries_the_moment_the_activity_entered_its_status(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        moment = datetime(2026, 10, 5, 19, 38, 52, tzinfo=UTC)
        summary = replace(_summary(), state_since=moment)
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: summary)
        monkeypatch.setattr(
            record_db_rules,
            "read_records_db",
            lambda session, summaries, **kwargs: {
                sys_id: replace(_record(sys_id), summary=value)
                for sys_id, value in summaries.items()
            },
        )

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["summary"]["state_since"] == "2026-10-05T19:38:52+00:00"

    def test_a_moment_that_was_never_seen_is_null_not_a_guess(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(detail_rules, "read_summary", lambda session, sys_id: _summary())

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        assert body["summary"]["state_since"] is None


class TestTheFilesWindow:
    WINDOW = window_files_rules.FilesWindow(date(2026, 9, 27), date(2026, 11, 15), "Asia/Jerusalem")

    def status(
        self, state: str = "ok", refreshed: datetime | None = None
    ) -> window_files_rules.WindowStatus:
        return window_files_rules.WindowStatus(
            state=state,
            window=self.WINDOW,
            refreshed_at=refreshed,
            attempted_at=refreshed,
            activities=51,
            files=7,
        )

    def test_it_says_which_dates_are_kept_current_and_when_they_last_were(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        moment = datetime(2026, 10, 8, 3, 4, 47, tzinfo=UTC)
        monkeypatch.setattr(
            window_files_rules, "status", lambda session, settings: self.status("ok", moment)
        )

        body = client.get(f"{PREFIX}/files/window").json()

        assert body == {
            "state": "ok",
            "start_date": "2026-09-27",
            "end_date_exclusive": "2026-11-15",
            "timezone": "Asia/Jerusalem",
            "refreshed_at": "2026-10-08T03:04:47+00:00",
            "attempted_at": "2026-10-08T03:04:47+00:00",
            "activities": 51,
            "files": 7,
        }

    def test_nothing_yet_is_null_not_a_time(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            window_files_rules, "status", lambda session, settings: self.status("never")
        )

        body = client.get(f"{PREFIX}/files/window").json()

        assert body["state"] == "never" and body["refreshed_at"] is None

    def test_it_only_reads_and_takes_nothing_from_the_browser(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[object] = []

        def fake(session: object, settings: object) -> window_files_rules.WindowStatus:
            asked.append(settings)
            return self.status()

        monkeypatch.setattr(window_files_rules, "status", fake)

        assert (
            client.get(f"{PREFIX}/files/window", params={"start_date": "2030-01-01"}).status_code
            == 200
        )
        assert client.post(f"{PREFIX}/files/window").status_code == 405
        # The refresh a person's filters used to start is gone: there is nothing to POST to.
        assert client.post(f"{PREFIX}/files/refresh").status_code in (404, 405)
        assert client.get(f"{PREFIX}/files/status").status_code in (404, 405, 422)
        assert len(asked) == 1  # the one real read, and it took the server's own settings


class TestSeveralRecordsAtOnce:
    IDS = ["1" * 32, "2" * 32, "3" * 32]

    @pytest.fixture
    def known(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        """Two of the three are known to the mirror; the third is not."""
        calls: dict[str, Any] = {"read": [], "approvals": []}

        def summaries(session: object, ids: list[str]) -> dict[str, MirrorSummary]:
            return {
                sys_id: MirrorSummary(**{**_summary().__dict__, "sys_id": sys_id})
                for sys_id in ids
                if sys_id != "3" * 32
            }

        def read(session: object, summaries: dict[str, MirrorSummary], **kwargs: Any):
            calls["read"].append(list(summaries))
            return {sys_id: _record(sys_id) for sys_id in summaries}

        def approvals(session: object, sys_ids: list[str]):
            calls["approvals"].append(set(sys_ids))
            return {"2" * 32: _approval()}

        monkeypatch.setattr(detail_rules, "read_summaries", summaries)
        monkeypatch.setattr(record_db_rules, "read_records_db", read)
        monkeypatch.setattr(approval_rules, "current_approvals", approvals)
        return calls

    def test_each_known_record_comes_back_in_the_order_asked(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)}).json()

        assert [r["summary"]["sys_id"] for r in body["records"]] == ["1" * 32, "2" * 32]
        assert body["unknown"] == ["3" * 32]

    def test_it_is_one_read_of_the_copy_and_one_lookup_of_the_approvals(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)})

        # Not one per activity: the whole call is one assembly over the known ones.
        assert known["read"] == [["1" * 32, "2" * 32]]
        assert known["approvals"] == [{"1" * 32, "2" * 32}]

    def test_each_record_has_its_own_approval(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(f"{PREFIX}/records", params={"ids": ",".join(self.IDS)}).json()

        by_id = {r["summary"]["sys_id"]: r["approval"] for r in body["records"]}
        assert by_id["1" * 32] is None
        assert by_id["2" * 32] == {"approved_at": "2026-10-01T09:30:00+00:00"}

    def test_a_repeated_identity_is_read_once(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        body = client.get(
            f"{PREFIX}/records", params={"ids": f"{self.IDS[0]},{self.IDS[0]}, {self.IDS[0]} "}
        ).json()

        assert len(body["records"]) == 1
        assert known["read"] == [["1" * 32]]

    @pytest.mark.parametrize(
        "ids",
        ["", " , ", "not-an-id", f"{'1' * 32},oops", "Z" * 32, "1" * 31, "1" * 33],
    )
    def test_nothing_malformed_reaches_the_instance(
        self, client: TestClient, known: dict[str, Any], ids: str
    ) -> None:
        assert client.get(f"{PREFIX}/records", params={"ids": ids}).status_code == 422
        assert known["read"] == []

    def test_it_is_bounded(self, client: TestClient, known: dict[str, Any]) -> None:
        within = ",".join(f"{index:032x}" for index in range(record_rules.MAX_RECORDS_PER_REQUEST))
        beyond = ",".join(
            f"{index:032x}" for index in range(record_rules.MAX_RECORDS_PER_REQUEST + 1)
        )

        assert client.get(f"{PREFIX}/records", params={"ids": within}).status_code == 200
        assert client.get(f"{PREFIX}/records", params={"ids": beyond}).status_code == 422

    def test_it_takes_nothing_but_identities(
        self, client: TestClient, known: dict[str, Any]
    ) -> None:
        client.get(
            f"{PREFIX}/records",
            params={"ids": self.IDS[0], "fields": "password", "table": "sys_user"},
        )

        assert known["read"] == [["1" * 32]]


# Serving a file - its bytes, headers, caching, states and removal - is proven against real
# tables in ``tests/schema/test_activity_record_db_only_api.py``: a stand-in session cannot
# honestly stand in for "the stored bytes belong to the version the headers describe".


class TestApproving:
    def test_the_stamp_is_returned_and_saved(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: _approval())

        response = client.post(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json()["approval"] == {"approved_at": "2026-10-01T09:30:00+00:00"}
        assert session.commits == 1

    def test_an_unknown_activity_is_a_404_and_saves_nothing(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: None)

        response = client.post(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 404
        assert session.commits == 0

    def test_a_malformed_identity_is_the_same_404_and_never_reaches_the_service(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def must_not_run(*_a: object, **_k: object) -> None:
            raise AssertionError("a malformed identity reached the approval service")

        monkeypatch.setattr(approval_rules, "approve", must_not_run)
        monkeypatch.setattr(approval_rules, "revoke", must_not_run)

        for bad in ("not-an-id", "Z" * 32, "a" * 31, "a" * 33):
            assert client.post(f"{PREFIX}/activities/{bad}/approval").status_code == 404, bad
            assert client.delete(f"{PREFIX}/activities/{bad}/approval").status_code == 404, bad

    def test_the_request_names_only_the_activity(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The plan an approval is given for is the server's, never the caller's."""
        seen: list[tuple[object, ...]] = []

        def fake(*args: object, **kwargs: object) -> approval_rules.Approval:
            seen.append((*args[1:], *kwargs.items()))
            return _approval()

        monkeypatch.setattr(approval_rules, "approve", fake)

        client.post(
            f"{PREFIX}/activities/{SYS_ID}/approval",
            json={
                "planned_start": "2030-01-01T00:00:00Z",
                "planned_end": "2030-01-02T00:00:00Z",
                "approved_at": "2020-01-01T00:00:00Z",
            },
        )

        # Only the identity reached the service; whatever else was sent was never
        # read.
        assert seen == [(SYS_ID,)]

    def test_it_writes_to_nothing_but_the_approval_table(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ServiceNow is never contacted: no client is even opened."""

        def forbidden(*_a: object, **_k: object) -> None:
            raise AssertionError("an approval reached for ServiceNow")

        monkeypatch.setattr(detail_rules, "open_client", forbidden)
        monkeypatch.setattr(related_rules, "read_related", forbidden)
        monkeypatch.setattr(approval_rules, "approve", lambda session, sys_id: _approval())

        assert client.post(f"{PREFIX}/activities/{SYS_ID}/approval").status_code == 200


class TestTakingAnApprovalBack:
    def test_the_answer_is_no_approval_and_it_is_saved(
        self, client: TestClient, session: _Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: True)

        response = client.delete(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json() == {"approval": None}
        assert session.commits == 1

    def test_withdrawing_what_is_not_approved_is_not_an_error(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Safe to repeat: the second press of a button, or two people's presses.
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: False)

        response = client.delete(f"{PREFIX}/activities/{SYS_ID}/approval")

        assert response.status_code == 200
        assert response.json() == {"approval": None}

    def test_it_needs_no_mirror_row(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An approval for an activity the mirror has since lost can still be taken
        # back - so the route never asks the mirror whether the activity exists.
        def must_not_run(*_a: object, **_k: object) -> None:
            raise AssertionError("the withdrawal consulted the mirror")

        monkeypatch.setattr(detail_rules, "read_summary", must_not_run)
        monkeypatch.setattr(approval_rules, "revoke", lambda session, sys_id: True)

        assert client.delete(f"{PREFIX}/activities/{SYS_ID}/approval").status_code == 200


class TestTheApprovalRoute:
    def test_it_is_registered_for_exactly_two_verbs(self, app: FastAPI) -> None:
        operations = app.openapi()["paths"][f"{PREFIX}/activities/{{sys_id}}/approval"]

        assert set(operations) == {"post", "delete"}

    def test_nothing_else_here_writes(self, app: FastAPI) -> None:
        """The reads stay reads. The one write is the meeting's approval (to CloudVision's own
        table): no request the page makes can start a read of ServiceNow."""
        paths = {
            path: set(operations)
            for path, operations in app.openapi()["paths"].items()
            if path.startswith(PREFIX)
        }

        writes = {path for path, verbs in paths.items() if verbs - {"get"}}

        assert writes == {f"{PREFIX}/activities/{{sys_id}}/approval"}
        assert paths[f"{PREFIX}/files/window"] == {"get"}

    def test_neither_verb_takes_a_body(self, app: FastAPI) -> None:
        operations = app.openapi()["paths"][f"{PREFIX}/activities/{{sys_id}}/approval"]

        for verb in ("post", "delete"):
            assert "requestBody" not in operations[verb], verb

    def test_the_reads_refuse_a_write(self, client: TestClient) -> None:
        for path in (
            f"{PREFIX}/activities",
            f"{PREFIX}/activities/{SYS_ID}",
            f"{PREFIX}/activities/{SYS_ID}/related/execution",
        ):
            for verb in ("post", "put", "patch", "delete"):
                assert getattr(client, verb)(path).status_code == 405, (path, verb)
