"""Optional IMAP polling for SMS forwarded to a mailbox as email.

A&A can forward inbound SMS to an email address. Point the IMAP_* settings
at that mailbox and poll_email_once() will parse unseen messages and log
them as inbound history entries.
"""

import email
import email.header
import imaplib
import os
import re
import threading
import time

import aa_client
import storage


def _imap_config():
    return {
        "host": os.environ.get("IMAP_HOST", ""),
        "user": os.environ.get("IMAP_USER", ""),
        "password": os.environ.get("IMAP_PASSWORD", ""),
        "folder": os.environ.get("IMAP_FOLDER", "INBOX"),
        "sender_filter": os.environ.get("IMAP_SENDER_FILTER", "").strip(),
        "default_profile_id": os.environ.get("IMAP_DEFAULT_PROFILE_ID", "profile_1"),
        "from_regex": os.environ.get("EMAIL_FROM_REGEX", r"From[:\s]+\+?(\d{7,15})"),
        "body_regex": os.environ.get("EMAIL_BODY_REGEX", r"Message[:\s]+(.+)"),
    }


def _decode_header(value):
    if not value:
        return ""
    parts = email.header.decode_header(value)
    decoded = []
    for text, charset in parts:
        if isinstance(text, bytes):
            decoded.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(text)
    return "".join(decoded)


def _extract_body(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return str(msg.get_payload())
    charset = msg.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def poll_email_once(profiles):
    """Poll the configured mailbox once. Returns (logged_entries, error).

    logged_entries is a list of history entries created; error is None on
    success or a human-readable message on failure.
    """
    cfg = _imap_config()
    if not cfg["host"] or not cfg["user"]:
        return [], "IMAP is not configured (set IMAP_HOST and IMAP_USER in .env)"

    profile = profiles.get(cfg["default_profile_id"])
    if profile is None:
        return [], f"IMAP_DEFAULT_PROFILE_ID '{cfg['default_profile_id']}' does not match any profile"

    try:
        conn = imaplib.IMAP4_SSL(cfg["host"])
        conn.login(cfg["user"], cfg["password"])
        conn.select(cfg["folder"])
    except (imaplib.IMAP4.error, OSError) as exc:
        return [], f"IMAP connection failed: {exc}"

    logged = []
    try:
        criteria = ["UNSEEN"]
        if cfg["sender_filter"]:
            criteria += ["FROM", f'"{cfg["sender_filter"]}"']
        status, data = conn.search(None, *criteria)
        if status != "OK":
            return [], f"IMAP search failed: {status}"

        for msg_id in data[0].split():
            status, msg_data = conn.fetch(msg_id, "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            subject = _decode_header(msg.get("Subject", ""))
            body = _extract_body(msg)
            searchable = subject + "\n" + body

            from_match = re.search(cfg["from_regex"], searchable)
            body_match = re.search(cfg["body_regex"], searchable)
            if not from_match or not body_match:
                continue

            sender_number = aa_client.normalise_number(from_match.group(1))
            message_text = body_match.group(1).strip()
            contact = storage.find_contact_by_number(sender_number, profile_id=profile["id"])

            entry = {
                "id": storage.new_id(),
                "direction": "inbound",
                "timestamp": storage.utc_now_iso(),
                "profile_id": profile["id"],
                "profile_name": profile["name"],
                "from": sender_number,
                "to": profile["number"],
                "contact_name": contact["name"] if contact else None,
                "message": message_text,
                "aa_response": None,
                "status": "received-email",
                "source": "email",
            }
            storage.append_history(entry)
            logged.append(entry)
    finally:
        try:
            conn.close()
            conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    return logged, None


def start_background_polling(profiles):
    """Start a daemon thread polling the mailbox on a timer, if enabled."""
    enabled = os.environ.get("EMAIL_POLL_ENABLED", "").strip().lower() in ("true", "1", "yes")
    if not enabled:
        return None

    interval = int(os.environ.get("EMAIL_POLL_INTERVAL_SECONDS", "60"))

    def loop():
        while True:
            logged, error = poll_email_once(profiles)
            if error:
                print(f"[email-poller] {error}")
            elif logged:
                print(f"[email-poller] logged {len(logged)} inbound message(s)")
            time.sleep(interval)

    thread = threading.Thread(target=loop, name="email-poller", daemon=True)
    thread.start()
    return thread
