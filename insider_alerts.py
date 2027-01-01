"""Insider buying alerts: watch SEC Form 4 filings and send a Telegram message
when a company's own people, or a very large shareholder, buy its shares.

Data: the SEC's free public filings. Insiders file a Form 4 within two
business days of a trade, with its date, price and number of shares.
  Newest filings: https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4
  One filing:     https://www.sec.gov/Archives/edgar/data/<company>/<id>.txt

There are about 600 filings a day and most aren't a decision to buy: share
awards, tax sales, purchases set up in advance. Only purchases on the open
market count, and an alert needs one of these (the amounts are in insiders.json):
  a very large purchase by one investor,
  a large one by a chief executive, finance chief, chairman or president,
  or purchases by several insiders of one company within days.

When another insider of the company sells a lot at about the same time, the
alert says so. If that sale is reported after the alert, a follow-up is sent.

What has been read is kept in insiders_state.json. It changes on most runs, so
the workflow keeps it in its cache, and it's only saved to the repo when an
alert goes out or a new day starts.
"""

import collections
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import guru_alerts as ga

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "insiders.json")
STATE_FILE = os.path.join(HERE, "insiders_state.json")
CACHE = os.path.join(HERE, ".cache")
FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4"
        "&owner=only&count=100&output=atom&start=")
FEED_PAGES = 30  # the feed holds about two days
ARCHIVES = "https://www.sec.gov/Archives/"
# Shares outstanding of every company on the NYSE, Nasdaq or Cboe, from our own
# site's stock calculators.
COMPANIES_URL = "https://tinyinvestmenttools.xyz/calculators/companies.json"
MAX_FILINGS_PER_RUN = 500
SETTLE = dt.timedelta(hours=1)  # a filing can show up in the feed a little late
KEEP_SEEN = dt.timedelta(hours=8)
SMALL = 10_000  # smaller purchases don't count towards a group
OLD = dt.timedelta(days=7)  # purchases reported later than this are old news
BIG_SALE = 250_000  # smaller sales are never mentioned
NEAR = dt.timedelta(days=3)  # a sale this close to a purchase is mentioned with it...
SALE_PART = 0.5  # ...if the sales come to at least this part of the purchase
# Days the SEC closes besides weekends and federal holidays. Missing one only
# makes an alert say "2 business days later" instead of "next business day".
EXTRA_CLOSED = {"2026-12-24"}

DEFAULTS = {"channel": False, "investor": 10_000_000, "boss": 250_000, "group": 250_000,
            "group_people": 3, "group_days": 10, "smallest_company": 300_000_000}

# Words in a filing's footnotes that mean it wasn't a purchase on the market.
NOT_MARKET = re.compile(
    r"private placement|public offering|underwrit|offering price|subscription|rights offering|"
    r"registered direct|purchase agreement|dividend reinvest|reinvestment of dividend|\bDRIP\b|"
    r"employee stock purchase|\bESPP\b|401\(k\)|promissory note|change in form|in exchange for|"
    r"pursuant to a merger|tender offer|initial public|\bIPO\b|backstop|\bPIPE\b|"
    r"deferred compensation|directed share|(?:upon|on|by|through|from) (?:the |a )?(?:\w+ )?conversion|conversion price|exercise of", re.I)
NOT_ORDINARY = re.compile(r"prefer|note|warrant|unit|right|debenture|bond|deposit", re.I)
FUND = re.compile(r"\b(fund|municipal|acquisition corp|bdc)\b", re.I)
FIRM = re.compile(r"\b(LP|L\.P\.|LLC|L\.L\.C\.|INC|CORP|FUND|TRUST|CAPITAL|PARTNERS|MANAGEMENT|HOLDINGS?|"
                  r"LTD|ADVISORS|N\.A\.|BANK|A/S|PLC|S\.A\.|GROUP|INVEST)\b", re.I)


# ---------------------------------------------------------------- reading

