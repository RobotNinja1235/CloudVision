"""How each kind of table is written by the general sync, and how its position is handed over.

The general sync reads every table the system reads, but a row of ``incident`` and a row of
``sys_journal_field`` are not the same kind of thing, and the hourly sync already has one correct
way to keep each. A *loader* is that way: it says what is asked for (the fields, the scope), where
a page of rows goes (the same code the hourly round writes with, so a row loaded is a row the
hourly sync would have kept), and how the hourly sync is given its position.

``mirror``    the four record tables, through the sync service's own page writer (the Change
              derivation, the observed transitions, the cross-source identities);
``feed``      the staged tables (``task_sla``, ``contract_sla``, ``kb_category``), into
              ``servicenow_feed_rows``, with the hourly plan's own row. The company's ``task_sla``
              is the exception (:class:`SlaResponseLoader`): its rows are judged in memory and one
              row per ticket is kept, with the same hourly hand-over;
``children``  the six related ``u_*`` tables of an activity, applied the way the hourly detection
              stream applies a changed row;
``files``     the files' metadata of the activities, through the files list's own writer;
``journal``   the Urgent tickets' journal, in memory: the first answer is kept, the entries are
              forgotten, exactly as the hourly read does.

**The hand-over is "set when absent".** The hourly sync's position of a table is placed at the
anchor (less the clock-skew allowance) - and only when the table has none. A table that already has
one is being read by the hourly sync, which covers everything after its own position; moving it
forward to the anchor would skip what changed in the gap and was not created in the window (an old
row edited yesterday). So a run on an empty database gives every table its position, and a run on a
database that is already running leaves the positions alone.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import func, select

from app.core.config import Settings
from app.models.common import SOURCE_SERVICENOW
from app.models.record_facts import IncidentSlaResponse
from app.models.servicenow_general_sync import (
    FAMILY_CHILDREN,
    FAMILY_FEED,
    FAMILY_FILES,
    FAMILY_JOURNAL,
    FAMILY_MIRROR,
)
from app.services.activity_children import delta, refresh, streams
from app.services.activity_children.mapping import (
    SOURCE_NAME as CHILDREN_SOURCE,
)
from app.services.activity_children.mapping import (
    SectionMapping,
    required_version,
)
from app.services.activity_coordination import metadata, related
from app.services.servicenow import registry
from app.services.servicenow.conversion import ServiceNowRecordConversionError, convert_record
from app.services.servicenow.datasets import display_value_mode, requested_fields
from app.services.servicenow.importer import (
    InitialServiceNowImporter,
    get_importable_source_columns,
)
from app.services.servicenow.sanitizer import sanitize_message
from app.services.servicenow.source_schema import ResolvedTable
from app.services.sync import feeds, sla_response, watermark
from app.services.sync.cursor import SyncCursor, source_value
from app.services.sync.first_response_plan import (
    REQUIRED_KEYS,
    SOURCE_KEY,
    CohortTicket,
    first_answers,
    result_row,
    select_cohort,
    upsert_results,
    validate_shape,
)
from app.services.sync.general_sync.context import GeneralContext
from app.services.sync.servicenow_sync import ServiceNowSyncService


@dataclass
class Written:
    """What one page became."""

    written: int = 0
    failed: int = 0
    #: A few of the reasons rows could not be written (never the rows).
    failures: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


class Loader(Protocol):
    """One table of the general sync."""

    table: str
    family: str
    #: False for a reference table: read whole, not only what was created in the window.
    windowed: bool
    #: Tables that must be loaded before this one is read: the journal's cohort is the tickets of
    #: the incident table, and reading it before they are all there would leave out the ones still
    #: to come.
    after: tuple[str, ...]

    def scope(self) -> str:
        """The condition every request of the table carries beside the window."""
        ...

    def fields(self) -> list[str]: ...

    def display_value(self) -> bool | str: ...

    def prepare(self, ctx: GeneralContext) -> str | None:
        """Get ready; a reason the table is not read (a skipped table), or None."""
        ...

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written: ...

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        """After the last page; what to say about the table."""
        ...

    def hand_over(self, ctx: GeneralContext) -> None:
        """Place the hourly sync's position (only where it has none)."""
        ...


def _with_keys(fields: Sequence[str]) -> list[str]:
    """The fields asked for, and always the two the position is taken from."""
    return list(dict.fromkeys([*fields, "sys_id", "sys_created_on"]))


