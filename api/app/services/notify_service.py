"""Notifications when a site's alert level changes (#282).

A level change that crosses ``NOTIFY_MIN_LEVEL`` (a site becomes Critical,
or drops back below it) is written to ``notification_outbox`` in the same
transaction that records the change, one row per configured channel.  The
background scheduler, which runs in one process at a time, sends what is
due; rows are claimed with ``FOR UPDATE SKIP LOCKED``, so overlapping
senders never take the same row.  Delivery is at least once: a crash after
the receiver accepted a message but before "sent" is saved resends it, so
every event carries a stable ``id`` receivers can use to drop duplicates.
Failures are retried per row with a growing delay and given up after
``MAX_ATTEMPTS``.  More than ``NOTIFY_SUMMARY_THRESHOLD`` messages due at
once for a channel go out as summaries of at most ``SUMMARY_MAX_EVENTS``.

Channels: a generic JSON webhook (optionally signed), a Microsoft Teams
Workflows webhook (Adaptive Card) and email (SMTP).  Customers (#707): a status
token's notification addresses get their own, customer-safe mail about their
tenant's sites (``customer_email``, one row per address), with SMTP_HOST alone.
A customer's alarm waits the token's ``notify_after_minutes`` (#729) and is
cancelled when the site is back first; one alarm per outage, and a recovery only
after an alarm that went out.  Webhook URLs and SMTP
passwords are secrets: errors are logged and reported without them.

Ported from nautobot_maps/notify.py (#602): only the imports changed.
"""

import asyncio
import hashlib
import hmac
import html
import json
import os
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import httpx
from loguru import logger

from app.clients import http
from app.core.settings import settings
from app.db import aconnection
from app.db import connection as db
from app.repositories import tenant_visibility_repository as visibility_store
from app.services import inventory_service as inventory
from app.services import itsm_service as itsm
from app.services import status_service as status
from app.utils import timeutil

LEVEL_RANK = {"ok": 0, "no_data": 0, "low": 1, "medium": 2, "critical": 3}
LEVEL_LABEL = {
    "ok": "OK",
    "no_data": "No data",
    "low": "Low",
    "medium": "Medium",
    "critical": "Critical",
    "maintenance": "Maintenance",
}
CHANNELS = ("webhook", "teams", "email", "customer_email")
CUSTOMER_CHANNEL = "customer_email"
MAX_ATTEMPTS = 10
# Delay before attempt n+1 (minutes), capped at the last value.
RETRY_MINUTES = (1, 2, 5, 10, 15, 30)
SEND_TIMEOUT_SECONDS = 10
KEEP_DAYS = 30
MAX_DEVICES_IN_MESSAGE = 20
# Events per summary message: keeps a backlog within webhook, Teams and mail size limits.
SUMMARY_MAX_EVENTS = 25
# NOTIFY_LOG_FILE (#806): rotated at this size, keeping .1 to .5.
LOG_FILE_MAX_BYTES = 10 * 1024 * 1024
LOG_FILE_KEEP = 5


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def configured_channels() -> list[str]:
    channels = []
    if settings.NOTIFY_WEBHOOK_URL:
        channels.append("webhook")
    if settings.NOTIFY_TEAMS_WEBHOOK_URL:
        channels.append("teams")
    if settings.NOTIFY_EMAIL_TO and settings.SMTP_HOST:
        channels.append("email")
    return channels


def customer_mail_on() -> bool:
    """Whether customers' addresses (status tokens', #707) can be mailed."""
    return bool(settings.SMTP_HOST)


def event_kind(from_level: str, to_level: str, tier: str = "") -> str | None:
    """ "alarm" when a site reaches the minimum level or worse (or gets worse
    above it), "recovery" when it drops below it, otherwise None.  The
    minimum is NOTIFY_MIN_LEVEL, or the site's tier's (#293)."""
    # Going into maintenance is planned (#283): no message.  Coming out of it
    # counts from "nothing": still Critical when it ends is an alarm.
    if to_level == "maintenance":
        return None
    minimum = LEVEL_RANK[
        settings.NOTIFY_MIN_LEVEL_BY_TIER.get((tier or "").lower(), settings.NOTIFY_MIN_LEVEL)
    ]
    before, after = LEVEL_RANK.get(from_level, 0), LEVEL_RANK.get(to_level, 0)
    if after >= minimum and after > before:
        return "alarm"
    if before >= minimum > after:
        return "recovery"
    return None


def dropped_below_minimum(from_level: str, to_level: str, tier: str = "") -> bool:
    """The level went down and is below the site's minimum now, but was below it before too."""
    if to_level == "maintenance":
        return False
    minimum = LEVEL_RANK[
        settings.NOTIFY_MIN_LEVEL_BY_TIER.get((tier or "").lower(), settings.NOTIFY_MIN_LEVEL)
    ]
    before, after = LEVEL_RANK.get(from_level, 0), LEVEL_RANK.get(to_level, 0)
    return after < before and before < minimum


