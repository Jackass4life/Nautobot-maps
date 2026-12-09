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


def upgrade_sql(name: str, monkeypatch) -> list[str]:  # type: ignore[no-untyped-def]
    """The statements a revision's upgrade runs (each ``op.execute``)."""
    module = migration(name)
    ran: list[str] = []
    monkeypatch.setattr(module.op, "execute", ran.append)
    module.upgrade()
    return ran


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
    # A role an admin made, reading help through session:basic, and one without it.
    adb.sql("INSERT INTO roles (name, label, landing) VALUES ('auditor', 'Auditor', '/')")
    adb.sql("INSERT INTO roles (name, label, landing) VALUES ('robot', 'Robot', '/')")
    adb.sql(
        "INSERT INTO permissions (scope, role_id) "
        "SELECT 'session:basic', id FROM roles WHERE name = 'auditor'"
    )
    for statement in upgrade_sql("help_permissions", monkeypatch):
        adb.sql(statement)

    roles = adb.call(role_service.load)
    assert roles.pop("auditor").scopes == {"session:basic", "help:read"}
    assert roles.pop("robot").scopes == frozenset()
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
