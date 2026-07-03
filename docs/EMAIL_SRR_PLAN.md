# Email SRR implementation plan

Recorded preferences and technical spec for per-profile IMAP ingestion of A&A SMS emails.

## User preferences

| Topic | Decision |
|-------|----------|
| Mailboxes | **One inbox per profile** — each profile uses its own Gmail account |
| SRR vs inbound | **Same email per profile** — `AA_PROFILE_N_SRR` is both the SRR destination and where inbound SMS is forwarded |
| Outbound confirmation | Delivery reports arrive at the same mailbox as inbound forwards |
| Outbound UI | **Double tick (✓✓)** when delivery report says **"Delivered to handset"** |
| Backfill scope | As far as message history in each inbox, **max 3 months** |
| After processing | **Mark emails as read** in IMAP |
| IMAP provider | **Gmail** with app passwords |
| Inbound UI labels | **Keep subtle** indicators: "via email" vs "logged manually" |
| Auto-refresh | **120s** when app open; **20s** when a chat thread is open |
| Sender filter | **Only** `sms@aa.net.uk` |

## Email formats (A&A)

### Inbound SMS → email

```
From: +44701407770 <sms@aa.net.uk>
Subject: SMS from 07701 407770 to 07441 116567

{message body}

--
This message was sent to you via Andrews & Arnold's SMS to Email service...
```

- **Profile:** determined by which mailbox is polled (and validated against "to" number in subject).
- **Sender:** first number in subject (`from`).
- **Body:** text before `--` footer.
- **Timestamp:** email `Date` header.

### Outbound delivery report (SRR)

```
From: +447830040242 <sms@aa.net.uk>
Subject: SMS Delivered to handset for +447830040242

Message time 2026-07-03 10:54:16
Message from +447401931314
Message to   +447830040242
Code (1) Delivered to handset
Message:-
{message text}
```

Note: A&A omits colons after field labels in some emails (`Message time` not `Message time :`).

- **Catch-up:** create outbound history from delivery reports when no app send exists.
- **Live:** update existing outbound entry when the app already logged the send.
- **UI:** show ✓✓ only when `delivery_status === "delivered"`.

### Archived Gmail mail

`IMAP_FOLDER=INBOX` only sees non-archived mail. Use:

```env
IMAP_FOLDER=[Gmail]/All Mail
```

to include archived SMS during backfill.

## Configuration

Per profile (in addition to existing `AA_PROFILE_N_*` keys):

```env
AA_PROFILE_N_SRR=profile@gmail.com          # mailbox + SRR address (same)
AA_PROFILE_N_IMAP_PASSWORD=gmail_app_password
```

Global:

```env
EMAIL_POLL_ENABLED=true
EMAIL_POLL_INTERVAL_SECONDS=120
IMAP_HOST=imap.gmail.com
IMAP_FOLDER=INBOX
IMAP_BACKFILL_MONTHS=3
```

Removed / deprecated: single `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_DEFAULT_PROFILE_ID`, `EMAIL_FROM_REGEX`, `EMAIL_BODY_REGEX`.

## Sync state

File: `data/email_sync.json` (per profile):

```json
{
  "profile_1": {
    "backfill_complete": true,
    "last_uid": 12345,
    "processed_message_ids": ["<msg-id@...>"]
  }
}
```

1. **First run:** search `FROM sms@aa.net.uk SINCE {3 months ago}`, process oldest→newest, record UIDs and Message-IDs, mark read.
2. **Thereafter:** only `UID > last_uid` from `sms@aa.net.uk`.
3. **Dedup:** skip if Message-ID already processed or `email_message_id` exists in history.

## Implementation checklist

- [x] `aa_email.py` — classify and parse inbound vs outbound AA emails
- [x] `email_poller.py` — per-profile poll loop, backfill, mark read
- [x] `storage.py` — sync state, history update, outbound matching
- [x] `app.py` — load per-profile IMAP credentials from env
- [x] `static/app.js` — 120s/20s refresh, ✓✓ for delivered
- [x] `.env.example` — documented new config shape

## Out of scope (backlog later)

- Per-mailbox routing beyond profile=SRR email (already covered)
- Delivery status UI for rejected/buffered (store only; ✓✓ for delivered only)
- Public webhook SRR URL