def in_alarm(level: str, tier: str = "") -> bool:
    """Whether *level* is at the site's minimum or worse (not maintenance)."""
    if level == "maintenance":
        return False
    minimum = LEVEL_RANK[
        settings.NOTIFY_MIN_LEVEL_BY_TIER.get((tier or "").lower(), settings.NOTIFY_MIN_LEVEL)
    ]
    return LEVEL_RANK.get(level, 0) >= minimum


def tenant_matches(tenants: list[str]) -> bool:
    if not settings.NOTIFY_TENANTS:
        return True
    return any((tenant or "").strip().lower() in settings.NOTIFY_TENANTS for tenant in tenants)


def build_event(kind: str, from_level: str, to_level: str, site: dict, changed_at: str) -> dict:
    """What a message says, from the site's board row at the moment of the change."""
    devices = site.get("down_devices") or []
    cases = sorted({case for device in devices for case in (device.get("case_numbers") or [])})
    # From every device, before the list is cut to MAX_DEVICES_IN_MESSAGE (#285).
    likely_cause = {
        "cores": [
            device.get("device_name") or device.get("device_id") or ""
            for device in devices
            if device.get("core")
        ],
        "behind": sum(1 for device in devices if device.get("probable_cause")),
    }
    site_id = site.get("id") or ""
    return {
        # The same on every channel and every resend: receivers can drop duplicates.
        "id": hashlib.sha256(
            f"{site_id}|{changed_at}|{from_level}|{to_level}".encode()
        ).hexdigest()[:32],
        "type": kind,
        "changed_at": changed_at,
        "level": to_level,
        "previous_level": from_level,
        "site": {
            "id": site_id,
            "name": site.get("name") or "",
            "path": status.site_path(site),
            "address": status.site_address(site),
            "tenants": status.site_tenants(site),
        },
        "reason": site.get("alert_reason") or "",
        "tier": site.get("tier") or "",
        "down_device_count": site.get("down_device_count") or len(devices),
        "device_count": site.get("device_count") or 0,
        "down_devices": [
            {
                "name": device.get("device_name") or device.get("device_id") or "",
                "ip": device.get("device_ip") or "",
                "role": device.get("role") or "",
                "down_since": device.get("down_started_at") or "",
                "cases": device.get("case_numbers") or [],
                # The likely cause (#285): a core device, or what one is behind.
                "core": bool(device.get("core")),
                "probable_cause": device.get("probable_cause") or "",
            }
            for device in devices[:MAX_DEVICES_IN_MESSAGE]
        ],
        "cases": cases,
        "likely_cause": likely_cause,
        "board_url": board_url(),
    }


def board_url() -> str:
    return f"{settings.NOTIFY_BOARD_URL}/alerts" if settings.NOTIFY_BOARD_URL else ""


async def enqueue_change(
    conn: aconnection.Connection,
    site_id: str,
    from_level: str,
    to_level: str,
    site: dict | None,
    changed_at: str,
    quiet_recovery: bool = False,
) -> int:
    """Queue messages for one level change, inside the caller's transaction.

    *quiet_recovery*: the level dropped because devices went into
    maintenance (#283), which is planned, not a recovery to announce.
    Returns how many rows were queued: one per configured channel.  Customers'
    mails follow their own level, not the site's: ``enqueue_customer_changes``.
    """
    channels = configured_channels()
    if not channels:
        return 0
    tier = (site or {}).get("tier") or ""
    kind = event_kind(from_level, to_level, tier)
    if kind is None and site_id and dropped_below_minimum(from_level, to_level, tier):
        # The alarm went out under another threshold (the site's tier changed
        # since, #293): its end is still a recovery.
        row = (
            await conn.execute(
                "SELECT kind FROM notification_outbox WHERE site_id = %s AND channel <> %s "
                "ORDER BY id DESC LIMIT 1",
                (site_id, CUSTOMER_CHANNEL),
            )
        ).fetchone()
        if row is not None and row["kind"] == "alarm":
            kind = "recovery"
    if kind is None or (quiet_recovery and kind == "recovery"):
        return 0
    site = site or {"id": site_id}
    queued = 0
    if tenant_matches(status.site_tenants(site)):
        payload = json.dumps(
            build_event(kind, from_level, to_level, site, changed_at), sort_keys=True
        )
        for channel in channels:
            await _queue(conn, channel, kind, site_id, payload, changed_at)
        queued += len(channels)
    return queued


async def _customer_addresses(
    conn: aconnection.Connection,
) -> dict[str, dict[str, tuple[str, int]]]:
    """``{tenant key: {lowercase address: (address, wait in minutes)}}`` from the active
    status tokens with addresses (#707), each address with the shortest wait of its
    tenant's tokens (#729)."""
    rows = (
        await conn.execute(
            "SELECT tenant, notify_email, notify_after_minutes FROM api_tokens "
            "WHERE role = 'status' "
            "AND notify_email <> '' AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > %s)",
            (_now(),),
        )
    ).fetchall()
    found: dict[str, dict[str, tuple[str, int]]] = {}
    for row in rows:
        key = (row["tenant"] or "").strip().casefold()
        if not key:
            continue
        # None: saved without a wait, at once.
        wait = row["notify_after_minutes"] or 0
        addresses = found.setdefault(key, {})
        for address in (part.strip() for part in row["notify_email"].split(",")):
            if not address:
                continue
            spelled, before = addresses.get(address.lower(), (address, wait))
            addresses[address.lower()] = (spelled, min(wait, before))
    return found


