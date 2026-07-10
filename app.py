"""AA SMS Mini App — local Flask app for sending SMS via the A&A API."""

import os
import re

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

import aa_client
import email_poller
import storage

load_dotenv()

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True


def load_profiles():
    """Discover AA_PROFILE_N_* blocks from the environment.

    Returns an ordered dict of profile_id -> profile, sorted by N.
    """
    indices = set()
    for key in os.environ:
        match = re.fullmatch(r"AA_PROFILE_(\d+)_NAME", key)
        if match:
            indices.add(int(match.group(1)))

    profiles = {}
    for n in sorted(indices):
        prefix = f"AA_PROFILE_{n}_"
        required = ["NAME", "NUMBER", "USERNAME", "PASSWORD"]
        missing = [k for k in required if not os.environ.get(prefix + k)]
        if missing:
            raise SystemExit(
                f"Incomplete profile block AA_PROFILE_{n}_*: missing "
                + ", ".join(prefix + k for k in missing)
            )
        profile_id = f"profile_{n}"
        profile = {
            "id": profile_id,
            "name": os.environ[prefix + "NAME"],
            "number": os.environ[prefix + "NUMBER"],
            "username": os.environ[prefix + "USERNAME"],
            "password": os.environ[prefix + "PASSWORD"],
        }
        srr = os.environ.get(prefix + "SRR", "").strip()
        if srr:
            profile["srr"] = srr
        imap_password = os.environ.get(prefix + "IMAP_PASSWORD", "").strip()
        if srr and imap_password:
            profile["imap"] = {
                "host": os.environ.get("IMAP_HOST", "imap.gmail.com"),
                "user": srr,
                "password": imap_password,
                "folder": os.environ.get("IMAP_FOLDER", "INBOX"),
            }
        profiles[profile_id] = profile

    if not profiles:
        raise SystemExit(
            "No number profiles found. Define at least AA_PROFILE_1_NAME, "
            "AA_PROFILE_1_NUMBER, AA_PROFILE_1_USERNAME and AA_PROFILE_1_PASSWORD "
            "in .env (see .env.example)."
        )
    return profiles


PROFILES = load_profiles()


def public_profile(profile):
    return {"id": profile["id"], "name": profile["name"], "number": profile["number"]}


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.get("/api/profiles")
def api_profiles():
    return jsonify([public_profile(p) for p in PROFILES.values()])


# --- Contacts ---

@app.get("/api/contacts")
def api_contacts_list():
    contacts = storage.load_contacts()
    profile_id = request.args.get("profile_id")
    if profile_id:
        contacts = [c for c in contacts if c.get("profile_id") == profile_id]
    return jsonify(contacts)


@app.post("/api/contacts")
def api_contacts_create():
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    number = aa_client.normalise_number(payload.get("number"))
    profile_id = payload.get("profile_id")

    if not name or not number:
        return jsonify({"error": "name and number are required"}), 400
    if profile_id not in PROFILES:
        return jsonify({"error": f"unknown profile_id '{profile_id}'"}), 400

    contact = {
        "id": storage.new_id(),
        "name": name,
        "number": number,
        "profile_id": profile_id,
        "notes": (payload.get("notes") or "").strip(),
        "created_at": storage.utc_now_iso(),
    }
    contacts = storage.load_contacts()
    contacts.append(contact)
    storage.save_contacts(contacts)
    return jsonify(contact), 201


@app.put("/api/contacts/<contact_id>")
def api_contacts_update(contact_id):
    payload = request.get_json(silent=True) or {}
    contacts = storage.load_contacts()
    contact = next((c for c in contacts if c["id"] == contact_id), None)
    if contact is None:
        return jsonify({"error": "contact not found"}), 404

    if "name" in payload:
        name = (payload["name"] or "").strip()
        if not name:
            return jsonify({"error": "name cannot be empty"}), 400
        contact["name"] = name
    if "number" in payload:
        number = aa_client.normalise_number(payload["number"])
        if not number:
            return jsonify({"error": "number cannot be empty"}), 400
        contact["number"] = number
    if "profile_id" in payload:
        if payload["profile_id"] not in PROFILES:
            return jsonify({"error": f"unknown profile_id '{payload['profile_id']}'"}), 400
        contact["profile_id"] = payload["profile_id"]
    if "notes" in payload:
        contact["notes"] = (payload["notes"] or "").strip()

    storage.save_contacts(contacts)
    return jsonify(contact)


