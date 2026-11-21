"""The shape of the "Postgres DB" category of the sources window.

The server and every table of CloudVision's own database, with how many rows each holds and how
much room it takes. Counts, sizes and dates only - no column name, no value, no row.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class PostgresTableResponse(BaseModel):
    name: str
    family: str = Field(
        description="What the table is for, by its name: servicenow_mirror, servicenow_sync, "
        "activity, derived, search_ai, whatsapp, dci, organization, system or other"
    )
    rows: int | None = Field(default=None, description="null: the table could not be counted")
    approximate: bool = Field(
        default=False, description="The count is the planner's estimate, not an exact count"
    )
    heap_bytes: int = Field(description="The rows themselves, without large values and indexes")
    toast_bytes: int = Field(
        description="The large values PostgreSQL keeps apart (long text, JSON)"
    )
    index_bytes: int
    total_bytes: int = Field(description="Rows, large values and indexes together")
    columns: int
    indexes: int
    dead_rows: int | None = Field(
        default=None, description="Rows deleted or replaced and not yet reclaimed"
    )
    last_vacuum: datetime | None = None
    last_analyze: datetime | None = None
    comment: str | None = Field(
        default=None, description="The table's own COMMENT, when it has one"
    )


class PostgresExtensionResponse(BaseModel):
    name: str
    version: str


class PostgresOverviewResponse(BaseModel):
    """The server and its tables, sized."""

    generated_at: datetime
    database: str
    schema_name: str
    server_version: str
    started_at: datetime | None = None
    size_bytes: int = Field(description="The whole database on disk")
    connections: int = Field(description="Sessions open on this database right now")
    max_connections: int | None = None
    extensions: list[PostgresExtensionResponse]
    migration: str | None = Field(
        default=None, description="The migration the database is at (alembic_version)"
    )
    total_tables: int
    total_rows: int
    tables_bytes: int = Field(description="What the tables take, indexes included")
    index_bytes: int = Field(description="Of which the indexes")
    tables: list[PostgresTableResponse]
