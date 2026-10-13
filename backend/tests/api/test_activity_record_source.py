"""Where the coordination record is read from: PostgreSQL, and nowhere else.

Contract level, like the rest of ``tests/api/``: the session and the readers are
substituted. What is pinned is the *absence of a switch*:

* ``ACTIVITY_RECORD_SOURCE`` has one value, ``db``. ``live`` and ``shadow`` - which used to
  send a person's request to ServiceNow - are refused when the settings are built, with a
  message that says what to do, rather than quietly accepted or quietly ignored;
* the record, the batch of records the page loads in the background, a section's further
  rows and a file are served from PostgreSQL, and every way into ServiceNow is replaced by
  one that fails the test, so a request that still asked would be loud;
* a failure reading the copy is an error, never a reason to ask ServiceNow instead.

The same property is proved end to end - real tables, a configured instance, a rigged
transport - in ``tests/schema/test_activity_record_db_only_api.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.activity_children import freshness as freshness_rules
from app.services.activity_coordination import approvals as approval_rules
from app.services.activity_coordination import detail as detail_rules
from app.services.activity_coordination import nature as nature_rules
from app.services.activity_coordination import record as record_rules
from app.services.activity_coordination import record_db as record_db_rules
from app.services.activity_coordination import related as related_rules
from app.services.activity_coordination import similar as similar_rules
from app.services.activity_coordination.detail import MirrorSummary

PREFIX = "/api/activity-coordination"
SYS_ID = "d" * 32
OTHER = "e" * 32
CHECKED = datetime(2026, 10, 6, 11, 55, tzinfo=UTC)
PUBLISHED = datetime(2026, 10, 6, 11, 50, tzinfo=UTC)


class _Result:
    """Every statement the route runs answers "nothing there"."""

    def one_or_none(self) -> Any:
        return None

    def scalar_one_or_none(self) -> Any:
        return None


class _Session:
    def rollback(self) -> None:
        pass

    def commit(self) -> None:
        pass

    def execute(self, *args: Any, **kwargs: Any) -> _Result:
        return _Result()


def _summary(sys_id: str = SYS_ID) -> MirrorSummary:
    return MirrorSummary(
        sys_id=sys_id,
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


def _db_record(summary: MirrorSummary) -> record_rules.ActivityRecord:
    return record_rules.ActivityRecord(
        summary=summary,
        form=record_rules.RecordForm(state="loaded", fields=[], fetched_at=CHECKED),
        attachments=record_rules.RecordAttachments(state="not_synced"),
        sections=[
            record_rules.RecordSection(spec, "not_synced", None) for spec in related_rules.SECTIONS
        ],
    )


class Spy:
    """Every way into ServiceNow, each of which fails the test if it is used."""

    def __init__(self) -> None:
        self.reads: list[str] = []

    def forbid(self, name: str) -> Any:
        def refuse(*args: Any, **kwargs: Any) -> Any:
            self.reads.append(name)
            raise AssertionError(f"ServiceNow was reached through {name}")

        return refuse


def _client(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    *,
    known: tuple[str, ...] = (SYS_ID,),
) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: Settings(servicenow_url=None)
    app.dependency_overrides[get_db] = lambda: _Session()
    monkeypatch.setattr(approval_rules, "current_approvals", lambda session, sys_ids: {})
    # Which instance's copy is served is a database question (``served_instance``); no URL here.
    monkeypatch.setattr(record_db_rules, "served_instance", lambda session, settings: "")
    monkeypatch.setattr(
        nature_rules,
        "read_natures",
        lambda session, summaries: {
            k: nature_rules.Nature(value="תחזוקה", source="default") for k in summaries
        },
    )
    monkeypatch.setattr(
        similar_rules,
        "read_similar",
        lambda session, summaries, **kw: {
            k: similar_rules.Similar(state="none", total=0) for k in summaries
        },
    )
    monkeypatch.setattr(
        detail_rules,
        "read_summary",
        lambda session, sys_id: _summary(sys_id) if sys_id in known else None,
    )
    monkeypatch.setattr(
        detail_rules,
        "read_summaries",
        lambda session, ids: {i: _summary(i) for i in ids if i in known},
    )
    return TestClient(app)


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Spy:
    spy = Spy()
    monkeypatch.setattr(detail_rules, "open_client", spy.forbid("open_client"))
    monkeypatch.setattr(record_rules, "read_records", spy.forbid("read_records"))
    monkeypatch.setattr(related_rules, "read_related", spy.forbid("read_related"))
    return spy


@pytest.fixture
def db_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        record_db_rules,
        "read_records_db",
        lambda session, summaries, **kw: {k: _db_record(s) for k, s in summaries.items()},
    )
    monkeypatch.setattr(
        record_db_rules,
        "publications",
        lambda session, ids: {i: record_db_rules.Publication(PUBLISHED, False, False) for i in ids},
    )
    monkeypatch.setattr(
        freshness_rules,
        "read_freshness",
        lambda session, settings, **kw: freshness_rules.Freshness(
            state="fresh",
            mirror_checked_at=CHECKED,
            children_checked_at=CHECKED,
            reconciled_at=None,
            stale_after_minutes=15,
            last_error=None,
        ),
    )


class TestThereIsNoLiveMode:
    def test_the_setting_defaults_to_the_database(self) -> None:
        assert Settings(servicenow_url=None).activity_record_source == "db"

    def test_the_running_configuration_is_visible_to_an_operator_in_the_startup_summary(
        self,
    ) -> None:
        summary = Settings(servicenow_url=None).safe_summary()

        assert summary["activity_record_source"] == "db"
        assert summary["activity_children_sync_enabled"] is True

    def test_the_database_is_accepted_spelled_out(self) -> None:
        assert (
            Settings(servicenow_url=None, activity_record_source="db").activity_record_source
            == "db"
        )

    @pytest.mark.parametrize("old", ["live", "shadow", "LIVE", " shadow "])
    def test_the_modes_that_read_servicenow_for_a_person_are_refused_with_the_way_out(
        self, old: str
    ) -> None:
        with pytest.raises(ValidationError) as refused:
            Settings(servicenow_url=None, activity_record_source=old)  # type: ignore[arg-type]

        message = str(refused.value)
        assert "no longer supported" in message
        assert "Remove the setting or use `db`" in message

    def test_a_leftover_environment_variable_is_refused_not_ignored(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ACTIVITY_RECORD_SOURCE", "live")

        with pytest.raises(ValidationError):
            Settings(servicenow_url=None)

    def test_a_value_nobody_defined_is_refused_too(self) -> None:
        with pytest.raises(ValidationError):
            Settings(servicenow_url=None, activity_record_source="maybe")  # type: ignore[arg-type]


class TestAServerReadingFromPostgres:
    def test_one_record_makes_no_servicenow_request(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy, db_source: None
    ) -> None:
        client = _client(app, monkeypatch)

        response = client.get(f"{PREFIX}/activities/{SYS_ID}")

        assert response.status_code == 200
        assert spy.reads == []
        body = response.json()
        assert body["attachments"]["state"] == "not_synced"
        assert {s["state"] for s in body["sections"]} == {"not_synced"}

    def test_it_says_how_current_the_copy_is_and_when_this_activity_was_published(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy, db_source: None
    ) -> None:
        client = _client(app, monkeypatch)

        freshness = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["freshness"]

        assert freshness == {
            "source": "db",
            "state": "fresh",
            "published_at": "2026-10-06T11:50:00+00:00",
            "mirror_checked_at": "2026-10-06T11:55:00+00:00",
            "children_checked_at": "2026-10-06T11:55:00+00:00",
            "reconciled_at": None,
            "stale_after_minutes": 15,
            "last_error": None,
            "failed_streams": [],
            "waiting": False,
            "refresh_failed": False,
            "removal_pending": False,
        }

    def test_the_form_carries_when_the_mirror_was_last_checked(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy, db_source: None
    ) -> None:
        client = _client(app, monkeypatch)

        form = client.get(f"{PREFIX}/activities/{SYS_ID}").json()["form"]

        assert form["fetched_at"] == "2026-10-06T11:55:00+00:00"

    def test_the_batch_the_page_loads_in_the_background_makes_none_either(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy, db_source: None
    ) -> None:
        client = _client(app, monkeypatch, known=(SYS_ID, OTHER))

        response = client.get(f"{PREFIX}/records", params={"ids": f"{SYS_ID},{OTHER},{'f' * 32}"})

        assert response.status_code == 200
        body = response.json()
        assert [r["summary"]["sys_id"] for r in body["records"]] == [SYS_ID, OTHER]
        assert body["unknown"] == ["f" * 32]
        assert all(r["freshness"]["source"] == "db" for r in body["records"])
        assert spy.reads == []

    def test_a_sections_further_rows_come_from_the_copy(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy
    ) -> None:
        spec = related_rules.SECTIONS_BY_KEY["execution"]
        seen: dict[str, Any] = {}

        def read(session: object, spec: Any, sys_id: str, *, offset: int, limit: int) -> Any:
            seen.update(sys_id=sys_id, offset=offset, limit=limit)
            return related_rules.SectionResult(spec, "loaded", offset=offset, limit=limit, total=0)

        monkeypatch.setattr(record_db_rules, "read_section_db", read)
        client = _client(app, monkeypatch)

        response = client.get(
            f"{PREFIX}/activities/{SYS_ID}/related/{spec.key}", params={"offset": 50, "limit": 50}
        )

        assert response.status_code == 200
        assert seen == {"sys_id": SYS_ID, "offset": 50, "limit": 50}
        assert spy.reads == []

    def test_a_file_the_copy_does_not_hold_is_a_404_and_is_not_asked_of_servicenow(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy
    ) -> None:
        client = _client(app, monkeypatch)

        response = client.get(f"{PREFIX}/attachments/{'a' * 32}/file")

        assert response.status_code == 404
        assert spy.reads == []

    def test_a_file_that_is_not_an_identity_is_the_same_404(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy
    ) -> None:
        client = _client(app, monkeypatch)

        for attachment in ("short", "Z" * 32, "../etc/passwd"):
            assert client.get(f"{PREFIX}/attachments/{attachment}/file").status_code == 404
        assert spy.reads == []


class TestNoQuietFallbackToLive:
    def test_a_failure_reading_the_copy_is_an_error_not_a_live_read(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy
    ) -> None:
        def broken(session: object, summaries: object, **kwargs: object) -> object:
            raise RuntimeError("the copy could not be read")

        monkeypatch.setattr(record_db_rules, "read_records_db", broken)
        _client(app, monkeypatch)
        client = TestClient(app, raise_server_exceptions=False)

        single = client.get(f"{PREFIX}/activities/{SYS_ID}")
        batch = client.get(f"{PREFIX}/records", params={"ids": SYS_ID})

        assert single.status_code == 500 and batch.status_code == 500
        assert spy.reads == []  # and ServiceNow was not asked instead

    def test_a_record_that_was_never_published_is_not_filled_in_live_either(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch, spy: Spy, db_source: None
    ) -> None:
        client = _client(app, monkeypatch)

        body = client.get(f"{PREFIX}/activities/{SYS_ID}").json()

        # Everything says it is not synchronised yet; nothing went to ServiceNow to find out.
        assert body["attachments"]["state"] == "not_synced"
        assert spy.reads == []
