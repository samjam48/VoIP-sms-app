# Backlog

Ideas and future work for the AA SMS Mini App. Not committed to any order beyond the top item.

## Next up

### Email SRR handling via IMAP

**In progress** — see `docs/EMAIL_SRR_PLAN.md` for spec and preferences.

Extend the existing email poller to handle A&A emails from the per-profile `SRR` address (and/or a shared mailbox), so the app can:

- **Outbound:** parse send/delivery report emails and correlate them with logged history entries (confirm what A&A accepted/sent).
- **Inbound:** continue logging received texts from the same email hook where profiles forward inbound SMS.

Requires sample emails from A&A for both report types, regex/parser design, and matching logic (destination, message body, timestamp window). Keeps everything localhost-friendly without a public webhook URL.

---

## Later

### Public delivery-report webhook URL

Add an `POST /api/sms-delivery` (or similar) endpoint and pass an HTTPS URL as `srr` instead of email. A&A calls back with `%code`, `%dest`, `%oa`, etc. Enables in-app delivery status (e.g. double-tick) when reports arrive.

Needs a publicly reachable host (deploy, tunnel, etc.). Delivery reports are best-effort per A&A docs — do not rely on them always arriving.

### Electron desktop app

Wrap the Flask app (or a extracted frontend) in Electron for a dedicated desktop window, system tray, notifications, and optional auto-start — without changing the core send/history logic.

### In-app delivery status UI

Once reports are ingested (email or webhook), show delivery state on outbound bubbles separately from the single ✓ (A&A accepted). e.g. `delivery_status` field on history entries and ✓✓ / “rejected” in meta.

### Per-profile IMAP routing

If each profile uses a different mailbox for SRR and inbound forwarding, map profiles to mailboxes instead of a single `IMAP_DEFAULT_PROFILE_ID`.
