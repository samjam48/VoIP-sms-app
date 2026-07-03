"""Parse inbound SMS and outbound delivery-report emails from A&A (sms@aa.net.uk)."""

import email.utils
import re
from datetime import datetime, timezone

import aa_client

AA_SENDER = "sms@aa.net.uk"

_INBOUND_SUBJECT = re.compile(
    r"^SMS from (.+?) to (.+?)\s*$", re.IGNORECASE
)
_OUTBOUND_SUBJECT = re.compile(
    r"^SMS .+ for (.+?)\s*$", re.IGNORECASE
)
_FIELD_TIME = re.compile(r"Message time\s*:?\s*(.+)", re.IGNORECASE)
_FIELD_FROM = re.compile(r"Message from\s*:?\s*(.+)", re.IGNORECASE)
_FIELD_TO = re.compile(r"Message to\s*:?\s*(.+)", re.IGNORECASE)
_FIELD_CODE = re.compile(r"Code\s*\((\d+)\)\s*(.+)", re.IGNORECASE)
_FIELD_MESSAGE = re.compile(r"Message:-\s*([\s\S]*)", re.IGNORECASE)

_DELIVERY_STATUS = {
    1: "delivered",
    2: "rejected",
    4: "buffered",
    8: "accepted",
    16: "rejected_smsc",
}


def _normalise_sender_address(from_header):
    """Return lowercase email address from a From header value."""
    if not from_header:
        return ""
    _, addr = email.utils.parseaddr(from_header)
    return addr.strip().lower()


def is_aa_email(from_header):
    return _normalise_sender_address(from_header) == AA_SENDER


def _parse_email_date(date_header):
    if not date_header:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(date_header)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_report_time(value):
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S%z"):
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def _strip_inbound_body(body):
    text = (body or "").strip()
    if not text:
        return ""
    parts = re.split(r"\n--\s*\n", text, maxsplit=1)
    message = parts[0].strip()
    # Drop AA footer if it slipped in without a separator.
    message = re.sub(
        r"\n+This message was sent to you via Andrews & Arnold.*$",
        "",
        message,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()
    return message


def _delivery_status(code, description):
    description = (description or "").lower()
    if code == 1 and "delivered to handset" in description:
        return "delivered"
    return _DELIVERY_STATUS.get(code, "unknown")


def classify_aa_email(subject, body, from_header):
    """Return 'inbound', 'outbound_report', or None."""
    if not is_aa_email(from_header):
        return None
    subject = (subject or "").strip()
    if _INBOUND_SUBJECT.match(subject):
        return "inbound"
    if _OUTBOUND_SUBJECT.match(subject) or _FIELD_TIME.search(body or ""):
        return "outbound_report"
    return None


def parse_inbound(subject, body, from_header, date_header):
    """Parse an inbound SMS email. Returns dict or None."""
    match = _INBOUND_SUBJECT.match((subject or "").strip())
    if not match:
        return None

    sender = aa_client.normalise_number(match.group(1))
    recipient = aa_client.normalise_number(match.group(2))
    message = _strip_inbound_body(body)
    if not sender or not recipient or not message:
        return None

    received_at = _parse_email_date(date_header)
    return {
        "kind": "inbound",
        "from": sender,
        "to": recipient,
        "message": message,
        "received_at": received_at.isoformat().replace("+00:00", "Z") if received_at else None,
    }


def parse_outbound_report(subject, body):
    """Parse an outbound delivery-report email. Returns dict or None."""
    body = body or ""
    time_match = _FIELD_TIME.search(body)
    from_match = _FIELD_FROM.search(body)
    to_match = _FIELD_TO.search(body)
    code_match = _FIELD_CODE.search(body)
    message_match = _FIELD_MESSAGE.search(body)

    if not all([time_match, from_match, to_match, message_match]):
        return None

    originator = aa_client.normalise_number(from_match.group(1).strip())
    destination = aa_client.normalise_number(to_match.group(1).strip())
    message_text = message_match.group(1).strip()
    report_time = _parse_report_time(time_match.group(1))

    code = int(code_match.group(1)) if code_match else None
    code_desc = code_match.group(2).strip() if code_match else ""
    status = _delivery_status(code, code_desc) if code is not None else "unknown"

    return {
        "kind": "outbound_report",
        "from": originator,
        "to": destination,
        "message": message_text,
        "report_time": report_time.isoformat().replace("+00:00", "Z") if report_time else None,
        "delivery_code": code,
        "delivery_description": code_desc,
        "delivery_status": status,
    }
