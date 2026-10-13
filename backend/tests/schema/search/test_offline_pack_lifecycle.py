"""A real import-to-active-index edit/retirement cycle on the test database.

The pack is intentionally tiny and isolated from the operator's library. The
fake embedding backend proves publication and source freshness, not relevance.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.search import SearchChunk, SearchDocument
from app.services.knowledge.importer import import_pack
from app.services.knowledge.pack import read_pack
from app.services.search import repository
from app.services.search.knowledge_builders import (
    GENERAL_KNOWLEDGE_TABLE,
    SOURCE_GENERAL_KNOWLEDGE,
)
from tests.schema.search.conftest import builder, service

pytestmark = pytest.mark.integration

PACK_ID = "cloudvision-index-lifecycle-probe"
CHANGING_KEY = "probe/changing"
STABLE_KEY = "probe/stable"


def _pack(directory: Path, *, version: str, changing: str | None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "stable.md").write_text(
        "# Stable\n\nThe stable reference stays unchanged.\n", encoding="utf-8"
    )
    documents = [
        {
            "key": STABLE_KEY,
            "path": "stable.md",
            "title": "Stable",
            "technology": "Stable",
            "license": "CC0-1.0",
        }
    ]
    if changing is not None:
        (directory / "changing.md").write_text(changing, encoding="utf-8")
        documents.append(
            {
                "key": CHANGING_KEY,
                "path": "changing.md",
                "title": "Changing",
                "technology": "Changing",
                "license": "CC0-1.0",
            }
        )
    manifest: dict[str, object] = {
        "pack_id": PACK_ID,
        "pack_version": version,
        "prepared_at": "2026-10-12",
        "documents": documents,
    }
    if changing is None:
        manifest["retired"] = [CHANGING_KEY]
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _import(session_factory: sessionmaker[Session], directory: Path) -> None:
    with session_factory.begin() as session:
        import_pack(session, read_pack(directory))


def _indexed(
    session_factory: sessionmaker[Session], generation_id: int, key: str
) -> tuple[int, str, list[str]]:
    with session_factory() as session:
        row = session.execute(
            select(SearchDocument).where(
                SearchDocument.generation_id == generation_id,
                SearchDocument.source_kind == SOURCE_GENERAL_KNOWLEDGE,
                SearchDocument.source_table == GENERAL_KNOWLEDGE_TABLE,
                SearchDocument.source_identity == key,
            )
        ).scalar_one()
        chunks = (
            session.execute(
                select(SearchChunk.content)
                .where(SearchChunk.document_id == row.id)
                .order_by(SearchChunk.chunk_index)
            )
            .scalars()
            .all()
        )
        return row.id, row.status, chunks


def test_import_edit_retirement_reconciles_in_the_active_generation(
    session_factory: sessionmaker[Session], backend, tmp_path: Path
) -> None:
    """Old text stops answering; an unchanged page keeps its representation."""
    try:
        _import(
            session_factory,
            _pack(tmp_path / "v1", version="1", changing="# Changing\n\nOld unique fact.\n"),
        )
        build = builder(session_factory, backend).build()
        assert build.activated
        assert build.generation_id is not None
        generation_id = build.generation_id
        old_id, old_status, old_chunks = _indexed(session_factory, generation_id, CHANGING_KEY)
        stable_id, stable_status, _ = _indexed(session_factory, generation_id, STABLE_KEY)
        assert old_status == stable_status == repository.DOC_CURRENT
        assert any("Old unique fact" in chunk for chunk in old_chunks)

        _import(
            session_factory,
            _pack(tmp_path / "v2", version="2", changing="# Changing\n\nNew unique fact.\n"),
        )
        edited = service(session_factory, backend).reconcile()
        assert edited.generation_id == generation_id
        changed_id, changed_status, changed_chunks = _indexed(
            session_factory, generation_id, CHANGING_KEY
        )
        assert changed_id == old_id
        assert changed_status == repository.DOC_CURRENT
        assert any("New unique fact" in chunk for chunk in changed_chunks)
        assert all("Old unique fact" not in chunk for chunk in changed_chunks)
        assert _indexed(session_factory, generation_id, STABLE_KEY)[0] == stable_id

        _import(session_factory, _pack(tmp_path / "v3", version="3", changing=None))
        retired = service(session_factory, backend).reconcile()
        assert retired.generation_id == generation_id
        retired_id, retired_status, retired_chunks = _indexed(
            session_factory, generation_id, CHANGING_KEY
        )
        assert retired_id == old_id
        assert retired_status == repository.DOC_STALE
        assert retired_chunks == []
        assert _indexed(session_factory, generation_id, STABLE_KEY)[0] == stable_id

        no_op = service(session_factory, backend).reconcile()
        assert no_op.generation_id == generation_id
        assert no_op.counters.embedded == 0
    finally:
        with session_factory.begin() as session:
            session.execute(
                text(
                    "DELETE FROM knowledge_documents WHERE import_id IN "
                    "(SELECT id FROM knowledge_imports WHERE pack_id = :pack_id)"
                ),
                {"pack_id": PACK_ID},
            )
            session.execute(
                text("DELETE FROM knowledge_imports WHERE pack_id = :pack_id"),
                {"pack_id": PACK_ID},
            )