def parse_feed(text):
    """[(id, folder of the filing, when it was accepted, form)], newest first,
    once each: the feed lists a filing under the company and each person."""
    out, had = [], set()
    for entry in re.findall(r"<entry>(.*?)</entry>", text, re.S):
        acc = re.search(r"accession-number=([\d-]+)", entry)
        folder = re.search(r"/Archives/(edgar/data/\d+)/", entry)
        when = re.search(r"<updated>([^<]+)</updated>", entry)
        form = re.search(r'term="([^"]+)"', entry)
        if acc and folder and when and form and acc.group(1) not in had:
            had.add(acc.group(1))
            out.append((acc.group(1), folder.group(1), when.group(1), form.group(1)))
    return out


def new_filings(state, get):
    """Filings not read yet, oldest first."""
    floor = dt.datetime.fromisoformat(state["read_to"]) - SETTLE
    found = {}
    for page in range(FEED_PAGES):
        entries = parse_feed(get(FEED + str(page * 100)))
        for acc, folder, when, form in entries:
            if dt.datetime.fromisoformat(when) >= floor and acc not in state["seen"]:
                found[acc] = (when, folder, form)
        if not entries or dt.datetime.fromisoformat(entries[-1][2]) < floor:
            break
    else:
        print("The feed doesn't go back far enough: some filings may have been missed", file=sys.stderr)
    return sorted((when, acc, folder, form) for acc, (when, folder, form) in found.items())


def value(node, path):
    """The text at path. Form 4 puts most answers in a <value> inside the tag."""
    x = node.find(path)
    if x is None:
        return ""
    inner = x.find("value")
    return ((inner.text if inner is not None else x.text) or "").strip()


def number(text):
    try:
        return float(text)
    except ValueError:
        return 0.0


def yes(text):
    return text.lower() in ("1", "true")


def parse_filing(text):
    """A Form 4 as a dict with its purchases (transaction code P), or None."""
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", text, re.S)
    if not m:
        return None
    doc = ET.fromstring(m.group(0))
    owners = []
    for o in doc.findall("reportingOwner"):
        r = "reportingOwnerRelationship/"
        owners.append({"name": value(o, "reportingOwnerId/rptOwnerName"), "title": value(o, r + "officerTitle"),
                       "officer": yes(value(o, r + "isOfficer")), "director": yes(value(o, r + "isDirector"))})
    buys, sells = [], []
    for t in doc.findall("nonDerivativeTable/nonDerivativeTransaction"):
        a = "transactionAmounts/"
        shares, price = number(value(t, a + "transactionShares")), number(value(t, a + "transactionPricePerShare"))
        kind = value(t, "transactionCoding/transactionCode") + value(t, a + "transactionAcquiredDisposedCode")
        if kind in ("PA", "SD") and shares * price > 0 and value(t, "transactionDate"):
            (buys if kind == "PA" else sells).append({"security": value(t, "securityTitle"), "date": value(t, "transactionDate")[:10],
                         "shares": shares, "price": price,
                         "after": number(value(t, "postTransactionAmounts/sharesOwnedFollowingTransaction")),
                         "account": value(t, "ownershipNature/directOrIndirectOwnership") + value(t, "ownershipNature/natureOfOwnership")})
    return {"company": value(doc, "issuer/issuerName"), "ticker": value(doc, "issuer/issuerTradingSymbol"),
            "plan": yes(value(doc, "aff10b5One")), "owners": owners, "buys": buys, "sells": sells,
            "notes": " ".join("".join(f.itertext()).strip() for f in doc.findall("footnotes/footnote"))}


# ---------------------------------------------------------------- deciding

def drop_old(report, filed):
    """Leave out purchases reported long after they were made. They can sit in
    the same filing as new ones."""
    new = [b for b in report["buys"] if filed - day(b["date"]) <= OLD]
    report["late"] = len(report["buys"]) - len(new)
    report["buys"] = new


