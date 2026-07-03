"""Client for the A&A outbound SMS gateway (https://sms.aa.net.uk/sms.cgi)."""

import os
import re

import requests

SMS_GATEWAY_URL = "https://sms.aa.net.uk/sms.cgi"


def normalise_number(raw):
    """Strip formatting from a phone number and convert leading 0 to +44."""
    number = re.sub(r"[\s\-().]", "", raw or "")
    if number.startswith("00"):
        number = "+" + number[2:]
    elif number.startswith("0"):
        number = "+44" + number[1:]
    return number


def dry_run_enabled():
    return os.environ.get("AA_DRY_RUN", "").strip().lower() in ("true", "1", "yes")


def send_sms(profile, destination, message):
    """Send an SMS via the A&A API (or fake it in dry-run mode).

    Returns (status, aa_response) where status is "sent", "dry-run" or
    "failed", and aa_response is the raw response text from A&A.
    """
    if dry_run_enabled():
        return "dry-run", "OK: dry-run (not sent)"

    try:
        data = {
            "username": profile["username"],
            "password": profile["password"],
            "da": destination,
            "ud": message,
            "oa": profile["number"],
        }
        if profile.get("srr"):
            data["srr"] = profile["srr"]
        response = requests.post(
            SMS_GATEWAY_URL,
            data=data,
            timeout=30,
        )
    except requests.RequestException as exc:
        return "failed", f"ERR: request failed ({exc})"

    text = response.text.strip()
    if text.startswith("OK:") or text.startswith("OK"):
        return "sent", text
    return "failed", text or f"ERR: HTTP {response.status_code} with empty body"
