"""What each customer sees (#818): ``tenant_sites`` and ``tenant_device_roles``
(no rows: all), and ``tenant_site_levels``, each customer's own last level per site.

The choices are read and saved with the request's `AsyncSession`; the board build
and the customer mails use ``aconnection`` (one read a build, and the mails in the
level changes' transaction).
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import aconnection


async def _rows(db: AsyncSession, sql: str, params: dict) -> list[dict]:
    result = await db.execute(text(sql), params)
    return [dict(row) for row in result.mappings()] if result.returns_rows else []


async def read(db: AsyncSession, key: str) -> tuple[list[str], list[str]]:
    """``(site ids, roles)`` chosen for the tenant *key*; empty: all."""
    sites = await _rows(
        db,
        "SELECT site_id FROM tenant_sites WHERE tenant_key = :key ORDER BY site_id",
        {"key": key},
    )
    roles = await _rows(
        db,
        "SELECT role FROM tenant_device_roles WHERE tenant_key = :key ORDER BY role",
        {"key": key},
    )
    return [row["site_id"] for row in sites], [row["role"] for row in roles]


async def replace(db: AsyncSession, key: str, sites: list[str], roles: list[str], who: str) -> None:
    """The tenant's choice, whole: what isn't given any more is gone.  Two saves at
    once for one tenant take turns (a lock until the commit), so one wins whole."""
    await _rows(
        db, "SELECT pg_advisory_xact_lock(hashtext('tenant_visibility:' || :key))", {"key": key}
    )
    await _rows(db, "DELETE FROM tenant_sites WHERE tenant_key = :key", {"key": key})
    await _rows(db, "DELETE FROM tenant_device_roles WHERE tenant_key = :key", {"key": key})
    if sites:
        await _rows(
            db,
            "INSERT INTO tenant_sites (tenant_key, site_id, set_by) "
            "SELECT :key, site, :who FROM unnest(CAST(:sites AS text[])) AS t(site)",
            {"key": key, "sites": sites, "who": who},
        )
    if roles:
        await _rows(
            db,
            "INSERT INTO tenant_device_roles (tenant_key, role, set_by) "
            "SELECT :key, role, :who FROM unnest(CAST(:roles AS text[])) AS t(role)",
            {"key": key, "roles": roles, "who": who},
        )


async def read_all(conn: aconnection.Connection) -> dict[str, dict[str, list[str]]]:
    """``{tenant key: {"sites": [...], "roles": [...]}}`` for every tenant with a choice."""
    # One statement: both tables as one save left them, never half of another.
    rows = (
        await conn.execute(
            "SELECT tenant_key, 'sites' AS kind, site_id AS value FROM tenant_sites "
            "UNION ALL SELECT tenant_key, 'roles', role FROM tenant_device_roles"
        )
    ).fetchall()
    chosen: dict[str, dict[str, list[str]]] = {}
    for row in rows:
        chosen.setdefault(row["tenant_key"], {"sites": [], "roles": []})[row["kind"]].append(
            row["value"]
        )
    return chosen


async def lock_levels(
    conn: aconnection.Connection, keys: list[str], site_ids: list[str]
) -> dict[tuple[str, str], str]:
    """``{(tenant key, site id): level}`` stored for these, locked until the commit."""
    rows = (
        await conn.execute(
            "SELECT tenant_key, site_id, alert_level FROM tenant_site_levels "
            "WHERE tenant_key = ANY(%s) AND site_id = ANY(%s) "
            "ORDER BY tenant_key, site_id FOR UPDATE",
            (sorted(keys), sorted(site_ids)),
        )
    ).fetchall()
    return {(row["tenant_key"], row["site_id"]): row["alert_level"] for row in rows}


async def set_level(
    conn: aconnection.Connection, key: str, site_id: str, level: str, at: str
) -> None:
    await conn.execute(
        "INSERT INTO tenant_site_levels (tenant_key, site_id, alert_level, updated_at) "
        "VALUES (%s, %s, %s, %s::text::timestamptz) "
        "ON CONFLICT (tenant_key, site_id) DO UPDATE "
        "SET alert_level = EXCLUDED.alert_level, updated_at = EXCLUDED.updated_at",
        (key, site_id, level, at),
    )


async def forget_level(conn: aconnection.Connection, key: str, site_id: str) -> None:
    await conn.execute(
        "DELETE FROM tenant_site_levels WHERE tenant_key = %s AND site_id = %s", (key, site_id)
    )


async def device_roles(db: AsyncSession) -> set[str]:
    """Every device role in the last sync, case-folded."""
    rows = await _rows(
        db, "SELECT DISTINCT role FROM nautobot_device_cache WHERE coalesce(role, '') <> ''", {}
    )
    return {row["role"].strip().casefold() for row in rows}
