"""Flat-file storage: data/contacts.json and data/history.jsonl."""

import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CONTACTS_PATH = os.path.join(DATA_DIR, "contacts.json")
HISTORY_PATH = os.path.join(DATA_DIR, "history.jsonl")
ARCHIVED_PATH = os.path.join(DATA_DIR, "archived.json")
EMAIL_SYNC_PATH = os.path.join(DATA_DIR, "email_sync.json")

DEDUP_WINDOW = timedelta(hours=24)

# Serialise all disk I/O so Flask request threads and the email poller
# cannot interleave appends with full-file rewrites.
_lock = threading.RLock()


def _with_lock(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return wrapper


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _load_json_file(path, default):
    """Load JSON from path, or return default if missing/corrupt."""
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[storage] failed to load {path}: {exc} — using empty default")
        return default


def _atomic_write_json(path, data):
    _ensure_data_dir()
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _atomic_write_text(path, content):
    _ensure_data_dir()
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def new_id():
    return uuid.uuid4().hex[:8]


def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Contacts ---

@_with_lock
def load_contacts():
    return _load_json_file(CONTACTS_PATH, [])


@_with_lock
def save_contacts(contacts):
    _atomic_write_json(CONTACTS_PATH, contacts)


@_with_lock
def find_contact_by_number(number, profile_id=None):
    """Find a contact by number, optionally scoped to one profile."""
    for contact in load_contacts():
        if contact.get("number") != number:
            continue
        if profile_id is not None and contact.get("profile_id") != profile_id:
            continue
        return contact
    return None


# --- History ---

@_with_lock
def append_history(entry):
    _ensure_data_dir()
    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    profile_id = entry.get("profile_id")
    peer = _thread_peer(entry)
    if profile_id and peer and is_thread_archived(profile_id, peer):
        unarchive_thread(profile_id, peer)


def _read_history_lines():
    if not os.path.exists(HISTORY_PATH):
        return []
    entries = []
    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                print(f"[storage] skipping corrupt history line: {exc}")
                continue
    return entries


def _write_history_lines(entries):
    content = "".join(
        json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries
    )
    _atomic_write_text(HISTORY_PATH, content)


@_with_lock
def load_history(number=None, limit=None, profile_id=None, include_archived=False):
    """Return history entries, newest first."""
    entries = _read_history_lines()
    if profile_id:
        entries = [e for e in entries if e.get("profile_id") == profile_id]
        if not include_archived:
            archived = get_archived_numbers(profile_id)
            if archived:
                entries = [
                    e for e in entries
                    if _thread_peer(e) not in archived
                ]
    if number:
        entries = [
            e for e in entries
            if e.get("to") == number or e.get("from") == number
        ]
    entries.reverse()
    if limit:
        entries = entries[:limit]
    return entries


@_with_lock
def history_has_email_message_id(message_id):
    if not message_id:
        return False
    return any(e.get("email_message_id") == message_id for e in _read_history_lines())


def normalize_message(text):
    """Normalize SMS text for duplicate comparison."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    normalized = "\n".join(lines).strip()
    return re.sub(r" +", " ", normalized)


def messages_match(left, right):
    """Return True when two messages are likely the same SMS."""
    left_norm = normalize_message(left)
    right_norm = normalize_message(right)
    if not left_norm or not right_norm:
        return False
    if left_norm == right_norm:
        return True
    if len(left_norm) >= 20 and len(right_norm) >= 20:
        if left_norm in right_norm or right_norm in left_norm:
            return True
    return False


def _parse_timestamp(iso_value):
    if not iso_value:
        return None
    try:
        return datetime.fromisoformat(iso_value.replace("Z", "+00:00"))
    except ValueError:
        return None


def within_day(left_time, right_time):
    """True when two timestamps are within 24 hours of each other."""
    return abs(left_time - right_time) <= DEDUP_WINDOW


def _thread_peer(entry):
    if entry.get("direction") == "outbound":
        return entry.get("to")
    return entry.get("from")


def _entry_keep_score(entry):
    """Higher score = prefer keeping this duplicate."""
    direction = entry.get("direction")
    status = entry.get("status")
    if direction == "inbound":
        return {"received-email": 3, "received-manual": 2}.get(status, 1)
    return {"sent": 3, "sent-email": 2, "dry-run": 1}.get(status, 0)


@_with_lock
def find_duplicate_inbound(profile_id, sender, message, received_at_iso):
    """Return an existing inbound entry that likely matches the same SMS."""
    received_at = _parse_timestamp(received_at_iso)
    if received_at is None:
        return None

    for entry in reversed(_read_history_lines()):
        if entry.get("direction") != "inbound":
            continue
        if entry.get("profile_id") != profile_id:
            continue
        if entry.get("from") != sender:
            continue
        entry_time = _parse_timestamp(entry.get("timestamp"))
        if entry_time is None or not within_day(entry_time, received_at):
            continue
        if messages_match(entry.get("message"), message):
            return entry
    return None


@_with_lock
def find_duplicate_outbound(profile_id, destination, message, timestamp_iso):
    """Return an existing outbound entry that likely matches the same SMS."""
    timestamp = _parse_timestamp(timestamp_iso)
    if timestamp is None:
        return None

    for entry in reversed(_read_history_lines()):
        if entry.get("direction") != "outbound":
            continue
        if entry.get("profile_id") != profile_id:
            continue
        if entry.get("to") != destination:
            continue
        entry_time = _parse_timestamp(entry.get("timestamp"))
        if entry_time is None or not within_day(entry_time, timestamp):
            continue
        if messages_match(entry.get("message"), message):
            return entry
    return None


@_with_lock
def find_outbound_for_delivery_report(profile_id, destination, message, report_time_iso):
    """Find the outbound history entry that matches a delivery report."""
    report_time = _parse_timestamp(report_time_iso)
    if report_time is None:
        return None

    candidates = []
    for entry in _read_history_lines():
        if entry.get("direction") != "outbound":
            continue
        if entry.get("profile_id") != profile_id:
            continue
        if entry.get("to") != destination:
            continue
        if not messages_match(entry.get("message"), message):
            continue
        if entry.get("status") not in ("sent", "dry-run", "sent-email"):
            continue
        sent_at = _parse_timestamp(entry.get("timestamp"))
        if sent_at is None:
            continue
        if sent_at > report_time:
            continue
        if report_time - sent_at > timedelta(days=7):
            continue
        candidates.append((report_time - sent_at, entry))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


@_with_lock
def find_duplicate_outbound_email(profile_id, destination, message, report_time_iso):
    """Backward-compatible alias for outbound duplicate detection."""
    return find_duplicate_outbound(profile_id, destination, message, report_time_iso)


@_with_lock
def merge_delivery_fields(entry, parsed, message_id):
    """Merge delivery-report fields onto an existing outbound entry."""
    updates = {
        "delivery_status": parsed["delivery_status"],
        "delivery_code": parsed.get("delivery_code"),
        "delivery_description": parsed.get("delivery_description"),
        "delivery_report_at": parsed.get("report_time"),
        "delivery_report_message_id": message_id,
    }
    return update_history_entry(entry["id"], updates)


@_with_lock
def dedupe_history():
    """Remove duplicate history entries, keeping the best source per message."""
    entries = _read_history_lines()
    kept = []
    removed = 0

    for entry in entries:
        entry_time = _parse_timestamp(entry.get("timestamp"))
        duplicate_index = None
        for index, existing in enumerate(kept):
            if entry.get("profile_id") != existing.get("profile_id"):
                continue
            if entry.get("direction") != existing.get("direction"):
                continue
            if _thread_peer(entry) != _thread_peer(existing):
                continue
            existing_time = _parse_timestamp(existing.get("timestamp"))
            if entry_time is None or existing_time is None:
                continue
            if not within_day(entry_time, existing_time):
                continue
            if not messages_match(entry.get("message"), existing.get("message")):
                continue
            duplicate_index = index
            break

        if duplicate_index is None:
            kept.append(entry)
            continue

        removed += 1
        existing = kept[duplicate_index]
        winner, loser = (
            (entry, existing)
            if _entry_keep_score(entry) > _entry_keep_score(existing)
            else (existing, entry)
        )
        for field in (
            "delivery_status", "delivery_code", "delivery_description",
            "delivery_report_at", "delivery_report_message_id", "email_message_id",
        ):
            if loser.get(field) and not winner.get(field):
                winner[field] = loser[field]
        kept[duplicate_index] = winner

    if removed:
        _write_history_lines(kept)
    return removed


@_with_lock
def update_history_entry(entry_id, updates):
    """Update a history entry in place. Returns the updated entry or None."""
    entries = _read_history_lines()
    for index, entry in enumerate(entries):
        if entry.get("id") != entry_id:
            continue
        entries[index] = {**entry, **updates}
        _write_history_lines(entries)
        return entries[index]
    return None


# --- Archived threads ---

@_with_lock
def load_archived():
    return _load_json_file(ARCHIVED_PATH, [])


@_with_lock
def save_archived(archived):
    _atomic_write_json(ARCHIVED_PATH, archived)


@_with_lock
def get_archived_numbers(profile_id):
    return {
        item["number"]
        for item in load_archived()
        if item.get("profile_id") == profile_id and item.get("number")
    }


@_with_lock
def is_thread_archived(profile_id, number):
    return number in get_archived_numbers(profile_id)


@_with_lock
def archive_thread(profile_id, number):
    if is_thread_archived(profile_id, number):
        return None
    record = {
        "id": new_id(),
        "profile_id": profile_id,
        "number": number,
        "archived_at": utc_now_iso(),
    }
    archived = load_archived()
    archived.append(record)
    save_archived(archived)
    return record


@_with_lock
def unarchive_thread(profile_id, number):
    archived = load_archived()
    remaining = [
        item for item in archived
        if not (item.get("profile_id") == profile_id and item.get("number") == number)
    ]
    if len(remaining) == len(archived):
        return False
    save_archived(remaining)
    return True


# --- Email sync state ---

@_with_lock
def load_email_sync():
    return _load_json_file(EMAIL_SYNC_PATH, {})


@_with_lock
def save_email_sync(state):
    _atomic_write_json(EMAIL_SYNC_PATH, state)


@_with_lock
def get_profile_email_sync(profile_id):
    state = load_email_sync()
    profile_state = state.get(profile_id, {})
    return {
        "backfill_complete": bool(profile_state.get("backfill_complete")),
        "last_uid": int(profile_state.get("last_uid") or 0),
        "folder_uids": dict(profile_state.get("folder_uids") or {}),
        "processed_message_ids": list(profile_state.get("processed_message_ids") or []),
    }


@_with_lock
def update_profile_email_sync(profile_id, **updates):
    state = load_email_sync()
    profile_state = state.get(profile_id, {})
    profile_state.update(updates)
    state[profile_id] = profile_state
    save_email_sync(state)
    return profile_state


@_with_lock
def mark_email_message_processed(profile_id, message_id, uid, folder=None):
    """Record a processed Message-ID and advance the UID watermark."""
    if not message_id and not uid:
        return
    profile_state = get_profile_email_sync(profile_id)
    processed = set(profile_state["processed_message_ids"])
    if message_id:
        processed.add(message_id)
    profile_state["processed_message_ids"] = sorted(processed)[-5000:]
    if uid:
        folder_key = folder or "_default"
        folder_uids = dict(profile_state.get("folder_uids") or {})
        if uid > int(folder_uids.get(folder_key) or 0):
            folder_uids[folder_key] = uid
        profile_state["folder_uids"] = folder_uids
        if uid > profile_state["last_uid"]:
            profile_state["last_uid"] = uid
    update_profile_email_sync(profile_id, **profile_state)


@_with_lock
def reset_profile_email_sync(profile_id):
    """Clear sync state so a full backfill can run again."""
    state = load_email_sync()
    state.pop(profile_id, None)
    save_email_sync(state)
