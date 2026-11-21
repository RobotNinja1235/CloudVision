"""Time zones: one place, five meanings, and one hour in both systems (Z01-Z26).

Since 2026-11-02 the ServiceNow instance and the API account show Israel time - the zone this
application shows - so a person reads the same hour for the same instant in both. What the system
stores, compares, counts and keys on never depended on that: it is UTC, and the time written in the
address of a request is the only thing written in another zone's clock. The instance reads plain
text as UTC and a ``gs.dateGenerate`` expression in the account's zone, so the zone UTC sends the
first and any other zone sends the second (the suite itself runs on UTC, see ``conftest.py``; the
tests of the Israel form set the zone). These tests pin all of it.

The suspicion they started from (owner, 2026-10-19): a ``sys_updated_on`` window logged as
``>=2026-10-18 01:30:09`` and ``<=2026-10-19 15:06:11`` does not read like the clock on the wall.
It is not evidence of a bug - 15:06:11 UTC and 18:06:11 in Israel are one instant - and these tests
pin what is canonical (UTC), what is only a way to show an instant (viewer, instance, account
zones), and the single setting that decides what a literal means.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.paths import BACKEND_DIR, REPO_ROOT
from app.services.activity_coordination.metadata import FieldMeta
from app.services.activity_coordination.values import convert as convert_field
from app.services.servicenow import time_evidence, timebase
from app.services.servicenow.client import _attribution, query_shape
from app.services.servicenow.conversion import (
    SERVICENOW_DATETIME_FORMAT,
    format_servicenow_timestamp,
    parse_servicenow_datetime,
)
from app.services.servicenow.time_canary import (
    VERDICT_INCONCLUSIVE,
    VERDICT_NOT_UTC,
    VERDICT_UTC,
    Probe,
    build_query,
    judge,
)
from app.services.sync.cursor import SyncCursor, build_single_query
from app.services.sync.slots import slot_of
from app.services.sync.watermark import resolve_read_cursor

IL = ZoneInfo("Asia/Jerusalem")
NY = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")
INSTANT = datetime(2026, 10, 19, 15, 6, 11, tzinfo=UTC)


def zoned(text: str) -> str:
    """``2026-11-06 17:03:42`` as the expression the instance reads in the account's zone."""
    day, clock = text.split(" ")
    return f"javascript:gs.dateGenerate('{day}','{clock}')"