async def enqueue_customer_changes(
    conn: aconnection.Connection,
    before: dict[str, str | None],
    sites: dict[str, dict],
    changed_at: str,
    quiet_sites: set[str] | None = None,
    edited_sites: set[str] | None = None,
    quiet_tenants: set[tuple[str, str]] | None = None,
) -> int:
    """Queue the customers' mails for this build, in the caller's transaction (#818).

    Each customer with addresses (their status tokens') is mailed about a site when
    *their own* level there crosses the threshold: of the device roles they see, at the
    sites they see (``status.customer_level``); a change of the site's level that
    isn't theirs (another customer's devices, a role or site they weren't given)
    mails nobody.  Their last level is kept per site (``tenant_site_levels``); without
    one yet, the site's level before this build (*before*; None: a new site) stands
    in when the customer sees the whole site (their level is the site's then), so the
    first build after the upgrade sends nothing new; a customer with roles of their
    own only gets their level stored then.  *sites*: each site's board row with its
    level this build; *quiet_sites*: dropped into maintenance (no recovery), and
    *quiet_tenants* ``(tenant key, site id)`` the same for a customer's own roles;
    *edited_sites*: only a criticality edit changed them (#377).
    Returns how many mails were queued."""
    if not customer_mail_on() or not sites:
        return 0
    addresses = await _customer_addresses(conn)
    if not addresses:
        return 0
    levels: dict[tuple[str, str], tuple[str, str | None]] = {}
    for site_id, row in sites.items():
        for tenant in status.site_tenants(row):
            key = tenant.strip().casefold()
            if key in addresses:
                levels[(key, site_id)] = (tenant, status.customer_level(row, tenant))
    if not levels:
        return 0
    stored = await visibility_store.lock_levels(
        conn, sorted({key for key, _ in levels}), sorted({site for _, site in levels})
    )
    queued = 0
    for (key, site_id), (tenant, level) in sorted(levels.items()):
        previous = stored.get((key, site_id))
        scoped = key in (sites[site_id].get("tenant_alerts") or {})
        if level is None:
            # Not theirs to see now: forgotten, so it starts afresh if it is again,
            # and an alarm still waiting for its time never goes out.
            if previous is not None:
                await visibility_store.forget_level(conn, key, site_id)
                await _cancel_pending_alarms(conn, tenant, site_id, addresses[key])
            continue
        if previous == level:
            continue
        await visibility_store.set_level(conn, key, site_id, level, changed_at)
        if previous is None and not scoped:
            previous = before.get(site_id)
        if previous is None or previous == level or site_id in (edited_sites or ()):
            continue
        quiet = (
            (key, site_id) in (quiet_tenants or ()) if scoped else site_id in (quiet_sites or ())
        )
        queued += await _enqueue_customer(
            conn,
            tenant,
            addresses[key],
            previous,
            level,
            sites[site_id],
            changed_at,
            quiet_recovery=quiet,
        )
    return queued


async def _enqueue_customer(
    conn: aconnection.Connection,
    tenant: str,
    addresses: dict[str, tuple[str, int]],
    from_level: str,
    to_level: str,
    site: dict,
    changed_at: str,
    quiet_recovery: bool = False,
) -> int:
    """One customer's mails for their level's change at *site*: the rules of #707 and
    #729 (one alarm per outage, the wait, a recovery only after a sent alarm)."""
    site_id = site.get("id") or ""
    tier = site.get("tier") or ""
    if not in_alarm(to_level, tier):
        # Back up (or in maintenance) before their alarm went out (#729): it never
        # does, and no recovery follows.
        await _cancel_pending_alarms(conn, tenant, site_id, addresses)
    kind = event_kind(from_level, to_level, tier)
    if kind is None and dropped_below_minimum(from_level, to_level, tier):
        kind = "recovery"  # sent only to those whose last mail was a sent alarm
    if kind is None or (quiet_recovery and kind == "recovery"):
        return 0
    last = await _last_customer_mails(conn, site_id, tenant)
    payload = json.dumps(
        await customer_event_for(conn, kind, from_level, to_level, site, changed_at, tenant),
        sort_keys=True,
    )
    queued = 0
    for lowered, (recipient, delay) in sorted(addresses.items()):
        before = last.get(lowered)
        alarm_out = before is not None and before["kind"] == "alarm"
        if kind == "alarm":
            # One alarm per outage (#729): not while one waits or went out.
            if alarm_out and before["status"] in ("pending", "sent"):
                continue
            due = (timeutil.parse_iso_datetime(changed_at) or _now()) + timedelta(minutes=delay)
        else:
            # A recovery only for an alarm the customer got.
            if not (alarm_out and before["status"] == "sent"):
                continue
            due = None
        await _queue(conn, CUSTOMER_CHANNEL, kind, site_id, payload, changed_at, recipient, due)
        queued += 1
    return queued


