import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guru_alerts as ga  # noqa: E402
import senate_alerts as sa  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return f.read()


def link(kind, uid, text="Periodic Transaction Report for 12/07/2026"):
    return f'<a href="/search/view/{kind}/{uid}/" target="_blank">{text}</a>'


# Rows as eFD's search returns them (copied from a real response).
ROWS = [
    ["A. Mitchell", "McConnell, Jr.", "McConnell, A. Mitchell Jr. (Senator)",
     link("ptr", "8025fb1f"), "12/15/2026"],
    ["Thomas H", "Tuberville", "Tuberville, Tommy (Senator)", link("ptr", "66d86a8b"), "12/07/2026"],
    ["Rick", "Scott", "Scott, Rick (Senator)", link("paper", "5bd12135"), "12/09/2026"],
    ["James Conley", "Justice, II", "Justice II,  James Conley (Senator)",
     link("ptr", "0a93a20c", "Periodic Transaction Report Amendment"), "09/28/2026"],
    ["Jane", "Doe", "Doe, Jane (Candidate)", link("ptr", "cafe0001"), "12/10/2026"],
]

SENATORS_XML = b"""<?xml version="1.0" encoding="UTF-8"?><contact_information>
<member><last_name>Scott</last_name><first_name>Tim</first_name><state>SC</state></member>
<member><last_name>Scott</last_name><first_name>Rick</first_name><state>FL</state></member>
<member><last_name>Tuberville</last_name> <first_name>Tommy</first_name><state>AL</state></member>
<member><last_name>Justice</last_name><first_name>James C.</first_name><state>WV</state></member>
</contact_information>"""

PAGES = {
    "/search/view/ptr/8025fb1f/": fixture("senate_ptr_dividend.html"),
    "/search/view/ptr/66d86a8b/": fixture("senate_ptr_tickers_in_names.html"),
}


class FakeSession:
    def __init__(self, rows):
        self.rows, self.fetched = rows, []

    def agree(self):
        pass

    def search(self, since):
        return self.rows, True

    def get(self, path):
        self.fetched.append(path)
        return PAGES.get(path, "<html></html>")


