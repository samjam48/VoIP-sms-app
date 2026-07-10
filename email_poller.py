"""Per-profile IMAP polling for A&A inbound SMS and outbound delivery reports."""

import email
import email.header
import imaplib
import os
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import aa_client
import aa_email
import storage

AA_SENDER = aa_email.AA_SENDER

# Skips that are done forever — mark processed, advance UID, mark seen.
_PERMANENT_SKIP_REASONS = frozenset({
    "already processed",
    "not from AA",
    "duplicate inbound",
    "recipient mismatch",
    "originator mismatch",
})

# Parse / classify failures — leave watermark alone so the next poll retries.
_RETRYABLE_SKIP_REASONS = frozenset({
    "unparsed inbound",
    "unparsed outbound report",
    "unrecognised AA email",
})

_poll_lock = threading.Lock()


def _imap_global_config():
    folder_setting = os.environ.get("IMAP_FOLDER", "INBOX")
    folders = [f.strip() for f in folder_setting.split(",") if f.strip()]
    return {
        "host": os.environ.get("IMAP_HOST", "imap.gmail.com"),
        "folders": folders or ["INBOX"],
        "backfill_months": int(os.environ.get("IMAP_BACKFILL_MONTHS", "3")),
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


def _imap_since_date(months):
    since = datetime.now(timezone.utc) - timedelta(days=30 * months)
    return since.strftime("%d-%b-%Y")


def _connect(profile):
    cfg = _imap_global_config()
    imap = profile.get("imap")
    if not imap:
        return None, "IMAP not configured for this profile"

    try:
        conn = imaplib.IMAP4_SSL(imap["host"])
        conn.login(imap["user"], imap["password"])
        return conn, None
    except (imaplib.IMAP4.error, OSError) as exc:
        return None, f"IMAP connection failed for {imap['user']}: {exc}"


def _select_folder(conn, folder):
    status, _ = conn.select(f'"{folder}"' if " " in folder else folder)
    if status != "OK":
        return f"IMAP select failed for folder '{folder}': {status}"
    return None


def _mailbox_uid_high_water(conn):
    status, data = conn.uid("search", None, "ALL")
    if status != "OK" or not data or not data[0]:
        return 0
    uids = [int(uid) for uid in data[0].split() if uid]
    return max(uids) if uids else 0


def _search_message_uids(conn, profile_id, folder, backfill=False):
    cfg = _imap_global_config()
    profile_state = storage.get_profile_email_sync(profile_id)
    folder_uids = profile_state.get("folder_uids") or {}
    last_uid = int(folder_uids.get(folder) or 0)

    if backfill or not profile_state["backfill_complete"]:
        criteria = ["SINCE", _imap_since_date(cfg["backfill_months"]), "FROM", f'"{AA_SENDER}"']
    else:
        next_uid = last_uid + 1
        criteria = ["UID", f"{next_uid}:*", "FROM", f'"{AA_SENDER}"']

    status, data = conn.uid("search", None, *criteria)
    if status != "OK":
        return [], f"IMAP search failed in '{folder}': {status}"

    uids = [int(uid) for uid in data[0].split() if uid]
    uids.sort()
    return uids, None


def _fetch_message(conn, uid):
    status, msg_data = conn.uid("fetch", str(uid), "(RFC822)")
    if status != "OK" or not msg_data or msg_data[0] is None:
        return None
    return email.message_from_bytes(msg_data[0][1])


def _mark_seen(conn, uid):
    conn.uid("store", str(uid), "+FLAGS", "(\\Seen)")


def _already_processed(profile_id, message_id):
    if not message_id:
        return False
    profile_state = storage.get_profile_email_sync(profile_id)
    if message_id in profile_state["processed_message_ids"]:
        return True
    return storage.history_has_email_message_id(message_id)


def _process_inbound(profile, parsed, message_id):
    if aa_client.normalise_number(parsed["to"]) != profile["number"]:
        return None, "recipient mismatch"

    contact = storage.find_contact_by_number(parsed["from"], profile_id=profile["id"])
    received_at = parsed.get("received_at") or storage.utc_now_iso()

    if storage.find_duplicate_inbound(
        profile["id"], parsed["from"], parsed["message"], received_at
    ):
        return None, "duplicate inbound"

    entry = {
        "id": storage.new_id(),
        "direction": "inbound",
        "timestamp": received_at,
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "from": parsed["from"],
        "to": profile["number"],
        "contact_name": contact["name"] if contact else None,
        "message": parsed["message"],
        "aa_response": None,
        "status": "received-email",
        "source": "email",
        "email_message_id": message_id,
    }
    storage.append_history(entry)
    return entry, None


def _process_outbound_report(profile, parsed, message_id):
    if aa_client.normalise_number(parsed["from"]) != profile["number"]:
        return None, "originator mismatch"

    report_time = parsed.get("report_time") or storage.utc_now_iso()

    existing = storage.find_outbound_for_delivery_report(
        profile["id"],
        parsed["to"],
        parsed["message"],
        report_time,
    )
    if existing is not None:
        updated = storage.merge_delivery_fields(existing, parsed, message_id)
        return updated, "updated"

    duplicate = storage.find_duplicate_outbound(
        profile["id"], parsed["to"], parsed["message"], report_time
    )
    if duplicate is not None:
        updated = storage.merge_delivery_fields(duplicate, parsed, message_id)
        return updated, "updated"

    contact = storage.find_contact_by_number(parsed["to"], profile_id=profile["id"])
    entry = {
        "id": storage.new_id(),
        "direction": "outbound",
        "timestamp": report_time,
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "from": profile["number"],
        "to": parsed["to"],
        "contact_name": contact["name"] if contact else None,
        "message": parsed["message"],
        "aa_response": None,
        "status": "sent-email",
        "source": "email",
        "email_message_id": message_id,
        "delivery_status": parsed["delivery_status"],
        "delivery_code": parsed.get("delivery_code"),
        "delivery_description": parsed.get("delivery_description"),
        "delivery_report_at": report_time,
    }
    storage.append_history(entry)
    return entry, "logged"


def _process_message(profile, msg, uid):
    message_id = (msg.get("Message-ID") or "").strip()
    if _already_processed(profile["id"], message_id):
        return None, "already processed"

    subject = _decode_header(msg.get("Subject", ""))
    body = _extract_body(msg)
    from_header = msg.get("From", "")
    if not aa_email.is_aa_email(from_header):
        return None, "not from AA"

    kind = aa_email.classify_aa_email(subject, body, from_header)
    if kind == "inbound":
        parsed = aa_email.parse_inbound(
            subject, body, from_header, msg.get("Date", "")
        )
        if parsed is None:
            return None, "unparsed inbound"
        entry, error = _process_inbound(profile, parsed, message_id)
        if entry is None:
            return None, error
        return {"type": "inbound", "entry": entry}, None

    if kind == "outbound_report":
        parsed = aa_email.parse_outbound_report(subject, body)
        if parsed is None:
            return None, "unparsed outbound report"
        entry, outcome = _process_outbound_report(profile, parsed, message_id)
        if entry is None:
            return None, outcome
        action = "outbound_logged" if outcome == "logged" else "outbound_updated"
        return {"type": action, "entry": entry}, None

    return None, "unrecognised AA email"


def poll_profile_once(profile):
    """Poll one profile mailbox. Returns result dict."""
    result = {
        "profile_id": profile["id"],
        "inbound": [],
        "outbound_logged": [],
        "outbound_updated": [],
        "skipped": 0,
        "skipped_reasons": {},
        "error": None,
    }

    if not profile.get("imap"):
        result["error"] = "IMAP not configured (set AA_PROFILE_N_IMAP_PASSWORD)"
        return result

    conn, error = _connect(profile)
    if error:
        result["error"] = error
        return result

    cfg = _imap_global_config()
    profile_state = storage.get_profile_email_sync(profile["id"])
    backfill = not profile_state["backfill_complete"]
    skip_reasons = Counter()

    try:
        for folder in cfg["folders"]:
            select_error = _select_folder(conn, folder)
            if select_error:
                result["error"] = select_error
                return result

            uids, error = _search_message_uids(conn, profile["id"], folder, backfill=backfill)
            if error:
                result["error"] = error
                return result

            folder_high_uid = int((profile_state.get("folder_uids") or {}).get(folder) or 0)
            retryable_uids = []

            for uid in uids:
                msg = _fetch_message(conn, uid)
                if msg is None:
                    continue

                processed, reason = _process_message(profile, msg, uid)
                message_id = (msg.get("Message-ID") or "").strip()

                if processed is not None:
                    storage.mark_email_message_processed(
                        profile["id"], message_id, uid, folder=folder
                    )
                    _mark_seen(conn, uid)
                    folder_high_uid = max(folder_high_uid, uid)
                    if processed["type"] == "inbound":
                        result["inbound"].append(processed["entry"])
                    elif processed["type"] == "outbound_logged":
                        result["outbound_logged"].append(processed["entry"])
                    else:
                        result["outbound_updated"].append(processed["entry"])
                    continue

                result["skipped"] += 1
                skip_reasons[reason or "unknown"] += 1

                if reason in _PERMANENT_SKIP_REASONS:
                    storage.mark_email_message_processed(
                        profile["id"], message_id, uid, folder=folder
                    )
                    _mark_seen(conn, uid)
                    folder_high_uid = max(folder_high_uid, uid)
                else:
                    # Retryable (or unknown) — do not advance past this UID.
                    retryable_uids.append(uid)
                    if reason in _RETRYABLE_SKIP_REASONS or reason:
                        print(
                            f"[email-poller] {profile['id']} uid={uid} "
                            f"deferred ({reason}) — will retry"
                        )

            if retryable_uids:
                # Keep the watermark below the oldest deferred message so
                # UID last_uid+1:* still includes it on the next poll.
                folder_high_uid = min(folder_high_uid, min(retryable_uids) - 1)

            if backfill and not uids:
                folder_high_uid = max(folder_high_uid, _mailbox_uid_high_water(conn))

            folder_uids = dict(storage.get_profile_email_sync(profile["id"]).get("folder_uids") or {})
            folder_uids[folder] = max(0, folder_high_uid)
            storage.update_profile_email_sync(profile["id"], folder_uids=folder_uids)

        if backfill:
            storage.update_profile_email_sync(profile["id"], backfill_complete=True)

    finally:
        try:
            conn.close()
            conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    result["skipped_reasons"] = dict(skip_reasons)
    return result


def poll_email_once(profiles):
    """Poll all configured profile mailboxes once.

    Serialized so the background thread and POST /api/poll-email cannot overlap.
    """
    with _poll_lock:
        return _poll_email_once_unlocked(profiles)


def _poll_email_once_unlocked(profiles):
    """Poll all configured profile mailboxes once (caller holds _poll_lock)."""
    configured = [p for p in profiles.values() if p.get("imap")]
    if not configured:
        return {
            "profiles": [],
            "inbound": [],
            "outbound_logged": [],
            "outbound_updated": [],
            "count": 0,
        }, "No profiles have IMAP configured (set AA_PROFILE_N_IMAP_PASSWORD in .env)"

    all_inbound = []
    all_outbound_logged = []
    all_outbound_updated = []
    profile_results = []
    errors = []

    for profile in configured:
        result = poll_profile_once(profile)
        profile_results.append(result)
        all_inbound.extend(result["inbound"])
        all_outbound_logged.extend(result["outbound_logged"])
        all_outbound_updated.extend(result["outbound_updated"])
        if result["error"]:
            errors.append(f"{profile['name']}: {result['error']}")

    count = len(all_inbound) + len(all_outbound_logged) + len(all_outbound_updated)
    summary = {
        "profiles": profile_results,
        "inbound": all_inbound,
        "outbound_logged": all_outbound_logged,
        "outbound_updated": all_outbound_updated,
        "count": count,
        "logged": all_inbound,
    }

    if errors and len(errors) == len(configured):
        return summary, "; ".join(errors)
    return summary, None


def start_background_polling(profiles):
    """Start a daemon thread polling all profile mailboxes on a timer."""
    enabled = os.environ.get("EMAIL_POLL_ENABLED", "").strip().lower() in ("true", "1", "yes")
    if not enabled:
        return None

    interval = int(os.environ.get("EMAIL_POLL_INTERVAL_SECONDS", "120"))

    def loop():
        while True:
            summary, error = poll_email_once(profiles)
            if error:
                print(f"[email-poller] {error}")
            elif summary["count"]:
                print(
                    f"[email-poller] processed {summary['count']} message(s) "
                    f"({len(summary['inbound'])} inbound, "
                    f"{len(summary['outbound_logged'])} outbound logged, "
                    f"{len(summary['outbound_updated'])} delivery updates)"
                )
            time.sleep(interval)

    thread = threading.Thread(target=loop, name="email-poller", daemon=True)
    thread.start()
    return thread