def why_not(report, companies):
    """Why a filing's purchases don't count, or ""."""
    ticker, buys = clean_ticker(report["ticker"]), report["buys"]
    if not buys:
        return "filed late" if report["late"] else "no purchases"
    if ticker not in companies:
        return "not on a main exchange"
    if FUND.search(report["company"]):
        return "fund or shell company"
    if any(NOT_ORDINARY.search(b["security"]) for b in buys):
        return "not ordinary shares"
    if report["plan"]:
        return "planned in advance"
    if NOT_MARKET.search(report["notes"]):
        return "not bought on the market"
    prices = [b["price"] for b in buys]
    outstanding = companies[ticker]["shares"]
    bought = sum(b["shares"] for b in buys)
    if max(prices) > 10 * min(prices) or (outstanding and bought > outstanding * 0.2) or (
            not outstanding and sum(b["shares"] * b["price"] for b in buys) > 100_000_000):
        return "looks like a typing mistake"
    return ""


def sale(report, companies, acc, folder, when):
    """What's kept about a filing's sales, or None if they don't count."""
    sells = [s for s in report["sells"] if day(when[:10]) - day(s["date"]) <= OLD and not NOT_ORDINARY.search(s["security"])]
    ticker = clean_ticker(report["ticker"])
    if not sells or report["plan"] or ticker not in companies:
        return None
    outstanding = companies[ticker]["shares"]
    if outstanding and sum(s["shares"] for s in sells) > outstanding * 0.5:
        return None  # looks like a typing mistake
    sold = purchase({**report, "buys": sells}, acc, folder, when)
    keep = ("id", "folder", "when", "ticker", "person", "job", "value", "after", "from", "to", "low", "high", "trades")
    return {k: sold[k] for k in keep} if sold["value"] >= BIG_SALE else None


def other_side(ps, sales):
    """Sales by other insiders close to these purchases, if they come to enough
    to matter."""
    buyers, filings = {p["person"] for p in ps}, {p["id"] for p in ps}
    first, last = day(min(p["from"] for p in ps)) - NEAR, day(max(p["to"] for p in ps)) + NEAR
    near = once_each([s for s in sales if s["ticker"] == ps[0]["ticker"] and s["person"] not in buyers
                      and s["id"] not in filings and day(s["to"]) >= first and day(s["from"]) <= last])
    enough = sum(s["value"] for s in near) >= SALE_PART * sum(p["value"] for p in ps)
    return near if enough else []


def mark_told(near, sales):
    """Remember that readers know about these sales, and about the same ones
    reported again by someone else."""
    told = {(s["ticker"], tuple(s["trades"]), s["after"]) for s in near}
    for s in sales:
        if (s["ticker"], tuple(s["trades"]), s["after"]) in told:
            s["told"] = True


def clean_ticker(text):
    return text.upper().strip().replace(".", "-")


def day(text):
    return dt.date.fromisoformat(text)


def rank(owners):
    """boss, insider (other executives and directors) or investor."""
    if any(o["officer"] for o in owners):
        titles = " ".join(o["title"] for o in owners).upper()
        top = re.search(r"CHIEF EXEC|\bCEO\b|CHIEF FINANCIAL|\bCFO\b|(?<!VICE )CHAIR", titles) or (
            re.search(r"PRESIDENT(?! OF)", titles) and not re.search(r"VICE|\b[ES]?VP\b", titles))
        return "boss" if top else "insider"
    if any(o["director"] for o in owners) and not all(FIRM.search(o["name"]) for o in owners):
        return "insider"
    return "investor"


