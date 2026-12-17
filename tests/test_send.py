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


class AnnouncePhotoTest(unittest.TestCase):
    """An announcement given as a file in announcements/ goes out with its picture."""

    def post(self, text):
        d = os.path.join(ga.HERE, "announcements")
        name = "zz-test-" + os.urandom(4).hex()
        self.addCleanup(lambda: [os.remove(os.path.join(d, name + ext))
                                 for ext in (".txt", ".png") if os.path.exists(os.path.join(d, name + ext))])
        with open(os.path.join(d, name + ".txt"), "w") as f:
            f.write(text)
        with open(os.path.join(d, name + ".png"), "wb") as f:
            f.write(b"\x89PNG fake")
        calls = []

        def fake_urlopen(req, timeout=30):
            calls.append((req.full_url.rsplit("/", 1)[1], req.headers, req.data))
            return mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None, read=lambda: b"{}")

        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHANNEL_ID": "@guru_channel",
               "ANNOUNCEMENT": f"announcements/{name}.txt"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", fake_urlopen):
            ga.announce()
        return calls

    def parts(self, headers, data):
        import email
        msg = email.message_from_bytes(
            b"Content-Type: " + headers["Content-type"].encode() + b"\r\n\r\n" + data)
        return {p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
                for p in msg.get_payload()}

    def test_short_text_is_the_caption(self):
        calls = self.post("<b>Update</b> &amp; more")
        self.assertEqual([c[0] for c in calls], ["sendPhoto"])
        parts = self.parts(calls[0][1], calls[0][2])
        self.assertEqual(parts["chat_id"], b"@guru_channel")
        self.assertEqual(parts["caption"], b"<b>Update</b> &amp; more")
        self.assertEqual(parts["parse_mode"], b"HTML")
        self.assertEqual(parts["photo"], b"\x89PNG fake")

    def test_long_text_follows_the_picture(self):
        calls = self.post("x" * 1100)
        self.assertEqual([c[0] for c in calls], ["sendPhoto", "sendMessage"])
        self.assertEqual(self.parts(calls[0][1], calls[0][2])["caption"], b"")

    def test_only_files_in_announcements_are_read(self):
        self.assertEqual(ga.load_announcement("../state.json"), ("../state.json", None))
        self.assertEqual(ga.load_announcement("announcements/../state.json")[1], None)
        with self.assertRaises(SystemExit):
            ga.load_announcement("announcements/missing.txt")
        text, image = ga.load_announcement("announcements/2026-12-17-paper-filings.txt")
        self.assertLessEqual(ga.visible_length(text), ga.CAPTION_LIMIT)
        self.assertTrue(image.endswith("2026-12-17-paper-filings.png"))


if __name__ == "__main__":
    unittest.main()
