# UniFi weekly system check

Runs a full health check of UniFi Network (on the Cloud Key) and UniFi Protect
(on the ENVR) every **Sunday at 5:30 AM Pacific**, then saves and sends a
pass / warn / fail report. It also exposes a small HTTP API so you can run a
check on demand.

Everything is **read-only**: it never changes controller settings.

## What it checks

**Network (Cloud Key)**
| Check | Fails / warns when |
|---|---|
| Controller | Network application update available |
| Device status | Any gateway, switch, AP or other device is not connected |
| Device firmware | Firmware updates are waiting |
| Device load and restarts | CPU ≥ 85 %, memory ≥ 90 %, or the device restarted this week |
| Internet (WAN) | WAN/Internet down, latency ≥ 80 ms, or drops |
| Internet speed test | No recent result from the gateway's scheduled speed test, or below `SYSCHECK_MIN_DOWN_MBPS` / `SYSCHECK_MIN_UP_MBPS` (never starts a test) |
| Link speeds | Any UniFi device (clients excluded) whose path to the gateway has a link below 1 Gbps or uses wireless mesh, or any active SFP/SFP+ port below 10 Gbps (`SYSCHECK_LINK_MIN_MBPS`, `SYSCHECK_SFP_MIN_MBPS`) |
| Device connections | Half duplex, ≥ 1000 port errors that are also ≥ 0.01 % of the port's traffic (`SYSCHECK_PORT_ERROR_RATE_WARN`), PoE faults, AP Wi-Fi experience < 70 % |
| LAN / Wi-Fi health | Controller reports LAN, Wi-Fi or VPN warnings |
| Alarms | Unarchived alarms in the last 7 days |
| Backups | No auto-backup, or the newest is older than 7 days |
| Clients | (info) clients online, wired vs. wireless |

**Protect (ENVR)**
| Check | Fails / warns when |
|---|---|
| Protect application | (info) version |
| Cameras online | Any camera offline |
| Sensors | Sensor offline or battery ≤ 20 % |
| Displays online | Any display offline |
| ENVR storage* | Any disk unhealthy, or estimated retention below 14 days |
| Recording* | Online camera not recording when it should be |
| Camera firmware* | Camera firmware updates waiting |

