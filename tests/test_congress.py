import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import congress_alerts as ca  # noqa: E402

SAMPLE = """ID Owner Asset Transaction
Type
Date Notification
Date
Amount Cap.
Gains >
$200?
SP Apple Inc. - Common Stock (AAPL) [ST] P 11/03/2026 11/04/2026 $1,001 - $15,000
F S : New
SP NVIDIA Corporation - Common Stock
(NVDA) [ST]
S (partial) 10/21/2026 10/22/2026 $250,001 -
$500,000
JT Microsoft Corp (MSFT) [OP] P 10/01/2026 10/02/2026 Over $50,000,000
"""

# Real layout: small-caps labels padded with NULs, names wrapping onto a
# second line, and an optional row ID in front of the name.
TAYLOR = ("$200?\n"
          "AT&T Inc. (T) [ST] S 12/09/2026 12/10/2026 $1,001 - $15,000\n"
          "F\x00\x00\x00 S\x00\x00: New\n"
          "S\x00\x00\x00 O\x00: David Taylor Trust > Sardinia Ready Mix 401(k) - Dave\n"
          "JP Morgan Chase & Co. Common\n"
          "Stock (JPM) [ST]\n"
          "P 12/09/2026 12/10/2026 $1,001 - $15,000\n"
          "C: This investment is held in a managed portfolio over\n"
          "which I have no authority\n"
          "2000143044 The Home Depot, Inc. (HD) [ST] S 12/09/2026 12/10/2026 $1,001 - $15,000\n")

class CongressTest(unittest.TestCase):
    def test_parse(self):
        t = ca.parse_trades(SAMPLE)
        self.assertEqual([x["ticker"] for x in t], ["AAPL", "NVDA", "MSFT"])
        self.assertEqual([x["type"] for x in t], ["P", "S (partial)", "P"])
        self.assertEqual(t[1]["amount"], "$250,001 - $500,000")
        self.assertEqual(t[2]["amount"], "Over $50,000,000")

    def test_company_names(self):
        self.assertEqual([x["company"] for x in ca.parse_trades(SAMPLE)],
                         ["Apple", "NVIDIA", "Microsoft"])
        t = ca.parse_trades(TAYLOR)
        self.assertEqual([(x["ticker"], x["company"]) for x in t],
                         [("T", "AT&T"), ("JPM", "JP Morgan Chase"), ("HD", "Home Depot")])
        self.assertEqual(ca.short_company("Alphabet Inc. - Class A Common Stock"), "Alphabet")
        self.assertEqual(ca.short_company("Eli Lilly and Company Common Stock"), "Eli Lilly")
        self.assertEqual(ca.short_company("Eaton Corporation, PLC Ordinary Shares"), "Eaton")

    def test_message_and_watchlist(self):
        r = {"name": "Hon. Jane Doe", "district": "CA11", "filed": "11/05/2026",
             "doc_id": "20012345", "year": "2026", "last": "Doe"}
        msg = ca.build_message(r, ca.parse_trades(SAMPLE), "https://example.com/x.pdf")
        self.assertIn("Bought <b>AAPL</b> (Apple) on 11/03/2026", msg)
        msg = ca.build_message(r, ca.parse_trades(TAYLOR), "u")
        self.assertIn("Sold <b>T</b> (AT&amp;T) on 12/09/2026", msg)
        self.assertIn("couldn't be read", ca.build_message(r, [], "u"))
        self.assertTrue(ca.matches_watchlist(r, []))
        self.assertTrue(ca.matches_watchlist(r, ["doe"]))
        self.assertFalse(ca.matches_watchlist(r, ["Pelosi"]))

if __name__ == "__main__":
    unittest.main()