# A customer mail is about these tenants (its payload's, #818): one address of two
# customers at a shared site keeps each customer's outage apart.
_FOR_TENANT = (
    "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
    "coalesce(payload_json::jsonb -> 'tenants', '[]'::jsonb)) AS t(name) "
    "WHERE lower(t.name) = lower(%s))"
)


async def _last_customer_mails(
    conn: aconnection.Connection, site_id: str, tenant: str
) -> dict[str, dict]:
    """Each address's last customer mail about *site_id* for *tenant* (cancelled ones
    aside), by lowercase address: its ``kind`` and ``status``."""
    rows = (
        await conn.execute(
            "SELECT DISTINCT ON (lower(recipient)) lower(recipient) AS address, kind, status "
            "FROM notification_outbox WHERE channel = %s AND site_id = %s "
            f"AND status <> 'cancelled' AND {_FOR_TENANT} ORDER BY lower(recipient), id DESC",
            (CUSTOMER_CHANNEL, site_id, tenant),
        )
    ).fetchall()
    return {row["address"]: row for row in rows}


async def _cancel_pending_alarms(
    conn: aconnection.Connection, tenant: str, site_id: str, addresses: dict
) -> None:
    """*tenant*'s alarm mails about *site_id* still waiting for their time: never sent."""
    await conn.execute(
        "UPDATE notification_outbox SET status = 'cancelled' WHERE channel = %s "
        "AND site_id = %s AND kind = 'alarm' AND status = 'pending' "
        f"AND lower(recipient) = ANY(%s) AND {_FOR_TENANT}",
        (CUSTOMER_CHANNEL, site_id, sorted(addresses), tenant),
    )


async def _queue(
    conn: aconnection.Connection,
    channel: str,
    kind: str,
    site_id: str,
    payload: str,
    changed_at: str,
    recipient: str = "",
    due: datetime | None = None,
) -> None:
    """One message to send from *due* on (default: at once, *changed_at*)."""
    await conn.execute(
        "INSERT INTO notification_outbox (channel, kind, site_id, payload_json, recipient, "
        "created_at, next_attempt_at) "
        "VALUES (%s, %s, %s, %s, %s, %s::text::timestamptz, %s::text::timestamptz)",
        (
            channel,
            kind,
            site_id,
            payload,
            recipient,
            changed_at,
            due.isoformat() if due is not None else changed_at,
        ),
    )


async def customer_event_for(
    conn: aconnection.Connection,
    kind: str,
    from_level: str,
    to_level: str,
    site: dict,
    changed_at: str,
    tenant: str,
) -> dict:
    """A customer mail's content for *tenant* (#707): what their status page shows
    about the site, and only that (#763): ``status.tenant_site``, the page's own
    entry, with its circuits; no IPs, roles, cases or board.  *from_level* and
    *to_level* are the customer's own (#818)."""
    links = await _status_links(conn, [tenant.casefold()])
    entry = status.tenant_site(site, tenant, changed_at)
    if entry is not None:
        entry["circuits"] = await _site_circuits(conn, tenant, site)
    return customer_event(
        kind, from_level, to_level, site, changed_at, [tenant], links, {tenant: entry}
    )


async def _site_circuits(conn: aconnection.Connection, tenant: str, row: dict) -> list[dict]:
    """The tenant's circuits at the site, as its status page lists them (#511, #763)."""
    circuits = await inventory.read_tenant_circuits(conn, tenant)
    if not circuits:
        return []
    where = {location for circuit in circuits for location in circuit.get("location_ids") or []}
    parents = await inventory.read_location_parents(conn, where | {row.get("id") or ""})
    return status.site_circuits([row], circuits, parents).get(row.get("id") or "", [])


async def _status_links(conn: aconnection.Connection, keys: list[str]) -> dict[str, str]:
    """Each case-folded tenant's status page address, when it has a link and
    NOTIFY_BOARD_URL says where the app is."""
    if not settings.NOTIFY_BOARD_URL or not keys:
        return {}
    rows = (
        await conn.execute(
            "SELECT tenant_key, link_id FROM status_links WHERE tenant_key = ANY(%s)", (keys,)
        )
    ).fetchall()
    return {
        row["tenant_key"]: f"{settings.NOTIFY_BOARD_URL}/status/{row['link_id']}" for row in rows
    }


def customer_event(
    kind: str,
    from_level: str,
    to_level: str,
    site: dict,
    changed_at: str,
    tenants: list[str],
    links: dict[str, str],
    pages: dict[str, dict | None] | None = None,
) -> dict:
    """A customer mail's content (#707): the site, the change, what each of the
    address's tenants sees about it on its status page (#763) and the page's link."""
    pages = pages or {}
    site_id = site.get("id") or ""
    return {
        "id": hashlib.sha256(
            f"{site_id}|{changed_at}|{from_level}|{to_level}|{'|'.join(tenants)}".encode()
        ).hexdigest()[:32],
        "type": kind,
        "changed_at": changed_at,
        # The customer's own level (#818), not the site's.
        "level": to_level,
        "previous_level": from_level,
        "site": {
            "id": site_id,
            "name": site.get("name") or "",
            "address": status.site_address(site),
        },
        "tenants": tenants,
        # Each tenant's entry from its status page; a tenant with nothing monitored
        # there has none.
        "status": [{"tenant": t, **pages[t]} for t in tenants if pages.get(t)],
        "status_pages": [links[t.casefold()] for t in tenants if t.casefold() in links],
    }


