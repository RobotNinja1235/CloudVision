"""Declarative base and shared SQLAlchemy metadata.

Alembic autogeneration imports :data:`Base.metadata` from here, so every future
ORM model must inherit from :class:`Base`.

Phase 01 intentionally defines no domain models. ServiceNow mirror tables are
created only after the real internal table and column names are discovered in
Phase 02.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

#: Deterministic constraint naming keeps Alembic migrations stable across
#: databases and makes later constraint-driven deduplication explicit.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """Base class for all CloudVision ORM models."""

    metadata = metadata


__all__ = ["NAMING_CONVENTION", "Base", "metadata"]
