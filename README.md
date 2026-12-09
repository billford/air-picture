# Air Picture — Aircraft Watch Agent

Monitors aircraft over Chagrin Falls, Ohio throughout the day. Logs all
ADS-B traffic to SQLite, detects anomalies, and generates a daily
intelligence-style briefing via Claude.

## Site

| Dashboard | Daily Briefings |
|-----------|----------------|
| ![Analytics Dashboard](screenshots/dashboard.png) | ![Daily Briefings](screenshots/index.png) |

## Setup

```bash
cd ~/air-picture

# 1. Create venv and install deps (mcp-sdr is a separate checkout; config
#    looks in ~/Projects/mcp-sdr, ~/mcp-sdr, then ~/Documents/mcp-sdr)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e ~/mcp-sdr

# 2. Configure credentials
cp .env.example .env
# Edit .env — set ANTHROPIC_API_KEY at minimum

# 3. Initialize database
.venv/bin/python agent.py --init

# 4. Test a scan (runs for SCAN_DURATION_MINUTES, default 5)
.venv/bin/python agent.py --scan

# 5. Check status
.venv/bin/python agent.py --status

# 6. Generate a report manually
.venv/bin/python agent.py --report

# 7. Download the FAA helicopter list (the report also does this monthly)
.venv/bin/python agent.py --refresh-registry
```

## Scheduling (macOS launchd)

Five LaunchAgent plists live in `launchd/`, with the repo path written as
`__REPO__`:

| Plist | Schedule |
|-------|----------|
| `local.air-picture.scan-30min.plist` | Every 30 min, off-peak hours |
| `local.air-picture.scan-morning.plist` | Every 15 min, 7–9 AM |
| `local.air-picture.scan-evening.plist` | Every 15 min, 4–7 PM |
| `local.air-picture.report-daily.plist` | Daily at 10 AM |
| `local.air-picture.build-site-hourly.plist` | Hourly site deploy |

Install and load them for this checkout (re-run after editing; `--remove`
unloads and deletes them):

```bash
launchd/install.sh
```

The site deploy needs wrangler authorized: either `wrangler login`, or
`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` in `.env` (a token with
Cloudflare Pages: Edit only). It runs on lola, which has no one at its screen
to log in, so lola uses the token.

Verify they are running:

```bash
launchctl list | grep air-picture
```

To prevent missed reports when the Mac is asleep, schedule a daily wake 5 minutes before the report fires:

```bash
sudo pmset repeat wake MTWRFSU 09:55:00
```

## Drones

The briefing has a DRONES section from [drone-watch](https://github.com/billford/drone-watch),
which hears FAA Remote ID broadcasts at the house. `drones.py` reads its
retained MQTT message `drone_watch/visits` (the last 48 h of visits) once per
report. Set `DRONE_MQTT_HOST`, `DRONE_MQTT_USER` and `DRONE_MQTT_PASS` in
`.env`; unset, the section says drone monitoring isn't configured. If the
broker can't be reached the report still goes out, saying the drone data was
unavailable.

The report is public, so only what flew, when, how high and how fast goes
into it: no positions, and no distances from the receivers.

## Helicopters

The briefing has a HELICOPTERS section. A logged aircraft counts as a
helicopter when its ICAO hex is a rotorcraft on the FAA registry, or when it
broadcast the rotorcraft ADS-B emitter category (OpenSky's category 8), which
also catches helicopters registered abroad.

`registry.py` downloads the FAA's releasable aircraft database (about 70 MB)
and keeps the roughly 30,000 rotorcraft in `rotorcraft.json`, which is not
committed. The report refreshes it when it is over 30 days old, and keeps the
old list if the download fails. To refresh it by hand:

```bash
.venv/bin/python agent.py --refresh-registry
```

Each flight records the closest it was seen to the observer (`min_dist_nm`)
and its altitude there. A helicopter seen within `HELI_NEARBY_NM` (default
2 nm) is marked as having passed close by. Like the drones, the public report
says only close or not, never a distance or position, and it names an
operator only when the registrant is a company or government body, never an
individual.

Most positions come from one OpenSky snapshot per scan, every 15 to 30
minutes, so the section is a sample: a pass overhead between scans is
missed.

## Conflict management

The agent writes a PID lock file to `/tmp/sdr_adsb.lock` before accessing
the RTL-SDR dongle. If Claude Desktop is running an ADS-B session, the
launchd job will detect the stale or active lock and skip the cycle cleanly.

## Delivery

| Channel | Config key | Notes |
|---------|-----------|-------|
| File archive | Always on | `~/air-picture/reports/airpicture_YYYY-MM-DD.txt` |
| GitHub Pages | `GITHUB_PAGES` (default `true`) | Rebuilds `docs/` and pushes after each report |
| ntfy.sh push | `NTFY_TOPIC` | Free, no account. Pick any topic name. |
| Facebook page | `FB_PAGE_ID` + `FB_ACCESS_TOKEN` | Reuses scanner-page token |
| Zapier webhook | `ZAPIER_WEBHOOK_URL` | POSTs `{date, report}` JSON |

## File structure

```
air-picture/
├── agent.py        # CLI entry point (--scan / --report / --init / --status)
├── config.py       # All settings + .env loader
├── db.py           # SQLite operations
├── detect.py       # Anomaly detection engine
├── report.py       # Claude API briefing generation
├── drones.py       # DRONES section from drone-watch (MQTT)
├── helicopters.py  # HELICOPTERS section
├── registry.py     # FAA registry: which hex codes are helicopters
├── deliver.py      # File / ntfy / Facebook / Zapier / GitHub Pages delivery
├── build_site.py       # Static site generator (reads reports/, writes docs/)
├── dashboard.py        # Analytics dashboard builder (writes docs/dashboard.html)
├── screenshot.py       # Headless screenshot tool (updates screenshots/)
├── notable_events.json # Hand-curated notable detections shown on dashboard
├── docs/               # Generated GitHub Pages site (committed)
├── screenshots/        # README screenshots (committed)
├── air_picture.db      # SQLite database (created on --init)
├── reports/            # Daily report archive (gitignored, local only)
└── .env                # Credentials (gitignored)
```
