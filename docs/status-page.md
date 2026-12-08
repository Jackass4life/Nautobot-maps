# Tenant status page

A **status page** answers one question for one customer: "are we affected?". It lists that customer's sites and whether each one works, without showing the rest of the network. You send the customer a private link, and they can open it any time.

- **[Using it](#using-it)**: what the customer sees, and how to send a link.
- **[Setting it up](#setting-it-up)**: what it needs from Nautobot and the app.
- **[Details](#details)**: the exact rules, access, the sign-in proxy and the API.

## Using it

### What the customer sees

![A tenant's status page: 3 of 75 sites affected, 11 devices down, the 72 operational sites folded](images/status-page.png)

- **At the top:** the customer's name, with their description from Nautobot ("Acme Corp – Retail bank, 24/7"), and one line for everything: "All 5 sites operational", or "2 of 5 sites affected · 4 devices down".
- **Each site**, the worst first:
  - its **state** and since when (see the table below);
  - its **description** from Nautobot, when it has one ("Primary Scandinavian data centre");
  - **where it is**: the address, opening a map in a new tab;
  - **its devices**, as counts: "12 network devices · 40 access points", or, with something down, "3 of 12 network devices down · 1 of 40 access points down";
  - optionally, **the customer's own devices by name**: "aar-ap01 · Down since 05:21" ([how](#the-tenants-own-devices));
  - folded, **the customer's circuits**: "▸ 3 circuits", opening to "DK-TELIA-123456 · Internet Transit · 1 Gbps".
- **Many sites:** a customer with more than 10 sites sees the ones that need a look first. The working ones fold into one line, "▸ 72 sites operational".
- It **updates itself** every minute, also after an error (the next answer clears it), and follows the viewer's light or dark setting.

| State | Means |
|---|---|
| **Outage** | Something important at the site is down (Critical on the board) |
| **Degraded** | Part of the site is down (Medium or Low on the board) |
| **Planned maintenance** (until …) | Planned work is going on |
| **No data** | The site's status can't be read right now |
| **Operational** | Everything works. Some access points can be down at an operational site: they are counted, but don't change its state |

### What the customer never sees

Other customers, other customers' sites, your own equipment's names, IP addresses, roles, case numbers, who acknowledged what, and the reasons for maintenance. Only counts, unless you turn on [their own devices by name](#the-tenants-own-devices). Their [alarm mails](notifications.md#customers) say the same about a site as this page (#763).

**Careful:** the customer's **description** and each **site's description** in Nautobot are shown. Keep internal notes out of both.

### Sending a customer their link

1. Open **Availability** or **Customers** (☰ menu). You need the **NWO** (operator) or **admin** role.
2. Click **Share…** next to the customer's name. It shows the customer's page link (without a key), to copy.
3. Choose how long the link should work, then **Create customer link**.
4. **Copy** the link and send it to the customer. It is shown only once.

The link looks like `https://maps.example.com/status/q3Vx9…#key=nmt_…`. It is random, so nobody can guess another customer's page.

- **A link has leaked?** **Share…** → **Replace link…**. The old link stops working at once, and every contact at that customer needs the new one.
- **No more status page for this customer?** **Share…** → **Delete link…**. Customers using the link lose access at once; **Create customer link** makes a new one later.
- **Stop one person's access?** Revoke their key on the **Admin** page ([how links and keys work](#who-can-see-it)).

### Choosing what a customer sees

By default a customer sees every site whose tenant they are in Nautobot, and every monitored device there. To show less, open **Share…** (or Admin → **Customer views**, which lists every customer with a link) and click **What they see…** (#818):

- **Sites:** untick **All sites**, then tick the sites they may see. A site that becomes theirs in Nautobot later isn't shown until you add it.
- **Devices:** untick **All monitored devices**, then tick the device roles they may see, e.g. only **Router** for one customer, **Router** and **Access Point** for another. Each role shows how many monitored devices it has at their sites.

**Save** applies it to the status page, its API and their [alarm mails](notifications.md#customers) within a minute (the board is rebuilt at once). The line above the button sums it up: "All sites · all devices", "3 of 12 sites · Router". A site or role that was chosen but that Nautobot no longer has for them is marked; untick it to drop it. Everyone with the link view (NWO, viewers of links) sees the summary; only NWO and admins change it. API: `GET`/`PUT /api/v1/tenants/<name>/visibility` with `{"sites": [location ids], "roles": [role names]}`; an empty list is all.

### Opening a customer's page yourself

Click the customer's name on **Availability** or **Customers**. It opens in the app, with no link or key: `/customer/tenants/<name>` for account managers (the customer role), `/nwo/tenants/<name>` for NWO, `/tenants/<name>` for viewers and admins.

## Setting it up

### In Nautobot

| For… | Set |
|---|---|
| A site on a customer's page | Location → **Tenant** (or link more tenants with a Relationship) |
| The text after the customer's name | Tenant → **Description** |
| A line under a site's name | Location → **Description** |
| The site's address | Location → **Physical address** |
| The customer's circuits | Circuit → **Tenant** = the customer, **Status** = Active |
| The customer's devices by name | Device → **Tenant** = the customer (and the setting below) |
| Only some roles count for a customer at a shared site | Location → JSON custom field (and the setting below) |

Where to click for each: [What to set in Nautobot and LibreNMS](nautobot-setup.md#customers-tenants).

### In the app

- **A database:** the links are stored in PostgreSQL (`NAUTOBOT_MAPS_DATABASE_URL`, bundled with Docker).
- **Optional:** `STATUS_PAGE_TENANT_DEVICES=true` for [their own devices by name](#the-tenants-own-devices), and `TENANT_SCOPE_FIELD` for [per-site device roles](#per-site-device-roles).
- **Behind a sign-in proxy:** customers must reach the page without signing in ([behind an SSO proxy](#behind-an-sso-proxy)). The bundled proxy already does this.

## Details

### What is counted

A site belongs to the tenant when it is the site's own tenant or one linked by a Relationship, the same rule as the board's tenant filter. Tenant names are matched without regard to case. Locations with nothing monitored (regions, buildings) are left out.

| State | Board level |
|-------|-------------|
| Outage | Critical |
| Degraded | Medium or Low |
| Planned maintenance (until …) | In a maintenance window |
| No data | No data, for a site with monitored devices |
| Operational | OK |

- **Kinds:** access points are the device roles in `ACCESS_POINT_ROLES` (default `Access Point`); every other monitored device is network equipment, as on [Availability](availability.md).
- **Down:** a device in maintenance, or at a site in maintenance, counts at its site but isn't down; nor are the devices of a site with no data.
- **Access points** a [wireless controller](sources.md#wireless-controllers-access-points) reports down show at a site that is otherwise operational too, and in the headline ("All 75 sites operational · 3 devices down"), without changing its state: a site with only access points down stays Operational, also while the board lists it under Wireless.
- **The site's place:** its address from Nautobot (or its facility, as on the board), or its GPS coordinates when it has no address. It opens OpenStreetMap in a new tab: a pin when the coordinates are known, else a search for the address. With a status token a customer only ever sees their own sites, and where the page is open to anyone, the board is too, and it already shows every site's address.
- **Circuits:** only the tenant's own (their tenant in Nautobot is this one; your uplinks and other customers' are never shown, so set the tenant on customer circuits), and only **Active** ones: those that end at the site, and those without a termination whose description is its address, as on the map. Circuit ID, type and bandwidth, never the provider. A site without any has no line.
- **More than 10 sites:** the ones that need a look come first (Outage, Degraded, Planned maintenance, No data). The operational ones fold into one line, "▸ 72 sites operational", which opens to list them and stays open across the minute's refresh. With every site fine, that line is all there is under "All 75 sites operational".

### Per-site device roles

The simple way is **What they see…** ([above](#choosing-what-a-customer-sees)): one choice of roles per customer, for all their sites. For a choice per site, set `TENANT_SCOPE_FIELD` to the name of a JSON custom field on Nautobot Locations to choose which device **roles** count for each tenant at each site; where the field has an entry for a tenant, it wins over their choice in the app:

```json
{"Acme Corp": ["Access Switch", "Firewall"]}
```

Tenant and role names are matched without regard to case. A tenant with no entry sees the whole site. A tenant with an entry sees the state and downtime start calculated from devices in those roles; no device names or IP addresses are returned, and the device counts are of those roles only, never another tenant's devices. If no monitored device at a site has a matching role, the site is hidden for that tenant. Maintenance and virtual chassis stacks are counted as they are on the board.

Leave `TENANT_SCOPE_FIELD` empty to turn this off. If the configured field contains malformed JSON or has an invalid shape, the sync logs one warning and that site falls back to all monitored devices.

### The tenant's own devices

For customers who need to know **which** device is down, not only "2 of 2 access points down": set `STATUS_PAGE_TENANT_DEVICES=true`, and each site also lists, by name, the monitored devices whose **Tenant in Nautobot** is that customer:

```
Aarhus Office                                   Degraded since 05:21
3 of 8 network devices down · 1 of 6 access points down
aar-acc-sw01  Down since 05:21
aar-ap01      Down since 05:21
▸ 10 devices up
```

Down first (since when), then in maintenance, then up, by name. A site with more than 5 lists only those down or in maintenance; the ones up fold into "▸ 10 devices up". Only the name and the state: never the role, IP address, serial, cases or maintenance reasons.

What to set in Nautobot, per device: its **Tenant** (Device → Edit → Tenancy; many at once with Edit Selected). A stack is listed once, by its virtual chassis name, with its master's tenant. The device is named only when:

- the site is on the tenant's page (its own tenant, or linked by a Relationship);
- the device is monitored (it counts in "8 network devices · 6 access points": a primary IP, or listed by a wireless controller);
- with roles chosen for the tenant ([What they see…](#choosing-what-a-customer-sees), or `TENANT_SCOPE_FIELD` at that site), its role is one of them;
- the site is one of those chosen for the tenant, when any are.

A device without a tenant, or with another one (yours, another customer's), is never named. Down, maintenance and "since" follow the counts: a device still within `ALERT_DELAY_SECONDS` is up, one in a maintenance window (or at a site in one) is in maintenance.

Turning it on names **every** monitored device that already has a tenant. Check first, per customer with a link: Nautobot → Devices, filtered by Tenant. A tenant change in Nautobot shows after the next inventory sync.

### Who can see it

- **Staff:** customer, viewer, NWO (operator) and admin see each tenant's status in the app, by its name (`/tenants/<name>`, or in their workspace), with no link involved. A tenant's name on Availability or Customers opens it. NOC doesn't.
- **A customer:** a **status token** for their tenant, sent in a link.

Each tenant's page has its own random link, such as `/status/q3Vx9…` (24 characters), not the tenant's name, so nobody can find another customer's page by guessing a name. A link by name (`/status/Acme%20Corp`, the form used by older versions) opens nothing: it gets the same "No sites found" answer as a link that doesn't exist, and the page tells the customer to ask for a new link. The links are kept in the app's PostgreSQL database; without it, `/api/v1/status/…` answers 503 and says so.

**On Availability or Customers** (NWO, the operator role, and admins): **Share…** next to a tenant's name shows its link to copy; **Create customer link** (and how long it works) shows the link with its key once, with **Copy**. An optional **Notification email** (several separated by commas) gets a [mail](notifications.md#customers) when one of the tenant's sites goes into alarm or recovers; to change it, revoke the token and make a new link. **Replace link…** replaces a link that leaked and **Delete link…** deletes it (each asks once more). Nobody else sees a link, and reading Availability never makes one (#687, #695).

**On the command line:**

```sh
docker compose exec api python -m app token create acme-status --role status --tenant "Acme Corp" --expires-days 365
```

Add `--notify-email "it@acme.example, noc@acme.example"` for the customer's [alarm mails](notifications.md#customers), and `--notify-after 15` to mail only once a site has been in alarm 15 minutes (without it: at once). The wait needs an address and can't be changed later: revoke the token and make a new one.

It prints the token, and below it the link to send, with the tenant's page and the key: `Share: /status/<id>#key=nmt_…`. The tenant must be one Nautobot has (as of the last sync; capitals don't matter), and the token keeps Nautobot's spelling: a typo such as `"Acme"` for "Acme Corp" is refused with `no tenant 'Acme' in Nautobot (as of the last sync)`, instead of making a link that shows nothing.

The tenant's page link on its own: `python -m app status-link "Acme Corp"` (a tenant Nautobot has, as of the last sync; a typo is refused). If a link leaks, `status-link "Acme Corp" --replace` (or `--new`) replaces it at once: the old link stops working, and every customer of that tenant needs the new one (their tokens keep working). `status-link "Acme Corp" --delete` deletes it, and `status-link --list` lists every tenant's link (#691).

**Through the API** (NWO, the operator role, or admin; #687):
- `POST /api/v1/tokens` with `{"name": "acme-status", "role": "status", "tenant": "Acme Corp", "expires_in_days": 365}`, and optionally `"notify_email": "it@acme.example"` with `"notify_after_minutes": 15` ([customer mails](notifications.md#customers)). The answer's `status_link` is the tenant's page, `/status/<id>`. Without admin, only status tokens can be made, listed and revoked.
- `POST /api/v1/status-links/Acme%20Corp` makes the tenant's link (asking again answers the same one): `{"tenant": "Acme Corp", "status_link": "/status/<id>"}`.
- `GET /api/v1/status-links/Acme%20Corp` reads it (404 when it has none: reading never makes one), `GET /api/v1/status-links` lists every link.
- `POST /api/v1/status-links/Acme%20Corp/replace` replaces it; `DELETE /api/v1/status-links/Acme%20Corp` deletes it, and every key sent with it stops working at once.
- A tenant Nautobot doesn't have answers 404.

**In the app, signed in** (customer, viewer, NWO or admin; #689): `GET /api/v1/tenants/Acme%20Corp/status` answers what the tenant's page shows, by its name, with no link involved: the same answer as `/api/v1/status/<id>`.

Then send this link:

```
https://maps.example.com/status/<id>#key=nmt_…
```

How the link and token behave:
- The key goes after `#`, so the browser never sends it to the server: it isn't in access logs, proxy logs or a `Referer`. The page's script sends it as `Authorization: Bearer`.
- A status token opens **only** that tenant's `/api/v1/status/…`. Everything else answers 403, including other tenants, the board and the API.
- To cut a link off, revoke the token (`token revoke <id>`, **Revoke** on the Admin page, or `POST /api/v1/tokens/<id>/revoke`). The page then says the link no longer works.

### Behind an SSO proxy

The page itself carries no data, so a customer's browser must reach these paths without signing in:
- `/status/`
- `/api/v1/status/`
- `/_nuxt/`: the page's files (it is built with Nuxt). They are the app's code only, no data.

Older versions loaded the page's files from `/static/` (`css/alerts.css`, `js/status/…`, `js/lib/…`); a proxy rule for those alone now leaves the page blank.

Let these past the proxy's sign-in (oauth2-proxy: `--skip-auth-route`). The app then checks access on `/api/v1/status/` itself.

So that staff can open a tenant's page from Availability without a key, `/api/v1/status/` should still carry who is signed in, when someone is: ask the proxy *optionally* there, passing on the user and groups when the session is valid and going on as anonymous (never to the login) when not. The [bundled proxy](authentication.md#the-bundled-proxy-https-and-company-sign-in) does this: an internal location asks oauth2-proxy's `/oauth2/auth` and turns its 401 into a 202 with no identity. Pass on a renewed session cookie there too (oauth2-proxy renews the session every `COOKIE_REFRESH`, and the old cookie then stops working), as the bundled proxy does since #727. A customer's key link works either way.

As on every unauthenticated route, the proxy must **remove** `X-Forwarded-User` and `X-Forwarded-Groups` from the client (see [authentication](authentication.md#api-tokens)).

### API

`GET /api/v1/status/<id>` (the tenant's link id; a name answers 404) returns:

```json
{
  "tenant": "Acme Corp",
  "description": "Retail bank, 24/7",
  "checked_at": "2026-10-09T12:00:00Z",
  "summary": {"sites": 5, "affected": 2, "devices_down": 4},
  "sites": [
    {
      "name": "London HQ", "description": "Head office", "state": "outage",
      "since": "2026-10-09T11:00:00Z", "until": null,
      "address": "1 Canada Square, London E14 5AB", "latitude": 51.5054, "longitude": -0.0235,
      "network_devices": 12, "access_points": 40, "network_devices_down": 3, "access_points_down": 1,
      "devices": [],
      "circuits": [{"cid": "DK-TELIA-123456", "type": "Internet Transit", "bandwidth": "1 Gbps"}]
    },
    {
      "name": "Amsterdam", "description": null, "state": "maintenance",
      "since": null, "until": "2026-10-09T14:00:00Z",
      "address": null, "latitude": null, "longitude": null,
      "network_devices": 4, "access_points": 0, "network_devices_down": 0, "access_points_down": 0,
      "devices": [],
      "circuits": []
    }
  ]
}
```

`devices` lists `{"name", "state", "since"}` with `STATUS_PAGE_TENANT_DEVICES=true`, else it is empty. It answers 404 when the tenant has no sites.
