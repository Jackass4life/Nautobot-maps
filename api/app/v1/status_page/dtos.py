"""The tenant status page's answers (#449)."""

from typing import Literal

from pydantic import BaseModel, Field

from app.v1.common import dtos as common


class StatusCircuit(common.Answer):
    """One of the tenant's active circuits at a site (#511): not its provider."""

    cid: str = Field(description="The circuit ID.")
    type: str = Field(description="Its circuit type, e.g. Internet Transit; empty without one.")
    bandwidth: str = Field(description="Its commit rate, e.g. 1 Gbps; empty without one.")


class StatusDevice(common.Answer):
    """One of the tenant's own devices at a site, by name (#555): nothing else of it."""

    name: str = Field(description="Its name in Nautobot; a stack's name for a stack.")
    state: Literal["down", "maintenance", "up"]
    since: str | None = Field(description="When it went down (ISO 8601, UTC); null unless down.")


class StatusSite(common.Answer):
    name: str
    description: str | None = Field(
        description="The location's description in Nautobot, when it has one (#558)."
    )
    state: Literal["outage", "degraded", "maintenance", "unknown", "operational"]
    since: str | None = Field(description="When an outage or degradation started (ISO 8601, UTC).")
    until: str | None = Field(description="When maintenance ends, as planned.")
    address: str | None = Field(
        description="The site's physical address in Nautobot, when it has one (#493)."
    )
    latitude: float | None = Field(
        description="Where the site is, when Nautobot has its coordinates (#493)."
    )
    longitude: float | None = Field(description="With ``latitude``, or both are null.")
    network_devices: int = Field(
        description="Its monitored devices that aren't access points (#503)."
    )
    access_points: int = Field(
        description="Its monitored devices with a role in ACCESS_POINT_ROLES (#503)."
    )
    network_devices_down: int = Field(
        description="Of ``network_devices``, down now; not those in maintenance."
    )
    access_points_down: int = Field(
        description="Of ``access_points``, down now; not those in maintenance."
    )
    devices: list[StatusDevice] = Field(
        description="With STATUS_PAGE_TENANT_DEVICES, the devices whose Nautobot tenant is this one (#555), "
        "down first, then by name; else empty."
    )
    circuits: list[StatusCircuit] = Field(
        description="The tenant's active circuits that end at the site or whose description is its address (#511)."
    )


class StatusSummary(common.Answer):
    sites: int
    affected: int = Field(description="Sites in outage or degraded.")
    devices_down: int = Field(
        description="Devices down now, but not at sites in maintenance or without data (#503, #508)."
    )


class TenantStatus(common.Answer):
    tenant: str = Field(description="The tenant's name as Nautobot spells it.")
    description: str | None = Field(
        description="The tenant's description in Nautobot, when it has one (#482)."
    )
    checked_at: str = Field(description="When the board was last built (ISO 8601, UTC).")
    summary: StatusSummary
    sites: list[StatusSite] = Field(description="Worst first, then by name.")


class StatusLink(common.Answer):
    tenant: str = Field(description="The tenant, as Nautobot spells it.")
    status_link: str = Field(
        description="Its status page, /status/<id> (#500); with a status token, send /status/<id>#key=<token>."
    )


class StatusLinkReplaced(StatusLink):
    message: str = Field(
        description="What changed: the old link stopped working; the tenant's tokens still work."
    )


class StatusLinkDeleted(common.Answer):
    tenant: str
    message: str = Field(description="What changed: the link stopped working.")


class StatusLinkEntry(common.Answer):
    tenant: str = Field(
        description="As Nautobot spells it; the lower-case name the link is kept under "
        "for a tenant Nautobot no longer has."
    )
    status_link: str = Field(description="/status/<id>")
    created_at: str = Field(description="When this link was made (ISO 8601, UTC).")


class StatusLinks(common.Answer):
    links: list[StatusLinkEntry]


class VisibilitySite(common.Answer):
    """One of the tenant's sites (#818)."""

    id: str = Field(description="The site's Nautobot location id.")
    name: str = Field(description="Empty for a saved site Nautobot no longer has.")
    path: str = Field(description="Where it is, e.g. EMEA › DNK.")
    chosen: bool = Field(
        description="Chosen: the customer sees it (with no site chosen, all are seen)."
    )
    known: bool = Field(description="False: saved, but no longer the tenant's on the board.")


class VisibilityRole(common.Answer):
    """A device role at the tenant's sites (#818)."""

    role: str = Field(
        description="As Nautobot spells it; lower case for a saved role it no longer has."
    )
    devices: int = Field(description="Monitored devices of this role at the tenant's sites.")
    chosen: bool = Field(
        description="Chosen: counted for the customer (with none chosen, all are)."
    )
    known: bool = Field(description="False: saved, but no device of the tenant's sites has it now.")


class TenantVisibility(common.Answer):
    """What a customer's status page and alarm mails show (#818)."""

    tenant: str = Field(description="The tenant, as Nautobot spells it.")
    all_sites: bool = Field(description="No site chosen: every site of the tenant, new ones too.")
    all_roles: bool = Field(description="No role chosen: every monitored device there.")
    sites: list[VisibilitySite] = Field(description="The tenant's sites, by name.")
    roles: list[VisibilityRole] = Field(description="The device roles at those sites, by name.")


class TenantVisibilityChange(BaseModel):
    """The whole choice: what isn't listed any more is no longer chosen."""

    sites: list[str] = Field(
        default_factory=list, description="Site (location) ids; empty: all the tenant's sites."
    )
    roles: list[str] = Field(
        default_factory=list, description="Device roles (capitals don't matter); empty: all."
    )
