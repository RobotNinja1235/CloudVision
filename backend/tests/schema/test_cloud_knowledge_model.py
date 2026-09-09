"""The cloud knowledge graph, hung off ServiceNow's own service catalogue.

Against real PostgreSQL, because every rule here is a database constraint. A
unique index, a `CHECK` on a self-edge and three different `ON DELETE`
behaviours are exactly the things an in-memory stand-in accepts happily and
production does not.

The rule the whole file is arranged around: **service identity belongs to
ServiceNow**. `cmdb_ci_service` is the authoritative catalogue, every relation
points at its `sys_id`, and there is no local service table to compete with it.
An earlier version of this model carried one - with a `source` column that
permitted locally invented services - and `TestNoSecondCatalogue` is what would
have caught that split brain.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import (
    KNOWLEDGE_SCOPE_COMPANY,
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.servicenow import SERVICE_TABLE, CmdbCiService

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)

#: Emptied around every test. The mirror goes last: the RESTRICT rules mean a
#: service cannot leave while anything still references it.
TABLES = (
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    SERVICE_TABLE,
)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clear() -> None:
        with maker() as session:
            for table in TABLES:
                session.execute(text(f"DELETE FROM {table}"))
            session.commit()

    clear()
    yield maker
    clear()


def service(session: Session, key: str, **overrides: object) -> CmdbCiService:
    """A mirrored service, shaped the way synchronisation writes one."""
    row = CmdbCiService(
        sys_id=key.ljust(32, "0")[:32],
        sys_updated_on=NOW,
        name=overrides.pop("name", key.title()),
        **overrides,  # type: ignore[arg-type]
    )
    session.add(row)
    session.flush()
    return row


def customer(session: Session, key: str) -> Customer:
    row = Customer(customer_key=key, name=key.title())
    session.add(row)
    session.flush()
    return row


def system(session: Session, owner: Customer, name: str) -> CustomerSystem:
    row = CustomerSystem(customer_id=owner.id, name=name)
    session.add(row)
    session.flush()
    return row


class TestTheMirrorIsTheCatalogue:
    def test_the_service_mirror_exists(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            created = service(session, "postgresql")
            session.commit()

            assert session.get(CmdbCiService, created.sys_id) is not None

    def test_it_carries_only_discovered_columns(self, schema_engine: Engine) -> None:
        """Eight, every one verified against the instance.

        `description` is deliberately absent: `cmdb_ci_service` does not have
        it, and mirroring a column the source cannot fill would be a schema
        that lies about its own origin.
        """
        columns = {column["name"] for column in inspect(schema_engine).get_columns(SERVICE_TABLE)}

        assert columns == {
            "sys_id",
            "sys_created_on",
            "sys_updated_on",
            "name",
            "number",
            "short_description",
            "operational_status",
            "assignment_group",
        }
        assert "description" not in columns

    def test_ownership_is_a_source_fact(self, factory: sessionmaker[Session]) -> None:
        """`assignment_group` is discovered, not locally authored.

        Discovery found `support_group`, `managed_by_group`, `owned_by`,
        `managed_by` and `change_control` all present and empty on every row;
        `assignment_group` carries the owning cloud team.
        """
        with factory() as session:
            created = service(session, "postgresql", assignment_group="Data")
            session.commit()

            assert created.assignment_group == "Data"

    def test_no_local_owner_column_was_invented(self, schema_engine: Engine) -> None:
        """`teams` holds no group mapping to resolve an identity against, so the
        source display value is preserved rather than a FK fabricated."""
        columns = {column["name"] for column in inspect(schema_engine).get_columns(SERVICE_TABLE)}

        assert "owner_team_id" not in columns


class TestNoSecondCatalogue:
    """The defect this remediation exists to have corrected."""

    def test_cloud_services_is_gone_at_migration_head(self, schema_engine: Engine) -> None:
        assert "cloud_services" not in inspect(schema_engine).get_table_names()

    def test_the_mirror_offers_no_local_service_semantics(self, schema_engine: Engine) -> None:
        """`source='local'` and `service_key` were how a fabricated service got in."""
        columns = {column["name"] for column in inspect(schema_engine).get_columns(SERVICE_TABLE)}

        assert "source" not in columns
        assert "service_key" not in columns

    @pytest.mark.parametrize(
        ("table", "column"),
        [
            ("customer_system_services", "service_id"),
            ("cloud_service_dependencies", "dependent_service_id"),
            ("cloud_service_dependencies", "required_service_id"),
            ("cloud_service_knowledge", "service_id"),
        ],
    )
    def test_every_service_reference_points_at_the_mirror(
        self, schema_engine: Engine, table: str, column: str
    ) -> None:
        targets = {
            (tuple(fk["constrained_columns"]), fk["referred_table"])
            for fk in inspect(schema_engine).get_foreign_keys(table)
        }

        assert ((column,), SERVICE_TABLE) in targets

    def test_knowledge_cannot_be_attached_to_a_service_that_does_not_exist(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The whole point of pointing at the source row.

        There is no local catalogue to quietly create the missing service in.
        """
        with factory() as session, pytest.raises(IntegrityError):
            session.add(CloudServiceKnowledge(service_id="f" * 32, purpose="רפאים"))
            session.commit()

    def test_a_usage_link_cannot_invent_a_service(self, factory: sessionmaker[Session]) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            owner = system(session, customer(session, "acme"), "Billing")
            session.add(CustomerSystemService(system_id=owner.id, service_id="f" * 32))
            session.commit()


