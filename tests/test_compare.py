import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guru_alerts as ga  # noqa: E402

def table(rows):
    body = "".join(
        f"<infoTable><nameOfIssuer>{n}</nameOfIssuer><cusip>{c}</cusip>"
        f"<value>{v}</value><shrsOrPrnAmt><sshPrnamt>{s}</sshPrnamt>"
        f"<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>"
        + (f"<putCall>{pc}</putCall>" if pc else "") + "</infoTable>"
        for n, c, v, s, pc in rows)
    return ('<?xml version="1.0"?><informationTable '
            'xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">'
            + body + "</informationTable>").encode()

OLD = table([
    ("APPLE INC", "037833100", 60000000000, 300000000, ""),
    ("BANK AMER CORP", "060505104", 30000000000, 800000000, ""),
    ("PARAMOUNT GLOBAL", "92556H206", 1000000, 60000000, ""),
    ("COCA COLA CO", "191216100", 25000000000, 400000000, ""),
])
NEW = table([
    ("APPLE INC", "037833100", 50000000000, 240000000, ""),
    ("BANK AMER CORP", "060505104", 30000000000, 790000000, ""),
    ("COCA COLA CO", "191216100", 25000000000, 400000000, ""),
    ("DOMINOS PIZZA INC", "25754A201", 500000000, 1200000, ""),
    ("DOMINOS PIZZA INC", "25754A201", 100000000, 200000, ""),
    ("SPDR S&amp;P 500", "78462F103", 900000, 2000, "Put"),
])

class CompareTest(unittest.TestCase):
    def test_changes(self):
        old, new = ga.parse_info_table(OLD), ga.parse_info_table(NEW)
        self.assertEqual(new["25754A201"]["shares"], 1400000)  # rows merged
        bought, sold, added, trimmed = ga.compare(old, new)
        self.assertEqual([b[0] for b in bought], ["Dominos Pizza Inc", "Spdr S&P 500 (put options)"])
        self.assertEqual([s[0] for s in sold], ["Paramount Global"])
        self.assertEqual(added, [])
        self.assertEqual([t[0] for t in trimmed], ["Apple Inc"])  # BofA -1% ignored

    def test_message(self):
        changes = ga.compare(ga.parse_info_table(OLD), ga.parse_info_table(NEW))
        msg = ga.build_message({"name": "Test Guru", "cik": "1067983"},
                               {"period": "2026-09-30", "filed": "2026-11-14"}, changes)
        self.assertIn("New buys", msg)
        self.assertIn("S&amp;P", msg)
        self.assertIsNone(ga.build_message({"name": "x", "cik": "1"}, {}, ([], [], [], [])))

if __name__ == "__main__":
    unittest.main()