def purchase(report, acc, folder, when):
    """What's kept about a filing's purchases, for this alert and later groups."""
    buys, accounts, held = report["buys"], collections.defaultdict(float), collections.defaultdict(float)
    for b in buys:
        kind = re.search(r"\bclass ([A-Z])\b", b["security"], re.I)
        key = f"Class {kind.group(1).upper()}" if kind else "", b["account"]
        accounts[key] = max(accounts[key], b["after"])
    for (kind, _), shares in accounts.items():
        held[kind] += shares
    return {"id": acc, "folder": folder, "when": when, "ticker": clean_ticker(report["ticker"]),
            "person": report["owners"][0]["name"] if report["owners"] else "Someone",
            "rank": rank(report["owners"]), "job": job(report["owners"]),
            "value": round(sum(b["shares"] * b["price"] for b in buys)), "shares": sum(b["shares"] for b in buys),
            "after": sum(held.values()), "held": dict(sorted(held.items())), "from": min(b["date"] for b in buys), "to": max(b["date"] for b in buys),
            "low": min(b["price"] for b in buys), "high": max(b["price"] for b in buys),
            "trades": sorted({f"{b['date']} {b['shares']:g} {b['price']:g}" for b in buys})}


def once_each(purchases):
    """Drop a purchase that repeats another's: a fund and the people who run it
    often each report the same trades, ending with the same holding."""
    out, had = [], set()
    for p in purchases:
        key = (p["ticker"], tuple(p["trades"]), p["after"])
        if key not in had:
            had.add(key)
            out.append(p)
    return out


def not_an_offering(purchases):
    """Drop purchases by three or more people on one day at one price: that's
    a share sale to them, not buying on the market."""
    at = collections.defaultdict(set)
    for p in purchases:
        if p["from"] == p["to"] and p["low"] == p["high"]:
            at[p["to"], p["low"]].add(p["person"])
    return [p for p in purchases if len(at.get((p["to"], p["low"]), ())) < 3 or p["low"] != p["high"]]


def alerts(new, state, companies, config, today):
    """The messages this run's purchases call for. Records them in state."""
    out = []
    since = (today - dt.timedelta(days=config["group_days"])).isoformat()
    for ticker in sorted({p["ticker"] for p in new}):
        fresh = once_each([p for p in new if p["ticker"] == ticker])
        outstanding = companies[ticker]["shares"]
        size = outstanding * max(p["high"] for p in fresh) if outstanding else None
        if size and size < config["smallest_company"]:
            continue
        sent = [s for s in state["sent"] if s["ticker"] == ticker and s["day"] >= since]

        # Several insiders?
        recent = not_an_offering(once_each([p for p in state["purchases"] if p["ticker"] == ticker
                                            and p["rank"] != "investor" and p["when"][:10] >= since]))
        people = collections.defaultdict(list)
        for p in recent:
            people[p["person"]].append(p)
        before = max((s["people"] for s in sent if "people" in s), default=0)
        enough = max(config["group_people"], before + 2 if before else 0)
        if (size and len(people) >= enough and sum(p["value"] for p in recent) >= config["group"]
                and any(p["rank"] != "investor" for p in fresh)):
            near = other_side(recent, state["sales"])
            mark_told(near, state["sales"])
            out.append(group_message(companies[ticker]["name"], ticker, people, size, near))
            state["sent"].append({"ticker": ticker, "day": today.isoformat(), "people": len(people)})
            for person, ps in people.items():
                state["sent"].append({"ticker": ticker, "day": today.isoformat(), "person": person,
                                      "value": sum(p["value"] for p in ps)})
            continue

        # One large purchase? Not again for a smaller top-up within days.
        by_person = collections.defaultdict(list)
        for p in fresh:
            by_person[p["person"]].append(p)
        for person, ps in by_person.items():
            spent = sum(p["value"] for p in ps)
            top = max((s["value"] for s in sent if s.get("person") == person), default=0)
            investor = spent >= config["investor"] and ps[0]["rank"] != "boss"
            boss = ps[0]["rank"] == "boss" and spent >= config["boss"] and size
            if (investor or boss) and spent > top:
                near = other_side(ps, state["sales"])
                mark_told(near, state["sales"])
                out.append(one_message(companies[ticker]["name"], ticker, ps, size, outstanding, investor, near))
                state["sent"].append({"ticker": ticker, "day": today.isoformat(), "person": person, "value": spent})
    return out


