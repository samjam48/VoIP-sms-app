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

```bash
./venv/bin/python app.py
```

Open http://127.0.0.1:5050 in your browser.

## Configuration

All configuration lives in `.env` (see `.env.example` for a documented template):

- **Number profiles** — `AA_PROFILE_N_NAME / NUMBER / USERNAME / PASSWORD` blocks.
  Add as many as you like; the app discovers them at startup.
- **`AA_DRY_RUN=true`** — fake sends without calling the real API (no charges),
  useful for trying the app out.
- **Email polling (optional)** — each profile's `AA_PROFILE_N_SRR` Gmail inbox is
  polled for inbound SMS and delivery reports from `sms@aa.net.uk`. See
  `docs/EMAIL_SRR_PLAN.md` and `.env.example`.

## Data

- `data/contacts.json` — contact list.
- `data/history.jsonl` — append-only log of all sent and logged-received messages.

Both are plain files, gitignored, created automatically.

## Notes

- A&A's API has no history or inbound endpoint, so history is logged locally
  and inbound texts are captured via the "Log reply" button or email polling.
- "Sent" means "accepted by the A&A API", not "confirmed delivered".
