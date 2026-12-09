"""Roles in the database (#713): the migration's five roles are the code's, a change in
the database reaches the checks after a refresh, and a database without roles (or
none at all) leaves the built-in ones."""

import asyncio
import importlib.util
import pathlib

import pytest

from app.auth import permissions
from app.services import role_service
from tests import db as adb

API_ROOT = pathlib.Path(__file__).resolve().parents[1]


def migration(name: str):  # type: ignore[no-untyped-def]
    (path,) = API_ROOT.glob(f"alembic/versions/*_{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def migration_seed() -> list:
    return migration("roles_and_identities").SEED


def upgrade(name: str, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A revision's upgrade, run by Alembic on the test database."""
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    from tests.conftest import TEST_DATABASE_URL

    module = migration(name)

    def run(sync) -> None:  # type: ignore[no-untyped-def]
        monkeypatch.setattr(module, "op", Operations(MigrationContext.configure(sync)))
        module.upgrade()

    engine = adb.SyncEngine(TEST_DATABASE_URL)
    try:
        with engine.begin() as conn:
            conn.run_sync(run)
    finally:
        engine.dispose()


def test_the_migrations_give_the_codes_roles(monkeypatch):
    """The first revision's five roles, then the help permissions' revision (#824), run
    on the database: role by role, scope by scope, the code's."""
    empty_roles()
    for name, label, landing, text, scopes in migration_seed():
        (row,) = adb.sql(
            "INSERT INTO roles (name, label, landing, description, built_in) "
            "VALUES (%(name)s, %(label)s, %(landing)s, %(text)s, true) RETURNING id",
            {"name": name, "label": label, "landing": landing, "text": text},
        )
        adb.many(
            "INSERT INTO permissions (scope, role_id) VALUES (%(scope)s, %(role)s)",
            [{"scope": scope, "role": row["id"]} for scope in scopes],
        )
    # Roles and identities of an admin's: reading help through session:basic or a
    # wildcard covering it, or not at all (Copilot on #825).
    own = {
        "auditor": ["session:basic"],
        "wild": ["session:*"],
        "basic": ["*:basic"],
        "robot": ["alerts:ack"],
        "reader": ["session:basic", "help:*"],
    }
    for name, scopes in own.items():
        adb.sql("INSERT INTO roles (name, label, landing) VALUES (%(n)s, %(n)s, '/')", {"n": name})
        adb.sql("INSERT INTO identities (unique_name) VALUES (%(n)s)", {"n": name})
        for scope in scopes:
            adb.sql(
                "INSERT INTO permissions (scope, role_id) "
                "SELECT %(s)s, id FROM roles WHERE name = %(n)s",
                {"s": scope, "n": name},
            )
            adb.sql(
                "INSERT INTO permissions (scope, identity_id) "
                "SELECT %(s)s, id FROM identities WHERE unique_name = %(n)s",
                {"s": scope, "n": name},
            )
    upgrade("help_permissions", monkeypatch)

    gets_help = {"auditor", "wild", "basic"}
    expected = {
        name: set(scopes) | ({"help:read"} if name in gets_help else set())
        for name, scopes in own.items()
    }
    roles = adb.call(role_service.load)
    assert {name: set(roles.pop(name).scopes) for name in own} == expected
    identities = {}
    for row in adb.sql(
        "SELECT i.unique_name, p.scope FROM permissions p JOIN identities i ON i.id = p.identity_id"
    ):
        identities.setdefault(row["unique_name"], set()).add(row["scope"])
    assert identities == expected
    assert {
        name: (role.label, role.landing, role.description, set(role.scopes))
        for name, role in roles.items()
    } == {
        name: (role.label, role.landing, role.description, {str(s) for s in role.scopes})
        for name, role in permissions.DEFAULT_ROLES.items()
    }


def empty_roles():
    adb.sql("TRUNCATE roles, permissions, identities, identities_to_roles CASCADE")


@pytest.fixture
def seeded():
    """The tables as a migrated database has them (each test empties them)."""
    empty_roles()
    adb.call(role_service.seed_defaults)
    role_service.forget()


def refresh():
    asyncio.run(role_service.refresh())


def test_read_from_the_database_they_are_the_matrix(seeded):
    permissions.ROLES.clear()
    refresh()
    assert permissions.ROLES == permissions.DEFAULT_ROLES
    for name in permissions.DEFAULT_ROLES:
        assert permissions.role_permissions(name) == permissions.DEFAULT_ROLES[name].permissions


def test_a_change_in_the_database_reaches_the_checks(seeded, monkeypatch):
    refresh()
    adb.sql(
        "INSERT INTO permissions (scope, role_id) "
        "SELECT 'alerts:*', id FROM roles WHERE name = 'viewer'"
    )
    adb.sql("UPDATE roles SET label = 'Read only' WHERE name = 'viewer'")
    adb.sql("INSERT INTO roles (name, label, landing) VALUES ('auditor', 'Auditor', '/')")
    # Within CACHE_SECONDS: the copy stands.
    monkeypatch.setattr(role_service, "CACHE_SECONDS", 30.0)
    refresh()
    assert "alerts:ack" not in permissions.role_permissions("viewer")
    role_service.forget()
    refresh()
    assert "alerts:ack" in permissions.role_permissions("viewer")
    assert permissions.ROLES["viewer"].label == "Read only"
    assert permissions.ROLES["auditor"].scopes == frozenset()


def test_without_roles_in_the_database_the_built_in_ones(caplog):
    empty_roles()
    permissions.ROLES.clear()
    role_service.forget()
    refresh()
    assert permissions.ROLES == permissions.DEFAULT_ROLES
    assert "No roles in the database" in caplog.text


def test_an_unreadable_database_keeps_the_last_ones(seeded, monkeypatch, caplog):
    refresh()
    permissions.ROLES["viewer"] = permissions.RoleDef("Kept", "/", frozenset())

    async def broken(conn):
        raise OSError("down")

    monkeypatch.setattr(role_service, "load", broken)
    role_service.forget()
    refresh()
    assert permissions.ROLES["viewer"].label == "Kept"
    assert "Roles could not be read, the last ones kept: OSError" in caplog.text


def test_seed_defaults_only_into_an_empty_table():
    empty_roles()
    assert adb.call(role_service.seed_defaults) == 5
    assert adb.call(role_service.seed_defaults) == 0
    assert adb.sql("SELECT count(*) AS n FROM roles WHERE built_in")[0]["n"] == 5
