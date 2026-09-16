"""Uploading a replacement export through the API.

The endpoint replaces the one canonical export file, so the question every test
here asks is some form of *what happens to the export that is already there*. A
refused upload must leave it untouched, byte for byte: the
realistic accident is an operator choosing the wrong file, and a system that
truncated a year of history because somebody picked a PDF would be worse than
one with no upload button at all.

**The upload is two calls now, and that is the point.** `POST
/knowledge/whatsapp/validate` stages a candidate and reports what importing it
would do, changing nothing; `POST /knowledge/whatsapp/import?token=…` is the
operator's confirmation, and only it mutates anything. An independent review
found the single-call version importing on selection, and - worse - replacing
the canonical export *before* ingestion was attempted, so a file that parsed but
failed to import destroyed the previous known-good export while the error
message said nothing had changed.

Exercised through the real FastAPI app against real PostgreSQL, because the
things worth proving are the interaction of four layers - the streamed body, the
staging directory, the incremental ingestion, and the atomic promotion - and
none of them is visible from a unit test of any one of them.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import SessionFactoryDep  # noqa: F401 - imported for the override below
from app.api.routes import knowledge_sources as route
from app.core.config import Settings, get_settings
from app.db.session import get_db, get_session_factory
from app.main import create_app
from app.services.whatsapp import selector, sync_state, upload
from app.services.whatsapp.exceptions import WhatsAppIngestionError

pytestmark = pytest.mark.integration

VALIDATE = "/api/knowledge/whatsapp/validate"
CONFIRM = "/api/knowledge/whatsapp/import"

DAY_ONE = (
    "\n".join(
        [
            "13/08/2026, 09:00 - Alice: starting the upgrade",
            "13/08/2026, 09:05 - Dana Levi: מתחילים בשדרוג",
            "13/08/2026, 09:10 - Bob: CHG0012345 is now in Implement",
        ]
    )
    + "\n"
)

DAY_TWO = (
    DAY_ONE
    + "\n".join(
        [
            "13/08/2026, 10:00 - Alice: upgrade finished",
            "13/08/2026, 10:05 - Bob: closing CHG0012345",
        ]
    )
    + "\n"
)

#: F07 at the API boundary: the third message steps back in time.
BACKWARDS = (
    "\n".join(
        [
            "13/08/2026, 09:00 - Alice: one",
            "13/08/2026, 09:05 - Alice: two",
            "13/08/2026, 09:00 - Alice: three",
        ]
    )
    + "\n"
)


@pytest.fixture
def export_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "input-export"
    directory.mkdir()
    return directory


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def wipe() -> None:
        with maker() as session:
            session.execute(text("DELETE FROM message_record_links"))
            session.execute(text("DELETE FROM conversation_group_messages"))
            session.execute(text("DELETE FROM conversation_groups"))
            session.execute(text("DELETE FROM whatsapp_message_occurrences"))
            session.execute(text("DELETE FROM whatsapp_messages"))
            session.execute(text("DELETE FROM whatsapp_sync_state"))
            session.execute(text("DELETE FROM whatsapp_monitor_state"))
            session.execute(text("DELETE FROM whatsapp_ingest_batches"))
            session.execute(text("DELETE FROM source_imports WHERE source_name = 'whatsapp'"))
            session.commit()

    wipe()
    yield maker
    wipe()


@pytest.fixture
def client(
    factory: sessionmaker[Session], export_dir: Path, schema_engine: Engine
) -> Iterator[TestClient]:
    """The real app, pointed at a temporary export directory.

    The export directory is overridden rather than mocked out, so the atomic
    promotion and the containment rule are exercised on a real filesystem - just
    not on the repository's own `input-export/`.
    """

    def settings() -> Settings:
        return Settings(  # type: ignore[call-arg]
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
            frontend_origin="http://localhost:5173",
            whatsapp_export_dir=str(export_dir),
            whatsapp_export_date_order="DMY",
            whatsapp_export_timezone="Asia/Jerusalem",
        )

    app = create_app()
    app.dependency_overrides[get_settings] = settings
    app.dependency_overrides[get_session_factory] = lambda: factory

    def _session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    yield TestClient(app)
    app.dependency_overrides.clear()


def canonical(export_dir: Path) -> Path:
    return export_dir / selector.MONITORED_EXPORT_NAME


def staged(export_dir: Path, token: str) -> Path:
    return upload.candidate_path(export_dir, token)


def leftovers(export_dir: Path) -> list[Path]:
    """Part files. There must never be any after a request."""
    return sorted((export_dir / upload.STAGING_DIR_NAME).glob(".upload-*"))


def validate(client: TestClient, body: str):
    return client.post(VALIDATE, content=body.encode("utf-8"))


def confirm(client: TestClient, token: str):
    return client.post(CONFIRM, params={"token": token})


def full_upload(client: TestClient, body: str):
    """Both steps, as the browser performs them."""
    first = validate(client, body)
    assert first.status_code == 200, first.text
    return confirm(client, first.json()["token"])


class TestValidationChangesNothing:
    """F09: the operator sees what they are about to do, and nothing has happened."""

    def test_it_does_not_create_the_canonical_export(
        self, client: TestClient, export_dir: Path
    ) -> None:
        response = validate(client, DAY_ONE)

        assert response.status_code == 200
        assert not canonical(export_dir).exists()

    def test_it_does_not_replace_an_existing_canonical_export(
        self, client: TestClient, export_dir: Path
    ) -> None:
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        validate(client, DAY_TWO)

        assert canonical(export_dir).read_bytes() == before

    def test_it_imports_nothing(self, client: TestClient, factory) -> None:
        validate(client, DAY_ONE)

        with factory() as session:
            assert session.execute(text("SELECT count(*) FROM whatsapp_messages")).scalar_one() == 0

    def test_it_reports_what_would_be_added(self, client: TestClient) -> None:
        body = validate(client, DAY_ONE).json()

        assert body["valid"] is True
        assert body["messages_in_file"] == 3
        assert body["messages_new"] == 3
        assert body["token"]

    def test_a_successor_reports_only_the_new_messages(self, client: TestClient) -> None:
        full_upload(client, DAY_ONE)

        body = validate(client, DAY_TWO).json()

        assert body["messages_in_file"] == 5
        assert body["messages_new"] == 2

    def test_an_exact_repeat_reports_nothing_new(self, client: TestClient) -> None:
        full_upload(client, DAY_ONE)

        body = validate(client, DAY_ONE).json()

        assert body["messages_new"] == 0
        assert body["already_imported"] is True

    def test_it_stages_the_candidate_where_recovery_can_find_it(
        self, client: TestClient, export_dir: Path
    ) -> None:
        token = validate(client, DAY_ONE).json()["token"]

        assert staged(export_dir, token).is_file()
        assert upload.read_manifest(export_dir, token) is not None
        assert leftovers(export_dir) == []


class TestConcurrentStagingKeepsCandidatesApart:
    """F04: stage A, stage B, promote A - and A must promote A.

    The reproduction an independent review supplied. The previous scheme staged
    every candidate at one fixed path, so B's bytes replaced A's on disk and A's
    token - still perfectly valid - promoted B. Candidates are addressed by the
    digest of their own content now, so a token names exactly one immutable
    file and the question cannot arise.
    """

    def test_two_validations_do_not_overwrite_each_other(
        self, client: TestClient, export_dir: Path
    ) -> None:
        a = validate(client, DAY_ONE).json()
        b = validate(client, DAY_TWO).json()

        assert a["token"] != b["token"]
        assert upload.candidate_path(export_dir, a["token"]).is_file()
        assert upload.candidate_path(export_dir, b["token"]).is_file()
        assert sorted(upload.pending_candidates(export_dir)) == sorted([a["token"], b["token"]])

    def test_confirming_the_first_promotes_the_first(
        self, client: TestClient, export_dir: Path
    ) -> None:
        """The exact reproduction: stage A, stage B, promote A."""
        a = validate(client, DAY_ONE).json()
        validate(client, DAY_TWO)

        response = confirm(client, a["token"])

        assert response.status_code == 200, response.text
        assert canonical(export_dir).read_text(encoding="utf-8") == DAY_ONE
        assert canonical(export_dir).read_text(encoding="utf-8") != DAY_TWO

    def test_confirming_the_second_promotes_the_second(
        self, client: TestClient, export_dir: Path
    ) -> None:
        """The mirror image, so the first test cannot pass by accident."""
        validate(client, DAY_ONE)
        b = validate(client, DAY_TWO).json()

        assert confirm(client, b["token"]).status_code == 200
        assert canonical(export_dir).read_text(encoding="utf-8") == DAY_TWO

    def test_a_token_binds_to_its_own_bytes(self, client: TestClient, export_dir: Path) -> None:
        """The token *is* the digest, so the binding is not a convention."""
        a = validate(client, DAY_ONE).json()

        import hashlib

        assert a["token"] == hashlib.sha256(DAY_ONE.encode("utf-8")).hexdigest()

    def test_a_candidate_whose_bytes_changed_is_refused(
        self, client: TestClient, export_dir: Path
    ) -> None:
        """A promise about bytes that nobody checks is a hope."""
        a = validate(client, DAY_ONE).json()
        upload.candidate_path(export_dir, a["token"]).write_text("tampered\n", encoding="utf-8")

        response = confirm(client, a["token"])

        assert response.status_code == 409
        assert not canonical(export_dir).exists()

    def test_promoting_clears_the_other_candidates(
        self, client: TestClient, export_dir: Path
    ) -> None:
        """The decision has been made; the rest are moot."""
        a = validate(client, DAY_ONE).json()
        validate(client, DAY_TWO)

        confirm(client, a["token"])

        assert upload.pending_candidates(export_dir) == []


class TestConfirmationIsRequired:
    """F09: import must not happen on selection."""

    def test_confirming_without_validating_is_refused(self, client: TestClient) -> None:
        response = confirm(client, "whatever")

        assert response.status_code == 409
        assert "no longer staged" in response.json()["detail"].lower()
        assert "nothing was changed" in response.json()["detail"].lower()

    def test_a_token_that_does_not_match_the_candidate_is_refused(
        self, client: TestClient, export_dir: Path
    ) -> None:
        validate(client, DAY_ONE)

        response = confirm(client, "0" * 64)

        assert response.status_code == 409
        assert canonical(export_dir).exists() is False

    def test_confirmation_applies_the_candidate(self, client: TestClient, export_dir: Path) -> None:
        response = full_upload(client, DAY_ONE)

        assert response.status_code == 200
        body = response.json()
        assert body["accepted"] is True
        assert body["stage"] == "promoted"
        assert body["canonical_replaced"] is True
        assert canonical(export_dir).read_text(encoding="utf-8") == DAY_ONE


class TestTheWriterLockIsTakenOnce:
    """The upload must not wait for a lock it is already holding.

    The route holds the WhatsApp writer lock for the whole transition, and the
    importer inside it takes the same lock. That only works because the helper
    is re-entrant through a context variable: the inner acquire sees the flag
    and does nothing.

    It was taken through the *generic* try-lock helper for a while, which sets
    no such flag - so the importer asked PostgreSQL for a key its own request
    already held on a different pooled connection, waited the full
    `lock_timeout`, and every confirmed upload failed after two minutes. The
    tests below all timed out rather than failing quickly, which is exactly how
    a deadlock presents and exactly why this is pinned here now.
    """

    def test_a_confirmed_upload_does_not_block_on_itself(
        self, client: TestClient, export_dir: Path
    ) -> None:
        """Fails in seconds if the re-entrancy is broken, not in two minutes."""
        import time

        started = time.monotonic()
        response = full_upload(client, DAY_ONE)
        elapsed = time.monotonic() - started

        assert response.status_code == 200
        assert elapsed < 30, (
            f"the confirmed upload took {elapsed:.0f}s; the writer lock is being "
            "taken twice, so the request is waiting for itself"
        )

    def test_the_importer_sees_the_lock_as_already_held(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The mechanism, not just the symptom.

        Re-entrancy is invisible from outside - an inner acquire that does
        nothing looks the same as one that was never made - so this observes the
        context variable at the moment the importer runs.
        """
        from app.services.sync import locking

        seen: list[bool] = []
        original = route.WhatsAppExportImporter.import_export

        def observing(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            seen.append(locking.writer_lock_is_held())
            return original(self, *args, **kwargs)

        monkeypatch.setattr(route.WhatsAppExportImporter, "import_export", observing)

        assert full_upload(client, DAY_ONE).status_code == 200
        assert seen == [True], "the route must already hold the writer lock"

    def test_a_second_import_in_flight_is_reported_rather_than_queued(
        self, client: TestClient, export_dir: Path, schema_engine: Engine
    ) -> None:
        """A person is waiting, so "try again" beats two minutes of silence.

        The lock is taken on a raw connection rather than through the helper,
        which is the faithful simulation: another *process* holds it, so the
        context variable this request would consult knows nothing about it.
        """
        token = validate(client, DAY_ONE).json()["token"]

        with _another_session_holds_the_writer_lock(schema_engine) as held:
            assert held
            response = confirm(client, token)

        assert response.status_code == 409
        assert "another whatsapp import is in progress" in response.json()["detail"].lower()
        assert canonical(export_dir).exists() is False, "and nothing was changed"


@contextmanager
def _another_session_holds_the_writer_lock(engine: Engine) -> Iterator[bool]:
    """Hold the writer lock the way a second process would.

    Deliberately raw SQL on its own connection: going through
    `try_whatsapp_writer_lock` would set the context variable this test's
    request inherits, and the request would then treat the lock as its own.
    """
    from app.services.sync.locking import WHATSAPP_WRITER_LOCK_KEY

    connection = engine.connect()
    try:
        held = bool(
            connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": WHATSAPP_WRITER_LOCK_KEY}
            ).scalar()
        )
        connection.commit()
        try:
            yield held
        finally:
            if held:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": WHATSAPP_WRITER_LOCK_KEY}
                )
                connection.commit()
    finally:
        connection.close()


