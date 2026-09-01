"""`u_duration` as a real INTERVAL, and the analytics it enables.

The point of storing a glide_duration as `INTERVAL` rather than text is that
`SUM`, `AVG`, comparison and timestamp arithmetic become correct. These tests
exercise exactly those, against real PostgreSQL.

They were written against `u_duration`, which ChangeForge stopped
mirroring. The property they prove did not go away with it - it moved to
`u_duration`, the verified planned-duration source, where it now matters more:
`db_duration` is decoded from this column, and every planned-duration statistic
reads that.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from app.services.servicenow.conversion import parse_servicenow_duration

pytestmark = pytest.mark.integration

CHANGE_TABLE = "change_request"


def insert_change(
    db: Session,
    sys_id: str,
    *,
    duration: timedelta | None,
    start: datetime,
) -> None:
    db.execute(
        text(
            f"INSERT INTO {CHANGE_TABLE} "  # noqa: S608 - fixed identifier
            "(sys_id, sys_updated_on, number, start_date, u_duration) "
            "VALUES (:sid, :updated, :number, :start, :duration)"
        ),
        {
            "sid": sys_id,
            "updated": start,
            "number": f"CHG{sys_id[:6]}",
            "start": start,
            "duration": duration,
        },
    )


class TestColumnType:
    def test_u_duration_is_an_interval(self, schema_engine: Engine) -> None:
        """Text would give lexical ordering and break every aggregate."""
        columns = {
            c["name"]: str(c["type"]) for c in inspect(schema_engine).get_columns(CHANGE_TABLE)
        }

        assert "INTERVAL" in columns["u_duration"].upper()

    def test_glide_date_time_columns_are_timestamptz(self, db: Session) -> None:
        """Read the catalogue: a reflected type repr hides the timezone flag."""
        types = dict(
            db.execute(
                text(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_name = :table"
                ),
                {"table": CHANGE_TABLE},
            ).all()
        )

        for column in ("start_date", "end_date", "sys_updated_on", "work_start"):
            assert types[column] == "timestamp with time zone", column
        assert types["u_duration"] == "interval"

    def test_the_type_map_agrees_with_the_column(self) -> None:
        from sqlalchemy import Date, Interval

        from app.db.source_types import column_type

        assert isinstance(column_type("glide_duration"), Interval)
        assert isinstance(column_type("glide_date"), Date)

    def test_an_unknown_type_still_raises(self) -> None:
        from app.db.source_types import UnknownServiceNowType, column_type

        with pytest.raises(UnknownServiceNowType):
            column_type("glide_quantum")


class TestRoundTrip:
    def test_a_parsed_duration_persists_and_reads_back_exactly(self, db: Session) -> None:
        parsed = parse_servicenow_duration("1970-01-08 06:55:44")
        insert_change(db, "d" * 32, duration=parsed, start=datetime(2026, 1, 5, tzinfo=UTC))
        db.flush()

        stored = db.execute(
            text(f"SELECT u_duration FROM {CHANGE_TABLE} WHERE sys_id = :sid"),  # noqa: S608
            {"sid": "d" * 32},
        ).scalar_one()

        assert stored == timedelta(days=7, hours=6, minutes=55, seconds=44)
        assert stored == parsed

    def test_seconds_are_preserved_exactly(self, db: Session) -> None:
        insert_change(
            db,
            "e" * 32,
            duration=parse_servicenow_duration("1970-01-05 03:02:01"),
            start=datetime(2026, 1, 5, tzinfo=UTC),
        )
        db.flush()

        seconds = db.execute(
            text(
                f"SELECT EXTRACT(EPOCH FROM u_duration) FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE sys_id = :sid"
            ),
            {"sid": "e" * 32},
        ).scalar_one()

        assert float(seconds) == 356521.0

    def test_a_null_duration_stays_null(self, db: Session) -> None:
        """An unset duration is unknown, not zero."""
        insert_change(db, "f" * 32, duration=None, start=datetime(2026, 1, 5, tzinfo=UTC))
        db.flush()

        stored = db.execute(
            text(f"SELECT u_duration FROM {CHANGE_TABLE} WHERE sys_id = :sid"),  # noqa: S608
            {"sid": "f" * 32},
        ).scalar_one()

        assert stored is None


class TestAggregation:
    """The reason the column is an INTERVAL at all."""

    @pytest.fixture(autouse=True)
    def sample_rows(self, db: Session) -> None:
        # 2 hours and 4 hours in January, 6 hours in February.
        insert_change(
            db, "1" * 32, duration=timedelta(hours=2), start=datetime(2026, 1, 5, 9, tzinfo=UTC)
        )
        insert_change(
            db, "2" * 32, duration=timedelta(hours=4), start=datetime(2026, 1, 20, 9, tzinfo=UTC)
        )
        insert_change(
            db, "3" * 32, duration=timedelta(hours=6), start=datetime(2026, 2, 3, 9, tzinfo=UTC)
        )
        # Unknown duration: must be excluded from averages, not counted as 0.
        insert_change(db, "4" * 32, duration=None, start=datetime(2026, 1, 25, 9, tzinfo=UTC))
        db.flush()

    def test_avg_returns_an_interval(self, db: Session) -> None:
        average = db.execute(
            text(f"SELECT AVG(u_duration) FROM {CHANGE_TABLE}")  # noqa: S608
        ).scalar_one()

        assert average == timedelta(hours=4)

    def test_sum_returns_an_interval(self, db: Session) -> None:
        total = db.execute(
            text(f"SELECT SUM(u_duration) FROM {CHANGE_TABLE}")  # noqa: S608
        ).scalar_one()

        assert total == timedelta(hours=12)

    def test_a_null_duration_does_not_drag_the_average_to_zero(self, db: Session) -> None:
        """Text storage plus a coalesce-to-zero habit is how this goes wrong."""
        average = db.execute(
            text(f"SELECT AVG(u_duration) FROM {CHANGE_TABLE}")  # noqa: S608
        ).scalar_one()

        assert average == timedelta(hours=4), "3 rows averaging 4h, the NULL excluded"

    def test_extract_epoch_gives_chart_friendly_seconds(self, db: Session) -> None:
        seconds = db.execute(
            text(
                f"SELECT EXTRACT(EPOCH FROM AVG(u_duration)) FROM {CHANGE_TABLE}"  # noqa: S608
            )
        ).scalar_one()

        assert float(seconds) == 14400.0

    def test_average_duration_by_month(self, db: Session) -> None:
        rows = db.execute(
            text(
                "SELECT date_trunc('month', start_date) AS month, "
                "AVG(u_duration) AS avg_duration "
                f"FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE start_date >= :from_ts AND start_date < :to_ts "
                "AND u_duration IS NOT NULL "
                "GROUP BY 1 ORDER BY 1"
            ),
            {
                "from_ts": datetime(2026, 1, 1, tzinfo=UTC),
                "to_ts": datetime(2026, 3, 1, tzinfo=UTC),
            },
        ).all()

        assert [(r[0].month, r[1]) for r in rows] == [
            (1, timedelta(hours=3)),
            (2, timedelta(hours=6)),
        ]

    def test_chart_friendly_decimal_hours_by_month(self, db: Session) -> None:
        rows = db.execute(
            text(
                "SELECT date_trunc('month', start_date) AS month, "
                "EXTRACT(EPOCH FROM AVG(u_duration)) / 3600.0 AS avg_hours "
                f"FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE u_duration IS NOT NULL GROUP BY 1 ORDER BY 1"
            )
        ).all()

        assert [(r[0].month, float(r[1])) for r in rows] == [(1, 3.0), (2, 6.0)]

    def test_weekly_grouping_works_the_same_way(self, db: Session) -> None:
        rows = db.execute(
            text(
                "SELECT date_trunc('week', start_date) AS week, "
                "AVG(u_duration) "
                f"FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE u_duration IS NOT NULL GROUP BY 1 ORDER BY 1"
            )
        ).all()

        assert len(rows) == 3, "three distinct weeks carry a duration"

    def test_durations_compare_and_order_numerically(self, db: Session) -> None:
        """Text storage would order '10:00:00' before '2:00:00'."""
        longest = db.execute(
            text(
                f"SELECT u_duration FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE u_duration IS NOT NULL "
                "ORDER BY u_duration DESC LIMIT 1"
            )
        ).scalar_one()

        assert longest == timedelta(hours=6)

    def test_a_duration_can_be_added_to_a_timestamp(self, db: Session) -> None:
        finish = db.execute(
            text(
                f"SELECT start_date + u_duration FROM {CHANGE_TABLE} "  # noqa: S608
                "WHERE sys_id = :sid"
            ),
            {"sid": "1" * 32},
        ).scalar_one()

        assert finish == datetime(2026, 1, 5, 11, tzinfo=UTC)


class TestMigratedLegacyValues:
    def test_the_legacy_wire_form_converts_to_the_exact_interval(self, db: Session) -> None:
        """The conversion migration 0006 applies, expressed as SQL."""
        converted = db.execute(
            text("SELECT '1970-01-08 06:55:44'::timestamp - TIMESTAMP '1970-01-01 00:00:00'")
        ).scalar_one()

        assert converted == timedelta(days=7, hours=6, minutes=55, seconds=44)

    def test_it_matches_what_the_python_parser_produces(self, db: Session) -> None:
        """Migration and importer must agree, or history would be inconsistent."""
        for wire in ("1970-01-01 00:00:00", "1970-01-05 03:02:01", "1970-01-08 06:55:44"):
            sql_result = db.execute(
                text("SELECT CAST(:wire AS timestamp) - TIMESTAMP '1970-01-01 00:00:00'"),
                {"wire": wire},
            ).scalar_one()

            assert sql_result == parse_servicenow_duration(wire), wire