# ---------------------------------------------------------------- writing

def follow_ups(new_sales, state, companies):
    """Messages about sales reported after the alert on the purchase."""
    out = []
    for ticker in sorted({s["ticker"] for s in new_sales}):
        people = {s["person"]: s["day"] for s in state["sent"] if s["ticker"] == ticker and "person" in s}
        bought = once_each([p for p in state["purchases"] if p["ticker"] == ticker and p["person"] in people])
        if len({p["person"] for p in bought}) == 1:  # only what the latest alert was about
            bought = [p for p in bought if p["when"][:10] == max(people.values())] or bought
        mark_told([s for s in state["sales"] if s.get("told")], state["sales"])  # one may have been reported again
        fresh = [s for s in state["sales"] if s["ticker"] == ticker and not s.get("told")]
        near = other_side(bought, fresh) if bought else []
        if near:
            mark_told(near, state["sales"])
            out.append(follow_up_message(companies[ticker]["name"], ticker, bought, near, max(people.values())))
    return out


def job(owners):
    o = next((o for o in owners if o["officer"]), owners[0] if owners else {"title": "", "officer": False, "director": False})
    title = o["title"].upper()
    if o["officer"]:
        if re.search(r"CHIEF EXEC|\bCEO\b", title):
            return "chief executive" + (" and chairman" if re.search(r"(?<!VICE )CHAIR", title) else "")
        if re.search(r"CHIEF FINANCIAL|\bCFO\b", title):
            return "finance chief"
        if re.search(r"(?<!VICE )CHAIR", title):
            return "chairman"
        if "PRESIDENT" in title and not re.search(r"VICE|\b[ES]?VP\b", title):
            return "president"
        return "executive"
    return "director" if o["director"] else "large shareholder"


def money(x):
    return (f"${x / 1e9:.1f} billion" if x >= 1e9 else f"${x / 1e6:.1f} million" if x >= 999_500
            else f"${round(x, -3):,.0f}")


def company_size(x):
    return f"${x / 1e9:.0f} billion" if x >= 1e10 else f"${x / 1e9:.1f} billion" if x >= 1e9 else f"${x / 1e6:.0f} million"


def company_name(name):
    name = re.sub(r",? (National Association|Inc\.?|Corp\.?|Ltd\.?|plc|LLC)$", "", name, flags=re.I).rstrip(",")
    return re.sub(r"-([a-z])", lambda m: "-" + m.group(1).upper(), name.replace(" AIR ", " Air "))


def person_name(name):
    """'Goncalves Celso L Jr' -> 'Celso Goncalves Jr'. The SEC puts the family
    name first. Firms keep their order and lose their 'LLC'."""
    words = re.sub(r"\s+", " ", name).strip().split()
    if FIRM.search(name):
        words = [w if "." in w or "/" in w or (len(w) <= 4 and w.upper() != "INC") or not w.isupper() else w.capitalize() for w in words]
        return re.sub(r",? (Inc|LLC|L\.P\.|LP|Corp)\.?$", "", " ".join(words), flags=re.I)
    words = [w.strip(".,") for w in re.sub(r"\bet al\b\.?", "", " ".join(words), flags=re.I).split()]
    ending = [w for w in words if w.upper() in ("JR", "SR", "II", "III", "IV")]
    words = [w for w in words if w not in ending]
    given = words[1:2]
    if len(words) > 2 and len(words[1]) == 1:  # goes by the middle name, like V. Prem Watsa
        given = [f"{w}." if len(w) == 1 else w for w in words[1:3]]
    full = [w.capitalize() if w.isupper() and len(w) > 1 and w[-1] != "." else w for w in given + words[:1]]
    return " ".join(full + [e.capitalize() if e.upper() in ("JR", "SR") else e.upper() for e in ending[:1]])


