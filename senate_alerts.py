"""Senate trade alerts: watch US Senators' stock trade reports (Periodic
Transaction Reports) and send Telegram messages.

Data: the Senate's free public disclosure site, eFD.
  Search: https://efdsearch.senate.gov/search/
  Report: https://efdsearch.senate.gov/search/view/ptr/<id>/
  States: https://www.senate.gov/general/contact_information/senators_cfm.xml

eFD asks every visitor to agree to its terms before searching, so each run
loads the home page, agrees, then searches. Senators file within 45 days of a
trade. Reports filed online are HTML tables, so trades are read exactly;
scanned paper filings can't be read and the alert links to them instead.

congress.json's watchlist applies here too. An empty watchlist means every
Senator.
"""

import datetime as dt
import html
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import congress_alerts as ca
import guru_alerts as ga

BASE = "https://efdsearch.senate.gov"
SENATORS_XML = "https://www.senate.gov/general/contact_information/senators_cfm.xml"
USER_AGENT = "Mozilla/5.0 (compatible; GuruTradeAlerts)"
LOOKBACK_DAYS = 30
PAGE_SIZE = 100
MAX_PAGES = 5
MAX_REPORTS_PER_RUN = 25
PTR_REPORT_TYPE = 11  # eFD's code for Periodic Transaction Reports

TYPE_LABEL = {"Purchase": "🟢 Bought", "Sale (Full)": "🔴 Sold", "Sale": "🔴 Sold",
              "Sale (Partial)": "🔴 Sold part", "Exchange": "🔁 Exchanged"}
NAME_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}
# Online reports sometimes leave the Ticker column as "--" and start the asset
# name with it instead: "AAPL - Apple Inc. - Common Stock".
TICKER_IN_NAME_RE = re.compile(r"^([A-Z][A-Z0-9.\-]{0,6}) - (.+)$")
DRIP_RE = re.compile(r"dividend\s+reinvest", re.I)


# ---------------------------------------------------------------- eFD access

class EfdSession:
    """Cookies and the CSRF token eFD needs after agreeing to its terms."""

    def __init__(self):
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies))
        self.opener.addheaders = [("User-Agent", USER_AGENT)]
        self.csrf = None

    def get(self, path, data=None, headers=None):
        req = urllib.request.Request(BASE + path, headers=headers or {},
                                     data=urllib.parse.urlencode(data).encode() if data else None)
        for attempt in range(2):
            try:
                with self.opener.open(req, timeout=20) as resp:
                    return resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code in (429, 502, 503) and attempt == 0:
                    time.sleep(3)
                    continue
                raise

    def agree(self):
        page = self.get("/search/home/")
        m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
        if not m:
            raise RuntimeError("eFD home page has no agreement form (site changed or down)")
        self.get("/search/home/", {"prohibition_agreement": "1", "csrfmiddlewaretoken": m.group(1)},
                 {"Referer": BASE + "/search/home/"})
        self.csrf = next((c.value for c in self.cookies if c.name == "csrftoken"), None)
        if not self.csrf:
            raise RuntimeError("eFD didn't accept the terms agreement")

    def search(self, since):
        """Return (rows, complete) for trade reports filed on or after `since`."""
        rows, complete = [], False
        for page in range(MAX_PAGES):
            body = {
                "start": str(page * PAGE_SIZE), "length": str(PAGE_SIZE),
                "report_types": f"[{PTR_REPORT_TYPE}]", "filer_types": "[]",
                "submitted_start_date": since.strftime("%m/%d/%Y 00:00:00"),
                "submitted_end_date": "", "candidate_state": "", "senator_state": "",
                "office_id": "", "first_name": "", "last_name": "",
                "order[0][column]": "4", "order[0][dir]": "desc",
            }
            text = self.get("/search/report/data/", body,
                            {"Referer": BASE + "/search/", "X-CSRFToken": self.csrf})
            try:
                data = json.loads(text)
            except ValueError:
                raise RuntimeError("eFD search didn't return results (terms not accepted?)")
            rows += data.get("data", [])
            if len(rows) >= int(data.get("recordsFiltered") or 0) or not data.get("data"):
                complete = True
                break
        return rows, complete


