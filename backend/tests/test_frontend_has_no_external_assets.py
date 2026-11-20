"""The page starts without the internet (X28, T84): nothing in it is fetched from another host.

A web font from a CDN, a script from unpkg, an image from a public host: each is a request the
closed network cannot answer, and the page would come up half-drawn or not at all. The only
addresses the frontend source may carry are XML namespaces (an SVG's ``xmlns``), which are names,
not downloads. This is a static check of what the page asks the browser to load; it does not start
a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

#: Hosts that appear as names (XML namespaces), never as something the browser downloads.
NAMES_NOT_DOWNLOADS = {"www.w3.org"}

SUFFIXES = {".ts", ".tsx", ".css", ".html", ".svg"}
URL = re.compile(r"https?://([A-Za-z0-9.-]+)")


def files() -> list[Path]:
    found = [FRONTEND / "index.html"]
    found += [
        path for path in (FRONTEND / "src").rglob("*") if path.is_file() and path.suffix in SUFFIXES
    ]
    return [path for path in found if path.is_file()]


def test_the_source_loads_nothing_from_another_host() -> None:
    assert files(), "the frontend source was not found"
    external: dict[str, set[str]] = {}
    for path in files():
        for host in URL.findall(path.read_text(encoding="utf-8", errors="replace")):
            if host in NAMES_NOT_DOWNLOADS or host in {"localhost", "127.0.0.1"}:
                continue
            external.setdefault(host, set()).add(path.relative_to(FRONTEND).as_posix())

    assert external == {}, f"the page would fetch from: {sorted(external)}"


def test_no_stylesheet_imports_a_font_or_sheet_from_a_url() -> None:
    offenders = [
        path.relative_to(FRONTEND).as_posix()
        for path in files()
        if path.suffix == ".css"
        and re.search(r"@import\s+url\(\s*['\"]?https?:", path.read_text(encoding="utf-8"))
    ]

    assert offenders == []