def short_day(d):
    return f"{d.day} {d.strftime('%b')}"


def days_of(ps):
    a, b = day(min(p["from"] for p in ps)), day(max(p["to"] for p in ps))
    if a == b:
        return f"on {short_day(a)}"
    return f"from {a.day if a.month == b.month else short_day(a)} to {short_day(b)}"


def prices_of(ps):
    a, b = min(p["low"] for p in ps), max(p["high"] for p in ps)
    return f"${a:,.2f}" if f"{a:.2f}" == f"{b:.2f}" else f"${a:,.2f}–${b:,.2f}"


def sec_closed(d):
    """Weekends, federal holidays and EXTRA_CLOSED."""
    if d.weekday() >= 5 or d.isoformat() in EXTRA_CLOSED:
        return True
    # A holiday on a Saturday is kept on the Friday, one on a Sunday on the Monday.
    kept = [d] + [d + dt.timedelta(days=1)] * (d.weekday() == 4) + [d - dt.timedelta(days=1)] * (d.weekday() == 0)
    if any((k.month, k.day) in {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25)} for k in kept):
        return True
    week = (d.day + 6) // 7
    if d.weekday() == 0:
        return (d.month, week) in {(1, 3), (2, 3), (9, 1), (10, 2)} or (d.month == 5 and d.day > 24)
    return d.weekday() == 3 and (d.month, week) == (11, 4)


def public_line(ps):
    """When the latest filing came out. The SEC's times are New York's. Waits
    are in business days, like the two that insiders get."""
    at = dt.datetime.fromisoformat(max(p["when"] for p in ps))
    bought = day(max(p["to"] for p in ps))
    gap = (at.date() - bought).days
    working = sum(not sec_closed(bought + dt.timedelta(days=i)) for i in range(1, gap + 1))
    ago = ("same day" if gap == 0 else "next day" if gap == 1 else "next business day" if working == 1
           else f"{working} business days later" if working else f"{gap} days later")
    clock = f"{at.hour % 12 or 12}:{at.minute:02}{'am' if at.hour < 12 else 'pm'}"
    return f"Public {short_day(at.date())}, {clock} New York time ({ago})"


def link(ps, text):
    p = max(ps, key=lambda p: p["when"])
    return f'<a href="{ARCHIVES}{p["folder"]}/{p["id"].replace("-", "")}/{p["id"]}-index.htm">{text}</a>'


def sold_line(near):
    """Who sold, how much and when."""
    sellers = sorted({s["person"] for s in near})
    who = f"{ga.esc(person_name(sellers[0]))} ({near[0]['job']})" if len(sellers) == 1 else f"{len(sellers)} other insiders"
    return f"{who} sold {money(sum(s['value'] for s in near))} {days_of(near)}, at {prices_of(near)} a share"


def follow_up_message(name, ticker, bought, near, told):
    buyers = sorted({p["person"] for p in bought})
    who = ga.esc(person_name(buyers[0])) if len(buyers) == 1 else f"{len(buyers)} insiders"
    return "\n".join([
        f"⚖️ <b>An insider sale at {ga.esc(company_name(name))}</b> ({ticker})", sold_line(near), "",
        f"It's the other side of our {short_day(day(told))} alert: {who} bought {money(sum(p['value'] for p in bought))} {days_of(bought)}",
        public_line(near), link(near, "SEC filing")])


