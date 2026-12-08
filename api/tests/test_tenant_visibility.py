"""What each customer sees (#818): the sites and device roles chosen for them, on
their status page, its API and their alarm mails; nothing chosen is all."""

import asyncio
import json

import pytest

from app.db import connection as db
from app.services import alerts_service as alerts
from app.services import inventory_service as inventory
from app.services import status_service as status
from app.services import tenant_visibility_service as visibility
from tests import db as adb
from tests.fakes import auth_config, snapshot_device, snapshot_location
from tests.test_criticality import build

NOW = "2026-10-18T12:00:00Z"
OPERATOR = {"X-Forwarded-User": "olga", "X-Forwarded-Groups": "ops"}
VIEWER = {"X-Forwarded-User": "vera", "X-Forwarded-Groups": "viewers"}


def write(sites: dict[str, list[str]], devices: list[dict]) -> None:
    """*sites*: {site id: its tenants, its own first}; *devices*: snapshot devices."""
    adb.call(
        inventory.write_locations,
        [
            {**snapshot_location(sid, f"Site {sid}"), "tenant": tenants[0] if tenants else ""}
            for sid, tenants in sites.items()
        ],
    )
    adb.call(
        inventory.write_location_tenant_links,
        [
            {"location_id": sid, "tenant_id": f"t-{t}", "tenant": t, "relationship": "Customer"}
            for sid, tenants in sites.items()
            for t in tenants[1:]
        ],
    )
    names = sorted({t for tenants in sites.values() for t in tenants})
    adb.call(inventory.write_tenants, [{"tenant_id": f"t-{t}", "name": t} for t in names])
    adb.call(inventory.write_devices, devices)
    adb.call(
        inventory.record_sync_state,
        "nautobot_inventory",
        last_completed_at=NOW,
        last_successful_sync=NOW,
        cache_version=inventory.CACHE_VERSION,
    )


def devices(site_id: str, down: set[str] = frozenset()) -> list[dict]:
    """A router and four access switches; *down*: the ids that are offline."""
    ids = [(f"{site_id}-rt", "Router")] + [(f"{site_id}-sw{n}", "Access Switch") for n in range(4)]
    return [
        snapshot_device(i, site_id, role, "Offline" if i in down else "Active") for i, role in ids
    ]


def token(tenant: str, email: str, after: int | None = None) -> None:
    adb.sql(
        "INSERT INTO api_tokens (name, token_hash, prefix, role, tenant, notify_email, "
        "notify_after_minutes) VALUES (%s, %s, 'nmt_x', 'status', %s, %s, %s)",
        (f"tok-{tenant}", f"hash-{tenant}", tenant, email, after),
    )


def choose(tenant: str, sites=(), roles=()) -> None:
    for site in sites:
        adb.sql("INSERT INTO tenant_sites (tenant_key, site_id) VALUES (%s, %s)", (tenant, site))
    for role in roles:
        adb.sql(
            "INSERT INTO tenant_device_roles (tenant_key, role) VALUES (%s, %s)", (tenant, role)
        )


def customer_mails() -> list[tuple[str, str, str]]:
    rows = adb.sql(
        "SELECT recipient, kind, site_id FROM notification_outbox "
        "WHERE channel = 'customer_email' ORDER BY id"
    )
    return [(row["recipient"], row["kind"], row["site_id"]) for row in map(db.row_to_dict, rows)]


def page(rows: dict, tenant: str) -> dict | None:
    return status.tenant_status({"checked_at": NOW, "alerts": list(rows.values())}, tenant)


@pytest.fixture
def mail(board, override_settings):
    """Customer mail on (NOTIFY_MIN_LEVEL low: a switch down is an alarm)."""
    override_settings(
        SMTP_HOST="smtp.example.com", NOTIFY_MIN_LEVEL="low", STATUS_PAGE_TENANT_DEVICES=True
    )
    return board


class TestRoles:
    def test_a_router_only_customer_beside_one_who_sees_all(self, mail):
        """Acme sees the routers, Globex everything, on the site they share: a switch down
        is Globex's alarm, not Acme's (page or mail); the router down is Acme's too."""
        write({"s1": ["Acme", "Globex"]}, devices("s1"))
        token("Acme", "it@acme.example")
        token("Globex", "it@globex.example")
        choose("acme", roles=["router"])
        build(mail, NOW)

        write({"s1": ["Acme", "Globex"]}, devices("s1", down={"s1-sw0"}))
        rows = build(mail, "2026-10-18T12:05:00Z")
        assert rows["s1"]["alert_level"] == "low"
        assert customer_mails() == [("it@globex.example", "alarm", "s1")]
        acme = page(rows, "Acme")["sites"][0]
        assert acme["state"] == "operational" and acme["network_devices"] == 1
        assert acme["network_devices_down"] == 0
        globex = page(rows, "Globex")["sites"][0]
        assert globex["state"] == "degraded" and globex["network_devices"] == 5

        write({"s1": ["Acme", "Globex"]}, devices("s1", down={"s1-sw0", "s1-rt"}))
        rows = build(mail, "2026-10-18T12:10:00Z")
        # Globex's alarm is still out: one per outage.
        assert customer_mails() == [
            ("it@globex.example", "alarm", "s1"),
            ("it@acme.example", "alarm", "s1"),
        ]
        payload = adb.one(
            "SELECT payload_json FROM notification_outbox WHERE recipient = 'it@acme.example'"
        )["payload_json"]
        assert "s1-sw0" not in payload and "Globex" not in payload
        assert page(rows, "Acme")["sites"][0]["state"] == "outage"

    def test_the_locations_own_field_wins(self, mail, override_settings):
        override_settings(TENANT_SCOPE_FIELD="tenant_scope")
        write({"s1": ["Acme"]}, devices("s1", down={"s1-sw0"}))
        adb.sql(
            "UPDATE nautobot_location_cache SET tenant_scope_json = %s WHERE location_id = 's1'",
            ('{"acme": ["access switch"]}',),
        )
        choose("acme", roles=["router"])
        rows = build(mail, NOW)
        assert page(rows, "Acme")["sites"][0]["network_devices"] == 4


