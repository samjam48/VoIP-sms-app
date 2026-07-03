"""Flat-file storage: data/contacts.json and data/history.jsonl."""

import json
import os
import uuid
from datetime import datetime, timezone

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CONTACTS_PATH = os.path.join(DATA_DIR, "contacts.json")
HISTORY_PATH = os.path.join(DATA_DIR, "history.jsonl")


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def new_id():
    return uuid.uuid4().hex[:8]


def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Contacts ---

def load_contacts():
    if not os.path.exists(CONTACTS_PATH):
        return []
    with open(CONTACTS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_contacts(contacts):
    _ensure_data_dir()
    with open(CONTACTS_PATH, "w", encoding="utf-8") as f:
        json.dump(contacts, f, indent=2, ensure_ascii=False)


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

def append_history(entry):
    _ensure_data_dir()
    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_history(number=None, limit=None, profile_id=None):
    """Return history entries, newest first."""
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
            except json.JSONDecodeError:
                continue
    if profile_id:
        entries = [e for e in entries if e.get("profile_id") == profile_id]
    if number:
        entries = [
            e for e in entries
            if e.get("to") == number or e.get("from") == number
        ]
    entries.reverse()
    if limit:
        entries = entries[:limit]
    return entries
