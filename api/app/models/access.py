"""API tokens, tenant status page links and what each tenant sees (#818).

Today's schema (version 33 of nautobot_maps/db.py), generated from it (#590):
names, types, defaults, constraints and indexes as they are, so an existing database
is adopted as is. tests/test_schema.py checks it."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ApiToken(Base):
    __tablename__ = "api_tokens"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="api_tokens_pkey"),
        UniqueConstraint("name", name="api_tokens_name_key"),
        UniqueConstraint("token_hash", name="api_tokens_token_hash_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    prefix: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    tenant: Mapped[str | None] = mapped_column(Text)
    # The identity a key belongs to (#719): its rights are the identity's. None for a
    # status token, whose access is its tenant's status page.
    identity_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("identities.id", ondelete="CASCADE")
    )
    # A status token's customer addresses for notifications (#707), comma-separated.
    notify_email: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    # How long a site is in alarm before those addresses get the mail (#729), in
    # minutes; None: at once.
    notify_after_minutes: Mapped[int | None] = mapped_column(Integer)


class StatusLink(Base):
    __tablename__ = "status_links"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_key", name="status_links_pkey"),
        UniqueConstraint("link_id", name="status_links_link_id_key"),
    )

    tenant_key: Mapped[str] = mapped_column(Text)
    link_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


# What each customer sees (#818): chosen on Share… or the Admin page by NWO or an
# admin; keyed like status_links by the case-folded tenant name.  No rows: all.


class TenantDeviceRole(Base):
    """A device role (case-folded) the tenant's status page and mails count."""

    __tablename__ = "tenant_device_roles"
    __table_args__ = (PrimaryKeyConstraint("tenant_key", "role", name="tenant_device_roles_pkey"),)

    tenant_key: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    set_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class TenantSite(Base):
    """A site (the board row's Nautobot location id) the tenant's page and mails show."""

    __tablename__ = "tenant_sites"
    __table_args__ = (PrimaryKeyConstraint("tenant_key", "site_id", name="tenant_sites_pkey"),)

    tenant_key: Mapped[str] = mapped_column(Text)
    site_id: Mapped[str] = mapped_column(Text)
    set_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class TenantSiteLevel(Base):
    """The customer's own last level at a site, as their page counts it: their mails
    follow it, not the site's level (#818)."""

    __tablename__ = "tenant_site_levels"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_key", "site_id", name="tenant_site_levels_pkey"),
    )

    tenant_key: Mapped[str] = mapped_column(Text)
    site_id: Mapped[str] = mapped_column(Text)
    alert_level: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