@pytest.fixture
def zones(monkeypatch: pytest.MonkeyPatch):
    """Set the zone settings for one test and restore the cached settings after it."""

    def apply(**values: str) -> None:
        for name, value in values.items():
            monkeypatch.setenv(name.upper(), value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


class TestUtcIsCanonical:
    def test_z01_the_default_literal_is_utc_whatever_zone_the_instant_carries(self) -> None:
        assert format_servicenow_timestamp(INSTANT) == "2026-10-19 15:06:11"
        assert format_servicenow_timestamp(INSTANT.astimezone(TOKYO)) == "2026-10-19 15:06:11"
        assert format_servicenow_timestamp(INSTANT.astimezone(IL)) == "2026-10-19 15:06:11"

    def test_z02_the_owners_window_is_one_instant_shown_as_one_clock(self) -> None:
        window = "sys_updated_on>=2026-10-18 01:30:09^sys_updated_on<=2026-10-19 15:06:11"

        trace = timebase.trace_of(window)

        assert trace is not None and len(trace) == 2
        upper = trace[1]
        assert upper["utc"] == "2026-10-19T15:06:11+00:00"
        assert upper["viewer"] == "2026-10-19T18:06:11+03:00"
        # The instance and the account show the same hour as the application: one clock, no offset
        # between the three places a person might read it.
        assert upper["instance"] == upper["viewer"] == upper["account"]
        assert INSTANT.astimezone(IL).hour == 18
        # 37 h 36 m, as the log shows - measured on the UTC instants, not on any zone's clock.
        lower = timebase.read_literal(trace[0]["literal"])
        assert timebase.read_literal(upper["literal"]) - lower == timedelta(
            hours=37, minutes=36, seconds=2
        )

    def test_z03_the_response_side_is_utc_and_never_consults_the_machine_zone(self) -> None:
        parsed = parse_servicenow_datetime("2026-10-19 15:06:11")

        assert parsed == INSTANT and parsed.utcoffset() == timedelta(0)

    def test_z04_the_literal_format_is_the_wire_format(self) -> None:
        assert timebase.LITERAL_FORMAT == SERVICENOW_DATETIME_FORMAT

    def test_z05_a_literal_round_trips(self) -> None:
        text = timebase.render_literal(INSTANT)

        assert timebase.read_literal(text) == INSTANT


class TestTheLiteralZoneIsTheOnlyThingThatChangesTheText:
    def test_z06_another_literal_zone_writes_that_clock_as_a_gs_date_generate_and_reads_it_back(
        self, zones
    ) -> None:
        zones(servicenow_query_literal_zone="Asia/Tokyo")

        text = format_servicenow_timestamp(INSTANT)

        assert text == "javascript:gs.dateGenerate('2026-10-20','00:06:11')"
        assert timebase.read_literal(text) == INSTANT

    def test_z07_changing_the_viewer_instance_or_account_zone_changes_no_query(self, zones) -> None:
        before = format_servicenow_timestamp(INSTANT)
        query_before = build_single_query(
            "sys_updated_on",
            SyncCursor(updated_at=INSTANT, sys_id="a" * 32),
            INSTANT + timedelta(hours=1),
        )

        zones(
            app_timezone="Pacific/Auckland",
            servicenow_timezone="Asia/Tokyo",
            servicenow_api_account_timezone="Europe/London",
        )

        assert format_servicenow_timestamp(INSTANT) == before
        assert (
            build_single_query(
                "sys_updated_on",
                SyncCursor(updated_at=INSTANT, sys_id="a" * 32),
                INSTANT + timedelta(hours=1),
            )
            == query_before
        )

    def test_z08_changing_a_display_zone_changes_no_slot(self, zones) -> None:
        anchor = datetime(2026, 10, 16, 15, 6, 11, tzinfo=UTC)
        before = slot_of(INSTANT, anchor, timedelta(hours=1))

        zones(app_timezone="Pacific/Auckland", servicenow_timezone="Asia/Tokyo")

        assert slot_of(INSTANT, anchor, timedelta(hours=1)) == before

    @pytest.mark.parametrize(
        ("zone", "first", "second", "local_text"),
        [
            # Israel's clocks go back at 02:00 summer time on 2026-10-25: 01:30 happens twice.
            (
                IL,
                datetime(2026, 10, 24, 22, 30, tzinfo=UTC),
                datetime(2026, 10, 24, 23, 30, tzinfo=UTC),
                "2026-10-25 01:30:00",
            ),
            # New York's go back on 2026-11-01.
            (
                NY,
                datetime(2026, 11, 1, 5, 30, tzinfo=UTC),
                datetime(2026, 11, 1, 6, 30, tzinfo=UTC),
                "2026-11-01 01:30:00",
            ),
        ],
    )
    def test_z09_an_hour_that_repeats_is_written_as_utc_text_and_cannot_be_read_as_a_wall_clock(
        self, zone: ZoneInfo, first: datetime, second: datetime, local_text: str
    ) -> None:
        for moment in (first, second):
            # The wall clock names two instants there; the UTC text names exactly one.
            assert timebase.render_literal(moment, zone) == moment.strftime(timebase.LITERAL_FORMAT)
            assert timebase.read_literal(timebase.render_literal(moment, zone)) == moment
        with pytest.raises(timebase.TimebaseError):
            timebase.read_literal(zoned(local_text), zone)

    @pytest.mark.parametrize(
        ("zone", "skipped", "valid", "valid_utc"),
        [
            # Israel's clocks jump 02:00 -> 03:00 on Friday 2026-03-27.
            ("Asia/Jerusalem", "2026-03-27 02:30:00", "2026-03-27 03:30:00", (2026, 3, 27, 0, 30)),
            # New York's jump 02:00 -> 03:00 on 2026-03-08.
            ("America/New_York", "2026-03-08 02:30:00", "2026-03-08 03:30:00", (2026, 3, 8, 7, 30)),
        ],
    )
    def test_z10_an_hour_that_is_skipped_is_refused_too(
        self, zone: str, skipped: str, valid: str, valid_utc: tuple[int, ...]
    ) -> None:
        with pytest.raises(timebase.TimebaseError):
            timebase.read_literal(zoned(skipped), ZoneInfo(zone))
        assert timebase.read_literal(zoned(valid), ZoneInfo(zone)) == datetime(
            *valid_utc, tzinfo=UTC
        )


class TestTheSettings:
    def test_z11_the_defaults_are_the_owners_and_both_systems_share_one_zone(self) -> None:
        settings = Settings(database_url="postgresql://u:p@localhost/db")

        assert settings.app_timezone == "Asia/Jerusalem"
        assert settings.servicenow_timezone == "Asia/Jerusalem"
        assert settings.servicenow_timezone == settings.app_timezone
        assert settings.servicenow_api_account_timezone == ""
        # The product's default is Israel's clock in the address; the suite itself runs on UTC
        # (conftest), so the default is read from the field and not from the environment.
        assert Settings.model_fields["servicenow_query_literal_zone"].default == "Asia/Jerusalem"
        zones = timebase.current_zones()
        assert zones.account == zones.instance  # empty account zone = the instance's

    @pytest.mark.parametrize(
        "name",
        ["SERVICENOW_TIMEZONE", "SERVICENOW_API_ACCOUNT_TIMEZONE", "SERVICENOW_QUERY_LITERAL_ZONE"],
    )
    @pytest.mark.parametrize("bad", ["Pacific Standard", "Mars/Olympus", "UTC+3"])
    def test_z12_an_unknown_zone_is_refused_without_being_echoed(
        self, monkeypatch: pytest.MonkeyPatch, name: str, bad: str
    ) -> None:
        monkeypatch.setenv(name, bad)
        get_settings.cache_clear()
        try:
            with pytest.raises(ValidationError) as caught:
                Settings(database_url="postgresql://u:p@localhost/db")
        finally:
            monkeypatch.undo()
            get_settings.cache_clear()

        assert bad not in str(caught.value).replace(name, "")
        assert "IANA" in str(caught.value)

    def test_z13_the_nightly_zone_follows_the_app_zone_not_a_constant(self) -> None:
        from app.services.activity_children.service import RECONCILE_ZONE

        assert RECONCILE_ZONE.key == get_settings().app_timezone

    def test_z14_the_example_environment_file_says_what_the_code_defaults_to(self) -> None:
        example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        listed = dict(
            re.findall(r"^#? ?(APP_TIMEZONE|SERVICENOW_\w*(?:TIMEZONE|ZONE))=(.*)$", example, re.M)
        )
        fields = Settings.model_fields

        assert listed == {
            "APP_TIMEZONE": fields["app_timezone"].default,
            "SERVICENOW_TIMEZONE": fields["servicenow_timezone"].default,
            "SERVICENOW_API_ACCOUNT_TIMEZONE": fields["servicenow_api_account_timezone"].default,
            "SERVICENOW_QUERY_LITERAL_ZONE": fields["servicenow_query_literal_zone"].default,
        }


class TestEveryRequestShowsItsWindow:
    def test_z15_the_log_fields_carry_the_trace_and_still_mask_the_values(self) -> None:
        query = (
            "sys_updated_on>=2026-10-18 01:30:09^sys_updated_on<=2026-10-19 15:06:11"
            "^sys_id=0123456789abcdef0123456789abcdef"
        )

        fields = _attribution({"sysparm_query": query, "sysparm_limit": 2000})

        assert fields["sn_time_trace"][1]["viewer"] == "2026-10-19T18:06:11+03:00"
        assert fields["sn_query_shape"] == "sys_updated_on>=<T>^sys_updated_on<=<T>^sys_id=<id>"
        assert "0123456789abcdef" not in str(fields["sn_time_trace"])
        assert query_shape(None) is None and timebase.trace_of(None) is None

    def test_a_window_that_starts_at_the_cursor_is_not_a_window_that_starts_now(self) -> None:
        """The 37 h 36 m: the last row read minus the overlap, never the clock."""
        newest_row = datetime(2026, 10, 18, 1, 35, 9, tzinfo=UTC)

        read_from = resolve_read_cursor(SyncCursor(updated_at=newest_row, sys_id="a" * 32), 300)

        assert read_from.updated_at == datetime(2026, 10, 18, 1, 30, 9, tzinfo=UTC)
        assert (INSTANT - read_from.updated_at) == timedelta(hours=37, minutes=36, seconds=2)


class TestOneHourInBothSystems:
    """What ServiceNow shows and what this application shows are the same hour, always."""

    def test_z16_the_clock_on_the_wall_is_the_same_in_every_place_it_is_shown(self) -> None:
        now = timebase.describe()["same_instant_now"]

        assert now["viewer"] == now["instance"] == now["api_account"]
        # ... and it is the offset of Israel at that instant from the UTC clock, nothing else.
        utc = datetime.fromisoformat(now["UTC"])
        shown = datetime.fromisoformat(now["viewer"])
        assert shown == utc  # the same instant
        assert shown.utcoffset() == utc.astimezone(IL).utcoffset()
        assert shown.utcoffset() in (timedelta(hours=2), timedelta(hours=3))

    @pytest.mark.parametrize(
        ("instant", "shown"),
        [
            # Summer time ends: 02:00 summer time becomes 01:00 winter time.
            (datetime(2026, 10, 24, 22, 59, 59, tzinfo=UTC), "2026-10-25T01:59:59+03:00"),
            (datetime(2026, 10, 24, 23, 0, 0, tzinfo=UTC), "2026-10-25T01:00:00+02:00"),
            # Summer time starts: 02:00 winter time becomes 03:00 summer time.
            (datetime(2027, 3, 25, 23, 59, 59, tzinfo=UTC), "2027-03-26T01:59:59+02:00"),
            (datetime(2027, 3, 26, 0, 0, 0, tzinfo=UTC), "2027-03-26T03:00:00+03:00"),
            # The day of this change itself.
            (datetime(2026, 11, 2, 11, 0, 0, tzinfo=UTC), "2026-11-02T13:00:00+02:00"),
        ],
    )
    def test_z17_the_israel_clock_changes_are_followed_by_the_database_of_zones(
        self, instant: datetime, shown: str
    ) -> None:
        assert timebase.show(instant, "Asia/Jerusalem") == shown

    def test_z18_every_instant_servicenow_shows_is_the_instant_this_application_shows(self) -> None:
        """Simulate the instance in Israel for four days around each clock change, every 37 min.

        For each instant the instance sends ``value`` (UTC) and ``display_value`` (its screen).
        The activity record's field conversion must keep the instant, and rendering that instant in
        the application's zone must give exactly what the instance's screen shows.
        """
        meta = FieldMeta(
            name="start_date", label="Start", internal_type="glide_date_time", reference=None
        )
        starts = [datetime(2026, 3, 25, tzinfo=UTC), datetime(2026, 10, 23, tzinfo=UTC)]
        compared = 0
        for start in starts:
            moment = start
            while moment < start + timedelta(days=4):
                raw = {
                    "value": moment.strftime(timebase.LITERAL_FORMAT),
                    "display_value": moment.astimezone(IL).strftime(timebase.LITERAL_FORMAT),
                }
                converted = convert_field(raw, meta)
                assert converted.value is not None
                kept = datetime.fromisoformat(converted.value.replace("Z", "+00:00"))
                assert kept == moment, raw
                assert kept.astimezone(IL).strftime(timebase.LITERAL_FORMAT) == raw["display_value"]
                assert parse_servicenow_datetime(raw["value"]) == moment
                compared += 1
                moment += timedelta(minutes=37)
        assert compared > 300

    def test_z19_an_instance_still_on_another_zone_is_caught_not_absorbed(self) -> None:
        """If the instance were set back to another zone, the check says so instead of shifting."""
        row = {
            "sys_updated_on": {
                "value": "2026-11-02 11:00:00",
                "display_value": "2026-11-02 20:00:00",
            }
        }

        evidence = time_evidence.check_display([row], "Asia/Jerusalem")

        assert evidence.agrees is False
        assert evidence.offsets == {9 * 3600}
        assert evidence.examples[0].expected == "2026-11-02 13:00:00"

    def test_z20_a_row_inside_its_window_proves_the_text_is_read_as_the_configured_zone(
        self,
    ) -> None:
        query = (
            "sys_updated_on>=2026-11-02 10:05:09^sys_updated_on<=2026-11-02 11:06:11^ORDERBYsys_id"
        )
        rows = [
            {"sys_updated_on": "2026-11-02 11:00:03"},
            {"sys_updated_on": "2026-11-02 10:05:09"},
        ]

        (window,) = time_evidence.check_window(query, rows)

        assert (window.inside, window.before, window.after) == (2, 0, 0)

    def test_z21_rows_before_the_window_prove_the_text_is_read_in_a_later_zone(self) -> None:
        """Written as UTC, read as Israel winter time: the window sits two hours early."""
        query = "sys_updated_on>=2026-11-02 10:05:09^sys_updated_on<=2026-11-02 11:06:11"
        rows = [
            {"sys_updated_on": "2026-11-02 08:30:00"},
            {"sys_updated_on": "2026-11-02 09:04:00"},
        ]

        (window,) = time_evidence.check_window(query, rows)

        assert (window.inside, window.before, window.after) == (0, 2, 0)

    def test_z22_the_window_check_follows_the_configured_literal_zone(self, zones) -> None:
        zones(servicenow_query_literal_zone="Asia/Jerusalem")
        # The same window, written as Israel winter time: 12:05:09 .. 13:06:11 is
        # 10:05:09 .. 11:06:11 UTC.
        query = (
            f"sys_updated_on>={zoned('2026-11-02 12:05:09')}"
            f"^sys_updated_on<={zoned('2026-11-02 13:06:11')}"
        )
        rows = [{"sys_updated_on": "2026-11-02 10:30:00"}]

        (window,) = time_evidence.check_window(query, rows)

        assert (window.inside, window.outside) == (1, 0)

    def test_z22b_plain_text_stays_utc_whatever_the_literal_zone_is(self, zones) -> None:
        zones(servicenow_query_literal_zone="Asia/Jerusalem")
        query = "sys_updated_on>=2026-11-02 10:05:09^sys_updated_on<=2026-11-02 11:06:11"
        rows = [{"sys_updated_on": "2026-11-02 10:30:00"}]

        (window,) = time_evidence.check_window(query, rows)

        assert (window.inside, window.outside) == (1, 0)

    def test_z23_a_union_query_and_another_tables_condition_do_not_confuse_the_check(self) -> None:
        query = (
            "request_item.sys_created_on>=2026-01-01 00:00:00^sys_updated_on>=2026-11-02 10:07:41"
            "^sys_updated_on<=2026-11-02 11:08:41^NQsys_updated_on>=2026-11-02 10:07:41"
            "^sys_updated_on<=2026-11-02 11:08:41"
        )
        rows = [{"sys_updated_on": "2026-11-02 11:00:00", "sys_created_on": "2026-02-02 08:00:00"}]

        windows = time_evidence.check_window(query, rows)

        assert [(w.field, w.inside, w.outside) for w in windows] == [("sys_updated_on", 1, 0)]

    def test_z24_the_example_answer_of_a_round_sums_up_in_one_statement(self) -> None:
        url = (
            "https://x.invalid/api/now/table/incident?sysparm_query=sys_updated_on%3E%3D"
            "2026-11-02+10%3A05%3A09%5Esys_updated_on%3C%3D2026-11-02+11%3A06%3A11&sysparm_limit=2000"
        )
        answer = (
            '{"result":[{"sys_id":{"value":"a","display_value":"a"},'
            '"sys_updated_on":{"value":"2026-11-02 11:00:03",'
            '"display_value":"2026-11-02 13:00:03"},'
            '"opened_at":{"value":"2026-10-20 07:00:00","display_value":"2026-10-20 10:00:00"}}]}'
        )

        summary = time_evidence.summarise(
            [("incident", url, answer)], account_zone="Asia/Jerusalem", literal_zone="UTC"
        )

        assert summary.tables == ["incident"]
        assert summary.display.agrees is True and summary.display.checked == 2
        # The two instants sit on both sides of the clock change of 2026-10-25: two offsets.
        assert summary.as_dict()["display"]["offsets"] == ["+02:00", "+03:00"]
        assert summary.literal_as_configured is True and summary.rows_inside == 1

    def test_z25_an_empty_answer_says_nothing_about_a_clock(self) -> None:
        summary = time_evidence.summarise(
            [("incident", "https://x.invalid/api/now/table/incident", '{"result":[]}')],
            account_zone="Asia/Jerusalem",
            literal_zone="UTC",
        )

        assert summary.tables == []
        assert summary.display.agrees is None and summary.literal_as_configured is None

    def test_z26_no_module_names_a_zone_other_than_utc_and_the_applications(self) -> None:
        """A zone written into the code is a place where an hour could be shifted by mistake."""
        allowed = {"UTC", "Asia/Jerusalem"}
        named = re.compile(
            r"""["']((?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific)/[A-Za-z_]+)["']"""
        )
        found: dict[str, set[str]] = {}
        for path in (BACKEND_DIR / "app").rglob("*.py"):
            for zone in named.findall(path.read_text(encoding="utf-8")):
                if zone not in allowed:
                    found.setdefault(str(path.relative_to(BACKEND_DIR)), set()).add(zone)

        assert found == {}


class TestTheCanary:
    # Both rows were edited in summer time (2026-10-17), when the instance shows Israel at UTC+3.
    SUBJECT = Probe("a" * 32, datetime(2026, 10, 17, 0, 47, 50, tzinfo=UTC))
    CONTROL = Probe("b" * 32, datetime(2026, 10, 17, 0, 47, 51, tzinfo=UTC))
    # This one was edited after the clocks went back (2026-10-31): UTC+2.
    RECENT = Probe("c" * 32, datetime(2026, 10, 31, 2, 43, 8, tzinfo=UTC))

    @staticmethod
    def row(sys_id: str, raw: str, shown: str) -> dict[str, object]:
        return {
            "sys_id": {"value": sys_id, "display_value": sys_id},
            "sys_updated_on": {"value": raw, "display_value": shown},
        }

    def test_the_question_is_one_second_wide_around_a_stored_instant_written_as_utc(self) -> None:
        query = build_query(self.SUBJECT, self.CONTROL)

        assert query == (
            f"sys_id={'a' * 32}^sys_updated_on>=2026-10-17 00:47:49"
            "^sys_updated_on<=2026-10-17 00:47:51"
            f"^NQsys_id={'b' * 32}"
        )

    def test_a_third_row_is_asked_for_in_the_same_read_when_the_mirror_has_one(self) -> None:
        query = build_query(self.SUBJECT, self.CONTROL, self.RECENT)

        assert query.endswith(f"^NQsys_id={'b' * 32}^NQsys_id={'c' * 32}")
        assert query.count("^NQ") == 2

    def test_both_rows_back_with_the_israel_account_is_utc_and_the_zone_matches(self) -> None:
        rows = [
            self.row("a" * 32, "2026-10-17 00:47:50", "2026-10-17 03:47:50"),
            self.row("b" * 32, "2026-10-17 00:47:51", "2026-10-17 03:47:51"),
        ]

        verdict = judge(rows, self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.verdict == VERDICT_UTC
        assert verdict.measured_account_offset_seconds == 3 * 3600
        assert verdict.account_zone_matches is True
        assert verdict.display_compared == 2 and verdict.display_disagreed == 0

    def test_a_winter_row_and_a_summer_row_each_match_their_own_offset(self) -> None:
        rows = [
            self.row("a" * 32, "2026-10-17 00:47:50", "2026-10-17 03:47:50"),
            self.row("b" * 32, "2026-10-17 00:47:51", "2026-10-17 03:47:51"),
            self.row("c" * 32, "2026-10-31 02:43:08", "2026-10-31 04:43:08"),
        ]

        verdict = judge(rows, self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.account_zone_matches is True
        assert verdict.display_compared == 3

    def test_a_fixed_offset_account_is_caught_by_the_row_on_the_other_side_of_a_clock_change(
        self,
    ) -> None:
        """A constant UTC+3 account agrees all summer and disagrees once winter time starts."""
        rows = [
            self.row("a" * 32, "2026-10-17 00:47:50", "2026-10-17 03:47:50"),
            self.row("b" * 32, "2026-10-17 00:47:51", "2026-10-17 03:47:51"),
            self.row("c" * 32, "2026-10-31 02:43:08", "2026-10-31 05:43:08"),
        ]

        verdict = judge(rows, self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.account_zone_matches is False
        assert verdict.display_disagreed == 1
        assert verdict.display_examples[0]["expected"] == "2026-10-31 04:43:08"

    def test_the_control_alone_means_the_literal_is_not_read_as_utc(self) -> None:
        rows = [self.row("b" * 32, "2026-10-17 00:47:51", "2026-10-17 03:47:51")]

        verdict = judge(rows, self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.verdict == VERDICT_NOT_UTC
        assert "once more" in verdict.reason

    def test_no_control_proves_nothing(self) -> None:
        verdict = judge([], self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.verdict == VERDICT_INCONCLUSIVE

    def test_an_account_zone_that_disagrees_with_the_measured_offset_is_reported(self) -> None:
        rows = [
            self.row("a" * 32, "2026-10-17 00:47:50", "2026-10-17 09:47:50"),
            self.row("b" * 32, "2026-10-17 00:47:51", "2026-10-17 09:47:51"),
        ]

        verdict = judge(rows, self.SUBJECT, self.CONTROL, account_zone="Asia/Jerusalem")

        assert verdict.verdict == VERDICT_UTC
        assert verdict.measured_account_offset_seconds == 9 * 3600
        assert verdict.account_zone_matches is False