class TestTheCanonicalExportSurvivesEveryFailure:
    """F04's failure matrix, in order."""

    def test_a_validation_failure_leaves_it_untouched(
        self, client: TestClient, export_dir: Path
    ) -> None:
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        response = validate(client, "this is not a WhatsApp export\n")

        assert response.status_code == 400
        assert canonical(export_dir).read_bytes() == before
        assert leftovers(export_dir) == []

    def test_an_ingestion_failure_leaves_it_untouched(
        self, client: TestClient, export_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """B: the case that used to destroy the previous export.

        The old order replaced `_chat.txt` *before* importing, so a file that
        validated and then failed to ingest left the system with no good export
        and an error that claimed nothing had changed.
        """
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        class Exploding:
            def __init__(self, *args: object, **kwargs: object) -> None:
                pass

            def import_export(self, *args: object, **kwargs: object):
                raise WhatsAppIngestionError("ingestion failed on purpose")

        monkeypatch.setattr(route, "WhatsAppExportImporter", Exploding)

        first = validate(client, DAY_TWO)
        response = confirm(client, first.json()["token"])

        assert response.status_code == 500
        assert canonical(export_dir).read_bytes() == before
        assert "previous export is still in place" in response.json()["detail"]

    def test_a_grouping_failure_keeps_the_previous_projection_and_file(
        self, client: TestClient, export_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """C: ingested, not published - so nothing is promoted and nothing is lost."""
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        monkeypatch.setattr(route, "_reproject", lambda *a, **k: False)

        response = full_upload(client, DAY_TWO)

        assert response.status_code == 200
        body = response.json()
        assert body["projected"] is False
        assert body["stage"] == "ingested"
        assert body["canonical_replaced"] is False
        # The old export is still the live one, truthfully.
        assert canonical(export_dir).read_bytes() == before

    def test_a_promotion_failure_is_not_reported_as_success(
        self, client: TestClient, export_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """D: no false success, and the candidate is still there to retry."""
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        def refuse(*args: object, **kwargs: object):
            raise upload.UploadPathError("promotion refused on purpose")

        monkeypatch.setattr(route.upload, "promote", refuse)

        first = validate(client, DAY_TWO)
        response = confirm(client, first.json()["token"])

        assert response.status_code >= 400
        assert canonical(export_dir).read_bytes() == before

    def test_the_staged_candidate_survives_for_a_retry(
        self, client: TestClient, export_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """§9: a candidate that must survive recovery is retained under a durable name."""
        monkeypatch.setattr(route, "_reproject", lambda *a, **k: False)
        token = validate(client, DAY_ONE).json()["token"]
        confirm(client, token)

        assert staged(export_dir, token).is_file()
        manifest = upload.read_manifest(export_dir, token)
        assert manifest is not None
        assert manifest["sha256"] == token


class TestSemanticsAreNotOverwritten:
    """F06: the upload bypassed the drift protection and erased the evidence."""

    def test_a_drifted_interpretation_refuses_the_import(
        self, client: TestClient, export_dir: Path, factory
    ) -> None:
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        # Rewrite the recorded identity as if the rows had been produced under a
        # different timezone, which is the real operator mistake.
        with factory() as session:
            session.execute(
                text(
                    "UPDATE whatsapp_sync_state SET semantics = "
                    "replace(semantics, 'timezone=Asia/Jerusalem', 'timezone=UTC')"
                )
            )
            session.commit()

        first = validate(client, DAY_TWO)
        assert first.json()["semantics_drift"] is True
        assert "timezone" in first.json()["semantics_changed_fields"]

        response = confirm(client, first.json()["token"])

        assert response.status_code == 409
        assert canonical(export_dir).read_bytes() == before

    def test_the_recorded_interpretation_is_not_replaced_by_an_upload(
        self, client: TestClient, factory
    ) -> None:
        full_upload(client, DAY_ONE)
        with factory() as session:
            recorded = sync_state.current(session).semantics

        full_upload(client, DAY_TWO)

        with factory() as session:
            assert sync_state.current(session).semantics == recorded


class TestSourceOrderIsRefusedAtTheBoundary:
    """F07, where an operator actually meets it."""

    def test_a_backwards_export_is_refused_before_anything_changes(
        self, client: TestClient, export_dir: Path
    ) -> None:
        full_upload(client, DAY_ONE)
        before = canonical(export_dir).read_bytes()

        response = validate(client, BACKWARDS)

        assert response.status_code == 400
        assert "backwards" in response.json()["detail"].lower()
        assert canonical(export_dir).read_bytes() == before


class TestTheDestinationIsNotNegotiable:
    """F08: a computed path is still a filesystem object."""

    def test_the_canonical_path_must_be_inside_the_export_root(
        self, export_dir: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        target = export_dir / selector.MONITORED_EXPORT_NAME
        try:
            os.symlink(outside / "escaped.txt", target)
        except (OSError, NotImplementedError):
            pytest.skip("this account cannot create symlinks")

        with pytest.raises(upload.UploadPathError):
            upload.destination(export_dir)

    def test_the_staging_directory_must_be_inside_the_export_root(
        self, export_dir: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        try:
            os.symlink(outside, export_dir / upload.STAGING_DIR_NAME, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("this account cannot create symlinks")

        with pytest.raises(upload.UploadPathError):
            upload.staging_directory(export_dir)

    def test_the_client_cannot_name_a_destination(self, client: TestClient) -> None:
        """There is no filename parameter to traverse with."""
        schema = client.app.openapi()["paths"][VALIDATE]["post"]  # type: ignore[attr-defined]

        assert "requestBody" not in schema
        assert schema.get("parameters", []) == []


class TestASecondUploadIsIncremental:
    def test_only_the_new_messages_are_added(self, client: TestClient) -> None:
        full_upload(client, DAY_ONE)

        body = full_upload(client, DAY_TWO).json()

        assert body["messages_new"] == 2
        assert body["messages_skipped"] == 3

    def test_the_watermark_advances(self, client: TestClient, factory) -> None:
        full_upload(client, DAY_ONE)
        with factory() as session:
            first = sync_state.current(session).last_source_key

        full_upload(client, DAY_TWO)

        with factory() as session:
            assert sync_state.current(session).last_source_key > first

    def test_the_projection_is_published_before_the_response_returns(
        self, client: TestClient, factory
    ) -> None:
        """The page must be correct when the operator looks at it."""
        body = full_upload(client, DAY_ONE).json()

        assert body["projected"] is True
        with factory() as session:
            assert sync_state.current(session).has_projection is True


class TestRefusals:
    def test_an_empty_upload_is_refused(self, client: TestClient, export_dir: Path) -> None:
        response = client.post(VALIDATE, content=b"")

        assert response.status_code == 400
        assert not canonical(export_dir).exists()

    def test_a_file_with_no_messages_is_refused(self, client: TestClient) -> None:
        response = validate(client, "just some prose, no timestamps at all\n")

        assert response.status_code == 400
        assert "not a chat export" in response.json()["detail"]

    def test_an_oversized_upload_is_refused(
        self, client: TestClient, export_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(upload, "MAX_UPLOAD_BYTES", 128)

        response = client.post(VALIDATE, content=b"x" * 512)

        assert response.status_code == 400
        assert not canonical(export_dir).exists()
        assert leftovers(export_dir) == []

    def test_invalid_utf8_is_refused(self, client: TestClient, export_dir: Path) -> None:
        response = client.post(VALIDATE, content=b"\xff\xfe\x00not utf-8 at all")

        assert response.status_code == 400
        assert not canonical(export_dir).exists()