# ---------------------------------------------------------------------------
# Message text
# ---------------------------------------------------------------------------


def title(event: dict) -> str:
    site = event["site"]["name"] or event["site"]["id"]
    level = LEVEL_LABEL.get(event["level"], event["level"])
    if event["type"] == "recovery":
        return f"✅ {site} recovered (now {level})"
    if event["type"] == "test":
        return "Nautobot Maps test notification"
    return f"🔴 {site} is {level}"


def summary_title(events: list[dict]) -> str:
    alarms = sum(1 for event in events if event["type"] == "alarm")
    recoveries = len(events) - alarms
    parts = []
    if alarms:
        parts.append(f"{alarms} site{'s' if alarms != 1 else ''} in alarm")
    if recoveries:
        parts.append(f"{recoveries} recovered")
    return "Nautobot Maps: " + ", ".join(parts)


def readable_time(value: str) -> str:
    """ "2026-10-09 08:09 UTC" for people; the webhook keeps the exact ISO time."""
    parsed = timeutil.parse_iso_datetime(value) if value else None
    if parsed is None:
        return value or ""
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.strftime("%Y-%m-%d %H:%M UTC")


def detail_lines(event: dict) -> list[str]:
    """The message body as lines of plain text."""
    if event["type"] == "test":
        return ["Notifications from Nautobot Maps reach this channel."]
    site = event["site"]
    lines = []
    if site["path"]:
        lines.append(f"Location: {site['path']}")
    if site["address"]:
        lines.append(f"Address: {site['address']}")
    if site["tenants"]:
        lines.append(f"Tenants: {', '.join(site['tenants'])}")
    lines.append(
        f"Level: {LEVEL_LABEL.get(event['previous_level'], event['previous_level'])} → "
        f"{LEVEL_LABEL.get(event['level'], event['level'])}"
    )
    if event.get("tier"):
        lines.append(f"Tier: {event['tier'].capitalize()}")
    if event["reason"]:
        lines.append(f"Reason: {event['reason']}")
    if event["type"] == "alarm":
        lines.append(
            f"Down: {event['down_device_count']} of {event['device_count']} monitored devices"
        )
        cause = likely_cause_text(event)
        if cause:
            lines.append(f"Likely cause: {cause}")
        for device in event["down_devices"]:
            parts = [device["name"], device["ip"], device["role"]]
            if device.get("core"):
                parts.append("core")
            if device.get("probable_cause"):
                parts.append(f"likely caused by {device['probable_cause']}")
            if device["down_since"]:
                parts.append(f"down since {readable_time(device['down_since'])}")
            if device["cases"]:
                parts.append(f"case {', '.join(device['cases'])}")
            lines.append("- " + " | ".join(part for part in parts if part))
        lines.append(
            f"Cases: {', '.join(_case_text(case) for case in event['cases'])}"
            if event["cases"]
            else "Cases: none yet"
        )
    if event["board_url"]:
        lines.append(f"Board: {event['board_url']}")
    return lines


def _case_text(case: str) -> str:
    """ "INC-1 (https://itsm…/INC-1)" with CASE_URL_TEMPLATE (#289), else the number."""
    url = itsm.case_url(case)
    return f"{case} ({url})" if url else case


def likely_cause_text(event: dict) -> str:
    """ "core-rt01 down; 2 other devices probably behind it", or "" (#285)."""
    # Counted from every device when the event was made (older queued events: the listed ones).
    likely_cause = event.get("likely_cause") or {
        "cores": [device["name"] for device in event["down_devices"] if device.get("core")],
        "behind": sum(1 for device in event["down_devices"] if device.get("probable_cause")),
    }
    cores, behind = likely_cause["cores"], likely_cause["behind"]
    if not cores or not behind:
        return ""
    return f"{', '.join(cores)} down; {behind} other device{'s' if behind != 1 else ''} probably behind it"


def summary_lines(events: list[dict]) -> list[str]:
    lines = []
    for event in events:
        site = event["site"]["name"] or event["site"]["id"]
        level = LEVEL_LABEL.get(event["level"], event["level"])
        mark = "✅" if event["type"] == "recovery" else "🔴"
        extra = ""
        if event["type"] == "alarm":
            cause = likely_cause_text(event)
            extra = (
                f" ({event['down_device_count']} down; likely cause: {cause})"
                if cause
                else f" ({event['down_device_count']} down)"
            )
        tier = f" [{event['tier'].capitalize()}]" if event.get("tier") else ""
        lines.append(f"{mark} {site}{tier}: {level}{extra}")
    url = next((event["board_url"] for event in events if event["board_url"]), "")
    if url:
        lines.append(f"Board: {url}")
    return lines


# The status page's words for a state (web/utils/status.ts STATE_LABELS, #763).
STATE_LABEL = {
    "operational": "Operational",
    "degraded": "Degraded",
    "outage": "Outage",
    "maintenance": "Planned maintenance",
    "unknown": "No data",
}


