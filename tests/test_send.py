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


class PrivateTest(unittest.TestCase):
    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "123",
                                  "TELEGRAM_CHANNEL_ID": "@guru_channel"})
    def test_channel_false_reaches_only_your_chat(self):
        with mock.patch.object(ga, "_send_one") as send:
            ga.send_telegram("hello", channel=False)
        self.assertEqual([c.args[1] for c in send.call_args_list], ["123"])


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
        for value in ("../state.json", "announcements/../state.json",
                      "announcements/2026-12-17-paper-filings.html"):
            with self.assertRaises(SystemExit):
                ga.load_announcement(value)
        with self.assertRaises(SystemExit):
            ga.load_announcement("announcements/missing.txt")
        text, image = ga.load_announcement("announcements/2026-12-17-paper-filings.txt")
        self.assertLessEqual(ga.visible_length(text), ga.CAPTION_LIMIT)
        self.assertTrue(image.endswith("2026-12-17-paper-filings.png"))

    def test_plain_text_is_refused(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHANNEL_ID": "@c",
                                          "ANNOUNCEMENT": "<b>Update</b>\\nNew line"}), \
                mock.patch("urllib.request.urlopen") as urlopen:
            with self.assertRaises(SystemExit):
                ga.announce()
        urlopen.assert_not_called()

    def test_text_without_a_picture_is_refused(self):
        d = os.path.join(ga.HERE, "announcements")
        name = "zz-test-" + os.urandom(4).hex()
        path = os.path.join(d, name + ".txt")
        with open(path, "w") as f:
            f.write("No picture")
        self.addCleanup(os.remove, path)
        with self.assertRaises(SystemExit) as e:
            ga.load_announcement(f"announcements/{name}.txt")
        self.assertIn("needs a picture", str(e.exception))

    def test_every_announcement_has_its_picture_and_source(self):
        d = os.path.join(ga.HERE, "announcements")
        for f in os.listdir(d):
            # A .tweet.txt is the text of a post on X, for the picture next to it.
            if f.endswith(".txt") and not f.endswith(".tweet.txt") and not f.startswith("zz-test-"):
                stem = f[:-4]
                for ext in (".png", ".html"):
                    self.assertTrue(os.path.isfile(os.path.join(d, stem + ext)), f"{stem}{ext} is missing")


if __name__ == "__main__":
    unittest.main()