def group_message(name, ticker, people, size, near=()):
    every = [p for ps in people.values() for p in ps]
    ranked = sorted(people.items(), key=lambda kv: -sum(p["value"] for p in kv[1]))
    lines = [f"👥 <b>{len(people)} insiders bought {ga.esc(company_name(name))}</b> ({ticker})",
             f"{money(sum(p['value'] for p in every))} between them, {days_of(every)}, at {prices_of(every)} a share", ""]
    lines += [f"• {ga.esc(person_name(who))}, {ps[0]['job']}: {money(sum(p['value'] for p in ps))}" for who, ps in ranked[:4]]
    if len(ranked) > 4:
        lines.append(f"• and {len(ranked) - 4} more")
    if near:
        lines += ["", "⚖️ But " + sold_line(near)]
    return "\n".join(lines + ["", public_line(every), f"Company size: {company_size(size)}", link(every, "Latest filing")])


def one_message(name, ticker, ps, size, outstanding, investor, near=()):
    who, name = ga.esc(person_name(ps[0]["person"])), ga.esc(company_name(name))
    spent = f"{money(sum(p['value'] for p in ps))} {days_of(ps)}, at {prices_of(ps)} a share"
    if investor:
        lines = [f"🐋 <b>{who} bought {name}</b> ({ticker})", spent, ""]
        # A filing counts only the account that bought, so a small holding
        # says little about what someone owns in all.
        after, bought = ps[-1]["after"], sum(p["shares"] for p in ps)
        if outstanding and 0.05 <= after / outstanding < 1 and after > bought:
            up, held = bought / (after - bought), ps[-1]["held"]
            if set(held) == {""}:
                now = f"{after / 1e6:,.1f} million shares, {after / outstanding:.1%} of the company"
            else:  # it may own other classes too, which the filing needn't say
                now = " and ".join(f"{n / 1e6:,.1f} million {kind or 'common'}" for kind, n in held.items()) + " shares"
            lines.append(f"Now holds {now}, " + (f"up {up:.0%}" if up >= 0.01 else "up less than 1%"))
    else:
        lines = [f"👔 <b>{name}’s {ps[0]['job']} bought shares</b> ({ticker})", f"{who} spent {spent}", ""]
    if near:
        lines += [""] * (lines[-1] != "") + ["⚖️ But " + sold_line(near), ""]
    lines.append(public_line(ps))
    if size:
        lines.append(f"Company size: {company_size(size)}")
    return "\n".join(lines + [link(ps, "SEC filing")])


# ---------------------------------------------------------------- main loop

def load_companies(get, now):
    """{ticker: {name, shares outstanding or None}}, refreshed once a day."""
    path = os.path.join(CACHE, "companies.json")
    saved = ga.load_json(path, {})
    if saved.get("fetched", "") < (now - dt.timedelta(days=1)).isoformat():
        try:
            data = json.loads(get(COMPANIES_URL))
            at = {c: i for i, c in enumerate(data["columns"])}
            saved = {"fetched": now.isoformat(), "companies": {
                r[at["ticker"]]: {"name": r[at["name"]], "shares": r[at["shares"]] and r[at["shares"]] * 1e6}
                for r in data["companies"]}}
            os.makedirs(CACHE, exist_ok=True)
            with open(path, "w") as f:
                json.dump(saved, f)
        except Exception as e:
            print(f"Couldn't refresh the list of companies: {e}", file=sys.stderr)
    return saved.get("companies", {})


def load_state():
    """The newer of the workflow's cached copy and the repo's."""
    copies = [ga.load_json(p, {}) for p in (os.path.join(CACHE, "insiders_state.json"), STATE_FILE)]
    return max(copies, key=lambda s: dt.datetime.fromisoformat(s.get("read_to", "2000-01-01T00:00:00+00:00")))


