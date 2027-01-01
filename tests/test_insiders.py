import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import guru_alerts as ga  # noqa: E402
import insider_alerts as ia  # noqa: E402

COMPANIES = {"columns": ["ticker", "name", "end", "shares"], "companies": [
    ["ACME", "Acme Steel-works Inc.", None, 100.0], ["TINY", "Tiny Co", None, 10.0], ["GLOB", "Global plc", None, None]]}


def filing(person="DOE JANE A", title="Chief Executive Officer", shares=30000, price=10.0, ticker="ACME", officer=1,
           director=0, code="P", date="2026-12-01", after=90000, notes="", plan=0, security="Common Stock"):
    return f"""<SEC-DOCUMENT><ownershipDocument><issuer><issuerName>Acme</issuerName>
<issuerTradingSymbol>{ticker}</issuerTradingSymbol></issuer><reportingOwner><reportingOwnerId>
<rptOwnerName>{person}</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>{director}</isDirector>
<isOfficer>{officer}</isOfficer><officerTitle>{title}</officerTitle></reportingOwnerRelationship></reportingOwner>
<aff10b5One>{plan}</aff10b5One><nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>{security}</value></securityTitle>
<transactionDate><value>{date}</value></transactionDate><transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>{shares}</value></transactionShares><transactionPricePerShare><value>{price}</value>
</transactionPricePerShare><transactionAcquiredDisposedCode><value>{"D" if code == "S" else "A"}</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
<ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature></nonDerivativeTransaction>
</nonDerivativeTable><footnotes><footnote id="F1">{notes}</footnote></footnotes></ownershipDocument></SEC-DOCUMENT>"""


def together(*filings):
    """One filing with the purchases of several."""
    row = re.compile(r"<nonDerivativeTransaction>.*?</nonDerivativeTransaction>", re.S)
    rows = "".join(row.search(f).group(0) for f in filings)
    return row.sub(lambda m: rows, filings[0])


