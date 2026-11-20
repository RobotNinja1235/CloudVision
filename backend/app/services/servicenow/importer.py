"""One-time historical ServiceNow import.

Read-only toward ServiceNow, idempotent toward PostgreSQL, and recoverable
after a partial failure.

The shape of the run:

.. code-block:: text

    parent sync_run (initial_import)
      └─ child sync_run per source table
           └─ page: GET → convert → upsert mirror
                           → upsert source_records
                           → commit

Each page commits on its own. An hours-long transaction would be a worse
failure mode than a rerun: committed pages stay valid, the failed table is
recorded as failed, and rerunning re-upserts the same rows harmlessly.

Nothing here computes a derived value. Actual timing, durations and
classification belong to Phases 06 and 07; the importer writes source facts
and provenance only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Table
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.db.base import Base
from app.db.upsert import EMPTY_COUNTS, UpsertCounts, upsert_rows
from app.models import CHANGE_DERIVED_COLUMNS
from app.models.common import SOURCE_SERVICENOW
from app.models.servicenow import SERVICE_TABLE
from app.models.sync import SourceRecord
from app.services.company_knowledge import publication
from app.services.servicenow import registry
from app.services.servicenow.client import ServiceNowClient
from app.services.servicenow.conversion import (
    ServiceNowRecordConversionError,
    convert_record,
    # Re-exported: this module has rendered query boundaries since Phase 04 and
    # is where callers and tests still import it from. It is defined next to
    # the parser it mirrors.
    format_servicenow_timestamp,
)
from app.services.servicenow.datasets import (
    VIRTUAL_COLUMN_TYPES,
    display_value_fields,
    display_value_mode,
    requested_fields,
    upsert_batches,
)
from app.services.servicenow.exceptions import (
    ServiceNowError,
    ServiceNowSchemaMismatchError,
)
from app.services.servicenow.models import LogicalDataset
from app.services.servicenow.source_schema import ResolvedServiceNowSchema, ResolvedTable
from app.services.source_publication import join_source_publication
from app.services.sync import audit, watermark

logger = get_logger(__name__)

#: Deterministic order. No cross-table dependency exists, but a stable order
#: makes a partial failure reproducible.
IMPORT_ORDER: tuple[LogicalDataset, ...] = (
    # Reference data first. The four event tables reference both services and
    # assignment groups, and while no foreign key expresses either, loading what
    # things *are* before what happened to them makes a partial failure read the
    # right way round.
    LogicalDataset.SERVICES,
    LogicalDataset.USER_GROUPS,
    LogicalDataset.PROBLEMS,
    LogicalDataset.CHANGES,
    LogicalDataset.INCIDENTS,
    LogicalDataset.REQUEST_ITEMS,
)

#: Present on every record; their absence means the source schema moved.
REQUIRED_RESPONSE_FIELDS = ("sys_id", "sys_updated_on")


class InitialImportError(RuntimeError):
    """Base class for import failures."""


class InitialImportAlreadyCompletedError(InitialImportError):
    """A successful initial import already exists and rerun was not allowed."""


class InitialImportPreflightError(InitialImportError):
    """A precondition failed before any ServiceNow request was made."""


@dataclass(frozen=True)
class ImportWindow:
    """The frozen historical boundary of one import run."""

    from_timestamp: datetime
    to_timestamp: datetime

    def as_metadata(self) -> dict[str, str]:
        return {
            "import_from": self.from_timestamp.isoformat(),
            "import_to": self.to_timestamp.isoformat(),
        }


@dataclass
class TableImportResult:
    dataset: LogicalDataset
    internal_table: str
    date_field: str
    query: str
    status: str = audit.STATUS_RUNNING
    counts: UpsertCounts = EMPTY_COUNTS
    pages: int = 0
    run_id: int | None = None
    watermark: datetime | None = None
    error: str | None = None


@dataclass
class ImportRunResult:
    window: ImportWindow
    page_size: int
    dry_run: bool
    parent_run_id: int | None = None
    status: str = audit.STATUS_RUNNING
    tables: list[TableImportResult] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.status == audit.STATUS_SUCCEEDED


def subtract_years(moment: datetime, years: int) -> datetime:
    """Calendar-aware subtraction.

    A year is not always 365 days. 29 February has no counterpart in a
    non-leap year, so it clamps to 28 February - the same convention every
    calendar library uses.
    """
    try:
        return moment.replace(year=moment.year - years)
    except ValueError:
        return moment.replace(year=moment.year - years, day=28)


def resolve_initial_import_window(now: datetime, years: int = 1) -> ImportWindow:
    """Resolve the historical window from a timezone-aware ``now``.

    This is an *ingestion* boundary - which source rows get mirrored - not a
    business or dashboard date filter. Dashboards filter the mirrored data
    separately.
    """
    if now.tzinfo is None:
        raise ValueError("import window requires a timezone-aware 'now'")
    if years < 1:
        raise ValueError("import window must span at least one year")
    return ImportWindow(from_timestamp=subtract_years(now, years), to_timestamp=now)


def build_initial_import_query(
    date_field: str,
    window: ImportWindow,
    *,
    windowed: bool = True,
) -> str:
    """Build the stably ordered historical query, bounded unless told otherwise.

    ``>=`` and ``<=`` are both inclusive - verified on the instance. The
    ordering is what makes offset pagination safe: without it ServiceNow may
    return rows in an order that shifts between pages, silently skipping or
    repeating records.

    ``windowed=False`` drops the two date bounds and keeps the ordering, which
    is what reference data needs: the whole table is the baseline, because a
    row nobody has edited for five years is still the current answer rather than
    old news. See :data:`~app.services.servicenow.source_schema.UNWINDOWED_DATASETS`
    for which datasets that applies to and why. The ordering is retained in both
    modes - it is what makes pagination safe, and it is not part of the bound.
    """
    order = f"ORDERBY{date_field}^ORDERBYsys_id"
    if not windowed:
        return order
    return (
        f"{date_field}>={format_servicenow_timestamp(window.from_timestamp)}"
        f"^{date_field}<={format_servicenow_timestamp(window.to_timestamp)}"
        f"^{order}"
    )


def get_importable_source_columns(table_name: str) -> dict[str, Any]:
    """Mirror columns the importer is allowed to write.

    Derived columns are excluded here rather than in the upsert, so a new
    ``*_db`` column added later is automatically protected without touching
    the importer.
    """
    table: Table = Base.metadata.tables[table_name]
    # `attributes` is the registry's open-ended column, filled by `convert_record` from the same
    # response; it is not a typed source field. A column the registry no longer asks for
    # (`fetch = false`) is neither requested nor overwritten: its old value stays where it was.
    not_written = (
        set(CHANGE_DERIVED_COLUMNS) | {"attributes"} | registry.excluded_columns(table_name)
    )
    return {name: column for name, column in table.columns.items() if name not in not_written}


class InitialServiceNowImporter:
    """Imports the historical baseline for the configured source tables."""

    def __init__(
        self,
        client: ServiceNowClient,
        session_factory: sessionmaker[Session],
        schema: ResolvedServiceNowSchema,
        *,
        page_size: int = 500,
        refresh_existing: bool = False,
        page_writer: Callable[[ResolvedTable, Sequence[dict[str, Any]]], Any] | None = None,
    ) -> None:
        #: Where the first load's pages are written. Default: the import's own write. The bootstrap
        #: passes the sync service's :meth:`load_page`, so a loaded row is projected like a
        #: delta row.
        self._page_writer = page_writer
        self._client = client
        self._session_factory = session_factory
        self._schema = schema
        self._page_size = page_size
        #: Also rewrite rows the source has not changed since they were stored. For after a
        #: column is added to the mirror: those rows have no value for it, and their source
        #: version has not moved, so the ordinary "only if newer" rule would leave them empty.
        self._refresh_existing = refresh_existing

    # -- preflight ---------------------------------------------------------

    def preflight(self, *, datasets: Sequence[LogicalDataset], allow_rerun: bool) -> None:
        """Validate everything cheap before the first ServiceNow request."""
        problems: list[str] = []

        for dataset in datasets:
            try:
                resolved = self._schema.table(dataset)
            except Exception as exc:  # noqa: BLE001 - reported, not swallowed
                problems.append(f"{dataset.value}: {exc}")
                continue
            if resolved.internal_name not in Base.metadata.tables:
                problems.append(
                    f"{dataset.value}: mirror table {resolved.internal_name!r} is not in the "
                    "database model. Run `alembic upgrade head`."
                )
            for required in REQUIRED_RESPONSE_FIELDS:
                if required not in resolved.fields:
                    problems.append(f"{dataset.value}: required field {required} is unmapped")

        if problems:
            raise InitialImportPreflightError(
                "Initial import preconditions failed:\n  - " + "\n  - ".join(problems)
            )

        with self._session_factory() as session:
            for dataset in datasets:
                resolved = self._schema.table(dataset)
                if not self._mirror_table_exists(session, resolved.internal_name):
                    raise InitialImportPreflightError(
                        f"Mirror table {resolved.internal_name!r} does not exist in the "
                        "database. Run `alembic upgrade head` first."
                    )
            marker = audit.find_successful_initial_import(session)

        if marker is not None and not allow_rerun:
            raise InitialImportAlreadyCompletedError(
                "A successful initial ServiceNow import already exists "
                f"(recorded {marker.finished_at}). Re-running is safe - records are "
                "upserted by sys_id - but it is not the intended workflow. "
                "Pass --allow-rerun to proceed."
            )

    @staticmethod
    def _mirror_table_exists(session: Session, table_name: str) -> bool:
        from sqlalchemy import inspect

        return inspect(session.get_bind()).has_table(table_name)

    # -- run ---------------------------------------------------------------

    def run(
        self,
        window: ImportWindow,
        *,
        datasets: Sequence[LogicalDataset] | None = None,
        dry_run: bool = False,
    ) -> ImportRunResult:
        """Import each dataset, recording audit state throughout."""
        selected = tuple(datasets) if datasets else IMPORT_ORDER
        result = ImportRunResult(window=window, page_size=self._page_size, dry_run=dry_run)

        if dry_run:
            # No audit row, no writes: a dry run must leave no trace.
            for dataset in selected:
                result.tables.append(self._dry_run_table(dataset, window))
            result.status = audit.STATUS_SUCCEEDED
            return result

        with self._session_factory() as session:
            parent = audit.start_run(
                session,
                watermark_from=window.from_timestamp,
                watermark_to=window.to_timestamp,
                metadata={
                    **window.as_metadata(),
                    "page_size": self._page_size,
                    "datasets": [d.value for d in selected],
                    "source_mapping_version": self._schema.source_mapping_version,
                    "instance_host": self._schema.instance_host,
                },
            )
            audit.upsert_initial_import_marker(
                session, status=audit.STATUS_RUNNING, sync_run_id=parent.id
            )
            session.commit()
            result.parent_run_id = parent.id

        for dataset in selected:
            result.tables.append(self._import_table(dataset, window, result.parent_run_id))

        result.status = self._overall_status(result)
        self._finalise_parent(result)
        return result

    @staticmethod
    def _overall_status(result: ImportRunResult) -> str:
        statuses = {table.status for table in result.tables}
        if statuses == {audit.STATUS_SUCCEEDED}:
            return audit.STATUS_SUCCEEDED
        if audit.STATUS_SUCCEEDED in statuses:
            return audit.STATUS_PARTIAL
        return audit.STATUS_FAILED

    def _finalise_parent(self, result: ImportRunResult) -> None:
        from sqlalchemy import select

        from app.models.sync import SyncRun

        with self._session_factory() as session:
            parent = session.execute(
                select(SyncRun).where(SyncRun.id == result.parent_run_id)
            ).scalar_one()
            for table in result.tables:
                audit.update_run_counts(
                    parent,
                    seen=table.counts.seen,
                    inserted=table.counts.inserted,
                    updated=table.counts.updated,
                    unchanged=table.counts.unchanged,
                )
            failures = [t for t in result.tables if t.status != audit.STATUS_SUCCEEDED]
            summary = (
                None
                if not failures
                else "; ".join(f"{t.internal_table}: {t.error or t.status}" for t in failures)
            )
            audit.finish_run(parent, result.status, error_summary=summary)
            # The success marker is written only when every table succeeded,
            # so a partial run never looks like a completed baseline.
            audit.upsert_initial_import_marker(
                session,
                status=(
                    audit.STATUS_SUCCEEDED
                    if result.status == audit.STATUS_SUCCEEDED
                    else audit.STATUS_FAILED
                ),
                sync_run_id=result.parent_run_id,
                metadata={
                    **result.window.as_metadata(),
                    "tables": {t.internal_table: t.status for t in result.tables},
                },
            )
            session.commit()

    # -- per table ---------------------------------------------------------

    def _dry_run_table(self, dataset: LogicalDataset, window: ImportWindow) -> TableImportResult:
        resolved = self._schema.table(dataset)
        date_field = resolved.baseline_date_field
        query = build_initial_import_query(date_field, window, windowed=resolved.windowed_baseline)
        outcome = TableImportResult(
            dataset=dataset,
            internal_table=resolved.internal_name,
            date_field=date_field,
            query=query,
            status=audit.STATUS_SUCCEEDED,
        )
        columns = self._source_columns(resolved)
        try:
            page = self._client.get_records(
                resolved.internal_name,
                query=query,
                fields=requested_fields(resolved.internal_name, list(columns)),
                limit=self._page_size,
                display_value=display_value_mode(resolved.internal_name),
            )
            self._validate_page(resolved.internal_name, page)
            # Convert to prove the mapping works, then discard.
            for record in page:
                convert_record(resolved.internal_name, record, self._column_types(resolved))
            outcome.counts = UpsertCounts(seen=len(page), inserted=0, updated=0)
            outcome.pages = 1
        except (ServiceNowError, ServiceNowRecordConversionError, InitialImportError) as exc:
            outcome.status = audit.STATUS_FAILED
            outcome.error = str(exc)
        return outcome

    def _import_table(
        self,
        dataset: LogicalDataset,
        window: ImportWindow,
        parent_run_id: int | None,
    ) -> TableImportResult:
        resolved = self._schema.table(dataset)
        date_field = resolved.baseline_date_field
        query = build_initial_import_query(date_field, window, windowed=resolved.windowed_baseline)
        outcome = TableImportResult(
            dataset=dataset,
            internal_table=resolved.internal_name,
            date_field=date_field,
            query=query,
        )

        with self._session_factory() as session:
            run = audit.start_run(
                session,
                source_table=resolved.internal_name,
                parent_run_id=parent_run_id,
                watermark_from=window.from_timestamp,
                watermark_to=window.to_timestamp,
                metadata={"query": query, "date_field": date_field},
            )
            session.commit()
            outcome.run_id = run.id

        try:
            for page_number, page in enumerate(self._iter_pages(resolved, query), start=1):
                counts = self._write_page(resolved, page)
                outcome.counts = outcome.counts + counts
                outcome.pages = page_number
                self._record_page(outcome.run_id, counts)
                logger.info(
                    "servicenow_import_page",
                    extra={
                        "component": "servicenow_initial_import",
                        "run_id": outcome.run_id,
                        "sn_table": resolved.internal_name,
                        "page": page_number,
                        "records_received": counts.seen,
                        "records_inserted": counts.inserted,
                        "records_updated": counts.updated,
                    },
                )
        except (ServiceNowError, ServiceNowRecordConversionError, InitialImportError) as exc:
            outcome.status = audit.STATUS_FAILED
            outcome.error = str(exc)
            self._close_table_run(outcome, audit.STATUS_FAILED, str(exc))
            return outcome
        except Exception as exc:  # pragma: no cover - defensive
            outcome.status = audit.STATUS_FAILED
            outcome.error = f"{type(exc).__name__}: {exc}"
            self._close_table_run(outcome, audit.STATUS_FAILED, outcome.error)
            raise

        outcome.status = audit.STATUS_SUCCEEDED
        # The exact upper boundary of the window that just succeeded. No
        # overlap subtraction: Phase 05 applies overlap when it reads, and
        # doing it in both places would compound.
        outcome.watermark = window.to_timestamp
        self._close_table_run(outcome, audit.STATUS_SUCCEEDED, None)
        return outcome

    def _iter_pages(self, resolved: ResolvedTable, query: str) -> Iterator[list[dict[str, Any]]]:
        """Yield whole pages. One page is held in memory at a time."""
        columns = self._source_columns(resolved)
        offset = 0
        while True:
            page = self._client.get_records(
                resolved.internal_name,
                query=query,
                fields=requested_fields(resolved.internal_name, list(columns)),
                limit=self._page_size,
                offset=offset,
                display_value=display_value_mode(resolved.internal_name),
            )
            if not page:
                return
            self._validate_page(resolved.internal_name, page)
            yield page
            if len(page) < self._page_size:
                return
            offset += self._page_size

    @staticmethod
    def _validate_page(table_name: str, page: Sequence[dict[str, Any]]) -> None:
        for record in page:
            missing = [f for f in REQUIRED_RESPONSE_FIELDS if f not in record]
            if missing:
                raise ServiceNowSchemaMismatchError(
                    f"{table_name}: response is missing required field(s) "
                    f"{', '.join(missing)}. The source schema may have changed - "
                    "re-run `python -m app.jobs.servicenow_discover` and review "
                    "docs/servicenow/SCHEMA_DISCOVERY.md."
                )

    def _source_columns(self, resolved: ResolvedTable) -> dict[str, Any]:
        return get_importable_source_columns(resolved.internal_name)

    def _column_types(self, resolved: ResolvedTable) -> dict[str, str]:
        """Mirror column name -> ServiceNow internal type.

        A column with no discovered type raises rather than defaulting to
        text: silently reading a timestamp as a string would fail later, at
        the database, with a far less useful message.
        """
        types: dict[str, str] = {}
        unknown: list[str] = []
        for column in self._source_columns(resolved):
            servicenow_type = resolved.field_types.get(column) or VIRTUAL_COLUMN_TYPES.get(column)
            if servicenow_type is None:
                unknown.append(column)
            else:
                types[column] = servicenow_type
        if unknown:
            raise InitialImportPreflightError(
                f"{resolved.internal_name}: no discovered ServiceNow type for "
                f"column(s) {', '.join(sorted(unknown))}. Re-run "
                "`python -m app.jobs.servicenow_discover`."
            )
        return types

    def write_page(self, resolved: ResolvedTable, page: Sequence[dict[str, Any]]) -> UpsertCounts:
        """Convert and persist rows the first load (staged or from a file) has read."""
        if self._page_writer is not None:
            return self._page_writer(resolved, page)
        return self._write_page(resolved, page)

    def column_types(self, resolved: ResolvedTable) -> dict[str, str]:
        """Mirror column -> ServiceNow type, for checking a row converts before it is written."""
        return self._column_types(resolved)

    def _write_page(self, resolved: ResolvedTable, page: Sequence[dict[str, Any]]) -> UpsertCounts:
        """Convert and persist one page inside a single transaction."""
        column_types = self._column_types(resolved)
        rows = [convert_record(resolved.internal_name, record, column_types) for record in page]
        rows = [row for row in rows if row.get("sys_id")]
        if not rows:
            return EMPTY_COUNTS

        mirror: Table = Base.metadata.tables[resolved.internal_name]
        source_columns = list(self._source_columns(resolved))

        with self._session_factory() as session:
            # The same barrier the incremental sync takes, for the same reason.
            # An initial import is the most likely thing to be running while
            # somebody builds the first generation.
            join_source_publication(session)
            counts = EMPTY_COUNTS
            for update_columns, batch in upsert_batches(
                resolved.internal_name, list(source_columns), rows
            ):
                counts += upsert_rows(
                    session,
                    mirror,
                    batch,
                    conflict_columns=["sys_id"],
                    update_columns=update_columns,
                    only_if_newer_column="sys_updated_on",
                    at_same_version=self._refresh_existing,
                    merge_json_columns=("attributes",),
                )
            # Registered in the same transaction: a mirror row without its
            # cross-source identity would be invisible to correlation.
            self._register_source_records(session, resolved.internal_name, rows)
            if resolved.internal_name == SERVICE_TABLE:
                # The other path that writes the catalogue, and it owes the
                # derived documents the same statement the incremental sync
                # makes: these services changed. Without it a re-import could
                # move a service name while the assembled profile kept the old
                # one, and publication would then refuse the correction because
                # the content had moved and the revision had not.
                publication.record(
                    session,
                    publication.closure(session, service_ids=[row["sys_id"] for row in rows]),
                )
            session.commit()
        return counts

    @staticmethod
    def _register_source_records(
        session: Session, table_name: str, rows: Sequence[dict[str, Any]]
    ) -> None:
        identities = [
            {
                "source_name": SOURCE_SERVICENOW,
                "source_table": table_name,
                "source_record_id": row["sys_id"],
                "source_record_number": row.get("number"),
            }
            for row in rows
        ]
        upsert_rows(
            session,
            SourceRecord.__table__,
            identities,
            conflict_columns=["source_name", "source_table", "source_record_id"],
            update_columns=["source_record_number", "updated_at"],
        )

    def _record_page(self, run_id: int | None, counts: UpsertCounts) -> None:
        from sqlalchemy import select

        from app.models.sync import SyncRun

        with self._session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == run_id)).scalar_one()
            audit.update_run_counts(
                run,
                seen=counts.seen,
                inserted=counts.inserted,
                updated=counts.updated,
                unchanged=counts.unchanged,
            )
            session.commit()

    def _close_table_run(self, outcome: TableImportResult, status: str, error: str | None) -> None:
        """Close the child run and, only on success, hand off the watermark."""
        from sqlalchemy import select

        from app.models.sync import SyncRun

        with self._session_factory() as session:
            run = session.execute(select(SyncRun).where(SyncRun.id == outcome.run_id)).scalar_one()
            audit.finish_run(run, status, error_summary=error)
            if status == audit.STATUS_SUCCEEDED and outcome.watermark is not None:
                watermark.set_watermark(
                    session,
                    source_table=outcome.internal_table,
                    watermark=outcome.watermark,
                    run_id=outcome.run_id,
                )
            session.commit()


def register_source_record_identities(
    session: Session, table_name: str, rows: Sequence[dict[str, Any]]
) -> None:
    """Public wrapper used by tests and future importers."""
    InitialServiceNowImporter._register_source_records(session, table_name, rows)


__all__ = [
    "IMPORT_ORDER",
    "REQUIRED_RESPONSE_FIELDS",
    "ImportRunResult",
    "ImportWindow",
    "InitialImportAlreadyCompletedError",
    "InitialImportError",
    "InitialImportPreflightError",
    "InitialServiceNowImporter",
    "ServiceNowSchemaMismatchError",
    "TableImportResult",
    "build_initial_import_query",
    "format_servicenow_timestamp",
    "display_value_fields",
    "VIRTUAL_COLUMN_TYPES",
    "display_value_mode",
    "requested_fields",
    "get_importable_source_columns",
    "register_source_record_identities",
    "resolve_initial_import_window",
    "subtract_years",
]