def save_state(state, path):
    with open(path, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
        f.write("\n")


def fetch(url):
    return ga.http_get(url).decode("utf-8", "replace")


def run(get=fetch, now=None):
    config = {**DEFAULTS, **{k: v for k, v in ga.load_json(CONFIG_FILE, {}).items() if not k.startswith("_")}}
    now = now or dt.datetime.now(dt.timezone.utc)
    if not os.environ.get("SEC_CONTACT_EMAIL", "").strip():
        print("Insider alerts need the SEC_CONTACT_EMAIL secret: the SEC refuses scripts that don't give one")
        return 0
    state = load_state()
    if not state:
        state = {"read_to": now.isoformat(), "seen": {}, "purchases": [], "sent": []}
        print("Started tracking insider purchases")
    state.setdefault("sales", [])
    companies = load_companies(get, now)
    if not companies:
        print("No list of companies, so nothing can be checked this run", file=sys.stderr)
        return 1

    waiting = new_filings(state, get)[:MAX_FILINGS_PER_RUN]
    reasons, new, new_sales, unread = collections.Counter(), [], [], []

    def read(item):
        when, acc, folder, form = item
        if form != "4":
            return item, None  # amendments repeat what's already been reported
        try:
            return item, get(f"{ARCHIVES}{folder}/{acc}.txt")
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                raise  # refused: stop, and try again next run
            return item, e
        except Exception as e:
            return item, e

    # Two at a time, each pausing after a request, stays well under the SEC's
    # limit of 10 a second.
    with ThreadPoolExecutor(2) as pool:
        for (when, acc, folder, form), text in pool.map(read, waiting):
            if isinstance(text, Exception) and now - dt.datetime.fromisoformat(when) < dt.timedelta(hours=6):
                unread.append(when)
                print(f"Couldn't read {acc}, will try again: {text}", file=sys.stderr)
                continue
            state["seen"][acc] = when
            try:
                report = parse_filing(text) if isinstance(text, str) else None
            except ET.ParseError:
                report = None
            if report:
                sold = sale(report, companies, acc, folder, when)
                if sold:
                    new_sales.append(sold)
                drop_old(report, day(when[:10]))
            reason = why_not(report, companies) if report else "amended" if form != "4" else "unreadable"
            reasons[reason or "counted"] += 1
            if not reason:
                new.append(purchase(report, acc, folder, when))

    known = {p["id"] for p in state["purchases"]}
    new = [p for p in new if p["id"] not in known]
    state["purchases"] += [p for p in new if p["value"] >= SMALL]
    known = {s["id"] for s in state["sales"]}
    new_sales = [s for s in new_sales if s["id"] not in known]
    state["sales"] += new_sales
    today = day(max((w[0] for w in waiting), default=state["read_to"])[:10])
    messages = alerts(new, state, companies, config, today) + follow_ups(new_sales, state, companies)
    for message in messages:
        ga.send_telegram(message, channel=config["channel"])

    # Tidy up, and remember how far we've read.
    if waiting:
        state["read_to"] = max(state["read_to"], min(unread) if unread else waiting[-1][0], key=dt.datetime.fromisoformat)
        cutoff = dt.datetime.fromisoformat(state["read_to"]) - KEEP_SEEN
        state["seen"] = {k: v for k, v in state["seen"].items() if dt.datetime.fromisoformat(v) >= cutoff}
        old = (today - dt.timedelta(days=config["group_days"] + 1)).isoformat()
        state["purchases"] = [p for p in state["purchases"] if p["when"][:10] >= old]
        state["sales"] = [s for s in state["sales"] if s["when"][:10] >= old]
        state["sent"] = [s for s in state["sent"] if s["day"] >= old]
        os.makedirs(CACHE, exist_ok=True)
        save_state(state, os.path.join(CACHE, "insiders_state.json"))
        in_repo = ga.load_json(STATE_FILE, {})
        if messages or in_repo.get("read_to", "")[:10] != state["read_to"][:10]:
            save_state(state, STATE_FILE)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write("changed=true\n")
    print(f"Read {sum(reasons.values())} insider filings, sent {len(messages)} alerts"
          + (f" ({', '.join(f'{n} {r}' for r, n in reasons.most_common())})" if reasons else ""))
    return 0


if __name__ == "__main__":
    sys.exit(run())
