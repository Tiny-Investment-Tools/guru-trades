import io
import os
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guru_alerts as ga  # noqa: E402


class SendTest(unittest.TestCase):
    def setUp(self):
        ga.SEND_ERRORS.clear()

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "123",
                                  "TELEGRAM_CHANNEL_ID": "@guru_channel"})
    def test_one_failure_does_not_stop_the_other(self):
        sent = []

        def fake_urlopen(req, timeout=30):
            body = req.data.decode()
            if "guru_channel" in body:
                raise urllib.error.HTTPError(
                    req.full_url, 400, "Bad", {},
                    io.BytesIO(b'{"description":"Bad Request: chat not found"}'))
            sent.append(body)
            return mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None,
                                  read=lambda: b"{}")

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            ga.send_telegram("hello")
        self.assertEqual(len(sent), 1)
        self.assertIn("Not+financial+advice", sent[0])
        self.assertEqual(len(ga.SEND_ERRORS), 1)
        self.assertTrue(ga.SEND_ERRORS[0].startswith("TELEGRAM_CHANNEL_ID"))

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHANNEL_ID": "@guru_channel",
                                  "ANNOUNCEMENT": "<b>Update</b>\\nNew line"})
    def test_announce_goes_to_channel_without_footer(self):
        os.environ.pop("TELEGRAM_CHAT_ID", None)
        sent = []
        ok = mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None, read=lambda: b"{}")
        with mock.patch("urllib.request.urlopen", lambda req, timeout=30: sent.append(
                urllib.parse.parse_qs(req.data.decode())) or ok):
            ga.announce()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["chat_id"], ["@guru_channel"])
        self.assertEqual(sent[0]["text"], ["<b>Update</b>\nNew line\n"])


if __name__ == "__main__":
    unittest.main()
