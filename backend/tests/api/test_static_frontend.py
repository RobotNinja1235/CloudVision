"""The API serves the built web page when it is told where it is (the Docker image, 2026-11-11).

Pinned:

* it is **off** by default and when the folder holds no ``index.html``: the development API and a
  server with its own web server are unchanged;
* ``/`` and a route of the page (``/tickets``, ``/requests/42``) answer with ``index.html``;
* a file of the page is served as it is, and the build's hashed files may be kept by the browser
  while the page itself may not;
* an address under ``/api`` that the API does not know is the API's own JSON 404, never the page,
  and a missing file (a script, a stylesheet) is a 404, never the page;
* a route of the API always wins over a file of the page.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.static_frontend import LONG_CACHE, NO_CACHE, mount_frontend
from app.main import create_app

PAGE = "<!doctype html><title>CloudVision</title><div id='root'></div>"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    (tmp_path / "assets" / "app.abc123.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return tmp_path


def client_for(directory: str | None) -> TestClient:
    settings = Settings(frontend_dist_dir=directory)  # type: ignore[call-arg]
    return TestClient(create_app(settings))


class TestItIsOffUnlessTheFolderHoldsThePage:
    def test_by_default_nothing_is_served(self) -> None:
        assert Settings().frontend_dist_dir is None  # type: ignore[call-arg]
        assert client_for(None).get("/").status_code == 404

    def test_an_empty_value_is_off(self) -> None:
        assert client_for("").get("/").status_code == 404

    def test_a_folder_without_an_index_is_off(self, tmp_path: Path) -> None:
        assert mount_frontend(create_app(Settings()), str(tmp_path)) is False  # type: ignore[call-arg]
        assert client_for(str(tmp_path)).get("/").status_code == 404

    def test_a_folder_that_does_not_exist_is_off(self, tmp_path: Path) -> None:
        assert client_for(str(tmp_path / "nowhere")).get("/").status_code == 404


class TestThePageAndItsRoutes:
    def test_the_root_is_the_page(self, dist: Path) -> None:
        answer = client_for(str(dist)).get("/")

        assert answer.status_code == 200
        assert answer.text == PAGE
        assert answer.headers["content-type"].startswith("text/html")

    @pytest.mark.parametrize("route", ["/tickets", "/requests/42", "/ai/7", "/some/deep/route"])
    def test_a_route_of_the_page_is_the_page(self, dist: Path, route: str) -> None:
        answer = client_for(str(dist)).get(route)

        assert answer.status_code == 200
        assert answer.text == PAGE

    def test_a_file_of_the_page_is_served_as_it_is(self, dist: Path) -> None:
        client = client_for(str(dist))

        assert client.get("/favicon.svg").text == "<svg/>"
        assert client.get("/assets/app.abc123.js").text == "console.log(1)"

    def test_the_hashed_files_may_be_kept_and_the_page_may_not(self, dist: Path) -> None:
        client = client_for(str(dist))

        assert client.get("/assets/app.abc123.js").headers["cache-control"] == LONG_CACHE
        assert client.get("/").headers["cache-control"] == NO_CACHE
        assert client.get("/tickets").headers["cache-control"] == NO_CACHE


class TestWhatIsNeverThePage:
    def test_an_api_address_that_does_not_exist_is_the_apis_own_404(self, dist: Path) -> None:
        answer = client_for(str(dist)).get("/api/no-such-route")

        assert answer.status_code == 404
        assert not answer.headers["content-type"].startswith("text/html")
        assert "CloudVision" not in answer.text

    def test_a_missing_file_is_a_404_and_not_the_page(self, dist: Path) -> None:
        client = client_for(str(dist))

        for missing in ("/assets/gone.js", "/style.css", "/logo.png"):
            assert client.get(missing).status_code == 404, missing

    def test_a_path_that_climbs_out_of_the_folder_is_not_served(self, dist: Path) -> None:
        secret = dist.parent / "secret.txt"
        secret.write_text("never", encoding="utf-8")

        answer = client_for(str(dist)).get("/..%2Fsecret.txt")

        assert "never" not in answer.text

    def test_a_write_to_the_page_is_refused(self, dist: Path) -> None:
        assert client_for(str(dist)).post("/").status_code in (404, 405)


class TestTheApiWinsOverThePage:
    def test_a_route_of_the_api_is_not_shadowed(self, dist: Path) -> None:
        # /api/health answers from the API (200 or 503 by the database), never with the page.
        answer = client_for(str(dist)).get("/api/health")

        assert answer.status_code in (200, 503)
        assert answer.headers["content-type"].startswith("application/json")