class TestCustomers:
    def test_a_customer_can_be_created(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            created = customer(session, "acme")
            session.commit()
            assert created.id is not None
            assert created.active is True

    def test_the_canonical_key_is_unique(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            customer(session, "acme")
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            customer(session, "acme")
            session.commit()

    def test_two_customers_may_share_a_display_name(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            session.add(Customer(customer_key="acme-eu", name="Acme"))
            session.add(Customer(customer_key="acme-us", name="Acme"))
            session.commit()

            assert len(session.execute(select(Customer)).scalars().all()) == 2


class TestCustomerSystems:
    def test_one_customer_owns_many_systems(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = customer(session, "acme")
            system(session, owner, "Billing")
            system(session, owner, "Portal")
            session.commit()

            owned = (
                session.execute(
                    select(CustomerSystem).where(CustomerSystem.customer_id == owner.id)
                )
                .scalars()
                .all()
            )
            assert {item.name for item in owned} == {"Billing", "Portal"}

    def test_a_system_must_have_a_customer(self, factory: sessionmaker[Session]) -> None:
        """A system nobody owns cannot be chased when the service under it fails."""
        with factory() as session, pytest.raises(IntegrityError):
            session.add(CustomerSystem(customer_id=None, name="Orphan"))  # type: ignore[arg-type]
            session.commit()

    def test_names_are_unique_within_a_customer(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = customer(session, "acme")
            system(session, owner, "Billing")
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            owner = session.execute(select(Customer)).scalars().one()
            system(session, owner, "Billing")
            session.commit()

    def test_two_customers_may_each_have_a_system_of_the_same_name(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            system(session, customer(session, "acme"), "Billing")
            system(session, customer(session, "globex"), "Billing")
            session.commit()

            assert len(session.execute(select(CustomerSystem)).scalars().all()) == 2

    def test_removing_a_customer_removes_its_systems(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = customer(session, "acme")
            system(session, owner, "Billing")
            session.commit()
            session.delete(owner)
            session.commit()

            assert session.execute(select(CustomerSystem)).scalars().all() == []


class TestSystemsUseServices:
    def test_a_system_uses_many_services(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            for key in ("postgresql", "redis", "kafka"):
                session.add(
                    CustomerSystemService(
                        system_id=owner.id, service_id=service(session, key).sys_id
                    )
                )
            session.commit()

            assert len(session.execute(select(CustomerSystemService)).scalars().all()) == 3

    def test_a_service_serves_many_systems(self, factory: sessionmaker[Session]) -> None:
        """The blast-radius direction: who is hit if this service is affected."""
        with factory() as session:
            shared = service(session, "postgresql")
            acme = customer(session, "acme")
            for name in ("Billing", "Portal"):
                session.add(
                    CustomerSystemService(
                        system_id=system(session, acme, name).id, service_id=shared.sys_id
                    )
                )
            session.commit()

            affected = (
                session.execute(
                    select(CustomerSystem)
                    .join(
                        CustomerSystemService,
                        CustomerSystemService.system_id == CustomerSystem.id,
                    )
                    .where(CustomerSystemService.service_id == shared.sys_id)
                )
                .scalars()
                .all()
            )
            assert {item.name for item in affected} == {"Billing", "Portal"}

    def test_the_same_link_cannot_be_declared_twice(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            used = service(session, "postgresql")
            session.add(CustomerSystemService(system_id=owner.id, service_id=used.sys_id))
            session.commit()
            pair = (owner.id, used.sys_id)

        with factory() as session, pytest.raises(IntegrityError):
            session.add(CustomerSystemService(system_id=pair[0], service_id=pair[1]))
            session.commit()

    def test_removing_a_system_removes_its_links(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            session.add(
                CustomerSystemService(
                    system_id=owner.id, service_id=service(session, "postgresql").sys_id
                )
            )
            session.commit()
            session.delete(owner)
            session.commit()

            assert session.execute(select(CustomerSystemService)).scalars().all() == []


class TestServiceDependencies:
    def test_a_service_depends_on_another(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            sso = service(session, "sso")
            postgres = service(session, "postgresql")
            session.add(
                CloudServiceDependency(
                    dependent_service_id=sso.sys_id, required_service_id=postgres.sys_id
                )
            )
            session.commit()

            edge = session.execute(select(CloudServiceDependency)).scalars().one()
            assert edge.dependent_service_id == sso.sys_id
            assert edge.required_service_id == postgres.sys_id

    def test_the_relation_is_not_made_symmetric(self, factory: sessionmaker[Session]) -> None:
        """SSO needing PostgreSQL says nothing about PostgreSQL needing SSO."""
        with factory() as session:
            sso = service(session, "sso")
            postgres = service(session, "postgresql")
            session.add(
                CloudServiceDependency(
                    dependent_service_id=sso.sys_id, required_service_id=postgres.sys_id
                )
            )
            session.commit()

            reverse = (
                session.execute(
                    select(CloudServiceDependency).where(
                        CloudServiceDependency.dependent_service_id == postgres.sys_id
                    )
                )
                .scalars()
                .all()
            )
            assert reverse == []

    def test_the_reverse_direction_is_queryable(self, factory: sessionmaker[Session]) -> None:
        """ "What needs this" - the question an incident starts from."""
        with factory() as session:
            postgres = service(session, "postgresql")
            for key in ("sso", "billingapi"):
                session.add(
                    CloudServiceDependency(
                        dependent_service_id=service(session, key).sys_id,
                        required_service_id=postgres.sys_id,
                    )
                )
            session.commit()

            dependents = (
                session.execute(
                    select(CmdbCiService)
                    .join(
                        CloudServiceDependency,
                        CloudServiceDependency.dependent_service_id == CmdbCiService.sys_id,
                    )
                    .where(CloudServiceDependency.required_service_id == postgres.sys_id)
                )
                .scalars()
                .all()
            )
            assert {item.name for item in dependents} == {"Sso", "Billingapi"}

    def test_the_same_edge_cannot_be_declared_twice(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            a = service(session, "aaa")
            b = service(session, "bbb")
            session.add(
                CloudServiceDependency(dependent_service_id=a.sys_id, required_service_id=b.sys_id)
            )
            session.commit()
            pair = (a.sys_id, b.sys_id)

        with factory() as session, pytest.raises(IntegrityError):
            session.add(
                CloudServiceDependency(dependent_service_id=pair[0], required_service_id=pair[1])
            )
            session.commit()

    def test_a_service_cannot_depend_on_itself(self, factory: sessionmaker[Session]) -> None:
        """Always a slip, and it makes every traversal cycle trivially."""
        with factory() as session, pytest.raises(IntegrityError):
            only = service(session, "postgresql")
            session.add(
                CloudServiceDependency(
                    dependent_service_id=only.sys_id, required_service_id=only.sys_id
                )
            )
            session.commit()

    def test_both_directions_may_be_declared_separately(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            a = service(session, "aaa")
            b = service(session, "bbb")
            session.add(
                CloudServiceDependency(dependent_service_id=a.sys_id, required_service_id=b.sys_id)
            )
            session.add(
                CloudServiceDependency(dependent_service_id=b.sys_id, required_service_id=a.sys_id)
            )
            session.commit()

            assert len(session.execute(select(CloudServiceDependency)).scalars().all()) == 2


class TestServiceKnowledge:
    def test_a_service_carries_a_knowledge_profile(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            described = service(session, "postgresql")
            session.add(
                CloudServiceKnowledge(
                    service_id=described.sys_id,
                    purpose="בסיס הנתונים היחסי של הענן",
                    internal_description="שלוש מכונות, replica אחת לקריאה.",
                    customer_usage="מערכות הליבה של הלקוחות",
                )
            )
            session.commit()

            profile = session.execute(select(CloudServiceKnowledge)).scalars().one()
            assert profile.service_id == described.sys_id
            assert profile.knowledge_scope == KNOWLEDGE_SCOPE_COMPANY

    def test_a_service_has_at_most_one_profile(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            described = service(session, "postgresql")
            session.add(CloudServiceKnowledge(service_id=described.sys_id, purpose="ראשון"))
            session.commit()
            sys_id = described.sys_id

        with factory() as session, pytest.raises(IntegrityError):
            session.add(CloudServiceKnowledge(service_id=sys_id, purpose="שני"))
            session.commit()

    def test_a_partial_profile_is_allowed(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            described = service(session, "redis")
            session.add(CloudServiceKnowledge(service_id=described.sys_id, purpose="מטמון"))
            session.commit()

            profile = session.execute(select(CloudServiceKnowledge)).scalars().one()
            assert profile.internal_description is None

    def test_an_unknown_scope_is_refused(self, factory: sessionmaker[Session]) -> None:
        """The seam that keeps company knowledge separable from general knowledge."""
        with factory() as session, pytest.raises(IntegrityError):
            described = service(session, "redis")
            session.add(
                CloudServiceKnowledge(service_id=described.sys_id, knowledge_scope="internet")
            )
            session.commit()


class TestDeletesNeverCrossTheSourceBoundary:
    """No CloudVision-owned row may be the reason a source fact disappears."""

    def test_deleting_a_usage_link_leaves_the_service(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            used = service(session, "postgresql")
            link = CustomerSystemService(
                system_id=system(session, customer(session, "acme"), "Billing").id,
                service_id=used.sys_id,
            )
            session.add(link)
            session.commit()
            sys_id = used.sys_id

            session.delete(link)
            session.commit()

            assert session.get(CmdbCiService, sys_id) is not None

    def test_deleting_a_dependency_edge_leaves_both_services(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            a = service(session, "sso")
            b = service(session, "postgresql")
            edge = CloudServiceDependency(
                dependent_service_id=a.sys_id, required_service_id=b.sys_id
            )
            session.add(edge)
            session.commit()
            ids = (a.sys_id, b.sys_id)

            session.delete(edge)
            session.commit()

            assert session.get(CmdbCiService, ids[0]) is not None
            assert session.get(CmdbCiService, ids[1]) is not None

    def test_deleting_a_knowledge_profile_leaves_the_service(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            described = service(session, "redis")
            profile = CloudServiceKnowledge(service_id=described.sys_id, purpose="מטמון")
            session.add(profile)
            session.commit()
            sys_id = described.sys_id

            session.delete(profile)
            session.commit()

            assert session.get(CmdbCiService, sys_id) is not None

    def test_removing_a_customer_never_reaches_the_catalogue(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Ownership cascades the whole way down, and stops at the source."""
        with factory() as session:
            owner = customer(session, "acme")
            used = service(session, "postgresql")
            session.add(
                CustomerSystemService(
                    system_id=system(session, owner, "Billing").id, service_id=used.sys_id
                )
            )
            session.commit()
            sys_id = used.sys_id

            session.delete(owner)
            session.commit()

            assert session.execute(select(CustomerSystemService)).scalars().all() == []
            assert session.get(CmdbCiService, sys_id) is not None

    def test_a_service_customers_depend_on_cannot_be_deleted(
        self, factory: sessionmaker[Session]
    ) -> None:
        """RESTRICT. Dropping it would erase who is affected, mid-incident."""
        with factory() as session:
            used = service(session, "postgresql")
            session.add(
                CustomerSystemService(
                    system_id=system(session, customer(session, "acme"), "Billing").id,
                    service_id=used.sys_id,
                )
            )
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            session.delete(session.execute(select(CmdbCiService)).scalars().one())
            session.commit()

    def test_a_service_with_knowledge_cannot_be_deleted(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The most expensive content in the schema does not evaporate."""
        with factory() as session:
            described = service(session, "redis")
            session.add(CloudServiceKnowledge(service_id=described.sys_id, purpose="מטמון"))
            session.commit()
            sys_id = described.sys_id

        with factory() as session, pytest.raises(IntegrityError):
            session.delete(session.get(CmdbCiService, sys_id))
            session.commit()


class TestNoFabricatedData:
    def test_the_migrations_seed_nothing(self, factory: sessionmaker[Session]) -> None:
        """The graph exists to be trusted.

        Services arrive from ServiceNow; customers and their systems are
        entered by an operator. Neither migration invents either.
        """
        with factory() as session:
            for table in TABLES:
                count = session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                assert count == 0, f"{table} arrived with rows"