class Bot(unittest.TestCase):
    """Runs the whole script against a pretend SEC."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.filed, self.sent, self.reads, self.broken = [], [], [], {}
        for p in (mock.patch.object(ia, "CACHE", os.path.join(tmp.name, "cache")),
                  mock.patch.object(ia, "STATE_FILE", os.path.join(tmp.name, "state.json")),
                  mock.patch.object(ia, "CONFIG_FILE", os.path.join(tmp.name, "config.json")),
                  mock.patch.dict(os.environ, {"SEC_CONTACT_EMAIL": "me@example.com"}),
                  mock.patch.object(ga, "send_telegram", lambda text, channel=True: self.sent.append((channel, text)))):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("GITHUB_OUTPUT", None)
        ia.save_state({"read_to": "2026-12-01T09:00:00-05:00", "seen": {}, "purchases": [], "sent": []}, ia.STATE_FILE)

    def file(self, when="2026-12-01T16:05:00-05:00", form="4", **kw):
        acc = f"0000000001-26-{len(self.filed) + 1:06}"
        self.filed.append((when, acc, form, filing(**kw)))
        return acc

    def get(self, url):
        self.reads.append(url)
        if url == ia.COMPANIES_URL:
            return json.dumps(COMPANIES)
        if url.startswith(ia.FEED):
            page = int(url[len(ia.FEED):]) // 100
            newest = sorted(self.filed, reverse=True)[page * 50:page * 50 + 50]
            return "".join(2 * (f'<entry><link href="https://www.sec.gov/Archives/edgar/data/7/x/{a}-index.htm"/><updated>{w}</updated>'
                                f'<category term="{f}"/><id>urn:accession-number={a}</id></entry>') for w, a, f, _ in newest)
        acc = url.rsplit("/", 1)[1][:-4]
        if acc in self.broken:
            raise self.broken[acc]
        return next(text for _, a, _, text in self.filed if a == acc)

    def go(self, now="2026-12-01T21:10:00+00:00"):
        self.sent.clear()
        self.reads.clear()
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            ia.run(get=self.get, now=dt.datetime.fromisoformat(now))
        self.log = out.getvalue()
        return [text for _, text in self.sent]


class WhatCounts(Bot):
    def test_a_boss_buying(self):
        acc = self.file()
        self.assertEqual(self.go(), [
            "👔 <b>Acme Steel-Works’s chief executive bought shares</b> (ACME)\n"
            "Jane Doe spent $300,000 on 1 Dec, at $10.00 a share\n\n"
            "Public 1 Dec, 4:05pm New York time (same day)\nCompany size: $1.0 billion\n"
            f'<a href="https://www.sec.gov/Archives/edgar/data/7/{acc.replace("-", "")}/{acc}-index.htm">SEC filing</a>'])

    def test_a_large_investor(self):
        self.file(person="LARGE HOLDINGS LLC", title="", officer=0, shares=2_000_000, after=12_000_000, date="2026-11-30")
        text = self.go()[0]
        self.assertIn("🐋 <b>Large Holdings bought Acme Steel-Works</b> (ACME)\n$20.0 million on 30 Nov", text)
        self.assertIn("Now holds 12.0 million shares, 12.0% of the company, up 20%", text)
        self.assertIn("(next day)", text)

    def test_old_purchases_reported_late_and_two_classes_of_shares(self):
        # Like Fairfax's Under Armour filing of 28 December 2026.
        who = {"person": "WATSA V PREM ET AL", "title": "", "officer": 0}
        a, c = {"security": "Class A Common Stock"}, {"security": "Class C Common Stock"}
        self.filed.append(("2026-12-28T16:53:59-05:00", "0000000001-26-000001", "4", together(
            filing(shares=1_000_000, price=5.15, date="2026-05-15", after=9_000_000, **a, **who),
            filing(shares=4_000_000, price=4.25, date="2026-12-23", after=13_000_000, **a, **who),
            filing(shares=1_500_000, price=4.20, date="2026-12-24", after=7_000_000, **c, **who))))
        text, = self.go("2026-12-28T22:00:00+00:00")
        self.assertIn("🐋 <b>V. Prem Watsa bought Acme Steel-Works</b> (ACME)\n"
                      "$23.3 million from 23 to 24 Dec, at $4.20–$4.25 a share", text)
        self.assertIn("Now holds 13.0 million Class A and 7.0 million Class C shares, up 38%", text)
        self.assertIn("Public 28 Dec, 4:53pm New York time (next business day)", text)

    def test_old_purchases_alone_are_not_news(self):
        self.file(date="2026-11-23")
        self.assertEqual(self.go(), [])
        self.assertIn("1 filed late", self.log)

    def test_waits_are_in_business_days(self):
        for bought, public, words in (("2026-12-01", "2026-12-01", "same day"), ("2026-12-01", "2026-12-02", "next day"),
                                      ("2026-12-04", "2026-12-07", "next business day"), ("2026-12-04", "2026-12-08", "2 business days later"),
                                      ("2026-11-25", "2026-11-27", "next business day"), ("2026-12-31", "2027-01-05", "2 business days later")):
            with self.subTest(bought=bought, public=public):
                self.assertIn(f"({words})", ia.public_line([{"when": f"{public}T16:00:00-05:00", "to": bought}]))

    def test_names(self):
        for sec, ours in {"DOE JANE A": "Jane Doe", "Goncalves Celso L Jr": "Celso Goncalves Jr",
                          "WATSA V PREM ET AL": "V. Prem Watsa", "SMITH J R": "J. R. Smith"}.items():
            self.assertEqual(ia.person_name(sec), ours)

    def test_a_small_holding_is_not_given_as_all_they_own(self):
        self.file(person="ROE RICHARD", title="", officer=0, director=1, shares=2_000_000, after=2_500_000)
        self.assertNotIn("Now holds", self.go()[0])

    def test_what_is_left_out(self):
        for why, kw in {"too small": {"shares": 10000}, "an award": {"code": "A"}, "a plan": {"plan": 1},
                        "an offering": {"notes": "Bought in an underwritten public offering."},
                        "preferred shares": {"security": "Series A Preferred Stock"}, "a small company": {"ticker": "TINY"},
                        "not on an exchange": {"ticker": "NONE"}, "size not known": {"ticker": "GLOB"}, "late": {"date": "2026-11-20"},
                        "a typing mistake": {"shares": 30_000_000}, "an executive alone": {"title": "EVP and President, Pipes"},
                        "a vice chairman": {"title": "Vice Chairman"}, "an amendment": {"form": "4/A"}}.items():
            with self.subTest(why):
                self.filed.clear()
                self.setUp()
                self.file(**kw)
                self.assertEqual(self.go(), [])

    def test_a_currency_conversion_rate_is_not_an_offering(self):
        self.file(notes="Converted to dollars at that day's conversion rate.")
        self.assertEqual(len(self.go()), 1)


class Groups(Bot):
    def three(self, **kw):
        for i, (who, title) in enumerate([("ROE RICHARD", "Chief Financial Officer"), ("POE EDGAR A", "SVP"), ("LEE ANN", "General Counsel")]):
            self.file(person=who, title=title, shares=10000 + i, price=10.0 + i / 10, after=20000, **kw)

    def test_three_insiders(self):
        self.three()
        text, = self.go()
        self.assertTrue(text.startswith("👥 <b>3 insiders bought Acme Steel-Works</b> (ACME)\n$303,000 between them, on 1 Dec, at $10.00–$10.20 a share"))
        self.assertIn("• Ann Lee, executive: $102,000\n• Edgar Poe, executive: $101,000\n• Richard Roe, finance chief: $100,000", text)

    def test_they_can_file_on_different_days_but_not_weeks(self):
        self.file(person="ROE RICHARD", title="SVP", shares=12000)
        self.file(person="LEE ANN", title="SVP", shares=12001)
        self.assertEqual(self.go(), [])
        self.file(person="POE EDGAR", title="SVP", shares=12002, date="2026-12-09", when="2026-12-09T16:00:00-05:00")
        self.assertIn("3 insiders", self.go("2026-12-09T21:05:00+00:00")[0])

    def test_one_more_is_not_news_but_two_are(self):
        self.three()
        self.go()
        self.file(person="KAY MARY", title="SVP", shares=10010, price=10.3, when="2026-12-01T17:00:00-05:00")
        self.assertEqual(self.go(), [])
        self.file(person="ORR BOBBY", title="SVP", shares=10011, price=10.4, when="2026-12-01T17:10:00-05:00")
        self.assertIn("5 insiders", self.go()[0])

    def test_one_price_for_everyone_is_an_offering(self):
        for who in ("ROE RICHARD", "POE EDGAR", "LEE ANN"):
            self.file(person=who, title="SVP", shares=10000, after=len(who) * 1000)
        self.assertEqual(self.go(), [])

    def test_the_same_trade_reported_twice_counts_once(self):
        for who in ("ROE RICHARD", "POE EDGAR"):
            self.file(person=who, title="", officer=0, director=1, shares=1_200_000, after=3_000_000)
        self.assertEqual(len(self.go()), 1)


class Sales(Bot):
    """Like Borr Drilling on 30 December 2026: one director bought $18.2 million
    while another's company sold $54.6 million."""
    buyer = {"person": "Troim Tor Olav", "title": "", "officer": 0, "director": 1, "shares": 4_000_000, "price": 4.55, "after": 9_000_000}
    seller = {"person": "Mordehachvili Thiago", "title": "", "officer": 0, "director": 1, "shares": 12_000_000, "price": 4.55,
              "after": 20_000_000, "code": "S"}
    line = "Thiago Mordehachvili (director) sold $54.6 million on 1 Dec, at $4.55 a share"

    def test_a_sale_known_by_then_is_in_the_alert(self):
        self.file(**self.seller)
        self.file(**self.buyer)
        text, = self.go()
        self.assertTrue(text.startswith("🐋 <b>Tor Troim bought"))
        self.assertIn(f"\n\n⚖️ But {self.line}\n\nPublic", text)
        self.assertEqual(self.go(), [])

    def test_a_sale_reported_later_gets_one_follow_up(self):
        self.file(**self.buyer)
        self.assertNotIn("sold", self.go()[0])
        acc = self.file(when="2026-12-03T16:00:00-05:00", **self.seller)
        self.assertEqual(self.go("2026-12-03T21:05:00+00:00"), [
            f"⚖️ <b>An insider sale at Acme Steel-Works</b> (ACME)\n{self.line}\n\n"
            "It's the other side of our 1 Dec alert: Tor Troim bought $18.2 million on 1 Dec\n"
            "Public 3 Dec, 4:00pm New York time (2 business days later)\n"
            f'<a href="https://www.sec.gov/Archives/edgar/data/7/{acc.replace("-", "")}/{acc}-index.htm">SEC filing</a>'])
        # The same sale again, reported by the director's company.
        self.file(when="2026-12-03T17:00:00-05:00", **{**self.seller, "person": "GRANULAR CAPITAL LTD"})
        self.assertEqual(self.go("2026-12-03T22:05:00+00:00"), [])

    def test_a_follow_up_leaves_out_purchases_the_alert_did(self):
        self.file(**{**self.buyer, "shares": 500_000, "after": 5_000_000})
        self.assertEqual(self.go(), [])
        self.file(when="2026-12-02T16:00:00-05:00", **{**self.buyer, "date": "2026-12-02"})
        self.assertIn("$18.2 million on 2 Dec", self.go("2026-12-02T21:05:00+00:00")[0])
        self.file(when="2026-12-03T16:00:00-05:00", **self.seller)
        self.assertIn("our 2 Dec alert: Tor Troim bought $18.2 million on 2 Dec\n", self.go("2026-12-03T21:05:00+00:00")[0])

    def test_state_from_before_sales_were_kept(self):
        self.file(**self.buyer)
        self.go()
        for path in (ia.STATE_FILE, os.path.join(ia.CACHE, "insiders_state.json")):
            state = json.load(open(path))
            del state["sales"]
            ia.save_state(state, path)
        self.file(when="2026-12-03T16:00:00-05:00", **self.seller)
        self.assertEqual(len(self.go("2026-12-03T21:05:00+00:00")), 1)

    def test_sales_alone_are_not_news(self):
        self.file(**self.seller)
        self.assertEqual(self.go(), [])

    def test_sales_that_are_not_mentioned(self):
        for why, kw in {"small next to the purchase": {"shares": 1_900_000}, "a plan": {"plan": 1}, "tax withheld": {"code": "F"},
                        "weeks apart": {"date": "2026-11-25"}, "another company": {"ticker": "GLOB"},
                        "the buyer's own": {"person": "Troim Tor Olav"}, "not shares": {"security": "Warrant"}}.items():
            with self.subTest(why):
                self.filed.clear()
                self.setUp()
                self.file(**{**self.seller, **kw})
                self.file(**self.buyer)
                text, = self.go()
                self.assertNotIn("sold", text)

    def test_a_group_alert_mentions_them_too(self):
        for i, who in enumerate(("ROE RICHARD", "POE EDGAR", "LEE ANN")):
            self.file(person=who, title="SVP", shares=10000 + i, price=10.0 + i / 10)
        for i, who in enumerate(("KAY MARY", "ORR BOBBY")):
            self.file(person=who, title="SVP", shares=30000 + i, price=10.0, code="S")
        self.assertIn("\n\n⚖️ But 2 other insiders sold $600,000 on 1 Dec, at $10.00 a share\n\nPublic", self.go()[0])