# ---------------------------------------------------------------- parsing

def display_name(office):
    """'Tuberville, Tommy (Senator)' -> 'Tommy Tuberville',
    'McConnell, A. Mitchell Jr. (Senator)' -> 'A. Mitchell McConnell Jr.'"""
    office = re.sub(r"\s*\([^)]*\)\s*$", "", office).strip()
    last, _, first = (re.sub(r"\s+", " ", p).strip() for p in office.partition(","))
    words = first.split()
    suffix = []
    while words and words[-1].lower() in NAME_SUFFIXES:
        suffix.insert(0, words.pop())
    return " ".join(words + [last] + suffix) if words else last


def bare_last_name(office):
    """'Justice II,  James Conley (Senator)' -> 'Justice'."""
    words = office.partition(",")[0].split()
    while len(words) > 1 and words[-1].lower() in NAME_SUFFIXES:
        words.pop()
    return " ".join(words)


def parse_search_row(row):
    """One search result -> a report dict, or None if it isn't a Senator's."""
    first, last, office, link_html, filed = (row + [""] * 5)[:5]
    if not office.strip().endswith("(Senator)"):
        return None  # candidates and former Senators
    m = re.search(r'href="(/search/view/(ptr|paper)/([^/"]+)/?)"', link_html)
    if not m:
        return None
    nick = office.partition(",")[2]
    return {
        "id": m.group(3),
        "url": BASE + m.group(1),
        "paper": m.group(2) == "paper",
        "amendment": "amendment" in link_html.lower(),
        "name": display_name(office),
        "last": bare_last_name(office),
        "first": re.sub(r"\s*\([^)]*\)\s*$", "", nick).strip() or first.strip(),
        "legal_first": first.strip(),
        "filed": filed.strip(),
    }


def _cell_text(cell):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell))).strip()


def parse_trades(page):
    """Return (trades, dividend_reinvestments_skipped) from a report page."""
    start, end = page.find("<tbody"), page.find("</tbody>")
    if start < 0 or end < 0:
        return [], 0
    trades, skipped = [], 0
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page[start:end], re.S):
        cells = [_cell_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) < 8:
            continue
        _num, date, owner, ticker, asset, asset_type, kind, amount = cells[:8]
        comment = cells[8] if len(cells) > 8 else ""
        if DRIP_RE.search(comment):
            skipped += 1
            continue
        if ticker in ("", "--"):
            m = TICKER_IN_NAME_RE.match(asset)
            ticker, asset = (m.group(1), m.group(2)) if m else ("", asset)
        trades.append({"date": date, "owner": owner, "ticker": ticker,
                       "company": ca.short_company(asset), "asset_type": asset_type,
                       "type": kind, "amount": amount})
    return trades, skipped


def parse_states(xml_bytes):
    """{last name (lower case): [(first name, state), ...]} from senators_cfm.xml."""
    out = {}
    for m in ET.fromstring(xml_bytes).iter("member"):
        last = (m.findtext("last_name") or "").strip().lower()
        if last:
            out.setdefault(last, []).append(((m.findtext("first_name") or "").strip(),
                                             (m.findtext("state") or "").strip()))
    return out


def state_for(report, states):
    """The Senator's state, or "" if the list doesn't say (or can't tell two apart)."""
    found = states.get(report["last"].lower(), [])
    if len(found) == 1:
        return found[0][1]
    for first, state in found:
        first_word = first.split()[0].lower() if first else ""
        for name in (report["first"], report["legal_first"]):
            if first_word and name and name.split()[0].lower() == first_word:
                return state
    return ""


