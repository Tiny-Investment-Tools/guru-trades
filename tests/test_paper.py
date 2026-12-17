import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import congress_alerts as ca  # noqa: E402
import guru_alerts as ga  # noqa: E402
import paper_reader as pr  # noqa: E402

# An answer in the shape Claude returns, modelled on Thomas Cole's handwritten
# 7/21/2026 report, plus an empty row that should be dropped.
ANSWER = {"trades": [
    {"company": "Coley Hargreaves Snodgrass and Associates", "ticker": "",
     "kind": "stock", "type": "S", "date": "06/30/2026", "amount": "$15,001 - $50,000"},
    {"company": "Apple Inc. Common Stock", "ticker": "aapl", "kind": "stock",
     "type": "P", "date": "06/02/2026", "amount": ""},
    {"company": "", "ticker": "", "kind": "other", "type": "P", "date": "", "amount": ""},
]}


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    """Stands in for anthropic.Anthropic(); records the request it was sent."""

    def __init__(self, answer=ANSWER, stop_reason="end_turn"):
        self.sent = None
        text = SimpleNamespace(type="text", text=json.dumps(answer))
        message = SimpleNamespace(stop_reason=stop_reason, content=[text])
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))
        self.message = message

    def stream(self, **kwargs):
        self.sent = kwargs
        return FakeStream(self.message)


class PaperReaderTest(unittest.TestCase):
    def test_reads_trades(self):
        client = FakeClient()
        trades = pr.read_scanned_report(b"%PDF-1.4 scan", client)
        self.assertEqual(trades, [
            {"ticker": "", "company": "Coley Hargreaves Snodgrass and Associates",
             "asset": "ST", "type": "S", "date": "06/30/2026", "amount": "$15,001 - $50,000"},
            {"ticker": "AAPL", "company": "Apple Inc. Common Stock", "asset": "ST",
             "type": "P", "date": "06/02/2026", "amount": "amount unreadable"}])
        sent = client.sent
        self.assertEqual(sent["model"], "claude-opus-5-5")
        self.assertEqual(sent["fallbacks"], "default")
        self.assertEqual(sent["betas"], ["server-side-fallback-2026-07-01"])
        self.assertEqual(sent["output_config"]["format"]["schema"], pr.SCHEMA)
        doc = sent["messages"][0]["content"][0]
        self.assertEqual(doc["source"]["media_type"], "application/pdf")
        self.assertIn("Example Mega Corp", sent["messages"][0]["content"][1]["text"])

    def test_gives_up_quietly(self):
        self.assertIsNone(pr.read_scanned_report(b"x", FakeClient(stop_reason="refusal")))
        self.assertIsNone(pr.read_scanned_report(b"x", FakeClient({"trades": []})))
        broken = FakeClient()
        broken.beta.messages.stream = mock.Mock(side_effect=RuntimeError("down"))
        self.assertIsNone(pr.read_scanned_report(b"x", broken))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(pr.enabled())
            self.assertIsNone(pr.read_scanned_report(b"x"))

    def test_message(self):
        r = {"name": "Hon. Thomas J. Cole", "district": "OK04", "filed": "7/21/2026"}
        trades = pr.to_trades(ANSWER)
        msg = ca.build_message(r, trades, "u", scanned=True)
        self.assertIn("🔴 Sold <b>Coley Hargreaves Snodgrass and Associates</b> on "
                      "06/30/2026, $15,001 - $50,000", msg)
        self.assertIn("Bought <b>AAPL</b>", msg)
        self.assertIn("Read by AI from a scanned paper filing", msg)
        self.assertNotIn("couldn't be read", msg)
        self.assertIn("scanned paper filing, so the trades couldn't be read",
                      ca.build_message(r, [], "u", scanned=True))


class HouseRunTest(unittest.TestCase):
    """The House loop reads at most MAX_SCANS_PER_RUN scans and keeps the rest."""

    def setUp(self):
        d = tempfile.mkdtemp()
        self.state_file = os.path.join(d, "state.json")
        with open(self.state_file, "w") as f:
            json.dump({"house_ptr": []}, f)
        reports = [{"doc_id": str(9000 + i), "name": f"Hon. M {i}", "last": "M",
                    "district": "OK04", "filed": f"07/{10 + i}/2026", "year": "2026"}
                   for i in range(5)]
        self.sent = []
        patches = [
            mock.patch.object(ga, "STATE_FILE", self.state_file),
            mock.patch.object(ca, "CONFIG_FILE", os.path.join(d, "none.json")),
            mock.patch.object(ca, "load_index", lambda y, since=None: (reports, "lm")),
            mock.patch.object(ga, "http_get", lambda url: b"%PDF"),
            mock.patch.object(ca, "pdf_text", lambda pdf: ""),
            mock.patch.object(pr, "read_scanned_report",
                              lambda pdf: pr.to_trades(ANSWER)),
            mock.patch.object(ga, "send_telegram", self.sent.append),
            mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_scans_are_capped_and_the_rest_wait(self):
        ca.run()
        self.assertEqual(len(self.sent), ca.MAX_SCANS_PER_RUN)
        self.assertIn("Read by AI", self.sent[0])
        with open(self.state_file) as f:
            self.assertEqual(json.load(f)["house_ptr"], ["9000", "9001", "9002"])
        ca.run()
        self.assertEqual(len(self.sent), 5)


if __name__ == "__main__":
    unittest.main()
