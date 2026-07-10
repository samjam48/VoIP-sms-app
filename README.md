# AA SMS Mini App

A minimal localhost app for sending SMS via the [A&A SMS API](https://support.aa.net.uk/SMS_API),
with local message history, contacts, and multiple VoIP number profiles.
No database, no accounts — just `.env` config and flat files.

## Setup

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env   # then edit .env with your A&A credentials
```

## Run

### Dev mode (manual)

Both the launchd service and a manual run bind `127.0.0.1:5050`. **Stop the
service first** if it is installed, or the second process will fail to bind:

```bash
launchctl bootout gui/$(id -u)/com.samjam.aa-sms
./venv/bin/python app.py
```

Open http://127.0.0.1:5050 in your browser.

### Service mode (always-on background)

To keep the app running after you close the terminal — including email polling when
the browser is closed — install it as a macOS launchd service:

```bash
./scripts/install-launchd.sh
```

This installs two jobs:

- **App service** (`com.samjam.aa-sms`) — starts on login, restarts on crash
  (throttled to at most once per 15s if startup keeps failing)
- **Weekly backup** (`com.samjam.aa-sms-backup`) — Sundays at 03:00

After editing the plist templates under `launchd/`, re-run
`./scripts/install-launchd.sh` so `~/Library/LaunchAgents/` picks up the changes.

Verify the service is up:

```bash
curl http://127.0.0.1:5050/healthz
```

View logs:

```bash
tail -f logs/app.log
```

**Stop the service** (required before running manually in dev mode):

```bash
launchctl bootout gui/$(id -u)/com.samjam.aa-sms
```

**Uninstall both launchd jobs:**

```bash
launchctl bootout gui/$(id -u)/com.samjam.aa-sms
launchctl bootout gui/$(id -u)/com.samjam.aa-sms-backup
rm ~/Library/LaunchAgents/com.samjam.aa-sms.plist
rm ~/Library/LaunchAgents/com.samjam.aa-sms-backup.plist
```

The app binds to `127.0.0.1` only — it is not exposed to the internet.

## Configuration

All configuration lives in `.env` (see `.env.example` for a documented template):

- **Number profiles** — `AA_PROFILE_N_NAME / NUMBER / USERNAME / PASSWORD` blocks.
  Add as many as you like; the app discovers them at startup.
- **`AA_DRY_RUN=true`** — fake sends without calling the real API (no charges),
  useful for trying the app out.
- **Email polling (optional)** — each profile's `AA_PROFILE_N_SRR` Gmail inbox is
  polled for inbound SMS and delivery reports from `sms@aa.net.uk`. See
  `docs/EMAIL_SRR_PLAN.md` and `.env.example`.
  - **Background poll** (`EMAIL_POLL_ENABLED=true`) — recommended for service
    mode so inbound mail is ingested while the browser is closed.
  - **UI auto-refresh** only reloads contacts/history from disk; it does **not**
    check IMAP. Use the ↻ button (or enable background poll) to fetch new email.
  - Interval: `EMAIL_POLL_INTERVAL_SECONDS` (default 120).

## Data

- `data/contacts.json` — contact list.
- `data/history.jsonl` — append-only log of all sent and logged-received messages.
- `data/archived.json` — archived thread state.
- `data/email_sync.json` — IMAP sync watermarks.

All are plain files, gitignored, created automatically. JSON writes use atomic
replace (temp file + rename) to reduce corruption risk on crash.

### Backups

Weekly backups are stored at `data/backups/YYYY-MM-DD/` (last 8 kept).
Leftover `*.tmp` files from interrupted writes are skipped (and cleaned up).
Run a backup manually:

```bash
./scripts/backup-data.sh
```

Override retention: `KEEP_BACKUPS=12 ./scripts/backup-data.sh`

Scheduled backups copy while the app may still be writing — fine for routine
recovery. For a guaranteed consistent snapshot, stop the service, run the
backup script, then start the service again.

### Restore from backup

1. Stop the service: `launchctl bootout gui/$(id -u)/com.samjam.aa-sms`
2. Replace `data/` contents with a backup folder, e.g.:
   ```bash
   rm -rf data/contacts.json data/history.jsonl data/archived.json data/email_sync.json
   cp data/backups/2026-07-06/* data/
   ```
3. Restart: `launchctl kickstart -k gui/$(id -u)/com.samjam.aa-sms`

## Notes

- A&A's API has no history or inbound endpoint, so history is logged locally
  and inbound texts are captured via the "Log reply" button or email polling.
- "Sent" means "accepted by the A&A API", not "confirmed delivered".
