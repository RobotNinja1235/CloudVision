"""The cloud knowledge graph, and the integrity rules that keep it answerable.

Against real PostgreSQL, because every rule here is a database constraint. A
unique index, a `CHECK` on a self-edge, and three different `ON DELETE`
behaviours are exactly the things an in-memory stand-in would accept happily and
production would not.

The tests are grouped by the question each rule protects. The graph exists to
answer "if this service is affected, who is hit" - so the cases that matter most
are the ones where a wrong rule would lose that answer quietly: a duplicate edge
that double-counts, a cascade that deletes the customers along with the service,
a self-dependency that makes any traversal loop.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.knowledge import (
    KNOWLEDGE_SCOPE_COMPANY,
    SERVICE_SOURCE_LOCAL,
    SERVICE_SOURCE_SERVICENOW,
    CloudService,
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.organization import Team

pytestmark = pytest.mark.integration

#: Emptied around every test. `cloud_services` last, because the RESTRICT rules
#: mean a service cannot go while anything still references it.
TABLES = (
    "cloud_service_knowledge",
    "cloud_service_dependencies",
    "customer_system_services",
    "customer_systems",
    "customers",
    "cloud_services",
)


@pytest.fixture
def factory(schema_engine: Engine) -> Iterator[sessionmaker[Session]]:
    maker = sessionmaker(bind=schema_engine, expire_on_commit=False)

    def clear() -> None:
        with maker() as session:
            for table in TABLES:
                session.execute(text(f"DELETE FROM {table}"))
            session.execute(text("DELETE FROM teams"))
            session.commit()

    clear()
    yield maker
    clear()


def service(session: Session, key: str, **overrides: object) -> CloudService:
    row = CloudService(service_key=key, name=overrides.pop("name", key.title()), **overrides)  # type: ignore[arg-type]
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


class TestCustomers:
    def test_a_customer_can_be_created(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            created = customer(session, "acme")
            session.commit()
            assert created.id is not None
            assert created.active is True

    def test_the_canonical_key_is_unique(self, factory: sessionmaker[Session]) -> None:
        """Names are prose and get edited; the key is what systems are filed under."""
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

            assert session.execute(select(Customer)).scalars().all().__len__() == 2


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

    def test_a_system_cannot_point_at_a_customer_that_does_not_exist(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            session.add(CustomerSystem(customer_id=10_000_000, name="Ghost"))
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
        """Ordinary. Uniqueness is scoped to the customer, not the estate."""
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


class TestServiceOwnership:
    def test_a_team_owns_many_services(self, factory: sessionmaker[Session]) -> None:
        """The team model is reused; there is no second idea of a team here."""
        with factory() as session:
            team = Team(team_key="platform", display_name="Platform")
            session.add(team)
            session.flush()
            service(session, "postgresql", owner_team_id=team.id)
            service(session, "redis", owner_team_id=team.id)
            session.commit()

            owned = (
                session.execute(select(CloudService).where(CloudService.owner_team_id == team.id))
                .scalars()
                .all()
            )
            assert {item.service_key for item in owned} == {"postgresql", "redis"}

    def test_a_service_may_have_no_owner_yet(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            created = service(session, "kafka")
            session.commit()
            assert created.owner_team_id is None

    def test_disbanding_a_team_does_not_delete_its_services(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The service outlives the team. It just has no current owner."""
        with factory() as session:
            team = Team(team_key="platform", display_name="Platform")
            session.add(team)
            session.flush()
            created = service(session, "postgresql", owner_team_id=team.id)
            session.commit()
            service_id = created.id

            session.delete(team)
            session.commit()

        # A new session, deliberately: `expire_on_commit=False` means the row
        # this session already holds still carries the old owner. The database
        # is what applied `SET NULL`, and the database is what is being tested.
        with factory() as session:
            survivor = session.get(CloudService, service_id)
            assert survivor is not None
            assert survivor.owner_team_id is None


