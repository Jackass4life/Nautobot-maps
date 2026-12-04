# Notification log on the server

With `NOTIFY_LOG_FILE=/var/log/nautobot-maps/notifications.log` in `.env`, the API adds one line to `logs/notifications.log` here for every notification it sends, retries or gives up (#806): Teams, webhook, your own mails and customers' mails. `docker-compose.yml` maps this folder into the API's container. Nothing here except this README is ever committed (`.gitignore`).

The API runs as user 10001, so it must be allowed to write here, once:

```bash
sudo chown 10001:10001 logs
```

Without that, the app logs `NOTIFY_LOG_FILE … can't be written` and goes on sending.

One JSON line per message:

```json
{"time": "2026-12-04T09:12:03Z", "status": "sent", "channel": "customer_email", "to": "noc@customer.example", "subject": "🔴 Aarhus HQ: Outage", "events": 1, "outbox_ids": [4711], "error": ""}
```

- `status`: `sent`, `retrying` (failed, tried again later) or `given_up` (after 10 attempts).
- `channel`: `email` (`NOTIFY_EMAIL_TO`), `customer_email`, `teams` or `webhook`; `to` is empty for the last two.
- `events`: more than 1 is a summary mail.

The file holds customers' mail addresses: keep the folder readable only by whom may see them. At 10 MB it is renamed `notifications.log.1` (up to `.5`, the oldest deleted).

```bash
tail -f logs/notifications.log                          # as they are sent
grep '"given_up"' logs/notifications.log                # what never arrived
grep 'customer.example' logs/notifications.log | tail   # one customer's mails
```
