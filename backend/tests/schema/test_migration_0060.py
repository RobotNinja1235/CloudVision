"""Migration 0060 swaps the vocabulary of a problem's nature: twelve areas become seven causes.

The vocabulary lives in code; the database holds only the CHECK constraint that refuses a label
outside it and the rows made under the old list. The migration deletes the rows of the old list (an
area is not a cause: they are asked again), the remembered decisions of the nature, and swaps the
constraint. The downgrade puts the old constraint back. The database is at head again whether the
test passes or fails.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

PREVIOUS = "0059_sla_responses"


@pytest.fixture
def alembic_config(schema_engine: Engine) -> Config:
    database = schema_engine.url.database or ""
    if "test" not in database.lower():
        raise RuntimeError(f"refusing to run migrations against {database!r}")
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["target_url"] = schema_engine.url.render_as_string(hide_password=False)
    return config


@pytest.fixture(autouse=True)
def clean(schema_engine: Engine) -> Iterator[None]:
    def wipe() -> None:
        with schema_engine.begin() as connection:
            connection.execute(text("DELETE FROM record_classifications"))
            connection.execute(text("DELETE FROM classification_decisions"))

    wipe()
    yield
    wipe()


def classification(connection: Any, label: str, *, seed: str = "p") -> None:
    connection.execute(
        text(
            "INSERT INTO record_classifications (source_table, source_sys_id, task, label, status, "
            "confidence, input_fingerprint, classifier_version, source_updated_at, classified_at) "
            "VALUES ('problem', :id, 'problem_nature', :label, 'accepted', 0.9, :fp, 'pn-test', "
            "now(), now())"
        ),
        {"id": (seed * 32)[:32], "label": label, "fp": "f" * 64},
    )


class TestTheNewVocabulary:
    def test_a_cause_is_accepted_and_an_old_area_is_refused(self, schema_engine: Engine) -> None:
        with schema_engine.begin() as connection:
            classification(connection, "infrastructure")

        with pytest.raises(IntegrityError), schema_engine.begin() as connection:
            classification(connection, "network", seed="q")

    def test_the_vocabulary_in_code_is_the_one_the_constraint_allows(
        self, schema_engine: Engine
    ) -> None:
        from app.models.record_taxonomy import PROBLEM_NATURES

        for index, label in enumerate(PROBLEM_NATURES):
            with schema_engine.begin() as connection:
                classification(connection, label.key, seed=f"{index:x}")


class TestTheSwap:
    @pytest.fixture
    def before(self, schema_engine: Engine, alembic_config: Any) -> Iterator[None]:
        command.downgrade(alembic_config, PREVIOUS)
        try:
            yield
        finally:
            command.upgrade(alembic_config, "head")

    def test_the_downgrade_restores_the_twelve_areas_and_forgets_the_rows_of_the_causes(
        self, schema_engine: Engine, alembic_config: Any
    ) -> None:
        with schema_engine.begin() as connection:
            classification(connection, "software")
        command.downgrade(alembic_config, PREVIOUS)
        try:
            with schema_engine.begin() as connection:
                assert (
                    connection.execute(
                        text("SELECT count(*) FROM record_classifications")
                    ).scalar_one()
                    == 0
                )
                classification(connection, "network")
            with pytest.raises(IntegrityError), schema_engine.begin() as connection:
                classification(connection, "software", seed="q")
        finally:
            command.upgrade(alembic_config, "head")

    def test_the_upgrade_deletes_the_rows_and_the_decisions_of_the_old_list(
        self, schema_engine: Engine, alembic_config: Any, before: None
    ) -> None:
        with schema_engine.begin() as connection:
            classification(connection, "network")
            connection.execute(
                text(
                    "INSERT INTO classification_decisions (task, content_key, label, origin) "
                    "VALUES ('problem_nature', 'k1', 'network', 'model'), "
                    "('change_type', 'k2', 'שדרוג', 'model')"
                )
            )

        command.upgrade(alembic_config, "head")

        with schema_engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM record_classifications")).scalar_one()
                == 0
            )
            tasks = set(
                connection.execute(text("SELECT task FROM classification_decisions")).scalars()
            )
        # The activity types' decisions are not the problem nature's, and stay.
        assert tasks == {"change_type"}