def customer_state(event: dict) -> str:
    """The site's state in the page's words: the (first) tenant's, else the level's.
    Mails queued before #763 have no "status": the board's level then."""
    entries = event.get("status") or []
    state = entries[0]["state"] if entries else status.STATES.get(event["level"], "unknown")
    return STATE_LABEL.get(state, STATE_LABEL["unknown"])


def customer_title(event: dict) -> str:
    site = event["site"]["name"] or event["site"]["id"]
    state = customer_state(event)
    if event["type"] == "recovery":
        return f"✅ {site} recovered: {state}"
    return f"🔴 {site}: {state}"


def _count(total: int, down: int, word: str) -> str:
    noun = word if total == 1 else f"{word}s"
    return f"{down} of {total} {noun} down" if down else f"{total} {noun}"


def site_devices(entry: dict) -> str:
    """ "2 of 10 network devices down · 12 access points", as the page says it
    (web/utils/status.ts siteDevices): nothing down in maintenance or without data."""
    quiet = entry["state"] in ("maintenance", "unknown")
    parts = [
        _count(entry[total], 0 if quiet else entry[down], word)
        for total, down, word in (
            ("network_devices", "network_devices_down", "network device"),
            ("access_points", "access_points_down", "access point"),
        )
        if entry[total]
    ]
    return " · ".join(parts)


def _entry_lines(entry: dict) -> list[str]:
    """One tenant's status page entry for the site, as lines (#763)."""
    state = STATE_LABEL.get(entry["state"], STATE_LABEL["unknown"])
    if entry.get("since"):
        state += f" since {readable_time(entry['since'])}"
    elif entry.get("until"):
        state += f" until {readable_time(entry['until'])}"
    lines = [f"Status: {state}"]
    if entry.get("description"):
        lines.append(f"About: {entry['description']}")
    if devices := site_devices(entry):
        lines.append(f"Devices: {devices}")
    for device in entry.get("devices") or []:
        when = f" since {readable_time(device['since'])}" if device.get("since") else ""
        lines.append(f"  {device['name']}: {device['state']}{when}")
    for circuit in entry.get("circuits") or []:
        text = " · ".join(
            part for part in (circuit["cid"], circuit["type"], circuit["bandwidth"]) if part
        )
        lines.append(f"Circuit: {text}")
    return lines


def customer_lines(event: dict) -> list[str]:
    """A customer mail's body (#707): what their status page shows about the site
    (#763), nothing more."""
    lines = [f"Site: {event['site']['name'] or event['site']['id']}"]
    if event["site"]["address"]:
        lines.append(f"Address: {event['site']['address']}")
    entries = event.get("status") or []
    for entry in entries:
        if len(event["tenants"]) > 1:
            lines += ["", f"Customer: {entry['tenant']}"]
        elif event["tenants"]:
            lines.append(f"Customer: {entry['tenant']}")
        lines += _entry_lines(entry)
    if not entries:
        if event["tenants"]:
            lines.append(f"Customer: {', '.join(event['tenants'])}")
        lines.append(f"Status: {customer_state(event)}")
    lines.append(f"Time: {readable_time(event['changed_at'])}")
    lines += _status_page_lines(event["status_pages"])
    return lines


def customer_summary_title(events: list[dict]) -> str:
    return summary_title(events).replace("Nautobot Maps: ", "Your sites: ", 1)


def customer_summary_lines(events: list[dict]) -> list[str]:
    lines = []
    for event in events:
        site = event["site"]["name"] or event["site"]["id"]
        mark = "✅" if event["type"] == "recovery" else "🔴"
        devices = "; ".join(filter(None, (site_devices(e) for e in event.get("status") or [])))
        line = f"{mark} {site}: {customer_state(event)} ({readable_time(event['changed_at'])})"
        lines.append(f"{line} · {devices}" if devices else line)
    pages = sorted({page for event in events for page in event["status_pages"]})
    return lines + _status_page_lines(pages)


def _status_page_lines(pages: list[str]) -> list[str]:
    # The key isn't stored, so the link is without it: the customer's own link opens it.
    if not pages:
        return []
    label = "Status page" if len(pages) == 1 else "Status pages"
    return [f"{label} (open it with the link you were given): {', '.join(pages)}"]


# ---------------------------------------------------------------------------
# Channels
# ---------------------------------------------------------------------------


class SendError(Exception):
    """A channel failed; the message never contains a URL or password."""


def _post(url: str, **kwargs) -> httpx.Response:
    """Not retried (a resent alert would arrive twice): the client, not http.request.
    Called as ``notify._post()`` so tests can replace it."""
    return http.client().post(url, **kwargs)