def place_position(
    ctx: GeneralContext, table: str, *, source_name: str = SOURCE_SERVICENOW
) -> bool:
    """Give ``table`` the hourly sync's position at the hand-over, when it has none. True:
    placed."""
    with ctx.session_factory() as session:
        if watermark.get_watermark(session, source_table=table, source_name=source_name):
            session.commit()
            return False
        watermark.set_cursor(
            session,
            source_table=table,
            cursor=SyncCursor(updated_at=ctx.handover_at, sys_id=None),
            source_name=source_name,
        )
        session.commit()
    return True


# --- the four record tables -----------------------------------------------------------------------


class MirrorLoader:
    family = FAMILY_MIRROR
    windowed = True
    after: tuple[str, ...] = ()

    def __init__(
        self,
        resolved: ResolvedTable,
        service: ServiceNowSyncService,
        importer: InitialServiceNowImporter,
    ) -> None:
        self.table = resolved.internal_name
        self._resolved = resolved
        self._service = service
        self._importer = importer
        self._fields = _with_keys(
            requested_fields(self.table, list(get_importable_source_columns(self.table)))
        )

    def scope(self) -> str:
        return ""

    def fields(self) -> list[str]:
        return list(self._fields)

    def display_value(self) -> bool | str:
        return display_value_mode(self.table)

    def prepare(self, ctx: GeneralContext) -> str | None:
        return None

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        types = self._importer.column_types(self._resolved)
        good: list[dict[str, Any]] = []
        out = Written()
        for record in rows:
            try:
                convert_record(self.table, record, types)
            except (ServiceNowRecordConversionError, ValueError, TypeError) as exc:
                out.failed += 1
                if len(out.failures) < 10:
                    sys_id = str(source_value(record.get("sys_id")) or "?")
                    out.failures.append(f"{sys_id}: {sanitize_message(exc)[:160]}")
            else:
                good.append(record)
        if good:
            counts = self._service.load_page(self._resolved, good)
            out.written = counts.inserted + counts.updated + counts.unchanged
        return out

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        return {}

    def hand_over(self, ctx: GeneralContext) -> None:
        place_position(ctx, self.table)


# --- the staged tables ---------------------------------------------------------------------------


