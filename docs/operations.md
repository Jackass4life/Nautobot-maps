# Running in production

For the person who keeps the app running: upgrades, backups, monitoring and the Docker details. Installing it the first time: [README](../README.md#install).

## In short

| Task | How | More |
|---|---|---|
| Upgrade | Set the new version in `docker-compose.override.yml`, then `docker compose pull api web && docker compose up -d` | [Run a released version](#run-a-released-version) |
| Roll back | Set the previous version, restore the backup taken before the upgrade | [Backup and restore](#backup-and-restore) |
| Back up | The database, plus `.env` (and the proxy's `reverse-proxy/certs/`) | [Backup and restore](#backup-and-restore) |
| Change a port or volume | `docker-compose.override.yml`, never `docker-compose.yml` | [Local overrides](#local-overrides-ports-volumes-) |
| Watch it | `/healthz` for probes, `/metrics` for Prometheus | [Monitoring](#monitoring) |
| Fix sites missing from the map | The map's **Check** list | [Missing or wrong coordinates](#sites-with-missing-or-wrong-coordinates) |
| See what happened | `docker compose logs api` | [What the container does](#what-the-container-does) |

## Run a released version

`docker compose up --build` builds the images from your checkout: `api` (the API) and `web` (the pages). In production, run a published release instead, so every host runs exactly what CI built and tested, and a rollback is one line per image:

```yaml
# docker-compose.override.yml
services:
  api:
    image: ghcr.io/jackass4life/nautobot-maps-api:0.6.0   # the version to run
    build: !reset null
  web:
    image: ghcr.io/jackass4life/nautobot-maps-web:0.6.0   # the same version
    build: !reset null
```

```bash
docker compose pull api web && docker compose up -d
```

With the bundled proxy, its image is built on your host (its host name is built in): add `--build` to `docker compose up -d`. To roll back, set the previous version and run the same commands. Releases before 0.4.0 were one image, `ghcr.io/jackass4life/nautobot-maps`: see [one image per part](#one-image-per-part-674). The app refuses to start on a database that a newer release has already migrated; restore the backup taken before the upgrade (see [backup and restore](#backup-and-restore)). Releases are listed on the repository's Releases page and in `CHANGELOG.md`. After upgrading Nautobot or LibreNMS, check the log for "Data contract" warnings or `GET /api/v1/contract`: they name any field that no longer looks as the app expects ([data contract](data-contract.md)).

### The bundled proxy moved to `reverse-proxy/` (#667)

With the bundled HTTPS and sign-in proxy, its files are in `reverse-proxy/` (they were in `deploy/proxy/`). `git pull` moves the tracked files, but not your certificate, which git doesn't track, nor `COMPOSE_FILE` in your `.env`. Once, on each host:

```bash
git pull
mkdir -p reverse-proxy/certs
mv deploy/proxy/certs/fullchain.pem deploy/proxy/certs/privkey.pem reverse-proxy/certs/
sed -i 's#deploy/proxy/compose.yml#reverse-proxy/compose.yml#' .env
rm -r deploy        # only the old certificate folder is left in it
docker compose up -d
```

Without the certificate in `reverse-proxy/certs/`, nginx doesn't start and its log says so (`docker compose logs nginx`). If `COMPOSE_FILE` still names `deploy/proxy/compose.yml`, `docker compose` stops with "no such file or directory".

### One image per part (#674)

From 0.4.0 the app is two images, `api` and `web` (the pages), and the bundled proxy's nginx is built on your host from `reverse-proxy/` (its host name is built in). The database, redis, `.env` and `config/` stay as they are. Once, on each host:

```bash
git pull
# 1. docker-compose.override.yml, if you run released images: the two instead of one
#      services:
#        api: { image: ghcr.io/jackass4life/nautobot-maps-api:0.4.0, build: !reset null }
#        web: { image: ghcr.io/jackass4life/nautobot-maps-web:0.4.0, build: !reset null }
#    and any other override of `nautobot-maps` (ports, volumes) moves to `web` or `api`.
# 2. Start: --build builds what isn't a released image (with the bundled proxy, its
#    image); --remove-orphans removes the old nautobot-maps container.
docker compose pull api web          # with released images
docker compose up -d --build --remove-orphans
```

Then:
- **Commands** run in `api`: `docker compose exec api python -m app …` (was `exec nautobot-maps`), and its log is `docker compose logs api`. Change scripts and cron jobs that name `nautobot-maps`.
- **The address stays** `http://<host>:5000` without the proxy: `web` answers there and passes the API's paths (`/api/`, `/healthz`, `/metrics`, `/mcp`) on to `api`.
- **Your own sign-in proxy** (`AUTH_MODE=header`, not the bundled one): send the API's paths to `api:5000` and the rest to `web:3000`, and trust only the proxy's address ([sign-in](authentication.md#trusting-only-the-proxy)). Through `web`, the API sees `web`'s address, not the proxy's, and ignores the sign-in headers.
- **Prometheus** scraping `<host>:5000/metrics` keeps working through `web`.

### Upgrading to 0.6.0: identities, roles kept in the database, sign-in with AD

Take a [backup](#backup-and-restore) first. The first start migrates the database; nothing else to do beforehand:
- **Roles** are moved into the database, the same five with the same rights (#713). Admins can change them on the Admin page ([changing roles](authentication.md#changing-roles)).
- **Every API token** gets an identity of its own, named after it (lowercase, spaces as dashes, `-key` added if a person has the name), with the token's role (#719). The keys don't change: nothing needs to be sent out again. Customers' status tokens are untouched.
- **People keep the role their groups give** (`AUTH_GROUP_ROLES=true`, the default) until you give them [identities](authentication.md#identities); the log names each one signed in without an identity, once.
- **Breaking, for scripts that read permission names:** they are scopes now, `alerts:ack` (was `alerts.ack`), `status:links:view` (was `status.links.view`), in `access.permissions` of `GET /api/v1/me` and a refusal's `required_permission` (#711). Who may do what is unchanged.
- **With the bundled proxy**, `docker compose up -d --build` rebuilds its image: its configuration is split into parts (#723), with the same rules.

Afterwards, when you are ready (each optional): create an identity for each person (at least one admin first), then `AUTH_GROUP_ROLES=false` so only they get in ([moving to identities](authentication.md#identities)); or turn on [sign-in with AD](authentication.md#sign-in-with-ad), with the bundled proxy too ([with the bundled proxy](authentication.md#with-the-bundled-proxy)). To roll back to 0.5.x, restore the backup: 0.5.x doesn't start on a database 0.6.0 has migrated.

### Every setting in .env, no config/ folder (#739)

The compose files no longer set anything: every container reads the whole `.env`, and the files in `config/` became settings. Take a [backup](#backup-and-restore) of `.env` and `config/` first. Then, in the folder with `docker-compose.yml`:

```bash
git pull
chmod 600 .env
# 1. The stack's own settings, which docker-compose.yml used to fill in (use your POSTGRES_* values):
cat >> .env <<'EOF'
POSTGRES_DB=nautobot_maps
POSTGRES_USER=nautobot_maps
NAUTOBOT_MAPS_DATABASE_URL=postgresql://nautobot_maps:<your POSTGRES_PASSWORD>@postgres:5432/nautobot_maps
CACHE_TYPE=RedisCache
CACHE_REDIS_URL=redis://redis:6379/0
API_URL=http://api:5000
EOF
grep -q '^POSTGRES_PASSWORD=' .env || echo 'POSTGRES_PASSWORD=nautobot_maps' >> .env   # the old default
# 2. The wireless controllers, if you had config/wireless.yml: one line of JSON. Python
#    directly (--entrypoint): the image's entrypoint would first load the settings, which
#    stop on WIRELESS_CONTROLLERS_FILE. Check: the line is long, not WIRELESS_CONTROLLERS=''
echo "WIRELESS_CONTROLLERS='$(docker compose run --rm --no-deps --entrypoint python -v ./config:/old:ro api \
  -c 'import json, yaml; print(json.dumps(yaml.safe_load(open("/old/wireless.yml"))))')'" >> .env
# 3. The criticality rules, if you had config/criticality_rules.json
echo "CRITICALITY_RULES='$(tr -d '\n' < config/criticality_rules.json)'" >> .env
# 4. A company CA, if a *_VERIFY_SSL, a controller's verify_ssl or LDAP_CA_FILE named one
echo "EXTRA_CA_PEM=$(base64 -w0 config/certs/internal-ca.pem)" >> .env
```

Then edit `.env`: remove `WIRELESS_CONTROLLERS_FILE`, `CRITICALITY_RULES_FILE` and `LDAP_CA_FILE`; set each `*_VERIFY_SSL` that named a file back to `true` (in `WIRELESS_CONTROLLERS` too, `"verify_ssl": true` instead of a path). Releases after 0.6.0 can check the result (#758): it lists leftovers, names set twice and values the API would refuse, never a value:

```bash
docker compose run --rm --no-deps -T --entrypoint python api -m app.check_env - < .env
```

**With the bundled proxy**, the API's settings for it are now `.env`'s too. Add them, and rename oauth2-proxy's two secrets:

```bash
cat >> .env <<'EOF'
AUTH_MODE=header
AUTH_REQUIRE_VIEWER=true
AUTH_TRUSTED_PROXIES=172.30.0.10/32
EOF
# With oauth2-proxy (reverse-proxy/compose.yml) only:
echo 'AUTH_SIGN_OUT_URL=/oauth2/sign_out' >> .env
sed -i 's/^OIDC_CLIENT_SECRET=/OAUTH2_PROXY_CLIENT_SECRET=/; s/^OAUTH2_COOKIE_SECRET=/OAUTH2_PROXY_COOKIE_SECRET=/' .env
```

`AUTH_TRUSTED_PROXIES` is your `PROXY_IP` with `/32` (`172.30.0.10` unless you changed it). An identity provider's CA (`OIDC_CA_FILE`) is still a file, for oauth2-proxy: move it next to the TLS certificate and name it twice, `OIDC_CA_FILE=./reverse-proxy/certs/company-ca.pem` and `OAUTH2_PROXY_PROVIDER_CA_FILES=/etc/oauth2-proxy/provider-ca.pem` ([company CA](authentication.md#company-ca)).

Then `docker compose up -d --build` and check `docker compose logs api`: a setting from before stops the API at startup and names what replaces it (`WIRELESS_CONTROLLERS_FILE was removed (#739): set WIRELESS_CONTROLLERS ...`), and so does `AUTH_PROXY_SECRET` without `AUTH_MODE=header`. Once it runs, `config/` can go (keep the backup).

### Every API setting in .env, no defaults (#760)

The API no longer has defaults in its code: every setting it reads must be in `.env`, or it won't start (`Settings missing in .env: CACHE_TTL, …`, naming them all). An existing `.env` has only the lines you changed. Before you upgrade, add the rest with the values the code used until now, so nothing changes:

```bash
cp .env .env.backup
# The new image's check, on your .env: the lines it is missing, with the old values.
docker compose pull api   # or: docker compose build api
docker compose run --rm --no-deps -T --entrypoint python api -m app.check_env --fill - < .env >> .env
docker compose run --rm --no-deps -T --entrypoint python api -m app.check_env - < .env   # nothing missing
docker compose up -d
```

An empty value is now a value: `ACCESS_POINT_ROLES=` means no access point roles, `AUTH_TRUSTED_PROXIES=` trusts no proxy. A number or yes/no setting needs one (`CACHE_TTL=300`, not `CACHE_TTL=`).

### The proxy's certificate: tls.cert and tls.privkey (#768)

The proxy (`reverse-proxy/`) follows the reference layout now: one `nginx.conf`, and the certificate only ever mounted, under new names. Rename the two files before you start the new proxy, or nginx stops and prints these commands:

```bash
cd reverse-proxy/certs
mv fullchain.pem tls.cert
mv privkey.pem tls.privkey
cd ../..
docker compose up -d --build
```

For a key with a password (XCA's "PEM encrypted" export): put the password in `reverse-proxy/certs/tls.password` (`chmod 600`). `INCLUDE_CERTS` is gone: the image never holds the certificate, so a proxy you run without compose needs the folder mounted on `/etc/nginx/ssl`.

## Building the API, the pages and the proxy separately (#672)

Each part has its own Dockerfile, built from its own folder. `docker-compose.yml` builds `api` and `web` this way, and `reverse-proxy/compose.yml` the proxy; for a deployment that runs them some other way:

```bash
cd api           && docker build --build-context certs=../certs --build-context docs=.. --build-context packages=../packages -t nautobot-maps-api .
cd web           && docker build -t nautobot-maps-web .
cd reverse-proxy && docker build -t nautobot-maps-reverse-proxy --build-arg DOMAIN=maps.example.com --build-arg API_PORT=5000 .
```

**API** (`api/Dockerfile`): the app as today, without the pages. Port 5000 (`GUNICORN_BIND`, then `HEALTHCHECK_PORT` too); it migrates the database at start. The same settings as the one image ([configuration](configuration.md)). Three optional build contexts:
- `certs`: a folder of company CA certificates (`*.crt` or `*.pem`, PEM). The build trusts them (a company package index for `packages`), and so does the API's outgoing TLS (Nautobot, LibreNMS, the wireless controllers, e-mail), besides the public ones. `docker-compose.yml` passes `certs/` (#795); what you put there is never committed ([certs/README.md](../certs/README.md)).
- `docs`: the repository's root, for the help pages (`docs/`, `README.md`, `CONTRIBUTING.md`). Without it, the help pages say they aren't in the image.
- `packages`: company Python packages that aren't on PyPI, such as the [AD sign-in](authentication.md#sign-in-with-ad)'s package (#790): a `requirements.txt` (it may name your company's index), an optional `apt-packages.txt` (Debian packages installed first) and any `*.whl`/`*.tar.gz` files. They're held to the app's locked versions: one that needs others stops the build. `docker-compose.yml` passes `packages/`; what you put there is never committed ([packages/README.md](../packages/README.md)).

At run time `docker-compose.yml` also maps `logs/` into the API at `/var/log/nautobot-maps`, for `NOTIFY_LOG_FILE`'s [notification log](notifications.md#what-was-sent) (#806); its files are never committed ([logs/README.md](../logs/README.md)).

**Pages** (`web/Dockerfile`): Nuxt's server on bun, port 3000 (`PORT`). Set `MAP_TILE_URL` to the API's value, if you changed it: the pages' Content-Security-Policy allows the map's tiles from that server only. With `API_URL` (e.g. `http://api:5000`) it forwards the API's paths there, so it can run on its own without the proxy; behind the proxy, leave it unset.

**Reverse proxy** (`reverse-proxy/Dockerfile`): nginx with HTTPS and company sign-in through oauth2-proxy, as the bundled proxy ([sign-in](authentication.md#the-bundled-proxy-https-and-company-sign-in)), or with the app's own sign-in (`SIGN_IN=app`, [AD with the bundled proxy](authentication.md#with-the-bundled-proxy)).
- Build args: `DOMAIN` (required), `SIGN_IN` (`oauth2-proxy`, or `app`: no oauth2-proxy, the identity headers always empty), `API_HOST`/`API_PORT` (`api`, 5000), `WEB_HOST`/`WEB_PORT` (`web`, 3000), `OAUTH2_PROXY` (`oauth2-proxy:4180`), `RESOLVER` (127.0.0.11, Docker's DNS). The names are looked up as requests come in, so the proxy starts before the others.
- At run time: `AUTH_PROXY_SECRET` and, with oauth2-proxy, `OIDC_ISSUER_URL` (it stops and says so without them), `OIDC_LOGOUT_URL` (may be empty).
- The certificate is never in the image (#768): mount a folder with `tls.cert`, `tls.privkey` and, for an encrypted key, `tls.password` on `/etc/nginx/ssl` (`-v "$PWD/reverse-proxy/certs:/etc/nginx/ssl:ro"`). Without them it stops and says what is missing.
- How it is built: `substitute.py` writes the build args into `nginx.conf` and its includes (`proxy-to-*.inc`, `sign-in/<SIGN_IN>/`), then `nginx -t` checks them with a throwaway certificate, so a mistake fails the build. Python is only in that build stage, not in the image.
- oauth2-proxy runs as its own container: its fixed settings are its command line in `reverse-proxy/compose.yml`, its secrets come from `.env` (`OAUTH2_PROXY_CLIENT_SECRET`, `OAUTH2_PROXY_COOKIE_SECRET`).
- The API must trust the proxy for sign-in: `AUTH_MODE=header`, `AUTH_REQUIRE_VIEWER=true`, `AUTH_TRUSTED_PROXIES=<the proxy's address>/32`, the same `AUTH_PROXY_SECRET`, and `AUTH_SIGN_OUT_URL=/oauth2/sign_out`.

The proxy sends `/api/` (but the `/api/docs` page), `/healthz`, `/mcp`, `/help/images/` and the old `/docs`, `/openapi.json` and `/static/` to the API, and every other path to the pages. `/metrics` isn't served: Prometheus scrapes the API directly.

## The .env file

Every setting is in `.env` (#739), each of the API's with a value or empty (#760: the API has no defaults), and every container reads the whole file (`env_file: .env`): the compose files set nothing, and the app reads no other files. The wireless controllers and the criticality rules are JSON in their setting, a company CA its text (`EXTRA_CA_PEM`) ([how .env works](configuration.md#how-env-works)). It holds the passwords, so `chmod 600 .env`; it is git-ignored and never built into an image. A change takes effect with `docker compose up -d` (the containers are recreated). Back it up: it is not in the database.

## Local overrides (ports, volumes, …)

Don't edit `docker-compose.yml` for machine-specific settings: `git pull` would then refuse to update it. Put them in `docker-compose.override.yml` next to it; Docker Compose merges that file automatically, and it is git-ignored.

```yaml
# docker-compose.override.yml
services:
  web:
    # Port 5000 is taken on this machine: publish the app on 9000 instead.
    ports: !override
      - "127.0.0.1:9000:3000"
```

- `!override` replaces the port list instead of adding to it (Docker Compose v2.24.4 or newer).
- Ports are `host:container`: the pages inside their container listen on 3000 (and the API in its own on 5000, not published).
- Check the merged result with `docker compose config`.

## What the container does

- **Logs** go to `docker compose logs`: the app's messages (unexpected errors with their stack trace) and an access log line per request with the signed-in user, status and response time in ms (successful `/healthz` probes are left out). The bundled `docker-compose.yml` caps each container's log at 5 × 10 MB. `LOG_FORMAT=json` gives one JSON object per line. Each line names the part of the app it comes from: see [finding things in the logs](#finding-things-in-the-logs).

### Finding things in the logs

Every line says which part of the app wrote it, in brackets after the level:

```
2026-11-10 11:23:03.159 INFO [server] gunicorn.error: Listening at: http://0.0.0.0:5000
2026-11-10 11:23:04.051 INFO [scheduler] app.services.scheduler: Background scheduler started (tick every 30s)
2026-11-10 11:23:04.170 INFO [web] app.access: 10.0.0.5 "anna" "GET /alerts HTTP/1.1" 200 1839 2ms "Mozilla/5.0 …"
2026-11-10 11:23:04.237 INFO [api] app.access: 10.0.0.5 "anna" "GET /api/v1/alerts HTTP/1.1" 200 16031 62ms "Mozilla/5.0 …"
```

| Part | What |
|---|---|
| `api` | API requests (`/api/…`, `/mcp`, `/metrics`, `/healthz`) and the API's own messages |
| `web` | Requests for the pages and their files |
| `sync` | Reading Nautobot, LibreNMS and the wireless controllers; data contract checks |
| `board` | The alert board's rules |
| `scheduler` | The background jobs |
| `alerts-in` | Alerts pushed to the app: LibreNMS, webhooks |
| `notify` | Notifications sent out |
| `auth` | Sign-in and API tokens (created, revoked, purged) |
| `db` | Migrations and the database |
| `server` | gunicorn and uvicorn, the startup log, settings |

One part's lines:

```bash
docker compose logs api | grep '\[sync\]'
docker compose logs -f api | grep -E '\[(alerts-in|notify)\]'   # follow pushes and notifications
docker compose logs api | grep '\[api\]' | grep '" 5[0-9][0-9] '   # API errors
```

With `LOG_FORMAT=json` each line has `"part"` (and `time`, `level`, `logger`, `message`, `exception`); in Loki, for example, `{compose_service="api"} | json | part="sync"`. Request lines (`api`, `web`) go to stdout, everything else to stderr. `LOG_LEVEL=DEBUG` adds detail, e.g. every request the sync makes.
- **Security headers** on every response: a Content-Security-Policy that only runs the app's own scripts and styles (no inline ones: an HTML injection can't restyle the page) and loads images only from the app and the `MAP_TILE_URL` host, plus `nosniff`, `X-Frame-Options: DENY` and a `strict-origin-when-cross-origin` referrer policy.
- **Compression**: text answers over 1 KB (pages, JSON, CSS, JS, CSV) are gzipped for browsers that accept it, with `Vary: Accept-Encoding`. At 1,200 sites the board's data (about 1.3 MB) and the map's (0.8 MB) shrink to about a tenth, which matters with many boards and wall screens refreshing. Streamed exports, partial and not-modified answers, and a new API token's answer are left as they are. The access log's response size is then the compressed size. To compress in your proxy instead, set `COMPRESS_RESPONSES=false` there and, for nginx, turn it on for proxied JSON (by default nginx compresses only HTML, and nothing proxied):
  ```nginx
  gzip on;
  gzip_proxied any;
  gzip_types application/json application/javascript text/css text/csv image/svg+xml;
  gzip_vary on;
  ```
- **Unprivileged users:** the API runs as `app` (uid 10001), the pages as `bun`.
- **Health check:** the API's Docker `HEALTHCHECK` probes `/healthz` (the pages' asks for the page shell), so `docker ps` shows `healthy`/`unhealthy`. It never calls Nautobot or LibreNMS, so an upstream outage doesn't mark the app unhealthy.
- **Shared cache:** the bundled `docker-compose.yml` runs a `redis` service and sets `CACHE_TYPE=RedisCache`, so the 4 Gunicorn workers share one cache (the board, map levels, geocoding) and the MCP rate limit. Redis holds nothing that isn't rebuilt: it needs no volume or backup. With your own Redis, set `CACHE_REDIS_URL`. `CACHE_TYPE=SimpleCache` gives each worker its own cache again: it works, but each worker rebuilds and limits on its own.
- **Migrations:** before starting the app the container runs `python -m app migrate` (see [database migrations](#database-migrations)).

## Backup and restore

What to keep, and what comes back by itself:

- **Rebuilt automatically:** the Nautobot and LibreNMS inventory caches (cables included) and what the wireless controllers say (access points, Plug and Play, which switch port each is on). Losing them costs one full sync.
- **Not rebuilt from anywhere:** alert history (when devices went down and came back), case numbers, criticality overrides, site level changes, maintenance windows, API tokens and each tenant's status page link (lost, every customer needs a new link). **Back these up.**
- **Not in the database at all:** `.env` (every setting, the wireless controllers' passwords too) and, with the bundled proxy, `reverse-proxy/certs/`. Keep a copy with your other secrets.

With the bundled `docker-compose.yml` everything lives in the `postgres_data` volume; `docker compose down -v`, or losing the host, deletes it.

**Back up** (e.g. nightly from cron on the host; the dump is small):

```bash
docker compose exec -T postgres pg_dump -Fc -U nautobot_maps nautobot_maps > nautobot-maps-$(date +%F).dump
```

**Restore** (stop the app first so nothing writes meanwhile):

```bash
docker compose stop web api
docker compose exec -T postgres pg_restore --clean --if-exists --no-owner -U nautobot_maps -d nautobot_maps < nautobot-maps-2026-09-29.dump
docker compose start api web
```

Use your `POSTGRES_USER` / `POSTGRES_DB` if you changed them.

**Upgrading PostgreSQL to a new major version** (e.g. `postgres:16-alpine` → `postgres:17-alpine`): the new version can't read the old data directory, so dump, recreate, restore:

1. Take a backup as above.
2. `docker compose down`, then `docker volume rm <project>_postgres_data` (see `docker volume ls`).
3. Change the image in `docker-compose.yml` (or `docker-compose.override.yml`).
4. `docker compose up -d postgres`, restore the dump as above, then `docker compose up -d`.

**Growth:** alert history is kept for two years by default (`ALERT_HISTORY_RETENTION_DAYS=730`; `0` keeps it forever). The scheduler prunes once a day: resolved alerts with their events and cases, and site level changes. Open alerts are never pruned.

| What | On disk, with indexes |
|---|---|
| One device incident (down, then up): its alert, two events, and the site's level changes | ≈ 1.2 KB |
| 100 incidents a day | ≈ 45 MB a year |
| 1,000 incidents a day | ≈ 450 MB a year |

These figures were measured on PostgreSQL 17 with 20,000 incidents. Notes, cases and longer reasons add a little. A flapping device is one incident, not one per change.

How to choose:
- **Upgrading from a version that kept everything:** the first daily prune deletes history older than two years. To keep it, set `ALERT_HISTORY_RETENTION_DAYS=0` (or a longer period) before upgrading, or back up first.
- The [availability report](availability.md) refuses periods older than the retention (its calendar doesn't offer those days), so keep at least as long as you report on, e.g. two years for year-on-year.
- Back up before lowering it: pruning deletes for good.

Watch it in `/metrics`:
- `nautobot_maps_table_bytes{table}` and `nautobot_maps_table_rows_estimate{table}`: size per table;
- `nautobot_maps_history_oldest_timestamp_seconds`: how far back history goes, which stops moving back once retention prunes.

## Database migrations

The schema is versioned with Alembic: each change is applied once, before the app's workers start, so they never migrate. `python -m app schema-version` shows the database's revision and the one the release expects:

```bash
docker compose exec api python -m app schema-version
```

Rolling back to an older release after a newer one migrated the database stops at startup (it doesn't know the newer revision): run the release the database was migrated with, or restore a backup taken before the upgrade. Releases before 0.3.0 (before the new stack, #613) can't start on it any more: 0.5.2 changed the schema (#707). Going back that far needs the backup you took before 0.3.0.

### Upgrading from a release before the new stack (#613)

The first start of this release takes over the database as it is (schema version 33, every table and its data), then upgrades it; nothing to do beforehand but a [backup](#backup-and-restore). A database below version 33 is refused with what to do: start the previous release once on it, then this one. Then:

- **The API is under `/api/v1/...`.** The old paths (`/api/alerts`, `/api/librenms/alert`, `/api/alertmanager`, …) answer `308` with the new one, method and body kept: LibreNMS transports, Alertmanager and scripts keep working, but change their URLs to `/api/v1/...` when you can. `/api/docs` lists every route.
- **The command line** is `python -m app ...` (was `python -m nautobot_maps ...`), with the same commands and options.
- With the bundled proxy, update `reverse-proxy` with the rest of the repository: its status page rule covers `/api/v1/status/`.

## Monitoring

`/healthz` is the liveness probe: 200 while the app answers and, when a database is configured, the database too; 503 when a configured database doesn't answer. Without `NAUTOBOT_MAPS_DATABASE_URL` (a map-only setup) it checks only the app. It also reports `inventory_sync_age_seconds` (seconds since the Nautobot sync last succeeded, `null` if never) without failing on it, since restarting the app can't fix a sync that fails upstream. For people, the top bar on every page says the same in plain words, from `GET /api/v1/app-status` (`state`: ok, stale or down, and why per source).

`/metrics` serves Prometheus metrics, read from the database when scraped (so every worker gives the same answer):

| Metric | Meaning |
|---|---|
| `nautobot_maps_sync_last_success_timestamp_seconds{source}` | When the sync last finished without error |
| `nautobot_maps_sync_last_attempt_timestamp_seconds{source}` | When it last started |
| `nautobot_maps_sync_last_duration_seconds{source}` | How long the last finished sync took |
| `nautobot_maps_sync_failing{source}` / `nautobot_maps_sync_running{source}` | 1 if the last sync failed / while one runs |
| `nautobot_maps_open_alerts{level}` | Open device alerts by level |
| `nautobot_maps_sites{level}` | Sites by level at the last board build |
| `nautobot_maps_up` | Always 1: the app answered the scrape |
| `nautobot_maps_database_up` | The database answered this scrape |
| `nautobot_maps_notifications_pending{channel}` / `nautobot_maps_notifications_failed{channel}` | Notifications waiting to be sent / given up ([notifications](notifications.md)) |
| `nautobot_maps_board_builds_total{trigger}` / `nautobot_maps_board_build_seconds_total{trigger}` | Alert board builds and the time they took, by trigger: `scheduler` (after a sync), `push` (LibreNMS or webhook alert), `change` (case, acknowledgement, maintenance), `request` (a page found no stored board) |
| `nautobot_maps_board_build_last_duration_seconds{trigger}` | How long the last build took |
| `nautobot_maps_table_bytes{table}` / `nautobot_maps_table_rows_estimate{table}` | Each table's size on disk (with indexes) and PostgreSQL's row estimate ([growth](#backup-and-restore)) |
| `nautobot_maps_history_oldest_timestamp_seconds` | The oldest site level change kept: how far back history goes |
| `nautobot_maps_sites_coordinate_problems{problem}` | Board sites with missing or wrong coordinates: `invalid`, `zero`, `swapped`, `far`, `missing` ([below](#sites-with-missing-or-wrong-coordinates)) |
| `nautobot_maps_wireless_access_points{controller,state}` / `nautobot_maps_wireless_access_points_matched{controller}` | Access points each [wireless controller](sources.md#wireless-controllers-access-points) instance listed at its last answer, up or down, and how many match a Nautobot device; each instance's sync is in the `sync` series as `source="wireless:catalyst_center:<name>"` or `"wireless:aruba_central:<name>"` |
| `nautobot_maps_contract_mismatches{source,endpoint,field}` | Records of the last sync whose field didn't match the [data contract](data-contract.md); 0 series when all match |

`source` is `nautobot_inventory`, `nautobot_inventory_reconcile` (daily full sync), `librenms_inventory` or a wireless controller's (above). Request counts and response times are in the access log. `/metrics` needs no sign-in, even with `AUTH_REQUIRE_VIEWER=true`, since it holds only counts (no site or device names); set `METRICS_ENABLED=false` if even those should stay private.

**The board is built once, not per request:**
- The scheduler builds it after each sync and stores it in the cache. It stays stored a little longer than `CACHE_TTL`, until the next build replaces it.
- A case, acknowledgement or maintenance change rebuilds it in the background.
- Only one build runs at a time across all workers. A page that finds no stored board waits for the running build instead of starting another.

With the shared Redis cache, `nautobot_maps_board_builds_total{trigger="request"}` should hardly grow. If it does, the board expires between syncs: check that the scheduler runs (`BACKGROUND_SYNC_ENABLED`).

An example alert, for a sync interval of 5 minutes:

```yaml
- alert: NautobotMapsInventoryStale
  expr: time() - nautobot_maps_sync_last_success_timestamp_seconds{source="nautobot_inventory"} > 3 * 300
  for: 5m
  annotations:
    summary: "No successful Nautobot inventory sync for 15 minutes; the alert board shows old data"
```

## Sites with missing or wrong coordinates

A site without coordinates is missing from the map, and one with wrong coordinates pulls the map's first view out over the sea. The map shows a line under its count when the alert board has any, e.g. "12 sites aren't on the map · 2 have wrong coordinates · **Check**"; **Check** lists them worst first (the first 50, the rest in the CSV), each with a link to fix it in Nautobot and **Show** for those on the map.

| Problem | Meaning |
|---|---|
| `invalid` | Impossible coordinates: latitude beyond ±90 or longitude beyond ±180 |
| `zero` | At 0,0: the coordinates were never set |
| `swapped` | Far from the other sites in its region, but not with latitude and longitude swapped |
| `missing` | No coordinates: on the board, not on the map |
| `far` | Far from the other sites in its region: a hint to check (a lone site abroad can be right) |

**"Far" is measured within the site's region**, not from the middle of the whole network, so a network on several continents isn't flagged. The region is the closest part of the site's Nautobot location tree ("EMEA › DNK", then "EMEA") with at least 3 sites with coordinates; with none, the whole network. A site is far when it is more than 4 × the region's typical distance from the region's middle (the median point), and at least 1,000 km (2,000 km for the whole network). Each one says what it is compared with: "9,194 km from the other sites in EMEA › DNK". A page for some sites only (`?tenant=`) still compares them with every site in their region.

`far` is only a hint: the line counts the sites that are missing or wrong, and the far ones come last in the list under their own heading ("2 sites are far from the others" only when nothing else is wrong).

Only the board's sites are checked, and one without coordinates (or at 0,0) only when it has devices, in maintenance or down ones included: regions and buildings above the sites have none by design. The middle is a median per axis, so a region across the 180° meridian gets wrong results: read `far` there with care (and set `MAP_DEFAULT_VIEW`). It reads the stored board, so it costs no Nautobot call; the map checks again every 15 minutes. API: `GET /api/v1/locations/coordinate-check` (JSON, with counts) and `/api/v1/locations/coordinate-check.csv`, both taking `tenant=` and `q=` like the map: on a map for some sites only, the line, the list and the CSV cover those sites. The metric is left out until a board is stored (a scrape never builds one).

