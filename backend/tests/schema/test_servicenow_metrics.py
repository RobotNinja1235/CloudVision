"""The sync's cost and keep, read from the database and from nothing else (R36).

The report is for the owner and the operator, and its honesty is the point: a figure that would
need a request to ServiceNow (how many rows ``sc_item_option`` holds there) is *not measured*, and
an estimate says it is one. These tests seed a small, known world and check that the report counts
it exactly, that it makes no HTTP request, and that what it does not know it says.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import servicenow_metrics as metrics
from app.models.record_facts import RecordClassification
from app.models.servicenow import Problem
from app.models.servicenow_plans import (
    RequestVariable,
    ServiceNowDispatch,
    ServiceNowRequestClaim,
)
from app.models.sync import SyncRun
from tests.database_safety import assert_dedicated_test_database

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
SLOT = NOW.replace(minute=0)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clear() -> None:
        assert_dedicated_test_database(schema_engine.url)
        with schema_engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE servicenow_dispatches, servicenow_request_claims, "
                    "request_variables, "
                    "record_classifications, incident_first_responses, servicenow_feed_rows, "
                    "sync_runs, problem RESTART IDENTITY CASCADE"
                )
            )

    clear()
    yield maker
    clear()


def claim(table: str, slot: datetime, state: str = "completed") -> ServiceNowRequestClaim:
    return ServiceNowRequestClaim(
        source_name="servicenow_feed",
        source_table=table,
        slot_start=slot,
        claimed_at=slot,
        state=state,
    )


def world(maker: sessionmaker[Session]) -> None:
    with maker() as session:
        session.add_all(
            [
                claim("sc_item_option_mtom", SLOT),
                claim("sc_item_option_mtom", SLOT - timedelta(hours=1)),
                claim("sc_item_option_mtom", SLOT - timedelta(hours=2), "failed"),
                claim("incident", SLOT),
                claim("incident", SLOT - timedelta(days=3)),  # outside a 24 hour window
            ]
        )
        session.add(
            SyncRun(
                source_name="servicenow",
                source_table="incident",
                run_type="incremental_sync",
                status="succeeded",
                started_at=SLOT,
                records_seen=40,
                records_inserted=5,
                records_updated=7,
                records_unchanged=28,
            )
        )
        session.add(
            SyncRun(
                source_name="servicenow_feed",
                source_table="sc_item_option_mtom",
                run_type="variables_sync",
                status="failed",
                started_at=SLOT,
                extra={"blockage": "blocked_capacity", "http_requests": 1},
            )
        )
        for index, (empty, masked) in enumerate([(False, False), (True, False), (False, True)]):
            session.add(
                RequestVariable(
                    ownership_sys_id=f"{index}".ljust(32, "0"),
                    request_sys_id="r" * 32,
                    variable_name=f"v{index}",
                    value_kind="text",
                    value_text=None if empty or masked else "x",
                    is_empty=empty,
                    masked=masked,
                    ownership_updated_on=SLOT,
                )
            )
        session.add(
            Problem(
                sys_id="p" * 32,
                number="PRB0000001",
                short_description="x",
                sys_updated_on=SLOT,  # the mirror moved after the classification below
                attributes={
                    "past_problem_date": {"value": "2026-09-02 00:47:50", "quality": "unreadable"},
                    "monitored": False,
                },
            )
        )
        session.flush()
        session.add(
            RecordClassification(
                source_table="problem",
                source_sys_id="p" * 32,
                task="problem_nature",
                label="infrastructure",
                status="accepted",
                input_fingerprint="f" * 64,
                classifier_version="pn-2.3",
                source_updated_at=SLOT - timedelta(days=1),
                classified_at=SLOT - timedelta(days=1),
            )
        )
        session.commit()


def sent(
    table: str,
    *,
    at: datetime = SLOT + timedelta(seconds=1),
    budgeted: bool = True,
    admitted: bool = True,
    refusal: str | None = None,
    resource: str = "table",
    key: str | None = None,
    context: str = "scheduled",
    purpose: str | None = "delta_scan",
    status_code: int | None = 200,
    error: str | None = None,
) -> ServiceNowDispatch:
    return ServiceNowDispatch(
        source_instance="company.service-now.test",
        resource=resource,
        source_table=table,
        resource_key=key,
        slot_start=SLOT,
        dispatched_at=at,
        context=context,
        purpose=purpose,
        budgeted=budgeted,
        admitted=admitted,
        refusal=refusal,
        status_code=status_code,
        error=error,
    )


def report_of(factory: sessionmaker[Session], hours: int = 24) -> dict[str, Any]:
    with factory() as session:
        return metrics.build_report(session, hours=hours, now=NOW)


class TestWhatWasAsked:
    def test_the_claims_of_the_window_are_what_the_plans_reserved_not_what_was_sent(
        self, factory: sessionmaker[Session]
    ) -> None:
        world(factory)

        report = report_of(factory)

        assert report["requests"]["claims_by_table"] == {
            "incident": {"completed": 1},
            "sc_item_option_mtom": {"completed": 2, "failed": 1},
        }
        assert report["requests"]["claims_in_window"] == 4
        assert "requests_in_window" not in report["requests"]
        # Nothing was recorded by a transport: the claims prove nothing about what left.
        assert report["requests"]["dispatched"]["measured_since"] is None
        assert "not measured" in metrics.render_text(report)

    def test_no_table_is_ever_claimed_twice_in_a_slot(self, factory: sessionmaker[Session]) -> None:
        """The primary key says so; the report states the maximum it can be."""
        world(factory)
        with factory() as session:
            session.add(claim("incident", SLOT, "completed"))
            with pytest.raises(Exception, match="duplicate key|UniqueViolation|IntegrityError"):
                session.flush()

    def test_a_wider_window_sees_more(self, factory: sessionmaker[Session]) -> None:
        world(factory)

        with factory() as session:
            wide = metrics.build_report(session, hours=24 * 7, now=NOW)

        assert wide["requests"]["claims_by_table"]["incident"] == {"completed": 2}

    def test_each_run_is_counted_with_what_it_saw_and_wrote(
        self, factory: sessionmaker[Session]
    ) -> None:
        world(factory)

        with factory() as session:
            runs = metrics.build_report(session, hours=24, now=NOW)["requests"]["runs"]

        incident = next(run for run in runs if run["source_table"] == "incident")
        assert (incident["seen"], incident["inserted"], incident["updated"]) == (40, 5, 7)
        assert incident["unchanged"] == 28 and incident["status"] == "succeeded"
        # a run that stored no figure is "not recorded", never a zero that reads as "no request"
        assert incident["http_attempts"] is None
        blocked = next(run for run in runs if run["run_type"] == "variables_sync")
        assert blocked["status"] == "failed" and blocked["blockage"] == "blocked_capacity"
        assert blocked["http_attempts"] == 1 and blocked["seen"] == 0


class TestWhatIsKept:
    def test_rows_and_bytes_of_what_the_plans_keep(self, factory: sessionmaker[Session]) -> None:
        world(factory)

        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        kept = report["storage"]["kept"]
        assert kept["request_variables"]["rows"] == 3
        assert kept["request_variables"]["bytes"] > 0
        assert kept["servicenow_feed_rows"]["rows"] == 0
        assert report["request_variables"] == {
            "variables": 3,
            "requests": 1,
            "masked": 1,
            "empty": 1,
        }

    def test_the_cost_of_a_registry_field_is_visible_before_it_is_added(
        self, factory: sessionmaker[Session]
    ) -> None:
        world(factory)

        with factory() as session:
            sample = metrics.build_report(session, hours=24, now=NOW)["storage"][
                "mirror_attributes_sample"
            ]

        assert sample["problem"]["sampled_rows"] == 1
        assert sample["problem"]["avg_attribute_bytes"] >= 0


class TestWhatTheTypesCouldNotRead:
    def test_a_value_kept_as_text_is_counted_by_table_and_attribute_and_never_listed(
        self, factory: sessionmaker[Session]
    ) -> None:
        world(factory)

        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        assert report["data_quality"] == {
            "unreadable_attributes": {"problem": {"past_problem_date": 1}}
        }
        text_form = metrics.render_text(report)
        assert "problem: past_problem_date=1 rows" in text_form
        assert "2026-09-02" not in text_form

    def test_a_clean_mirror_says_none(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        assert report["data_quality"] == {"unreadable_attributes": {}}
        assert "none" in metrics.render_text(report)


class TestWhatIsAvoidedAndWhatIsNotKnown:
    def test_the_three_tables_are_named_and_their_size_is_not_invented(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            avoided = metrics.build_report(session, hours=24, now=NOW)["avoided_tables"]

        assert [item["table"] for item in avoided["tables"]] == [
            "sc_item_option",
            "item_option_new",
            "sys_journal_field",
        ]
        assert avoided["count"] == 3
        assert "not measured" in avoided["size_on_the_instance"]
        assert avoided["tables"][0]["owner_figure"] == "hundreds of thousands of rows"
        assert all("rows" not in item for item in avoided["tables"])

    def test_the_classification_saving_is_labelled_an_estimate_and_an_upper_bound(
        self, factory: sessionmaker[Session]
    ) -> None:
        world(factory)

        with factory() as session:
            classification = metrics.build_report(session, hours=24, now=NOW)["classification"]

        assert classification["by_task_and_status"] == {"problem_nature:accepted": 1}
        assert classification["estimate_of_model_calls_avoided_upper_bound"] == 1
        assert "upper bound" in classification["estimate_note"]


class TestItAsksServiceNowNothing:
    def test_building_the_report_makes_no_http_request(
        self, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world(factory)

        def forbidden(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("the metrics report made an HTTP request")

        monkeypatch.setattr(httpx.Client, "send", forbidden)
        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        assert report["measured_from"].startswith("PostgreSQL only")

    def test_the_text_says_what_it_did_not_measure(self, factory: sessionmaker[Session]) -> None:
        world(factory)
        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        text_form = metrics.render_text(report)

        assert "no request was made to ServiceNow" in text_form
        assert "size on the instance not measured" in text_form
        assert "estimate, upper bound" in text_form
        assert "sc_item_option_mtom: completed=2, failed=1" in text_form

    def test_the_report_is_json_serialisable(self, factory: sessionmaker[Session]) -> None:
        world(factory)
        with factory() as session:
            report = metrics.build_report(session, hours=24, now=NOW)

        assert json.loads(json.dumps(report, default=str))["window"]["hours"] == 24


def test_a_window_shorter_than_an_hour_is_a_usage_error() -> None:
    with pytest.raises(SystemExit):
        metrics.main(["--hours", "0"])


class TestWhatWasSent:
    """The figure comes from what the transport saw, and it can say more than one."""

    def test_the_most_requests_to_one_table_in_one_slot_is_measured_not_asserted(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add_all(
                [
                    sent("incident"),
                    sent("sys_attachment"),
                    # a catch-up split the files list: one claim, several requests
                    *[
                        sent("sys_attachment", budgeted=False, context="manual", purpose="x")
                        for _ in range(3)
                    ],
                ]
            )
            session.commit()

        dispatched = report_of(factory)["requests"]["dispatched"]

        assert dispatched["most_budgeted_requests_to_one_table_in_one_slot"] == 1
        assert dispatched["most_requests_to_one_table_in_one_slot"] == 4
        assert (
            dispatched["table_requests_sent"],
            dispatched["table_requests_budgeted"],
            dispatched["table_requests_unbudgeted"],
        ) == (5, 2, 3)
        assert dispatched["unbudgeted_actions"] == [
            {"context": "manual", "purpose": "x", "requests": 3}
        ]
        text_form = metrics.render_text(report_of(factory))
        assert "1 budgeted, 4 including unbudgeted" in text_form
        assert "unbudgeted: manual x: 3 requests" in text_form

    def test_a_claim_that_never_left_is_not_a_request(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            session.add(sent("incident"))
            # claimed, then the process failed before anything was sent
            session.add(
                ServiceNowRequestClaim(
                    source_instance="company.service-now.test",
                    source_name="servicenow",
                    source_table="problem",
                    slot_start=SLOT,
                    claimed_at=SLOT + timedelta(seconds=2),
                    state="failed",
                )
            )
            session.commit()

        dispatched = report_of(factory)["requests"]["dispatched"]

        assert dispatched["claimed_but_never_sent"] == 1
        assert "problem" not in dispatched["by_table"]
        assert dispatched["table_requests_sent"] == 1

    def test_a_failed_send_is_a_request_and_a_refused_one_is_not(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add_all(
                [
                    sent("incident", status_code=None, error="ConnectError"),
                    sent("incident", admitted=False, refusal="already_dispatched"),
                    sent("problem", admitted=False, refusal="unreserved"),
                ]
            )
            session.commit()

        dispatched = report_of(factory)["requests"]["dispatched"]

        assert dispatched["table_requests_sent"] == 1
        assert dispatched["refused_before_leaving"] == {"already_dispatched": 1, "unreserved": 1}
        assert dispatched["by_table"]["incident"] == {"budgeted": 1, "unbudgeted": 0, "refused": 1}

    def test_how_the_requests_ended_is_counted_by_status_and_by_error(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add_all(
                [
                    sent("incident"),
                    sent("problem"),
                    sent("sc_req_item", status_code=429),
                    sent("change_request", status_code=None, error="ReadTimeout"),
                    sent("cmdb_ci_service", status_code=None, error=None),  # never saw the end
                    sent("sys_user_group", admitted=False, refusal="unreserved"),  # did not leave
                ]
            )
            session.commit()

        report = report_of(factory)

        outcomes = report["requests"]["dispatched"]["table_request_outcomes"]
        assert outcomes == {"200": 2, "429": 1, "ReadTimeout": 1, "unfinished": 1}
        assert "how table requests ended" in metrics.render_text(report)

    def test_file_downloads_are_counted_apart_from_table_requests(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add_all(
                [
                    sent("sys_attachment"),
                    sent("sys_attachment", resource="binary", key="a" * 32, purpose="download"),
                    sent("sys_attachment", resource="binary", key="b" * 32, purpose="download"),
                ]
            )
            session.commit()

        dispatched = report_of(factory)["requests"]["dispatched"]

        assert dispatched["file_downloads"] == 2
        assert dispatched["table_requests_sent"] == 1
        assert dispatched["most_requests_to_one_table_in_one_slot"] == 1

    def test_a_window_that_began_before_the_record_is_counted_from_where_the_record_began(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            session.add(sent("incident", at=NOW - timedelta(hours=2)))
            session.commit()

        dispatched = report_of(factory, hours=24 * 7)["requests"]["dispatched"]

        assert dispatched["measured_since"] == (NOW - timedelta(hours=2)).isoformat()