def _post_json(url: str, body: bytes, headers: dict) -> None:
    try:
        resp = _post(
            url,
            content=body,
            headers={"Content-Type": "application/json", **headers},
            timeout=SEND_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        # httpx's messages include the URL, which holds the webhook's secret.
        raise SendError(type(exc).__name__) from None
    if not 200 <= resp.status_code < 300:
        raise SendError(f"HTTP {resp.status_code}")


def send_webhook(message: dict) -> None:
    body = json.dumps(message, sort_keys=True).encode("utf-8")
    headers = {}
    if settings.NOTIFY_WEBHOOK_SECRET:
        digest = hmac.new(
            settings.NOTIFY_WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        headers["X-Nautobot-Maps-Signature"] = f"sha256={digest}"
    _post_json(settings.NOTIFY_WEBHOOK_URL, body, headers)


def teams_card(heading: str, lines: list[str], url: str, kind: str) -> dict:
    """An Adaptive Card in the shape a Teams Workflows webhook posts to a channel."""
    color = {"recovery": "Good", "alarm": "Attention"}.get(kind, "Default")
    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {
                "type": "TextBlock",
                "text": heading,
                "weight": "Bolder",
                "size": "Medium",
                "wrap": True,
                "color": color,
            },
            *(
                {"type": "TextBlock", "text": line, "wrap": True, "spacing": "None"}
                for line in lines
            ),
        ],
    }
    if url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open the alert board", "url": url}]
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card,
            }
        ],
    }


def send_teams(heading: str, lines: list[str], url: str, kind: str) -> None:
    body = json.dumps(teams_card(heading, lines, url, kind)).encode("utf-8")
    _post_json(settings.NOTIFY_TEAMS_WEBHOOK_URL, body, {})


def send_email(heading: str, lines: list[str], to: str = "") -> None:
    """To NOTIFY_EMAIL_TO, or to *to* alone (a customer, #707: never with others)."""
    message = EmailMessage()
    message["Subject"] = heading
    message["From"] = settings.SMTP_FROM or settings.SMTP_USERNAME or "nautobot-maps@localhost"
    message["To"] = to or ", ".join(settings.NOTIFY_EMAIL_TO)
    message.set_content("\n".join(lines))
    message.add_alternative(
        f"<h3>{html.escape(heading)}</h3>"
        + "".join(f"<div>{html.escape(line)}</div>" for line in lines),
        subtype="html",
    )
    try:
        with smtplib.SMTP(
            settings.SMTP_HOST, settings.SMTP_PORT, timeout=SEND_TIMEOUT_SECONDS
        ) as smtp:
            if settings.SMTP_STARTTLS:
                smtp.starttls()
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise SendError(type(exc).__name__) from None


def subject(channel: str, events: list[dict]) -> str:
    """The message's title (a mail's subject) for one event or a summary."""
    if channel == CUSTOMER_CHANNEL:
        return customer_title(events[0]) if len(events) == 1 else customer_summary_title(events)
    return title(events[0]) if len(events) == 1 else summary_title(events)


def recipients(channel: str, recipient: str = "") -> str:
    """Who a message on *channel* goes to, as the log says it: the mail addresses;
    "" for webhook and Teams."""
    if channel == CUSTOMER_CHANNEL:
        return recipient
    if channel == "email":
        return ", ".join(settings.NOTIFY_EMAIL_TO)
    return ""


def deliver(channel: str, events: list[dict], recipient: str = "") -> None:
    """Send one message (or one summary for several events) on *channel*; a customer
    mail to *recipient*."""
    if channel == CUSTOMER_CHANNEL:
        if not recipient:
            raise SendError("no recipient")
        if len(events) == 1:
            send_email(subject(channel, events), customer_lines(events[0]), recipient)
        else:
            send_email(subject(channel, events), customer_summary_lines(events), recipient)
        return
    heading = subject(channel, events)
    if len(events) == 1:
        lines = detail_lines(events[0])
        kind, url = events[0]["type"], events[0]["board_url"]
        webhook_body = events[0]
    else:
        lines = summary_lines(events)
        kind = "alarm" if any(event["type"] == "alarm" for event in events) else "recovery"
        url = next((event["board_url"] for event in events if event["board_url"]), "")
        webhook_body = {"type": "summary", "events": events}
    if channel == "webhook":
        send_webhook(webhook_body)
    elif channel == "teams":
        send_teams(heading, lines, url, kind)
    elif channel == "email":
        send_email(heading, lines)
    else:
        raise SendError(f"unknown channel {channel}")


# ---------------------------------------------------------------------------
# Sending what is due
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return timeutil.parse_iso_datetime(timeutil.iso_utc_now())


def retry_delay(attempts: int) -> timedelta:
    return timedelta(minutes=RETRY_MINUTES[min(attempts, len(RETRY_MINUTES)) - 1])


