"""CloudVision's own PostgreSQL database, as the "Postgres DB" category of the sources window.

One read, from the database it belongs to. It contacts nothing and returns no column and no value:
the server (its version, its size, its extensions, its connections) and, for each table, how many
rows it holds, how much room it takes and when it was last looked after.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, status

from app.api.deps import SessionDep
from app.schemas.postgres import (
    PostgresExtensionResponse,
    PostgresOverviewResponse,
    PostgresTableResponse,
)
from app.services.sync import database_tables

router = APIRouter(prefix="/postgres")


@router.get(
    "/overview",
    response_model=PostgresOverviewResponse,
    status_code=status.HTTP_200_OK,
    summary="The database of CloudVision: the server, and every table with its rows and its size",
)
def read_postgres_overview(session: SessionDep) -> PostgresOverviewResponse:
    """The server and the tables.

    Row counts are exact where that is quick; a table too large to count within a few seconds
    reports the planner's estimate (``approximate``). Sizes come from the catalogue.
    """
    found = database_tables.overview(session)
    return PostgresOverviewResponse(
        generated_at=datetime.now(tz=UTC),
        database=found.database,
        schema_name=found.schema,
        server_version=found.server_version,
        started_at=found.started_at,
        size_bytes=found.size_bytes,
        connections=found.connections,
        max_connections=found.max_connections,
        extensions=[
            PostgresExtensionResponse(name=item.name, version=item.version)
            for item in found.extensions
        ],
        migration=found.migration,
        total_tables=len(found.tables),
        total_rows=found.total_rows,
        tables_bytes=found.table_bytes,
        index_bytes=found.index_bytes,
        tables=[
            PostgresTableResponse(
                name=item.name,
                family=item.family,
                rows=item.rows,
                approximate=item.approximate,
                heap_bytes=item.heap_bytes,
                toast_bytes=item.toast_bytes,
                index_bytes=item.index_bytes,
                total_bytes=item.total_bytes,
                columns=item.columns,
                indexes=item.indexes,
                dead_rows=item.dead_rows,
                last_vacuum=item.last_vacuum,
                last_analyze=item.last_analyze,
                comment=item.comment,
            )
            for item in found.tables
        ],
    )
