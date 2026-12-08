"""What each customer sees (#818): of the sites whose tenant they are, the ones NWO
or an admin chose, and of the devices there, those of the chosen roles.  Nothing
chosen: all of them, as before.  Their status page, its API and their alarm mails
all follow it.

Applied when the board is built: a site row's ``tenant_hidden`` names the tenants
(case-folded) it is hidden from, and the chosen roles join the location's
TENANT_SCOPE_FIELD scopes (the field, more precise, wins for its tenants), so
``tenant_scoped_alerts`` gives each customer their own level and counts.  When the
choices can't be read the rows are hidden from every customer (``*``), never shown
whole.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import aconnection
from app.repositories import tenant_visibility_repository as repository

# On a row when the choices couldn't be read: no customer sees it this build.
HIDDEN_FROM_ALL = "*"
# More than any customer has; a PUT with more is refused.
MAX_CHOICES = 5000


class VisibilityError(ValueError):
    """A choice that can't be saved: the message says why."""


def key(tenant: str) -> str:
    return (tenant or "").strip().casefold()


async def load(conn: aconnection.Connection) -> dict:
    """Every tenant's choice, for one build."""
    return await repository.read_all(conn)


def site_scopes(scopes: dict, tenants: list[str], chosen: dict | None) -> dict:
    """The location's TENANT_SCOPE_FIELD *scopes* with each of its *tenants'* chosen
    roles added, where the field has none for that tenant."""
    merged = dict(scopes)
    for tenant in tenants:
        name = key(tenant)
        roles = ((chosen or {}).get(name) or {}).get("roles") or []
        if roles and name not in merged:
            merged[name] = list(roles)
    return merged


def hidden_from(site_id: str, tenants: list[str], chosen: dict | None) -> list[str]:
    """The site's tenants (case-folded) who chose sites, and not this one."""
    if chosen is None:
        return [HIDDEN_FROM_ALL]
    hidden = []
    for tenant in tenants:
        sites = (chosen.get(key(tenant)) or {}).get("sites") or []
        if sites and site_id not in sites:
            hidden.append(key(tenant))
    return sorted(set(hidden))


def hidden(row: dict, tenant: str) -> bool:
    """Whether the board *row* is hidden from *tenant*."""
    names = row.get("tenant_hidden") or []
    return HIDDEN_FROM_ALL in names or key(tenant) in names


def _rows_of(board: dict, tenant: str) -> list[dict]:
    wanted = key(tenant)
    return [
        row
        for row in board.get("alerts") or []
        if any(key(name) == wanted for name in row.get("tenants") or [row.get("tenant") or ""])
    ]


def options(board: dict, tenant: str, sites: list[str], roles: list[str]) -> dict:
    """The tenant's sites and the device roles there (from *board*), each marked chosen
    or not; a saved site or role the board no longer has is listed as not ``known``."""
    rows = _rows_of(board, tenant)
    counts: dict[str, tuple[str, int]] = {}
    for row in rows:
        for role, count in (row.get("role_counts") or {}).items():
            spelled, total = counts.get(key(role), (role, 0))
            counts[key(role)] = (spelled, total + int(count or 0))
    site_list = [
        {
            "id": row.get("id") or "",
            "name": row.get("name") or "",
            "path": row.get("ancestor_path") or row.get("parent") or "",
            "chosen": (row.get("id") or "") in sites,
            "known": True,
        }
        for row in rows
    ]
    on_board = {site["id"] for site in site_list}
    site_list += [
        {"id": site, "name": "", "path": "", "chosen": True, "known": False}
        for site in sites
        if site not in on_board
    ]
    site_list.sort(key=lambda site: (not site["known"], site["name"].lower(), site["id"]))
    role_list = [
        {"role": spelled, "devices": total, "chosen": name in roles, "known": True}
        for name, (spelled, total) in counts.items()
    ]
    role_list += [
        {"role": role, "devices": 0, "chosen": True, "known": False}
        for role in roles
        if role not in counts
    ]
    role_list.sort(key=lambda role: (not role["known"], role["role"].lower()))
    return {
        "tenant": tenant,
        "all_sites": not sites,
        "all_roles": not roles,
        "sites": site_list,
        "roles": role_list,
    }


async def read(db: AsyncSession, tenant: str) -> tuple[list[str], list[str]]:
    return await repository.read(db, key(tenant))


async def save(
    db: AsyncSession,
    tenant: str,
    board: dict,
    sites: list[str],
    roles: list[str],
    known_roles: set[str],
    who: str,
) -> None:
    """Save the tenant's choice: sites of theirs on the board, roles Nautobot has
    (*known_roles*, case-folded), or ones saved before (still shown, marked).
    Raises VisibilityError for anything else."""
    if len(sites) > MAX_CHOICES or len(roles) > MAX_CHOICES:
        raise VisibilityError(f"At most {MAX_CHOICES} sites and {MAX_CHOICES} roles")
    saved_sites, saved_roles = await read(db, tenant)
    theirs = {row.get("id") or "" for row in _rows_of(board, tenant)} | set(saved_sites)
    site_ids = sorted({site.strip() for site in sites if site.strip()})
    if unknown := [site for site in site_ids if site not in theirs]:
        raise VisibilityError(f"Not a site of tenant {tenant!r}: {', '.join(unknown[:5])}")
    role_keys = sorted({key(role) for role in roles if key(role)})
    if unknown := [role for role in role_keys if role not in known_roles | set(saved_roles)]:
        raise VisibilityError(f"No device role {', '.join(unknown[:5])} in Nautobot")
    await repository.replace(db, key(tenant), site_ids, role_keys, who)


async def device_roles(db: AsyncSession) -> set[str]:
    return await repository.device_roles(db)