class TestSites:
    def test_a_site_not_chosen_is_on_no_page_and_in_no_mail(self, mail):
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2"))
        token("Acme", "it@acme.example")
        choose("acme", sites=["s1"])
        build(mail, NOW)
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2", down={"s2-rt"}))
        rows = build(mail, "2026-10-18T12:05:00Z")
        assert rows["s2"]["alert_level"] == "critical" and rows["s2"]["tenant_hidden"] == ["acme"]
        assert [site["name"] for site in page(rows, "Acme")["sites"]] == ["Site s1"]
        assert customer_mails() == []

    def test_nothing_chosen_is_everything(self, mail):
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2"))
        token("Acme", "it@acme.example")
        build(mail, NOW)
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2", down={"s2-rt"}))
        rows = build(mail, "2026-10-18T12:05:00Z")
        assert len(page(rows, "Acme")["sites"]) == 2
        assert customer_mails() == [("it@acme.example", "alarm", "s2")]

    def test_unreadable_choices_hide_every_site(self, mail, monkeypatch):
        write({"s1": ["Acme"]}, devices("s1"))

        async def broken(conn):
            raise RuntimeError("no table")

        monkeypatch.setattr(visibility, "load", broken)
        rows = build(mail, NOW)
        assert rows["s1"]["tenant_hidden"] == ["*"] and page(rows, "Acme") is None


class TestCustomerLevels:
    def test_no_mails_on_the_first_build_after_the_upgrade(self, mail, override_settings):
        """The router down before the upgrade (mail off): the customer's first own level
        is no news, whatever roles they see."""
        override_settings(SMTP_HOST="")
        write({"s1": ["Acme"]}, devices("s1", down={"s1-rt"}))
        token("Acme", "it@acme.example")
        choose("acme", roles=["router"])
        build(mail, NOW)
        override_settings(SMTP_HOST="smtp.example.com")
        build(mail, "2026-10-18T12:05:00Z")
        assert customer_mails() == []
        stored = adb.one("SELECT alert_level FROM tenant_site_levels WHERE tenant_key = 'acme'")
        assert stored["alert_level"] == "critical"

    def test_the_recovery_follows_their_level(self, mail):
        write({"s1": ["Acme"]}, devices("s1"))
        token("Acme", "it@acme.example")
        choose("acme", roles=["router"])
        build(mail, NOW)
        write({"s1": ["Acme"]}, devices("s1", down={"s1-rt", "s1-sw0"}))
        build(mail, "2026-10-18T12:05:00Z")
        adb.sql("UPDATE notification_outbox SET status = 'sent'")
        # The router back, a switch still down: the site is low, Acme's level ok.
        write({"s1": ["Acme"]}, devices("s1", down={"s1-sw0"}))
        build(mail, "2026-10-18T12:10:00Z")
        assert customer_mails() == [
            ("it@acme.example", "alarm", "s1"),
            ("it@acme.example", "recovery", "s1"),
        ]