def load_states():
    try:
        req = urllib.request.Request(SENATORS_XML, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return parse_states(resp.read())
    except Exception as e:
        print(f"Could not load Senators' states: {e}", file=sys.stderr)
        return {}


# ---------------------------------------------------------------- messages

def trade_line(t):
    label = TYPE_LABEL.get(t["type"], t["type"])
    kind = t["asset_type"] if t["asset_type"] not in ("", "--", "Stock") else ""
    if t["ticker"]:
        extra = [x for x in (t["company"] if t["company"] != t["ticker"] else "",
                             kind.lower()) if x]
        what = f"<b>{ga.esc(t['ticker'])}</b>" + (f" ({ga.esc(', '.join(extra))})" if extra else "")
    else:
        what = f"<b>{ga.esc(t['company'] or 'an asset')}</b>" + (f" ({ga.esc(kind.lower())})" if kind else "")
    owner = t["owner"].lower()
    whose = f" ({ga.esc(owner)})" if owner and owner != "self" else ""
    return f"{label} {what} on {t['date']}, {ga.esc(t['amount'])}{whose}"


def build_message(report, state, trades, skipped):
    where = f" ({state})" if state else ""
    what = "an amended stock trade report" if report["amendment"] else "a stock trade report"
    lines = [f"🏛 <b>Sen. {ga.esc(report['name'])}</b>{where} filed {what}",
             f"Filed {report['filed']}", ""]
    if trades:
        lines += [trade_line(t) for t in trades[:20]]
        if len(trades) > 20:
            lines.append(f"…and {len(trades) - 20} more")
        if skipped:
            lines.append(f"Not shown: {skipped} dividend reinvestment{'s' if skipped > 1 else ''}")
    elif report["paper"]:
        lines.append("This is a scanned paper filing, so the trades couldn't be "
                     "read automatically. Open the report to see them.")
    else:
        lines.append("Trades couldn't be read automatically. Open the report to see them.")
    lines += ["", f'<a href="{ga.esc(report["url"])}">Open the report</a>']
    return "\n".join(lines)


# ---------------------------------------------------------------- main loop

def save_state(state):
    with open(ga.STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")


def _filed_key(report):
    try:
        return dt.datetime.strptime(report["filed"], "%m/%d/%Y")
    except ValueError:
        return dt.datetime.min


def run(session=None, today=None):
    config = ga.load_json(ca.CONFIG_FILE, {"watchlist": []})
    if "senate" not in config.get("chambers", ["house", "senate"]):
        print("Senate alerts are turned off in congress.json")
        return 0
    watchlist = [w for w in config.get("watchlist", []) if w.strip()]
    state = ga.load_json(ga.STATE_FILE, {})
    first_time = "senate_ptr" not in state
    seen = set(state.get("senate_ptr", []))

    session = session or EfdSession()
    today = today or dt.date.today()
    session.agree()
    rows, complete = session.search(today - dt.timedelta(days=LOOKBACK_DAYS))
    reports = [r for r in (parse_search_row(row) for row in rows) if r]
    new = sorted((r for r in reports if r["id"] not in seen), key=_filed_key)

    if first_time:
        # Don't flood the channel with the last month on the first run.
        print(f"Started tracking Senate trade reports ({len(new)} existing reports skipped)")
    else:
        sent, states, done = 0, None, []
        for r in new:
            if not ca.matches_watchlist(r, watchlist):
                done.append(r)
                continue
            if sent >= MAX_REPORTS_PER_RUN:
                print("Reached the per-run limit; the rest will be sent next run.")
                break
            trades, skipped = [], 0
            if not r["paper"]:
                try:
                    trades, skipped = parse_trades(session.get(r["url"][len(BASE):]))
                except Exception as e:
                    print(f"Could not read {r['url']}: {e}", file=sys.stderr)
            done.append(r)
            if skipped and not trades:
                print(f"{r['name']}: only dividend reinvestments, not sent")
                continue
            if states is None:
                states = load_states()
            ga.send_telegram(build_message(r, state_for(r, states), trades, skipped))
            sent += 1
        new = done
        print(f"Sent {sent} Senate trade alerts")

    seen.update(r["id"] for r in new)
    if complete:
        # Keep only ids still in the search window so the file stays small.
        seen &= {r["id"] for r in reports}
    state["senate_ptr"] = sorted(seen)
    save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(run())
