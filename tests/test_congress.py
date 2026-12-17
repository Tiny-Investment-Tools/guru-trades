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

# Real rows with no ticker: municipal bonds and Treasury bills (Peters,
# 12/16/2026), a Treasury note shown by its CUSIP, a ticker whose [ST] code
# wraps onto the next line, a bond name holding a date, and a row with no
# asset-type code at all.
NO_TICKER = ("$200?\n"
             "SP Fairfield-Suisun CA SCH [GS] S 11/20/2026 11/30/2026 $500,001 -\n"
             "$1,000,000\n"
             "F S : New\n"
             "SP U.S. Treasury Bill [GS] P 11/23/2026 11/30/2026 $100,001 -\n"
             "$250,000\n"
             "F S : New\n"
             "US Treasury Note 3.5% DUE 1/31/30\n"
             "(91282CGJ4) [GS]\n"
             "P 03/24/2026 04/08/2026 $15,001 -\n"
             "$50,000\n"
             "F S: New\n"
             "SP Intuit Inc. - Common Stock (INTU)\n"
             "[ST]\n"
             "S 06/10/2026 07/07/2026 $15,001 -\n"
             "$50,000\n"
             "F S: New\n"
             "JT OKLAHOMA CNTY OKLA FIN AUTH\n"
             "LEASE REV 03.00000% 12/01/2028\n"
             "[GS]\n"
             "P 07/14/2026 08/05/2026 $15,001 - $50,000\n"
             "F S: New\n"
             "Edison International Common Stock P 11/20/2026 12/11/2026 $1,001 - $15,000\n")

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

    def test_rows_without_ticker(self):
        t = ca.parse_trades(NO_TICKER)
        self.assertEqual([(x["ticker"], x["company"], x["asset"], x["type"]) for x in t], [
            ("", "Fairfield-Suisun CA SCH", "GS", "S"),
            ("", "U.S. Treasury Bill", "GS", "P"),
            ("", "US Treasury Note 3.5% DUE 1/31/30", "GS", "P"),
            ("INTU", "Intuit", "ST", "S"),
            ("", "OKLAHOMA CNTY OKLA FIN AUTH LEASE REV 0…", "GS", "P"),
            ("", "Edison International", "", "P")])
        self.assertEqual(t[0]["amount"], "$500,001 - $1,000,000")
        msg = ca.build_message({"name": "Hon. Scott H. Peters", "district": "CA50",
                                "filed": "12/16/2026"}, t, "u")
        self.assertIn("Sold <b>Fairfield-Suisun CA SCH</b> (government bond) on "
                      "11/20/2026, $500,001 - $1,000,000", msg)
        self.assertIn("Sold <b>INTU</b> (Intuit) on 06/10/2026", msg)
        self.assertIn("Bought <b>Edison International</b> on 11/20/2026", msg)
        self.assertNotIn("couldn't be read", msg)

    def test_message_and_watchlist(self):
        r = {"name": "Hon. Jane Doe", "district": "CA11", "filed": "11/05/2026",
             "doc_id": "20012345", "year": "2026", "last": "Doe"}
        msg = ca.build_message(r, ca.parse_trades(SAMPLE), "https://example.com/x.pdf")
        self.assertIn("Bought <b>AAPL</b> (Apple) on 11/03/2026", msg)
        msg = ca.build_message(r, ca.parse_trades(TAYLOR), "u")
        self.assertIn("Sold <b>T</b> (AT&amp;T) on 12/09/2026", msg)
        self.assertIn("couldn't be read", ca.build_message(r, [], "u"))
        self.assertNotIn("paper", ca.build_message(r, [], "u"))
        self.assertIn("scanned paper filing", ca.build_message(r, [], "u", scanned=True))
        self.assertTrue(ca.matches_watchlist(r, []))
        self.assertTrue(ca.matches_watchlist(r, ["doe"]))
        self.assertFalse(ca.matches_watchlist(r, ["Pelosi"]))

if __name__ == "__main__":
    unittest.main()