class TestApi:
    @pytest.fixture
    def acme(self, board):
        write(
            {"s1": ["Acme"], "s2": ["Acme"], "s9": ["Globex"]},
            devices("s1") + devices("s2") + devices("s9"),
        )
        asyncio.run(alerts.board("request", rebuild=True))
        with auth_config(
            mode="header", viewer_groups={"viewers"}, operator_groups={"ops"}, admin_groups={"a"}
        ):
            yield

    def test_lists_the_tenants_sites_and_roles(self, client, acme):
        resp = client.get("/api/v1/tenants/acme/visibility", headers=OPERATOR)
        assert resp.status_code == 200
        body = resp.json()
        assert body["tenant"] == "Acme" and body["all_sites"] and body["all_roles"]
        assert [site["id"] for site in body["sites"]] == ["s1", "s2"]
        assert {role["role"]: role["devices"] for role in body["roles"]} == {
            "Access Switch": 8,
            "Router": 2,
        }

    def test_nwo_chooses_and_the_board_follows(self, client, acme):
        resp = client.put(
            "/api/v1/tenants/Acme/visibility",
            json={"sites": ["s1"], "roles": ["ROUTER"]},
            headers=OPERATOR,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert not body["all_sites"] and not body["all_roles"]
        assert [(s["id"], s["chosen"]) for s in body["sites"]] == [("s1", True), ("s2", False)]
        assert [r["role"] for r in body["roles"] if r["chosen"]] == ["Router"]
        rows = {row["id"]: row for row in asyncio.run(alerts.board("request"))["alerts"]}
        assert rows["s2"]["tenant_hidden"] == ["acme"]
        assert page(rows, "Acme")["sites"][0]["network_devices"] == 1
        # Empty again: all.
        resp = client.put("/api/v1/tenants/Acme/visibility", json={}, headers=OPERATOR)
        assert resp.json()["all_sites"] and resp.json()["all_roles"]
        assert adb.sql("SELECT * FROM tenant_sites") == []

    @pytest.mark.parametrize(
        ("body", "error"),
        [
            ({"sites": ["s9"]}, "Not a site of tenant 'Acme': s9"),
            ({"roles": ["Firewall"]}, "No device role firewall in Nautobot"),
            ({"sites": "s1"}, "sites and roles must be lists of text"),
        ],
    )
    def test_refuses_what_isnt_theirs(self, client, acme, body, error):
        resp = client.put("/api/v1/tenants/Acme/visibility", json=body, headers=OPERATOR)
        assert resp.status_code == 400 and resp.json()["error"] == error
        assert adb.sql("SELECT * FROM tenant_sites") == []

    def test_unknown_tenant_and_a_viewer(self, client, acme):
        resp = client.put("/api/v1/tenants/Nobody/visibility", json={}, headers=OPERATOR)
        assert resp.status_code == 404
        resp = client.put("/api/v1/tenants/Acme/visibility", json={}, headers=VIEWER)
        assert resp.status_code == 403


class TestCopilotCases:
    """Review of #819: a waiting alarm for a site taken away, the upgrade with
    TENANT_SCOPE_FIELD, one address of two customers."""

    def test_a_waiting_alarm_for_a_site_taken_away_never_goes_out(self, mail):
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2"))
        token("Acme", "it@acme.example", after=30)
        build(mail, NOW)
        write({"s1": ["Acme"], "s2": ["Acme"]}, devices("s1") + devices("s2", down={"s2-rt"}))
        build(mail, "2026-10-18T12:05:00Z")
        choose("acme", sites=["s1"])
        build(mail, "2026-10-18T12:06:00Z")
        rows = adb.sql("SELECT status FROM notification_outbox WHERE channel = 'customer_email'")
        assert [row["status"] for row in rows] == ["cancelled"]

    def test_the_upgrade_with_the_locations_scopes_mails_nothing(self, mail, override_settings):
        """Acme's routers down (Critical) but the site only Low for the board before
        the upgrade: Acme's first own level is no news."""
        override_settings(
            TENANT_SCOPE_FIELD="tenant_scope", SMTP_HOST="", NOTIFY_MIN_LEVEL="medium"
        )
        write({"s1": ["Acme"]}, devices("s1", down={"s1-sw0"}))
        build(mail, NOW)  # the site Low, stored
        adb.sql(
            "UPDATE nautobot_location_cache SET tenant_scope_json = %s WHERE location_id = 's1'",
            ('{"acme": ["router"]}',),
        )
        token("Acme", "it@acme.example")
        override_settings(SMTP_HOST="smtp.example.com")
        rows = build(mail, "2026-10-18T12:05:00Z")
        assert rows["s1"]["tenant_alerts"]["acme"]["alert_level"] in ("ok", "no_data")
        write({"s1": ["Acme"]}, devices("s1", down={"s1-sw0", "s1-rt"}))
        # Now Acme's own level changes: that is news.
        build(mail, "2026-10-18T12:10:00Z")
        assert customer_mails() == [("it@acme.example", "alarm", "s1")]

    def test_one_address_of_two_customers_keeps_their_outages_apart(self, mail):
        """Acme sees the router, Globex the switches; one address for both. Globex
        recovering cancels Globex's waiting alarm, never Acme's."""
        write({"s1": ["Acme", "Globex"]}, devices("s1"))
        for tenant in ("Acme", "Globex"):
            token(tenant, "noc@msp.example", after=30)
        choose("acme", roles=["router"])
        choose("globex", roles=["access switch"])
        build(mail, NOW)
        write({"s1": ["Acme", "Globex"]}, devices("s1", down={"s1-sw0", "s1-rt"}))
        build(mail, "2026-10-18T12:01:00Z")  # both alarms wait
        write({"s1": ["Acme", "Globex"]}, devices("s1", down={"s1-rt"}))
        build(mail, "2026-10-18T12:02:00Z")  # Globex back
        rows = adb.sql(
            "SELECT payload_json, status FROM notification_outbox "
            "WHERE channel = 'customer_email' ORDER BY id"
        )
        assert sorted((json.loads(r["payload_json"])["tenants"][0], r["status"]) for r in rows) == [
            ("Acme", "pending"),
            ("Globex", "cancelled"),
        ]