class FeedLoader:
    family = FAMILY_FEED
    after: tuple[str, ...] = ()

    def __init__(self, spec: feeds.FeedSpec) -> None:
        self._spec = spec
        self.table = spec.table
        # A dimension (a definition, a category) is read whole; an event is read by the window.
        self.windowed = spec.kind == feeds.KIND_EVENT

    def scope(self) -> str:
        return self._spec.condition

    def fields(self) -> list[str]:
        return _with_keys(self._spec.requested)

    def display_value(self) -> bool | str:
        return "false"

    def prepare(self, ctx: GeneralContext) -> str | None:
        return None

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        if self._spec.unexpected_of is not None:
            stray = self._spec.unexpected_of(list(rows))
            if stray:
                raise ValueError(
                    f"{self.table}: the answer holds rows of {len(stray)} definition(s) the "
                    "request did not ask for - the instance did not apply the condition; "
                    "nothing was written"
                )
        return self._store(ctx, rows)

    def _store(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        """Where the answer goes: the staging area (a feed with its own sink overrides this)."""
        staged = [feeds.staged_row(self._spec, record) for record in rows]
        with ctx.session_factory() as session, session.begin():
            feeds.upsert_staged(session, staged, run_id=ctx.audit_run_id(self.table))
        return Written(written=len(staged))

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        return {}

    def hand_over(self, ctx: GeneralContext) -> None:
        # A feed's position is where the first hourly round reads from: the hand-over. What it
        # *covers* begins where the first sync began reading: every row created since the window's
        # lower end is there, so a ticket opened in that window was looked at (a dimension is read
        # whole and has no such start). A baseline that exists is never moved (rows were read
        # against it).
        try:
            feeds.bootstrap(
                ctx.session_factory,
                self.table,
                since=ctx.handover_at,
                note=f"general sync run {ctx.run.id}",
                covered_from=ctx.run.window.lower if self.windowed else None,
            )
        except ValueError:
            return


class SlaResponseLoader(FeedLoader):
    """The first answer of each ticket, from ``task_sla``: a feed whose rows are not staged.

    The same request as the hourly plan's (the named definitions' completed rows), by the first
    sync's clock - ``sys_created_on`` over the window - and the same sink: every page is judged in
    memory and only the cycles that changed a ticket's first answer are written
    (:func:`app.services.sync.sla_response.apply_rows`). It comes after the incident table: the
    answers wait for their tickets in the readers, but a pass is easier to read when they are there.
    """

    after: tuple[str, ...] = ("incident",)

    def __init__(self) -> None:
        super().__init__(sla_response.response_spec())
        self._totals: Counter[str] = Counter()
        #: The demonstration's read also feeds the False Urgent card (sla_response.combined).
        self._combined = sla_response.combined()

    def _store(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        answers, staged = sla_response.routes(rows) if self._combined else (list(rows), [])
        with ctx.session_factory() as session, session.begin():
            counts = sla_response.apply_rows(session, answers)
            if staged:
                feeds.upsert_staged(
                    session,
                    [feeds.staged_row(self._spec, record) for record in staged],
                    run_id=ctx.audit_run_id(self.table),
                )
        # ``incidents`` counts the tickets of one page: summed over pages it would count a ticket
        # once for every page its rows were on, so the pass says how many answers it holds instead.
        self._totals.update({key: value for key, value in counts.items() if key != "incidents"})
        return Written(written=counts["stored"] + len(staged), detail=counts)

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        """What the pass made of the rows: the counters the hourly rounds also keep, and how many
        tickets hold an answer now."""
        with ctx.session_factory() as session:
            kept = session.execute(
                select(func.count()).select_from(IncidentSlaResponse)
            ).scalar_one()
            session.commit()
        return {**self._totals, "kept": int(kept)}


# --- the activity's related tables and files -----------------------------------------------------


class ChildSectionLoader:
    family = FAMILY_CHILDREN
    windowed = True
    after: tuple[str, ...] = ()

    def __init__(self, key: str, mapping: SectionMapping) -> None:
        self._key = key
        self._mapping = mapping
        self.table = mapping.table

    def scope(self) -> str:
        return ""

    def fields(self) -> list[str]:
        return _with_keys(delta.section_fields(self._mapping))

    def display_value(self) -> bool | str:
        return "all"

    def prepare(self, ctx: GeneralContext) -> str | None:
        return None

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        with ctx.session_factory() as session:
            applied = delta.apply_rows(session, self._mapping, self._key, rows, now=ctx.clock())
            session.commit()
        return Written(
            written=applied.inserted + applied.updated + applied.stale,
            detail={"orphans": applied.orphans, "activities": len(applied.activities)},
        )

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        return {}

    def hand_over(self, ctx: GeneralContext) -> None:
        # Given with the whole group: see :func:`hand_over_children`.
        return


class FilesLoader:
    """The files' metadata of the activities (the paperclip's and the file columns')."""

    family = FAMILY_FILES
    windowed = True
    after: tuple[str, ...] = ()
    table = "sys_attachment"

    def scope(self) -> str:
        change = metadata.CHANGE_TABLE
        return f"table_nameIN{change},{metadata.FIELD_ATTACHMENT_PREFIX}{change}"

    def fields(self) -> list[str]:
        return _with_keys(streams.ATTACHMENT_FIELDS)

    def display_value(self) -> bool | str:
        return "false"

    def prepare(self, ctx: GeneralContext) -> str | None:
        return None

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        activities = sorted(
            {activity for row in rows if (activity := related.identity(row.get("table_sys_id")))}
        )
        if not activities:
            return Written()
        settings = ctx.settings
        with ctx.session_factory() as session:
            changes = refresh.apply_file_listing(
                session,
                ids=activities,
                listing=rows,
                instance=ctx.client.host,
                now=ctx.clock(),
                states={},
                confirm_after=timedelta(minutes=settings.activity_children_removal_confirm_minutes),
                max_fraction=settings.activity_children_max_removal_fraction,
                outcome=refresh.RefreshOutcome(),
                moved_from=set(),
                emptied_is_suspect=False,
                # A page holds some of an activity's files, never a list to compare against: new and
                # changed files are applied, and none is read as gone.
                complete_ids=(),
            )
            session.commit()
        return Written(written=changes.added + changes.changed)

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        return {}

    def hand_over(self, ctx: GeneralContext) -> None:
        return


def hand_over_children(
    ctx: GeneralContext, mappings: Mapping[str, SectionMapping], tables: Sequence[str]
) -> dict[str, Any]:
    """Give the detection streams their positions and publish the activities the pass completed.

    Called once, when every table of the group (the related tables and the files) is loaded: an
    activity is published only when all of what hangs on it was read. Each stream gets its position
    where it has none, and the moment the streams started is said (an activity created after it has
    every related row in the hourly delta). Then every activity created in the window and not yet
    published is - its related rows and files were read up to the anchor, and what changed after it
    is the streams'.
    """
    placed = [table for table in tables if place_position(ctx, table, source_name=CHILDREN_SOURCE)]
    now = ctx.clock()
    with ctx.session_factory() as session:
        if placed:
            delta.remember_streams_started(session, ctx.handover_at, only_if_absent=True)
        published = delta.publish_new_activities(
            session,
            started_at=ctx.run.window.lower,
            now=now,
            mapping_version=required_version(mappings),
        )
        session.commit()
    return {"streams_placed": len(placed), "activities_published": published}


# --- the Urgent tickets' journal -----------------------------------------------------------------


class JournalLoader:
    """The journal of the window, read once, in memory: the first answer of each Urgent ticket."""

    family = FAMILY_JOURNAL
    windowed = True
    after: tuple[str, ...] = ("incident",)
    table = "sys_journal_field"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._source = registry.get_registry().source(SOURCE_KEY)
        self._remaining: dict[str, CohortTicket] = {}
        self._cohort_size = 0
        self._answered = 0
        self._left_out: dict[str, int] = {}
        self._excluded = frozenset(
            str(item).lower() for item in self._source.plan("exclude_authors", [])
        )

    def scope(self) -> str:
        return "^".join(str(part) for part in self._source.plan("scope", []))

    def fields(self) -> list[str]:
        return list(dict.fromkeys([*REQUIRED_KEYS, "sys_created_on"]))

    def display_value(self) -> bool | str:
        return "false"

    def prepare(self, ctx: GeneralContext) -> str | None:
        if not self._source.enabled:
            return "the first-response source is switched off in the registry"
        window = ctx.run.window
        with ctx.session_factory() as session:
            cohort, left_out = select_cohort(
                session,
                now=window.anchor,
                lookback_days=(window.anchor - window.lower).days + 1,
                limit=10**9,
                window_max=None,
            )
            session.commit()
        self._left_out = left_out
        self._remaining = {ticket.sys_id: ticket for ticket in cohort}
        self._cohort_size = len(cohort)
        if not cohort:
            return "no Urgent ticket of the window is owed a first response"
        return None

    def write(self, ctx: GeneralContext, rows: Sequence[dict[str, Any]]) -> Written:
        validate_shape(rows)
        answers = first_answers(
            list(self._remaining.values()), rows, excluded_authors=self._excluded
        )
        if answers:
            kept = [
                result_row(
                    ticket_id,
                    answer,
                    checked_at=ctx.run.window.anchor,
                    source=self._source,
                )
                for ticket_id, answer in answers.items()
            ]
            with ctx.session_factory() as session, session.begin():
                upsert_results(session, kept)
            for ticket_id in answers:
                self._remaining.pop(ticket_id, None)
            self._answered += len(answers)
        return Written(written=len(answers))

    def finalize(self, ctx: GeneralContext) -> dict[str, Any]:
        """Whoever is still without an answer was looked at, and nobody had answered."""
        unanswered = [
            result_row(ticket_id, None, checked_at=ctx.run.window.anchor, source=self._source)
            for ticket_id in sorted(self._remaining)
        ]
        with ctx.session_factory() as session, session.begin():
            upsert_results(session, unanswered)
        return {
            "cohort": self._cohort_size,
            "answered": self._answered,
            "unanswered": len(unanswered),
            **self._left_out,
        }

    def hand_over(self, ctx: GeneralContext) -> None:
        # Each ticket's own look (``checked_at``, the anchor) is its position: nothing to place.
        return


__all__ = [
    "ChildSectionLoader",
    "FeedLoader",
    "FilesLoader",
    "JournalLoader",
    "Loader",
    "MirrorLoader",
    "SlaResponseLoader",
    "Written",
    "hand_over_children",
    "place_position",
]
