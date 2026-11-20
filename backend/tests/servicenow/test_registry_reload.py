"""A registry edit reaches a process when it starts, never in the middle of what it is doing.

The owner's matrix (U17): "the file changes while a run is in progress - only the next round gets
the new configuration". The registry is read once per process and kept, so a round that is running
cannot see an edit; the scheduler and the API pick it up when they are restarted. This pins both
halves: an edit does not change what a loaded process sees, and a fresh load does see it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.services.servicenow import registry

FIRST_LABEL = 'label_he = "מספר"'
EDITED_LABEL = 'label_he = "מספר (נערך)"'


@pytest.fixture
def copied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The live registry file copied aside and made the process's registry for one test."""
    target = tmp_path / "servicenow_schema.toml"
    target.write_bytes(Path(registry.REGISTRY_PATH).read_bytes())
    monkeypatch.setattr(registry, "REGISTRY_PATH", target)
    registry.clear_cache()
    try:
        yield target
    finally:
        monkeypatch.undo()
        registry.clear_cache()


def test_an_edit_is_not_seen_by_a_process_that_has_loaded_the_file(copied: Path) -> None:
    before = registry.get_registry()
    assert before.source("incident").field("number").label_he == "מספר"

    text = copied.read_text(encoding="utf-8")
    assert FIRST_LABEL in text
    copied.write_bytes(text.replace(FIRST_LABEL, EDITED_LABEL, 1).encode("utf-8"))

    # The process keeps what it loaded: a round in progress works from one consistent registry.
    assert registry.get_registry() is before
    assert registry.get_registry().source("incident").field("number").label_he == "מספר"


def test_a_fresh_load_sees_the_edit(copied: Path) -> None:
    before = registry.get_registry()
    text = copied.read_text(encoding="utf-8")
    copied.write_bytes(text.replace(FIRST_LABEL, EDITED_LABEL, 1).encode("utf-8"))

    registry.clear_cache()  # what starting the process again does
    after = registry.get_registry()

    assert after is not before
    assert after.source("incident").field("number").label_he == "מספר (נערך)"