@app.delete("/api/contacts/<contact_id>")
def api_contacts_delete(contact_id):
    contacts = storage.load_contacts()
    remaining = [c for c in contacts if c["id"] != contact_id]
    if len(remaining) == len(contacts):
        return jsonify({"error": "contact not found"}), 404
    storage.save_contacts(remaining)
    return jsonify({"deleted": contact_id})


# --- Send ---

@app.post("/api/send")
def api_send():
    payload = request.get_json(silent=True) or {}
    profile_id = payload.get("profile_id")
    to_raw = payload.get("to")
    message = (payload.get("message") or "").strip()

    profile = PROFILES.get(profile_id)
    if profile is None:
        return jsonify({"error": f"unknown profile_id '{profile_id}'"}), 400
    destination = aa_client.normalise_number(to_raw)
    if not destination:
        return jsonify({"error": "destination number is required"}), 400
    if not message:
        return jsonify({"error": "message is required"}), 400

    status, aa_response = aa_client.send_sms(profile, destination, message)
    contact = storage.find_contact_by_number(destination, profile_id=profile["id"])

    entry = {
        "id": storage.new_id(),
        "direction": "outbound",
        "timestamp": storage.utc_now_iso(),
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "from": profile["number"],
        "to": destination,
        "contact_name": contact["name"] if contact else None,
        "message": message,
        "aa_response": aa_response,
        "status": status,
        "source": None,
    }
    storage.append_history(entry)

    http_status = 200 if status in ("sent", "dry-run") else 502
    return jsonify(entry), http_status


# --- History ---

@app.get("/api/history")
def api_history():
    number = request.args.get("number")
    if number:
        number = aa_client.normalise_number(number)
    limit = request.args.get("limit", type=int)
    profile_id = request.args.get("profile_id")
    return jsonify(
        storage.load_history(number=number, limit=limit, profile_id=profile_id)
    )


@app.post("/api/archive")
def api_archive_thread():
    payload = request.get_json(silent=True) or {}
    profile_id = payload.get("profile_id")
    number = aa_client.normalise_number(payload.get("number"))

    if profile_id not in PROFILES:
        return jsonify({"error": f"unknown profile_id '{profile_id}'"}), 400
    if not number:
        return jsonify({"error": "number is required"}), 400

    record = storage.archive_thread(profile_id, number)
    if record is None:
        return jsonify({"error": "thread already archived"}), 409
    return jsonify(record), 201


@app.get("/api/archived")
def api_archived_list():
    profile_id = request.args.get("profile_id")
    if not profile_id:
        return jsonify({"error": "profile_id is required"}), 400
    if profile_id not in PROFILES:
        return jsonify({"error": f"unknown profile_id '{profile_id}'"}), 400
    return jsonify(sorted(storage.get_archived_numbers(profile_id)))


# --- Inbound (manual log) ---

@app.post("/api/inbound")
def api_inbound():
    payload = request.get_json(silent=True) or {}
    profile_id = payload.get("profile_id")
    from_raw = payload.get("from")
    message = (payload.get("message") or "").strip()

    profile = PROFILES.get(profile_id)
    if profile is None:
        return jsonify({"error": f"unknown profile_id '{profile_id}'"}), 400
    sender = aa_client.normalise_number(from_raw)
    if not sender:
        return jsonify({"error": "from number is required"}), 400
    if not message:
        return jsonify({"error": "message is required"}), 400

    received_at = payload.get("received_at") or storage.utc_now_iso()
    duplicate = storage.find_duplicate_inbound(
        profile["id"], sender, message, received_at
    )
    if duplicate is not None:
        return jsonify(duplicate), 200

    contact = storage.find_contact_by_number(sender, profile_id=profile["id"])
    entry = {
        "id": storage.new_id(),
        "direction": "inbound",
        "timestamp": received_at,
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "from": sender,
        "to": profile["number"],
        "contact_name": contact["name"] if contact else None,
        "message": message,
        "aa_response": None,
        "status": "received-manual",
        "source": "manual",
    }
    storage.append_history(entry)
    return jsonify(entry), 201


# --- Email polling ---

@app.post("/api/poll-email")
def api_poll_email():
    summary, error = email_poller.poll_email_once(PROFILES)
    if error and summary["count"] == 0 and not summary["profiles"]:
        return jsonify({"error": error, **summary}), 502
    response = dict(summary)
    if error:
        response["warnings"] = error
    return jsonify(response)


if __name__ == "__main__":
    # Guard against Flask's debug reloader starting the poller twice.
    if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        removed = storage.dedupe_history()
        if removed:
            print(f"[storage] removed {removed} duplicate history entr{'y' if removed == 1 else 'ies'}")
        email_poller.start_background_polling(PROFILES)
    app.run(host="127.0.0.1", port=5050, debug=False)
