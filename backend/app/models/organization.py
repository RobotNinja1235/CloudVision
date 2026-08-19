"""CloudVision-local organisation model.

One human is one row in ``people``. Being a CEO, a manager or a team leader
is a *relationship*, never a separate table - otherwise the same person
appears three times and no analytic can tell they are one individual.

``display_name`` is indexed but not unique: two colleagues genuinely share a
name, and enforcing uniqueness would make the org editor reject valid data.

Rows are closed with ``valid_to`` rather than deleted, so last quarter's
reporting line stays reconstructable.

This model is CloudVision-local. Edits here are never written back to
ServiceNow.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, ValidityMixin, metadata_column

#: Membership roles within a team.
TEAM_ROLES = ("member", "team_leader")

#: How a person relates to an organisational unit. A CEO is modelled as an
#: executive_owner of the root unit, not as a special kind of person.
ORG_RELATIONSHIP_TYPES = ("manager", "executive_owner", "member")


class Person(Base, TimestampMixin):
    """One human being. Reused across every role they hold."""

    __tablename__ = "people"
    __table_args__ = (
        # Nullable and unique: an employee id may not be known yet, but when
        # it is, it identifies exactly one person. PostgreSQL allows many
        # NULLs under a unique constraint, which is the behaviour wanted.
        UniqueConstraint("external_key", name="uq_people_external_key"),
        Index("ix_people_display_name", "display_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    external_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: Intentionally not unique. See the module docstring.
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class OrgUnit(Base, TimestampMixin, ValidityMixin):
    """A department or organisational unit, nested via ``parent_unit_id``.

    The company root is simply the unit with no parent, which is where the
    CEO relationship attaches.
    """

    __tablename__ = "org_units"
    __table_args__ = (
        UniqueConstraint("unit_key", name="uq_org_units_unit_key"),
        Index("ix_org_units_parent_unit_id", "parent_unit_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    unit_key: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    parent_unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("org_units.id", ondelete="RESTRICT"), nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class Team(Base, TimestampMixin, ValidityMixin):
    """A cloud team, optionally owned by an organisational unit.

    No constraint caps teams per unit. The planning material describes about
    seven, but that is an observation about today's org chart, not a rule the
    editor should enforce.
    """

    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("team_key", name="uq_teams_team_key"),
        Index("ix_teams_org_unit_id", "org_unit_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    team_key: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    org_unit_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("org_units.id", ondelete="SET NULL"), nullable=True
    )
    #: Raw ServiceNow sys_user_group sys_id, when this team maps to one.
    #: Populated later; kept as a raw identity with no FK because the group
    #: table is not mirrored.
    servicenow_group_sys_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    extra: Mapped[dict[str, Any]] = metadata_column()


class TeamMembership(Base, TimestampMixin, ValidityMixin):
    """A person's role in a team, bounded in time.

    A team leader is a membership with ``role = 'team_leader'``. There is no
    separate leader table.
    """

    __tablename__ = "team_memberships"
    __table_args__ = (
        CheckConstraint("role IN ('" + "', '".join(TEAM_ROLES) + "')", name="role_allowed"),
        Index("ix_team_memberships_team_id", "team_id"),
        Index("ix_team_memberships_person_id", "person_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False
    )
    person_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, server_default="member")


class OrgRelationship(Base, TimestampMixin, ValidityMixin):
    """A person's relationship to an organisational unit, bounded in time.

    Managers and the CEO are represented here. The same person can hold
    different relationships over time, or several at once, without ever
    being duplicated in ``people``.
    """

    __tablename__ = "org_relationships"
    __table_args__ = (
        CheckConstraint(
            "relationship_type IN ('" + "', '".join(ORG_RELATIONSHIP_TYPES) + "')",
            name="relationship_type_allowed",
        ),
        Index("ix_org_relationships_person_id", "person_id"),
        Index("ix_org_relationships_org_unit_id", "org_unit_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="CASCADE"), nullable=False
    )
    org_unit_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("org_units.id", ondelete="CASCADE"), nullable=False
    )
    relationship_type: Mapped[str] = mapped_column(String(32), nullable=False)


__all__ = [
    "ORG_RELATIONSHIP_TYPES",
    "TEAM_ROLES",
    "OrgRelationship",
    "OrgUnit",
    "Person",
    "Team",
    "TeamMembership",
]
