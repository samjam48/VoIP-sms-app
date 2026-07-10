"""Tests for A&A email parsers and message matching."""

import os
import tempfile
import unittest
from unittest import mock

import aa_email
import storage


INBOUND_SUBJECT = "SMS from 07701 407770 to 07441 116567"
INBOUND_BODY = """Hello from the phone

--
This message was sent to you via Andrews & Arnold's SMS to Email service.
"""
INBOUND_FROM = "+44701407770 <sms@aa.net.uk>"
INBOUND_DATE = "Fri, 03 Jul 2026 10:54:16 +0100"

OUTBOUND_SUBJECT = "SMS Delivered to handset for +447830040242"
OUTBOUND_BODY = """Message time 2026-07-03 10:54:16
Message from +447401931314
Message to   +447830040242
Code (1) Delivered to handset
Message:-
Hello there
"""


class TestAaEmail(unittest.TestCase):
    def test_is_aa_email(self):
        self.assertTrue(aa_email.is_aa_email(INBOUND_FROM))
        self.assertTrue(aa_email.is_aa_email("sms@aa.net.uk"))
        self.assertFalse(aa_email.is_aa_email("someone@gmail.com"))

    def test_classify_inbound(self):
        kind = aa_email.classify_aa_email(INBOUND_SUBJECT, INBOUND_BODY, INBOUND_FROM)
        self.assertEqual(kind, "inbound")

    def test_classify_outbound_report(self):
        kind = aa_email.classify_aa_email(OUTBOUND_SUBJECT, OUTBOUND_BODY, INBOUND_FROM)
        self.assertEqual(kind, "outbound_report")

    def test_classify_rejects_non_aa(self):
        kind = aa_email.classify_aa_email(
            INBOUND_SUBJECT, INBOUND_BODY, "other@example.com"
        )
        self.assertIsNone(kind)

    def test_parse_inbound(self):
        parsed = aa_email.parse_inbound(
            INBOUND_SUBJECT, INBOUND_BODY, INBOUND_FROM, INBOUND_DATE
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["kind"], "inbound")
        self.assertEqual(parsed["from"], "+447701407770")
        self.assertEqual(parsed["to"], "+447441116567")
        self.assertEqual(parsed["message"], "Hello from the phone")
        self.assertTrue(parsed["received_at"].startswith("2026-07-03T"))

    def test_parse_inbound_rejects_bad_subject(self):
        parsed = aa_email.parse_inbound(
            "Not an SMS subject", INBOUND_BODY, INBOUND_FROM, INBOUND_DATE
        )
        self.assertIsNone(parsed)

    def test_parse_outbound_report(self):
        parsed = aa_email.parse_outbound_report(OUTBOUND_SUBJECT, OUTBOUND_BODY)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["kind"], "outbound_report")
        self.assertEqual(parsed["from"], "+447401931314")
        self.assertEqual(parsed["to"], "+447830040242")
        self.assertEqual(parsed["message"], "Hello there")
        self.assertEqual(parsed["delivery_code"], 1)
        self.assertEqual(parsed["delivery_status"], "delivered")
        self.assertEqual(parsed["delivery_description"], "Delivered to handset")

    def test_parse_outbound_report_without_colons(self):
        # A&A sometimes omits colons after field labels.
        body = """Message time 2026-07-03 10:54:16
Message from +447401931314
Message to   +447830040242
Code (2) Rejected
Message:-
Nope
"""
        parsed = aa_email.parse_outbound_report(OUTBOUND_SUBJECT, body)
        self.assertEqual(parsed["delivery_status"], "rejected")
        self.assertEqual(parsed["message"], "Nope")

    def test_parse_outbound_report_incomplete(self):
        self.assertIsNone(aa_email.parse_outbound_report(OUTBOUND_SUBJECT, "no fields"))


class TestMessagesMatch(unittest.TestCase):
    def test_exact_match(self):
        self.assertTrue(storage.messages_match("Hello", "Hello"))

    def test_whitespace_normalised(self):
        self.assertTrue(storage.messages_match("Hello   world", "Hello world"))
        self.assertTrue(storage.messages_match("a\r\nb", "a\nb"))

    def test_substring_for_long_messages(self):
        left = "x" * 25
        right = left + " trailing"
        self.assertTrue(storage.messages_match(left, right))

    def test_short_messages_not_substring(self):
        self.assertFalse(storage.messages_match("hi", "hi there friend"))

    def test_empty_rejected(self):
        self.assertFalse(storage.messages_match("", "hello"))
        self.assertFalse(storage.messages_match(None, "hello"))


class TestSoftFailJson(unittest.TestCase):
    def test_corrupt_contacts_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            contacts = os.path.join(tmp, "contacts.json")
            with open(contacts, "w", encoding="utf-8") as f:
                f.write("{not-json")
            with mock.patch.object(storage, "CONTACTS_PATH", contacts), \
                 mock.patch.object(storage, "DATA_DIR", tmp):
                self.assertEqual(storage.load_contacts(), [])


class TestPollRetrySemantics(unittest.TestCase):
    def test_retryable_and_permanent_sets(self):
        import email_poller

        self.assertIn("unparsed inbound", email_poller._RETRYABLE_SKIP_REASONS)
        self.assertIn("unrecognised AA email", email_poller._RETRYABLE_SKIP_REASONS)
        self.assertIn("duplicate inbound", email_poller._PERMANENT_SKIP_REASONS)
        self.assertIn("already processed", email_poller._PERMANENT_SKIP_REASONS)
        # Sets must not overlap.
        overlap = (
            email_poller._RETRYABLE_SKIP_REASONS & email_poller._PERMANENT_SKIP_REASONS
        )
        self.assertEqual(overlap, frozenset())


if __name__ == "__main__":
    unittest.main()