class Running(Bot):
    def test_nothing_is_sent_or_read_twice(self):
        self.file()
        self.assertEqual(len(self.go()), 1)
        self.assertEqual(self.go(), [])
        self.assertEqual([u for u in self.reads if "/edgar/data/" in u], [])

    def test_a_smaller_top_up_is_not_news(self):
        self.file()
        self.go()
        self.file(shares=26000, after=116000, when="2026-12-02T16:00:00-05:00", date="2026-12-02")
        self.assertEqual(self.go("2026-12-02T21:05:00+00:00"), [])
        self.file(shares=50000, after=166000, when="2026-12-03T16:00:00-05:00", date="2026-12-03")
        self.assertEqual(len(self.go("2026-12-03T21:05:00+00:00")), 1)

    def test_a_filing_that_will_not_load_is_tried_again(self):
        acc = self.file()
        self.file(person="ROE RICHARD", ticker="NONE", when="2026-12-01T17:30:00-05:00")
        self.broken[acc] = urllib.error.HTTPError("", 503, "Busy", {}, None)
        self.assertEqual(self.go(), [])
        self.broken.clear()
        self.assertEqual(len(self.go()), 1)

    def test_a_refusal_stops_the_run_and_loses_nothing(self):
        acc = self.file()
        self.broken[acc] = urllib.error.HTTPError("", 403, "Forbidden", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            self.go()
        self.broken.clear()
        self.assertEqual(len(self.go()), 1)

    def test_reads_back_as_far_as_it_needs(self):
        first = self.file(when="2026-12-01T10:00:00-05:00")
        for i in range(120):
            self.file(ticker="NONE", when=f"2026-12-01T15:{i % 60:02}:{i // 60:02}-05:00")
        self.assertEqual(len(self.go()), 1)
        self.assertTrue(any(first in u for u in self.reads))

    def test_first_ever_run_skips_the_past(self):
        os.remove(ia.STATE_FILE)
        self.file(when="2026-12-01T10:00:00-05:00")
        self.assertEqual(self.go(), [])
        self.assertIn("Started tracking", self.log)

    def test_the_repo_copy_changes_only_with_an_alert_or_a_new_day(self):
        self.file(ticker="NONE", when="2026-12-01T10:00:00-05:00")
        before = open(ia.STATE_FILE).read()
        self.go()
        self.assertEqual(open(ia.STATE_FILE).read(), before)
        self.file(when="2026-12-01T11:00:00-05:00")
        self.go()
        self.assertNotEqual(open(ia.STATE_FILE).read(), before)

    def test_private_until_the_channel_is_turned_on(self):
        self.file()
        self.go()
        self.assertEqual([channel for channel, _ in self.sent], [False])
        with open(ia.CONFIG_FILE, "w") as f:
            json.dump({"channel": True}, f)
        self.file(person="ROE RICHARD", when="2026-12-01T17:00:00-05:00")
        self.go()
        self.assertEqual([channel for channel, _ in self.sent], [True])

    def test_does_nothing_without_a_contact_email(self):
        self.file()
        with mock.patch.dict(os.environ, {"SEC_CONTACT_EMAIL": ""}):
            self.assertEqual(self.go(), [])
        self.assertEqual(self.reads, [])


class Names(unittest.TestCase):
    def test_people(self):
        for filed, want in [("GONCALVES LOURENCO", "Lourenco Goncalves"), ("Goncalves Celso L Jr", "Celso Goncalves Jr"),
                            ("BERKSHIRE HATHAWAY INC", "Berkshire Hathaway"), ("Coliseum Capital Management, LLC", "Coliseum Capital Management"),
                            ("APMH Invest A/S", "APMH Invest A/S"), ("Liberty 77 Capital L.P.", "Liberty 77 Capital")]:
            self.assertEqual(ia.person_name(filed), want)

    def test_money(self):
        self.assertEqual([ia.money(x) for x in (9_600, 452_700, 999_900, 1_049_620, 308_420_000)],
                         ["$10,000", "$453,000", "$1.0 million", "$1.0 million", "$308.4 million"])


if __name__ == "__main__":
    unittest.main()
