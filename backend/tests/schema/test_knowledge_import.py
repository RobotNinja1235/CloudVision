"""Importing a pack: added, unchanged, superseded, retired - and never partly.

Against real PostgreSQL, because the rule that matters most is a partial unique
index: exactly one version of a canonical key is current, and that is enforced
by the database rather than by whichever writer ran last.

The four outcomes are the whole design. Re-importing an identical pack is
something operators do routinely - after a restore, on a second environment,
when they are not sure whether it took - and it must not manufacture a new
version of every document. A changed pack must supersede without destroying what
the old version said, because an answer the assistant gave last month cited
something and being able to read it is what makes provenance real.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.offline_knowledge import (
    KNOWLEDGE_IMPORT_FAILED,
    KNOWLEDGE_IMPORT_SUCCEEDED,
    KnowledgeDocument,
    KnowledgeImport,
)
from app.services.knowledge.importer import import_pack, record_failure
from app.services.knowledge.pack import read_pack

pytestmark = pytest.mark.integration


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clear() -> None:
        with maker() as session:
            session.execute(text("DELETE FROM knowledge_documents"))
            session.execute(text("DELETE FROM knowledge_imports"))
            session.commit()

    clear()
    yield maker
    clear()


def build_pack(
    directory: Path,
    *,
    bodies: dict[str, str] | None = None,
    entries: list[dict] | None = None,
    retired: list[str] | None = None,
    version: str = "1",
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    content = bodies or {"pg.md": "# PostgreSQL\n\nA relational database.\n"}
    for name, body in content.items():
        (directory / name).write_text(body, encoding="utf-8")

    manifest: dict = {
        "pack_id": "cloud-technologies",
        "pack_version": version,
        "prepared_at": "2026-09-09",
        "documents": entries
        or [
            {
                "key": "postgresql/overview",
                "path": "pg.md",
                "title": "PostgreSQL",
                "technology": "PostgreSQL",
                "license": "CC0-1.0",
            }
        ],
    }
    if retired:
        manifest["retired"] = retired
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def apply(factory: sessionmaker[Session], directory: Path):
    with factory() as session:
        outcome = import_pack(session, read_pack(directory))
        session.commit()
    return outcome


class TestAFirstImport:
    def test_every_document_is_added(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        outcome = apply(factory, build_pack(tmp_path / "pack"))

        assert outcome.added == 1
        assert outcome.superseded == 0
        assert outcome.retired == 0

    def test_the_document_is_current_at_version_one(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        apply(factory, build_pack(tmp_path / "pack"))

        with factory() as session:
            document = session.execute(select(KnowledgeDocument)).scalars().one()

        assert document.version == 1
        assert document.is_current is True
        assert document.superseded_at is None
        assert document.retired_at is None

    def test_provenance_is_stored(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        apply(factory, build_pack(tmp_path / "pack"))

        with factory() as session:
            document = session.execute(select(KnowledgeDocument)).scalars().one()

        assert document.license == "CC0-1.0"
        assert document.technology == "PostgreSQL"
        assert document.source_type == "general_knowledge"

    def test_the_import_is_recorded_as_succeeded(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        apply(factory, build_pack(tmp_path / "pack"))

        with factory() as session:
            record = session.execute(select(KnowledgeImport)).scalars().one()

        assert record.status == KNOWLEDGE_IMPORT_SUCCEEDED
        assert record.imported_at is not None
        assert record.documents_added == 1


class TestReimportIsIdempotent:
    def test_the_same_pack_changes_nothing(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        directory = build_pack(tmp_path / "pack")
        apply(factory, directory)

        second = apply(factory, directory)

        assert second.already_imported is True
        assert second.added == 0
        assert second.superseded == 0

    def test_no_second_version_is_written(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        """A history full of identical entries tells nobody anything."""
        directory = build_pack(tmp_path / "pack")
        apply(factory, directory)
        apply(factory, directory)

        with factory() as session:
            documents = session.execute(select(KnowledgeDocument)).scalars().all()

        assert len(documents) == 1

    def test_a_second_import_row_is_not_created(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        directory = build_pack(tmp_path / "pack")
        apply(factory, directory)
        apply(factory, directory)

        with factory() as session:
            assert len(session.execute(select(KnowledgeImport)).scalars().all()) == 1


class TestChangedContentSupersedes:
    def test_a_new_version_becomes_current(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        apply(factory, build_pack(tmp_path / "one"))
        outcome = apply(
            factory,
            build_pack(
                tmp_path / "two",
                bodies={"pg.md": "# PostgreSQL\n\nA relational database. Now with replicas.\n"},
                version="2",
            ),
        )

        assert outcome.superseded == 1

        with factory() as session:
            current = (
                session.execute(
                    select(KnowledgeDocument).where(KnowledgeDocument.is_current.is_(True))
                )
                .scalars()
                .one()
            )

        assert current.version == 2
        assert "replicas" in current.body

    def test_the_old_version_is_kept(self, factory: sessionmaker[Session], tmp_path: Path) -> None:
        """What the assistant cited last month must stay readable."""
        apply(factory, build_pack(tmp_path / "one"))
        apply(
            factory,
            build_pack(
                tmp_path / "two",
                bodies={"pg.md": "# PostgreSQL\n\nEdited.\n"},
                version="2",
            ),
        )

        with factory() as session:
            versions = (
                session.execute(select(KnowledgeDocument).order_by(KnowledgeDocument.version))
                .scalars()
                .all()
            )

        assert [item.version for item in versions] == [1, 2]
        assert versions[0].is_current is False
        assert versions[0].superseded_at is not None
        assert "relational database" in versions[0].body

    def test_only_one_version_can_be_current(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        """The partial unique index, exercised directly.

        Application code maintains this today; the database is what guarantees
        it when some future writer forgets.
        """
        apply(factory, build_pack(tmp_path / "pack"))

        with factory() as session, pytest.raises(IntegrityError):
            existing = session.execute(select(KnowledgeDocument)).scalars().one()
            session.add(
                KnowledgeDocument(
                    canonical_key=existing.canonical_key,
                    version=99,
                    title="Rival",
                    body="Another current version",
                    content_hash="f" * 64,
                    is_current=True,
                    import_id=existing.import_id,
                )
            )
            session.commit()

    def test_an_unchanged_document_in_a_changed_pack_is_left_alone(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        entries = [
            {"key": "a", "path": "a.md", "license": "CC0-1.0"},
            {"key": "b", "path": "b.md", "license": "CC0-1.0"},
        ]
        apply(
            factory,
            build_pack(
                tmp_path / "one",
                bodies={"a.md": "# A\n\nOne.\n", "b.md": "# B\n\nTwo.\n"},
                entries=entries,
            ),
        )

        outcome = apply(
            factory,
            build_pack(
                tmp_path / "two",
                bodies={"a.md": "# A\n\nOne.\n", "b.md": "# B\n\nTwo, revised.\n"},
                entries=entries,
                version="2",
            ),
        )

        assert outcome.superseded == 1
        assert outcome.unchanged == 1


class TestRetirementIsExplicit:
    def test_a_retired_key_has_no_current_version(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        apply(factory, build_pack(tmp_path / "one"))

        outcome = apply(
            factory,
            build_pack(
                tmp_path / "two",
                bodies={"other.md": "# Other\n\nSomething else.\n"},
                entries=[{"key": "other", "path": "other.md", "license": "CC0-1.0"}],
                retired=["postgresql/overview"],
                version="2",
            ),
        )

        assert outcome.retired == 1

        with factory() as session:
            retired = (
                session.execute(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.canonical_key == "postgresql/overview"
                    )
                )
                .scalars()
                .one()
            )

        assert retired.is_current is False
        assert retired.retired_at is not None

    def test_absence_from_a_manifest_is_not_retirement(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        """Packs get split, renamed and rebuilt.

        Treating absence as withdrawal would empty a library because somebody
        reorganised a folder.
        """
        apply(factory, build_pack(tmp_path / "one"))

        apply(
            factory,
            build_pack(
                tmp_path / "two",
                bodies={"other.md": "# Other\n\nSomething else.\n"},
                entries=[{"key": "other", "path": "other.md", "license": "CC0-1.0"}],
                version="2",
            ),
        )

        with factory() as session:
            survivor = (
                session.execute(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.canonical_key == "postgresql/overview"
                    )
                )
                .scalars()
                .one()
            )

        assert survivor.is_current is True
        assert survivor.retired_at is None

    def test_retiring_something_absent_is_not_an_error(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        outcome = apply(
            factory,
            build_pack(tmp_path / "pack", retired=["never/existed"]),
        )

        assert outcome.retired == 0
        assert outcome.added == 1


class TestFailureLeavesNothingBehind:
    def test_a_rolled_back_import_writes_no_document(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        """The job owns the transaction, so a failure discards the whole pack."""
        directory = build_pack(tmp_path / "pack")

        with factory() as session:
            import_pack(session, read_pack(directory))
            session.rollback()

        with factory() as session:
            assert session.execute(select(KnowledgeDocument)).scalars().all() == []
            assert session.execute(select(KnowledgeImport)).scalars().all() == []

    def test_a_failure_is_recorded_so_the_absence_is_explained(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            record_failure(session, "cloud-technologies", "2026.09", "manifest.json is not JSON")
            session.commit()

        with factory() as session:
            record = session.execute(select(KnowledgeImport)).scalars().one()

        assert record.status == KNOWLEDGE_IMPORT_FAILED
        assert "manifest" in (record.error_summary or "")

    def test_a_failed_import_is_not_treated_as_already_imported(
        self, factory: sessionmaker[Session], tmp_path: Path
    ) -> None:
        """Only a success counts as "this pack is already in"."""
        with factory() as session:
            record_failure(session, "cloud-technologies", "1", "broken")
            session.commit()

        outcome = apply(factory, build_pack(tmp_path / "pack"))

        assert outcome.already_imported is False
        assert outcome.added == 1