\* Needs an optional read-only local Protect account (the API key can't see these).

Thresholds can be changed with environment variables (see `syscheck/config.py`).

## Setup

1. **Create API keys, or local read-only accounts.** On each console, look for
   *Integrations* (left sidebar in Network 11, *Settings → Control Plane →
   Integrations* in older versions) and create an API key. If there is no
   Integrations page, create a local **View Only** admin (*Admins & Users →
   Create New → Restrict to Local Access Only*) and set
   `UNIFI_NETWORK_USERNAME/PASSWORD` and `UNIFI_PROTECT_USERNAME/PASSWORD`
   instead. Every check works either way.
2. **(Optional) Read-only Protect account.** In UniFi OS on the ENVR, create a
   local user with **View Only** access to Protect. This enables the storage,
   recording and camera-firmware checks.
3. **Configure.** `cp .env.example .env` and fill it in on the machine that will
   run the check. Never commit `.env` or paste keys into chat.
4. **Run it** on any always-on machine inside the network (it must reach both
   consoles):

   ```bash
   docker compose up -d --build
   ```

   Or without Docker: `pip install -r requirements.txt && python -m syscheck serve`.

   Running it on an old Mac? See [docs/old-mac-linux-setup.md](docs/old-mac-linux-setup.md).

## Commands

```bash
python -m syscheck run --dry   # run now, print the report, send nothing
python -m syscheck run         # run now and deliver the report
python -m syscheck schedule    # weekly schedule only
python -m syscheck serve       # weekly schedule + HTTP API (Docker default)
```

The schedule uses `America/Los_Angeles`, so it stays at 5:30 AM local through
daylight-saving changes. Change it with `SYSCHECK_TZ`, `SYSCHECK_WEEKDAY`
(Mon=0 … Sun=6) and `SYSCHECK_TIME`.

## HTTP API

| Method | Path | Auth | Returns |
|---|---|---|---|
| GET | `/health` | none | `{"ok": true, "next_run": "…"}` |
| GET | `/report/latest` | Bearer token | Latest report as JSON |
| POST | `/check` | Bearer token | Runs a full check now and returns the report |

```bash
curl -X POST -H "Authorization: Bearer $SYSCHECK_API_TOKEN" http://<host>:8080/check
```

## Report delivery

### Discord (recommended)

Two Discord messages are posted after each run:

1. **Full report** (`DISCORD_WEBHOOK_FULL`): an overview with everything that
   needs attention, per-section counts and the 7-day speed tests, with the full
   report attached as a file.
2. **Network paths** (`DISCORD_WEBHOOK_SUMMARY`, defaults to the same channel):
   a green "ready to go" or red embed with one line per traced route.

Create a webhook in Discord: channel **Edit Channel → Integrations → Webhooks →
New Webhook → Copy Webhook URL**. Then run `./setup-discord.sh` on the Mac mini
and paste the link(s). Test with `./send-now.sh`.

### Live offline alerts

While the service runs (`./start.sh`), it also checks the key devices every 2
minutes and posts to Discord when one goes offline (confirmed on two checks in a
row, to skip blips) and again when it's back, with how long it was down. It also
alerts if the Cloud Key itself can't be reached. If the internet is down when an
alert happens, it's posted as soon as the connection returns.

- Devices: every device named in `SYSCHECK_ROUTES`, or set `SYSCHECK_WATCH_DEVICES`.
- Channel: `DISCORD_WEBHOOK_ALERTS`, defaulting to the summary channel.
- `SYSCHECK_WATCH_INTERVAL` (seconds, min 60), `SYSCHECK_WATCH=false` to turn off.

### More live alerts

- **Internet outages:** when the internet comes back, posts how long it was down
  and from when to when.
- **Link speed drops:** if any hop on a traced route drops below its required
  speed (or the path changes) mid-week, posts right away, and again when it's
  back to full speed. Offline devices are covered by the offline alert instead.
- **Extra route checks:** `SYSCHECK_EXTRA_ROUTE_CHECKS=Wed 17:30` (in
  settings.env) posts the route card to the summary channel at those times.
  The card also lists **port error growth**: only ports whose error counters
  went up since the previous mid-week check (at least `SYSCHECK_ERROR_GROWTH_WARN`
  new errors, default 100, that are also ≥ 0.01 % of that port's traffic).
  Counts are saved in `data/port-errors.json`. Run it now with `./midweek-now.sh`.
- **"Is the Mac mini alive?"** Create a free check at healthchecks.io (period 5
  minutes, grace 10 minutes, add its Discord integration), then run
  `./setup-healthcheck.sh` and paste the ping URL. The service checks in every 2
  minutes; if the check-ins stop, healthchecks.io alerts you.

### Power-flicker alerts

When the Mac mini starts up after losing power, it posts **"⚡ Mac mini lost
power and is back online"** with when it went off, how long it was off, and
which UniFi devices restarted around the same time. A safe shutdown also posts a
note, so you can tell them apart: **"🔄 Mac mini restarted"** when it's back
within 5 minutes (Ubuntu's Restart, `sudo reboot`, updates), or **"🔌 Mac mini was
powered off safely and is back online"** when it was off longer (a short press of
the power button or Ubuntu's Power Off). Set `SYSCHECK_ANNOUNCE_RESTARTS=false` to
only hear about power losses. Holding the power button down to force it off
counts as a power loss. This needs the Mac mini to power on by
itself after an outage (see docs/old-mac-linux-setup.md).

### Email

Two emails go out after each run:

1. **Full breakdown** to `SYSCHECK_EMAIL_TO`: every check, including the last 7
   days of the gateway's automatic speed tests.
2. **Network paths** to `SYSCHECK_SUMMARY_EMAIL_TO`: one line per traced route
   (gateway → each device named in `SYSCHECK_ROUTES`, comma-separated, names as
   shown in UniFi), with a green "ready to go" banner when every hop meets the
   speed rules. Hop details only appear for a route with a problem.

Test email delivery any time with `./send-now.sh`. Start the always-on weekly
service with `./start.sh`.

### Settings

Every run saves Markdown, HTML and JSON to `reports/`. It also sends to each of
these that is configured:

- **Email:** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SYSCHECK_EMAIL_TO` (comma-separated)
- **Chat webhook:** `SYSCHECK_WEBHOOK_URL` (Slack, Teams or Discord incoming webhook)

## Development

```bash
python -m pytest -q
```

Tests include an end-to-end run against a fake UniFi console.