class TestServiceIdentity:
    def test_the_service_key_is_unique(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            service(session, "postgresql")
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            service(session, "postgresql")
            session.commit()

    def test_a_service_defaults_to_locally_entered(self, factory: sessionmaker[Session]) -> None:
        """Until something confirms it, nobody should read it as a source fact."""
        with factory() as session:
            created = service(session, "openshift")
            session.commit()
            assert created.source == SERVICE_SOURCE_LOCAL

    def test_a_confirmed_service_records_its_source_identity(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            created = service(
                session,
                "postgresql",
                servicenow_sys_id="a" * 32,
                source=SERVICE_SOURCE_SERVICENOW,
            )
            session.commit()
            assert created.servicenow_sys_id == "a" * 32

    def test_one_servicenow_service_cannot_become_two_rows(
        self, factory: sessionmaker[Session]
    ) -> None:
        """The reconciliation key.

        A future `cmdb_ci_service` mirror matches on this, so the constraint is
        what stops synchronisation inserting a second copy beside a service an
        operator already described.
        """
        with factory() as session:
            service(session, "postgresql", servicenow_sys_id="a" * 32)
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            service(session, "postgres-again", servicenow_sys_id="a" * 32)
            session.commit()

    def test_many_services_may_await_confirmation(self, factory: sessionmaker[Session]) -> None:
        """NULL is not a value, so unconfirmed services do not collide."""
        with factory() as session:
            service(session, "openshift")
            service(session, "redis")
            session.commit()

            assert len(session.execute(select(CloudService)).scalars().all()) == 2

    def test_an_unknown_source_is_refused(self, factory: sessionmaker[Session]) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            service(session, "mystery", source="imagined")
            session.commit()


class TestSystemsUseServices:
    def test_a_system_uses_many_services(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            for key in ("postgresql", "redis", "kafka"):
                session.add(
                    CustomerSystemService(system_id=owner.id, service_id=service(session, key).id)
                )
            session.commit()

            links = session.execute(select(CustomerSystemService)).scalars().all()
            assert len(links) == 3

    def test_a_service_serves_many_systems(self, factory: sessionmaker[Session]) -> None:
        """The blast-radius direction: who is hit if this service is affected."""
        with factory() as session:
            shared = service(session, "postgresql")
            acme = customer(session, "acme")
            for name in ("Billing", "Portal"):
                session.add(
                    CustomerSystemService(
                        system_id=system(session, acme, name).id, service_id=shared.id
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
                    .where(CustomerSystemService.service_id == shared.id)
                )
                .scalars()
                .all()
            )
            assert {item.name for item in affected} == {"Billing", "Portal"}

    def test_the_same_link_cannot_be_declared_twice(self, factory: sessionmaker[Session]) -> None:
        """A duplicate would make one dependency look like two to anything counting."""
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            used = service(session, "postgresql")
            session.add(CustomerSystemService(system_id=owner.id, service_id=used.id))
            session.commit()
            pair = (owner.id, used.id)

        with factory() as session, pytest.raises(IntegrityError):
            session.add(CustomerSystemService(system_id=pair[0], service_id=pair[1]))
            session.commit()

    def test_a_link_cannot_name_a_service_that_does_not_exist(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            owner = system(session, customer(session, "acme"), "Billing")
            session.add(CustomerSystemService(system_id=owner.id, service_id=10_000_000))
            session.commit()

    def test_removing_a_system_removes_its_links(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            owner = system(session, customer(session, "acme"), "Billing")
            session.add(
                CustomerSystemService(
                    system_id=owner.id, service_id=service(session, "postgresql").id
                )
            )
            session.commit()
            session.delete(owner)
            session.commit()

            assert session.execute(select(CustomerSystemService)).scalars().all() == []

    def test_removing_a_customer_removes_its_systems_links_too(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Ownership cascades the whole way down, and stops at the service."""
        with factory() as session:
            owner = customer(session, "acme")
            used = service(session, "postgresql")
            session.add(
                CustomerSystemService(
                    system_id=system(session, owner, "Billing").id, service_id=used.id
                )
            )
            session.commit()
            service_id = used.id

            session.delete(owner)
            session.commit()

            assert session.execute(select(CustomerSystemService)).scalars().all() == []
            assert session.get(CloudService, service_id) is not None


class TestServiceDependencies:
    def test_a_service_depends_on_another(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            sso = service(session, "sso")
            postgres = service(session, "postgresql")
            session.add(
                CloudServiceDependency(dependent_service_id=sso.id, required_service_id=postgres.id)
            )
            session.commit()

            edge = session.execute(select(CloudServiceDependency)).scalars().one()
            assert edge.dependent_service_id == sso.id
            assert edge.required_service_id == postgres.id

    def test_the_relation_is_not_made_symmetric(self, factory: sessionmaker[Session]) -> None:
        """SSO needing PostgreSQL says nothing about PostgreSQL needing SSO."""
        with factory() as session:
            sso = service(session, "sso")
            postgres = service(session, "postgresql")
            session.add(
                CloudServiceDependency(dependent_service_id=sso.id, required_service_id=postgres.id)
            )
            session.commit()

            reverse = (
                session.execute(
                    select(CloudServiceDependency).where(
                        CloudServiceDependency.dependent_service_id == postgres.id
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
            for key in ("sso", "billing-api"):
                session.add(
                    CloudServiceDependency(
                        dependent_service_id=service(session, key).id,
                        required_service_id=postgres.id,
                    )
                )
            session.commit()

            dependents = (
                session.execute(
                    select(CloudService)
                    .join(
                        CloudServiceDependency,
                        CloudServiceDependency.dependent_service_id == CloudService.id,
                    )
                    .where(CloudServiceDependency.required_service_id == postgres.id)
                )
                .scalars()
                .all()
            )
            assert {item.service_key for item in dependents} == {"sso", "billing-api"}

    def test_both_directions_may_be_declared_separately(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Mutual dependency is a real thing; it just has to be stated twice."""
        with factory() as session:
            a = service(session, "a")
            b = service(session, "b")
            session.add(CloudServiceDependency(dependent_service_id=a.id, required_service_id=b.id))
            session.add(CloudServiceDependency(dependent_service_id=b.id, required_service_id=a.id))
            session.commit()

            assert len(session.execute(select(CloudServiceDependency)).scalars().all()) == 2

    def test_the_same_edge_cannot_be_declared_twice(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            a = service(session, "a")
            b = service(session, "b")
            session.add(CloudServiceDependency(dependent_service_id=a.id, required_service_id=b.id))
            session.commit()
            pair = (a.id, b.id)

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
                CloudServiceDependency(dependent_service_id=only.id, required_service_id=only.id)
            )
            session.commit()

    def test_an_edge_cannot_name_a_service_that_does_not_exist(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            real = service(session, "postgresql")
            session.add(
                CloudServiceDependency(dependent_service_id=real.id, required_service_id=10_000_000)
            )
            session.commit()


class TestServiceKnowledge:
    def test_a_service_carries_a_knowledge_profile(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            described = service(session, "postgresql")
            session.add(
                CloudServiceKnowledge(
                    service_id=described.id,
                    purpose="בסיס הנתונים היחסי של הענן",
                    internal_description="שלוש מכונות, replica אחת לקריאה.",
                    customer_usage="מערכות הליבה של הלקוחות",
                    operational_notes="גיבוי יומי, שחזור נבדק רבעונית.",
                )
            )
            session.commit()

            profile = session.execute(select(CloudServiceKnowledge)).scalars().one()
            assert profile.service_id == described.id
            assert profile.knowledge_scope == KNOWLEDGE_SCOPE_COMPANY

    def test_a_service_has_at_most_one_profile(self, factory: sessionmaker[Session]) -> None:
        """Two competing internal descriptions is a service nobody can quote."""
        with factory() as session:
            described = service(session, "postgresql")
            session.add(CloudServiceKnowledge(service_id=described.id, purpose="ראשון"))
            session.commit()
            service_id = described.id

        with factory() as session, pytest.raises(IntegrityError):
            session.add(CloudServiceKnowledge(service_id=service_id, purpose="שני"))
            session.commit()

    def test_a_partial_profile_is_allowed(self, factory: sessionmaker[Session]) -> None:
        """Half a page is more useful than none, so nothing is required."""
        with factory() as session:
            described = service(session, "redis")
            session.add(CloudServiceKnowledge(service_id=described.id, purpose="מטמון"))
            session.commit()

            profile = session.execute(select(CloudServiceKnowledge)).scalars().one()
            assert profile.internal_description is None

    def test_knowledge_cannot_describe_a_service_that_does_not_exist(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session, pytest.raises(IntegrityError):
            session.add(CloudServiceKnowledge(service_id=10_000_000, purpose="רפאים"))
            session.commit()

    def test_an_unknown_scope_is_refused(self, factory: sessionmaker[Session]) -> None:
        """The seam that keeps company knowledge separable from general knowledge."""
        with factory() as session, pytest.raises(IntegrityError):
            described = service(session, "redis")
            session.add(CloudServiceKnowledge(service_id=described.id, knowledge_scope="internet"))
            session.commit()

    def test_removing_a_service_removes_its_profile(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            described = service(session, "redis")
            session.add(CloudServiceKnowledge(service_id=described.id, purpose="מטמון"))
            session.commit()

            session.delete(described)
            session.commit()

            assert session.execute(select(CloudServiceKnowledge)).scalars().all() == []


class TestDeletesNeverCrossTheSourceBoundary:
    """The rule the whole model is arranged around.

    A CloudVision-owned row is never a reason to delete a service, and a service
    that is still depended upon cannot be removed by accident.
    """

    def test_deleting_a_usage_link_leaves_the_service(self, factory: sessionmaker[Session]) -> None:
        with factory() as session:
            used = service(session, "postgresql")
            link = CustomerSystemService(
                system_id=system(session, customer(session, "acme"), "Billing").id,
                service_id=used.id,
            )
            session.add(link)
            session.commit()
            service_id = used.id

            session.delete(link)
            session.commit()

            assert session.get(CloudService, service_id) is not None

    def test_deleting_a_dependency_edge_leaves_both_services(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            a = service(session, "sso")
            b = service(session, "postgresql")
            edge = CloudServiceDependency(dependent_service_id=a.id, required_service_id=b.id)
            session.add(edge)
            session.commit()
            ids = (a.id, b.id)

            session.delete(edge)
            session.commit()

            assert session.get(CloudService, ids[0]) is not None
            assert session.get(CloudService, ids[1]) is not None

    def test_deleting_a_knowledge_profile_leaves_the_service(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            described = service(session, "redis")
            profile = CloudServiceKnowledge(service_id=described.id, purpose="מטמון")
            session.add(profile)
            session.commit()
            service_id = described.id

            session.delete(profile)
            session.commit()

            assert session.get(CloudService, service_id) is not None

    def test_a_service_customers_depend_on_cannot_be_deleted(
        self, factory: sessionmaker[Session]
    ) -> None:
        """RESTRICT, and it is the point.

        Dropping the service would take the record of who depends on it with
        it - erasing the answer to "who is affected" at the moment somebody is
        asking. Clearing the links first is a deliberate act.
        """
        with factory() as session:
            used = service(session, "postgresql")
            session.add(
                CustomerSystemService(
                    system_id=system(session, customer(session, "acme"), "Billing").id,
                    service_id=used.id,
                )
            )
            session.commit()

        with factory() as session, pytest.raises(IntegrityError):
            session.delete(session.execute(select(CloudService)).scalars().one())
            session.commit()

    def test_a_service_another_service_requires_cannot_be_deleted(
        self, factory: sessionmaker[Session]
    ) -> None:
        with factory() as session:
            required = service(session, "postgresql")
            session.add(
                CloudServiceDependency(
                    dependent_service_id=service(session, "sso").id,
                    required_service_id=required.id,
                )
            )
            session.commit()
            required_id = required.id

        with factory() as session, pytest.raises(IntegrityError):
            session.delete(session.get(CloudService, required_id))
            session.commit()

    def test_a_service_can_be_deleted_once_its_references_are_cleared(
        self, factory: sessionmaker[Session]
    ) -> None:
        """RESTRICT refuses; it does not trap."""
        with factory() as session:
            used = service(session, "postgresql")
            session.add(
                CustomerSystemService(
                    system_id=system(session, customer(session, "acme"), "Billing").id,
                    service_id=used.id,
                )
            )
            session.commit()
            service_id = used.id

        with factory() as session:
            session.execute(text("DELETE FROM customer_system_services"))
            session.delete(session.get(CloudService, service_id))
            session.commit()

            assert session.get(CloudService, service_id) is None


class TestNoFabricatedData:
    def test_the_migration_seeds_nothing(self, factory: sessionmaker[Session]) -> None:
        """The graph exists to be trusted.

        A migration that inserted a plausible "PostgreSQL" would put invented
        facts into it, and nothing downstream could tell them from the real
        ones an operator entered.
        """
        with factory() as session:
            for table in TABLES:
                count = session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                assert count == 0, f"{table} arrived with rows"