def _log_sent(
    status: str, channel: str, recipient: str, events: list[dict], ids: list[int], error: str = ""
) -> None:
    """One line per message sent or failed (#806): *status* sent, retrying (tried again
    later) or given_up. Sent ones in the app's log (failures are logged by the caller)
    and, with NOTIFY_LOG_FILE, every one as a JSON line in that file. Never the body or
    a secret."""
    to = recipients(channel, recipient)
    heading = subject(channel, events)
    if status == "sent":
        logger.info(
            "Notification sent on {} to {!r}: {!r} ({} event(s), outbox {})",
            channel,
            to,
            heading,
            len(events),
            ids,
        )
    path = settings.NOTIFY_LOG_FILE
    if not path:
        return
    line = {
        "time": timeutil.iso_utc_now(),
        "status": status,
        "channel": channel,
        "to": to,
        "subject": heading,
        "events": len(events),
        "outbox_ids": ids,
        "error": error,
    }
    try:
        # One sender at a time (the scheduler's lock): no two writers rotate at once.
        if os.path.exists(path) and os.path.getsize(path) >= LOG_FILE_MAX_BYTES:
            for n in range(LOG_FILE_KEEP - 1, 0, -1):
                if os.path.exists(f"{path}.{n}"):
                    os.replace(f"{path}.{n}", f"{path}.{n + 1}")
            os.replace(path, f"{path}.1")
        with open(path, "a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError as exc:
        # The message itself went out (or will be retried): only the file line is lost.
        logger.warning("NOTIFY_LOG_FILE {!r} can't be written: {}", path, exc)


async def send_pending() -> int:
    """Send every message that is due, per channel; returns how many were sent."""
    if not db.dialect():
        return 0
    sent = 0
    async with aconnection.connect() as conn:
        for channel in CHANNELS:
            sent += await _send_channel(conn, channel)
        await conn.execute(
            "DELETE FROM notification_outbox WHERE status IN ('sent', 'failed', 'cancelled') "
            "AND created_at < %s",
            (_now() - timedelta(days=KEEP_DAYS),),
        )
    return sent


async def _send_channel(conn: aconnection.Connection, channel: str) -> int:
    now = _now()
    async with conn.transaction():
        rows = (
            await conn.execute(
                "SELECT id, payload_json, attempts, recipient FROM notification_outbox "
                "WHERE channel = %s AND status = 'pending' AND next_attempt_at <= %s "
                "ORDER BY id FOR UPDATE SKIP LOCKED",
                (channel, now),
            )
        ).fetchall()
        if not rows:
            return 0
        # Each recipient on its own (customers, #707; one group for the others).
        by_recipient: dict[str, list] = {}
        for row in rows:
            by_recipient.setdefault(row["recipient"], []).append(row)
        batches = []
        for recipient, its_rows in by_recipient.items():
            # A burst (e.g. a wide outage) goes out as summaries, not one message per
            # site, each small enough for the channel.
            if len(its_rows) > settings.NOTIFY_SUMMARY_THRESHOLD:
                batches += [
                    (recipient, its_rows[start : start + SUMMARY_MAX_EVENTS])
                    for start in range(0, len(its_rows), SUMMARY_MAX_EVENTS)
                ]
            else:
                batches += [(recipient, [row]) for row in its_rows]
        sent = 0
        for recipient, batch_rows in batches:
            batch = [json.loads(row["payload_json"]) for row in batch_rows]
            ids = [row["id"] for row in batch_rows]
            try:
                # Sent from a thread: SMTP and the posts are blocking calls.
                await asyncio.to_thread(deliver, channel, batch, recipient)
            except Exception as exc:
                error = str(exc) if isinstance(exc, SendError) else type(exc).__name__
                logger.warning(
                    "Notification on {} failed for {} message(s): {}", channel, len(ids), error
                )
                # A summary's rows count their own attempts: some may give up, some retry.
                given_up = [row["id"] for row in batch_rows if row["attempts"] + 1 >= MAX_ATTEMPTS]
                retrying = [row_id for row_id in ids if row_id not in given_up]
                for status, status_ids in (("retrying", retrying), ("given_up", given_up)):
                    if status_ids:
                        _log_sent(status, channel, recipient, batch, status_ids, error)
                # Each row keeps its own retry count: a fresh row in a summary
                # with an old one gets all its attempts.
                for row in batch_rows:
                    attempts = row["attempts"] + 1
                    failed = attempts >= MAX_ATTEMPTS
                    if failed:
                        logger.warning(
                            "Notification {} on {} given up after {} attempts",
                            row["id"],
                            channel,
                            attempts,
                        )
                    await conn.execute(
                        "UPDATE notification_outbox SET attempts = %s, last_error = %s, status = %s, "
                        "next_attempt_at = %s WHERE id = %s",
                        (
                            attempts,
                            error[:300],
                            "failed" if failed else "pending",
                            now + retry_delay(attempts),
                            row["id"],
                        ),
                    )
                continue
            await conn.execute(
                "UPDATE notification_outbox SET status = 'sent', sent_at = %s, attempts = attempts + 1, "
                "last_error = '' WHERE id = ANY(%s)",
                (now, ids),
            )
            _log_sent("sent", channel, recipient, batch, ids)
            sent += len(ids)
    return sent


def send_test() -> dict[str, str]:
    """Send a test message on every configured channel now; ``{channel: "ok" | error}``."""
    event = {
        "id": "test",
        "type": "test",
        "changed_at": timeutil.iso_utc_now(),
        "level": "",
        "previous_level": "",
        "site": {"id": "", "name": "", "path": "", "address": "", "tenants": []},
        "reason": "",
        "down_device_count": 0,
        "device_count": 0,
        "down_devices": [],
        "cases": [],
        "board_url": board_url(),
    }
    results = {}
    for channel in configured_channels():
        try:
            deliver(channel, [event])
            results[channel] = "ok"
        except SendError as exc:
            results[channel] = f"error: {exc}"
        except Exception as exc:
            results[channel] = f"error: {type(exc).__name__}"
    return results