class ParseTest(unittest.TestCase):
    def test_search_rows(self):
        reports = [sa.parse_search_row(r) for r in ROWS]
        self.assertIsNone(reports[4])  # candidates are skipped
        names = [r["name"] for r in reports[:4]]
        self.assertEqual(names, ["A. Mitchell McConnell Jr.", "Tommy Tuberville",
                                 "Rick Scott", "James Conley Justice II"])
        self.assertEqual([r["last"] for r in reports[:4]],
                         ["McConnell", "Tuberville", "Scott", "Justice"])
        self.assertTrue(reports[2]["paper"])
        self.assertTrue(reports[3]["amendment"])
        self.assertEqual(reports[1]["url"], sa.BASE + "/search/view/ptr/66d86a8b/")

    def test_trades_with_ticker_column(self):
        trades, skipped = sa.parse_trades(fixture("senate_ptr_dividend.html"))
        self.assertEqual((trades, skipped), ([], 1))  # one dividend reinvestment

    def test_trades_with_ticker_in_name(self):
        trades, skipped = sa.parse_trades(fixture("senate_ptr_tickers_in_names.html"))
        self.assertEqual(skipped, 0)
        self.assertEqual([(t["ticker"], t["company"], t["owner"], t["type"]) for t in trades],
                         [("AAPL", "Apple", "Self", "Sale (Partial)"),
                          ("GOOGL", "Alphabet", "Self", "Sale (Partial)"),
                          ("ORCL", "Oracle", "Joint", "Sale (Partial)")])
        self.assertEqual(trades[0]["amount"], "$50,001 - $100,000")
        self.assertEqual(trades[0]["date"], "11/30/2026")

    def test_ticker_link_cell(self):
        page = ("<table><tbody><tr><td>1</td><td>12/01/2026</td><td>Spouse</td>"
                '<td><a href="https://finance.yahoo.com/quote/WFC">WFC</a></td>'
                "<td>Wells Fargo &amp; Company Common Stock</td><td>Stock</td>"
                "<td>Purchase</td><td>$15,001 - $50,000</td><td>--</td></tr>"
                "<tr><td>2</td><td>12/02/2026</td><td>Self</td><td>--</td>"
                "<td>US Treasury Note 4.25% 2030</td><td>Corporate Bond</td>"
                "<td>Sale (Full)</td><td>$1,001 - $15,000</td><td>--</td></tr></tbody></table>")
        trades, _ = sa.parse_trades(page)
        self.assertEqual(trades[0]["ticker"], "WFC")
        self.assertEqual(trades[0]["company"], "Wells Fargo")
        self.assertEqual(sa.trade_line(trades[0]),
                         "🟢 Bought <b>WFC</b> (Wells Fargo) on 12/01/2026, $15,001 - $50,000 (spouse)")
        self.assertEqual(sa.trade_line(trades[1]),
                         "🔴 Sold <b>US Treasury Note 4.25% 2030</b> (corporate bond) "
                         "on 12/02/2026, $1,001 - $15,000")

    def test_states(self):
        states = sa.parse_states(SENATORS_XML)
        reports = [sa.parse_search_row(r) for r in ROWS[:4]]
        self.assertEqual([sa.state_for(r, states) for r in reports], ["", "AL", "FL", "WV"])

    def test_messages(self):
        r = sa.parse_search_row(ROWS[1])
        trades, _ = sa.parse_trades(fixture("senate_ptr_tickers_in_names.html"))
        msg = sa.build_message(r, "AL", trades, 2)
        self.assertIn("🏛 <b>Sen. Tommy Tuberville</b> (AL) filed a stock trade report", msg)
        self.assertIn("🔴 Sold part <b>AAPL</b> (Apple) on 11/30/2026, $50,001 - $100,000", msg)
        self.assertIn("<b>ORCL</b> (Oracle) on 11/30/2026, $1,001 - $15,000 (joint)", msg)
        self.assertIn("Not shown: 2 dividend reinvestments", msg)
        paper = sa.build_message(sa.parse_search_row(ROWS[2]), "", [], 0)
        self.assertIn("<b>Sen. Rick Scott</b> filed", paper)
        self.assertIn("scanned paper filing", paper)
        amended = sa.build_message(sa.parse_search_row(ROWS[3]), "WV", [], 0)
        self.assertIn("filed an amended stock trade report", amended)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.tmp.name, "state.json")
        self.config_file = os.path.join(self.tmp.name, "congress.json")
        self.write_config({"watchlist": []})
        patches = [mock.patch.object(ga, "STATE_FILE", self.state_file),
                   mock.patch.object(sa.ca, "CONFIG_FILE", self.config_file),
                   mock.patch.object(sa, "load_states", lambda: sa.parse_states(SENATORS_XML)),
                   mock.patch.object(ga, "send_telegram")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.sent = ga.send_telegram

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, config):
        with open(self.config_file, "w") as f:
            json.dump(config, f)

    def state(self):
        with open(self.state_file) as f:
            return json.load(f)

    def run_once(self, rows):
        session = FakeSession(rows)
        sa.run(session, dt.date(2026, 12, 15))
        return session

    def test_first_run_sends_nothing(self):
        session = self.run_once(ROWS)
        self.sent.assert_not_called()
        self.assertEqual(session.fetched, [])
        self.assertEqual(self.state()["senate_ptr"], ["0a93a20c", "5bd12135", "66d86a8b", "8025fb1f"])

    def test_new_reports_are_sent_once(self):
        self.run_once(ROWS[2:])
        self.run_once(ROWS)
        # McConnell's report is only a dividend reinvestment, so only Tuberville's is sent.
        self.assertEqual(self.sent.call_count, 1)
        self.assertIn("Sen. Tommy Tuberville</b> (AL)", self.sent.call_args[0][0])
        self.assertIn("8025fb1f", self.state()["senate_ptr"])
        self.run_once(ROWS)
        self.assertEqual(self.sent.call_count, 1)

    def test_old_ids_are_dropped(self):
        with open(self.state_file, "w") as f:
            json.dump({"senate_ptr": ["gone", "66d86a8b"]}, f)
        self.run_once(ROWS[1:2])
        self.assertEqual(self.state()["senate_ptr"], ["66d86a8b"])

    def test_watchlist_and_chambers(self):
        self.run_once([])
        self.write_config({"watchlist": ["Scott"]})
        self.run_once(ROWS)
        self.assertEqual(self.sent.call_count, 1)
        self.assertIn("Sen. Rick Scott</b> (FL)", self.sent.call_args[0][0])
        self.assertIn("8025fb1f", self.state()["senate_ptr"])  # skipped, but seen

        self.write_config({"watchlist": [], "chambers": ["house"]})
        with open(self.state_file, "w") as f:
            json.dump({"senate_ptr": []}, f)
        session = FakeSession(ROWS)
        session.agree = mock.Mock()
        sa.run(session)
        session.agree.assert_not_called()


if __name__ == "__main__":
    unittest.main()
