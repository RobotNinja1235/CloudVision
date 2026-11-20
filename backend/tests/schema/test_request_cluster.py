"""The cluster of a request: its catalogue variable ``cluster`` (the owner, 2026-11-03).

The Requests page can be narrowed to one cluster, lists the cluster of every request in every table
and dialog, and the request's own dialog draws it beside the project. Pinned here, against real
PostgreSQL:

* the narrowing reaches **everything** the page counts - the rail, the records behind a stage, the
  resource panels and the records behind a bar - because a figure and the list behind it must be
  made of the same requests;
* a request with no cluster is in "all" and in no cluster's narrowing; a cluster nobody carries is
  an empty list, not an error;
* the cluster a list shows is the one the request carries, and the filter's own list (the options)
  holds each name once, by name, with how many requests carry it - never a request the page hides;
* the search lists have it as a field (a choice over the same names) and find it by its words.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.main import create_app
from app.models.servicenow import RequestItem
from app.schemas.time_range import TimeRange
from app.services.dashboards import details, request_items
from tests.schema.test_dashboards import (
    AUGUST,
    IN_AUGUST,
    TZ,
    closed_request,
    keys,
    request_item,
    variables,
)

pytestmark = pytest.mark.integration

RANGE = {
    "from": "2026-08-01T00:00:00+03:00",
    "to": "2026-09-01T00:00:00+03:00",
    "timezone": TZ,
}


@pytest.fixture(autouse=True)
def _clean(schema_engine: Engine) -> Iterator[None]:
    def empty() -> None:
        with schema_engine.begin() as connection:
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if "test" not in database.lower():
                raise RuntimeError(f"refusing to truncate {database!r}")
            connection.execute(
                text(
                    "TRUNCATE sc_req_item, sys_user_group, teams, request_item_variables "
                    "RESTART IDENTITY CASCADE"
                )
            )

    empty()
    try:
        yield
    finally:
        empty()


def with_cluster(db: Session, sys_id: str, cluster: str | None, **kwargs: object) -> RequestItem:
    row = request_item(db, sys_id, **kwargs)  # type: ignore[arg-type]
    row.cluster = cluster
    db.flush()
    return row


def populate(db: Session) -> None:
    """Three open requests (alpha, beta, none) and a closed one in alpha that asked for memory."""
    with_cluster(db, "1" * 32, "alpha")
    with_cluster(db, "2" * 32, "beta")
    with_cluster(db, "3" * 32, None)
    row = with_cluster(db, "4" * 32, "alpha", status="closed")
    variables(db, row, memory_gb=Decimal("8"), project="P")


class TestTheNarrowingReachesEverythingThePageCounts:
    def total(self, db: Session, cluster: str | None) -> int:
        return request_items.board(db, AUGUST, team=None, impacts=(), cluster=cluster)["total"]

    def test_the_rail_counts_the_requests_of_the_cluster_only(self, db: Session) -> None:
        populate(db)

        assert self.total(db, None) == 4
        assert self.total(db, "alpha") == 2
        assert self.total(db, "beta") == 1

    def test_a_request_with_no_cluster_is_in_all_and_in_no_cluster(self, db: Session) -> None:
        populate(db)

        in_a_cluster = self.total(db, "alpha") + self.total(db, "beta")

        assert self.total(db, None) - in_a_cluster == 1

    def test_the_records_behind_a_stage_are_the_clusters_and_say_so(self, db: Session) -> None:
        populate(db)

        page = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), cluster="alpha"
        )

        assert keys(page["records"], "sys_id") == ["1" * 32]
        assert [row["cluster"] for row in page["records"]] == ["alpha"]

    def test_a_cluster_nobody_carries_is_an_empty_list_not_an_error(self, db: Session) -> None:
        populate(db)

        page = request_items.records(
            db, AUGUST, status="open", team=None, impacts=(), cluster="gamma"
        )

        assert page["total"] == 0 and page["records"] == []

    def test_the_resource_panel_and_the_records_behind_its_bar_are_the_clusters(
        self, db: Session
    ) -> None:
        populate(db)
        closed_request_in_beta = with_cluster(db, "5" * 32, "beta", status="closed")
        variables(db, closed_request_in_beta, memory_gb=Decimal("16"), project="Q")

        alpha = request_items.resource(
            db, AUGUST, kind="memory", team=None, impacts=(), cluster="alpha"
        )
        beta = request_items.resource(
            db, AUGUST, kind="memory", team=None, impacts=(), cluster="beta"
        )
        everyone = request_items.resource(db, AUGUST, kind="memory", team=None, impacts=())
        behind = request_items.bar_records(
            db, AUGUST, kind="memory", project=None, team=None, impacts=(), cluster="alpha"
        )

        assert alpha["total_quantity"] == 8.0 and beta["total_quantity"] == 16.0
        assert everyone["total_quantity"] == 24.0
        assert [row["cluster"] for row in alpha["requests"]] == ["alpha"]
        assert keys(behind["records"], "sys_id") == ["4" * 32]


class TestTheFiltersOwnList:
    def test_each_cluster_once_by_name_with_how_many_requests_carry_it(self, db: Session) -> None:
        populate(db)
        with_cluster(db, "6" * 32, "Alpha-2")
        with_cluster(db, "7" * 32, "   ")  # blank is no cluster
        with_cluster(db, "8" * 32, "beta")

        options = request_items.cluster_options(db)

        assert [(item["value"], item["count"]) for item in options] == [
            ("alpha", 2),
            ("Alpha-2", 1),
            ("beta", 2),
        ]
        assert all(item["label"] == item["value"] for item in options)

    def test_a_request_the_page_hides_does_not_make_a_cluster(self, db: Session) -> None:
        with_cluster(db, "1" * 32, "hidden-cluster", state=4)  # Closed Incomplete: shown nowhere
        with_cluster(db, "2" * 32, "shown-cluster")

        assert [item["value"] for item in request_items.cluster_options(db)] == ["shown-cluster"]


class TestTheSearchLists:
    def test_the_cluster_is_a_field_of_the_list_with_its_names_as_the_choices(
        self, db: Session
    ) -> None:
        populate(db)

        from app.services.dashboards.search_filters import describe

        fields = {item["key"]: item for item in describe(request_items.search_fields(), db)}

        assert fields["cluster"]["label"] == "קלאסטר" and fields["cluster"]["kind"] == "choice"
        assert [option["value"] for option in fields["cluster"]["options"]] == ["alpha", "beta"]

    def test_a_condition_on_the_cluster_narrows_the_list(self, db: Session) -> None:
        from app.services.dashboards.search_filters import Condition

        populate(db)

        page = request_items.search(
            db, "", conditions=(Condition("cluster", "in", ("beta",)),), match="all"
        )

        assert keys(page["records"], "sys_id") == ["2" * 32]
        assert page["records"][0]["cluster"] == "beta"

    def test_the_words_typed_find_a_request_by_its_cluster(self, db: Session) -> None:
        populate(db)

        page = request_items.search(db, "beta")

        assert keys(page["records"], "sys_id") == ["2" * 32]


class TestTheRecordInFull:
    def test_the_dialog_is_told_the_cluster_and_the_name_of_the_field_it_came_from(
        self, db: Session
    ) -> None:
        row = with_cluster(db, "1" * 32, "alpha")

        found = details.request_item(db, row.sys_id)

        assert found is not None
        assert found["cluster"] == "alpha"
        assert found["names"]["cluster"] == "variables.cluster"

    def test_a_request_with_no_cluster_says_none(self, db: Session) -> None:
        row = with_cluster(db, "1" * 32, None)

        found = details.request_item(db, row.sys_id)

        assert found is not None and found["cluster"] is None


class TestTheEndpoints:
    @pytest.fixture
    def client(self, db: Session) -> Iterator[TestClient]:
        app = create_app()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as test_client:
            yield test_client
        app.dependency_overrides.clear()

    def test_the_cluster_is_a_parameter_of_every_panel_and_is_echoed(
        self, client: TestClient, db: Session
    ) -> None:
        populate(db)
        beta = {**RANGE, "cluster": "beta"}

        board = client.get("/api/analytics/requests/board", params=beta).json()
        stage = client.get(
            "/api/analytics/requests/status-records", params={**beta, "status": "open"}
        ).json()
        resource = client.get("/api/analytics/requests/resources/memory", params=beta).json()
        behind = client.get(
            "/api/analytics/requests/bar-records", params={**beta, "resource": "memory"}
        ).json()

        assert board["total"] == 1 and board["cluster"] == "beta"
        assert [row["cluster"] for row in stage["records"]] == ["beta"]
        assert stage["cluster"] == "beta" and resource["cluster"] == "beta"
        assert resource["population_count"] == 0 and behind["total"] == 0

    def test_no_cluster_parameter_is_every_cluster_and_echoes_none(
        self, client: TestClient, db: Session
    ) -> None:
        populate(db)

        board = client.get("/api/analytics/requests/board", params=RANGE).json()

        assert board["total"] == 4 and board["cluster"] is None

    def test_the_filters_list_is_an_endpoint(self, client: TestClient, db: Session) -> None:
        populate(db)

        body = client.get("/api/analytics/requests/clusters").json()

        assert body == {
            "clusters": [
                {"value": "alpha", "label": "alpha", "count": 2},
                {"value": "beta", "label": "beta", "count": 1},
            ]
        }

    def test_the_search_fields_offer_the_cluster(self, client: TestClient, db: Session) -> None:
        populate(db)

        fields = client.get("/api/analytics/requests/search-fields").json()["fields"]

        assert "cluster" in [item["key"] for item in fields]

    def test_a_blank_cluster_is_no_narrowing(self, client: TestClient, db: Session) -> None:
        populate(db)

        board = client.get(
            "/api/analytics/requests/board", params={**RANGE, "cluster": "  "}
        ).json()

        assert board["total"] == 4 and board["cluster"] is None

    def test_an_absurdly_long_cluster_is_refused(self, client: TestClient, db: Session) -> None:
        response = client.get(
            "/api/analytics/requests/board", params={**RANGE, "cluster": "x" * 400}
        )

        assert response.status_code == 422


_ = (UTC, datetime, TimeRange, IN_AUGUST, closed_request)  # the shared helpers this module reuses
