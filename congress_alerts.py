"""Congress trade alerts: watch US House members' stock trade reports
(Periodic Transaction Reports) and send Telegram messages.

Data: the House Clerk's free public disclosure files.
  Index:  https://disclosures-clerk.house.gov/public_disc/financial-pdfs/<YEAR>FD.zip
  Report: https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/<YEAR>/<DocID>.pdf

Members file within 45 days of a trade. Reports are PDFs, so the trades listed
in each alert are read from the PDF on a best-effort basis; every alert links
to the original report. Scanned paper reports have no text to read: with an
ANTHROPIC_API_KEY secret, Claude reads them instead (see paper_reader.py).

Optional: list names in congress.json ("watchlist") to only hear about those
members. An empty watchlist means every House member. senate_alerts.py does the
same for the Senate; "chambers" in congress.json turns either one off.
"""

import io
import json
import os
import re
import sys
import zipfile
import datetime as dt
import xml.etree.ElementTree as ET

import guru_alerts as ga
import paper_reader

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "congress.json")
BASE = "https://disclosures-clerk.house.gov/public_disc"
MAX_REPORTS_PER_RUN = 25
MAX_SCANS_PER_RUN = 3  # scanned reports read by Claude; the rest wait a run

# One row of the trades table: the transaction type, its two dates and the
# amount, usually after an asset-type code such as [ST] (stock) or [GS]
# (government bond). Not every row has a ticker (bonds, Treasury bills,
# private funds), so the ticker is read from the asset name instead.
ROW_RE = re.compile(
    r"(?:\[([A-Z]{2})\]\s*"                   # asset type, e.g. [ST]
    r"(?:[^\n]{0,60}?\s)?)?(?<!\S)"
    r"(P|S \(partial\)|S|E)\s+"                # purchase / sale / exchange
    r"(\d{2}/\d{2}/\d{4})\s+(\d{2}/\d{2}/\d{4})\s+"
    r"(\$[\d,]+\s*-\s*\$[\d,]+|Over \$[\d,]+|\$[\d,]+ ?\+?)")
# "(AAPL)" at the end of the asset name; a 9-character "(91282CGJ4)" is a
# bond's CUSIP number, not a ticker.
TICKER_RE = re.compile(r"\s*\(([A-Z][A-Z0-9.\-]{0,6})\)\s*$")
CUSIP_RE = re.compile(r"\s*\((?=[A-Z0-9]*\d)[A-Z0-9]{9}\)\s*$")
# What to call an asset that has no ticker, by its asset-type code.
# https://fd.house.gov/reference/asset-type-codes.aspx
ASSET_KIND = {"GS": "government bond", "CS": "corporate bond",
              "AB": "asset-backed security", "CT": "crypto",
              "HN": "private fund", "OI": "business interest",
              "OL": "business interest", "PS": "private stock",
              "VA": "annuity", "OP": "option", "MF": "fund"}
# Lines that end the previous row or the table header, so a company name
# never reaches back past them: "F S: New", "S O: Trust", "$200?", amounts,
# and comments that wrap onto a line starting in lower case. A single date can
# be part of a bond's name ("Rev 3.00% 12/01/2028"), so only a pair stops it.
NAME_STOP_RE = re.compile(
    r"^\s*[A-Z](?:\s+[A-Z])*\s*:|\$|\d{2}/\d{2}/\d{4}\s+\d{2}/\d{2}/\d{4}|"
    r"Filing ID|^\s*[*a-z]")
# The row's optional ID number and owner (spouse, joint, dependent child).
ROW_PREFIX_RE = re.compile(r"^(?:\d{5,}\s+)?(?:(?:SP|JT|DC)\s+)?")
# Share-class words after the company name: "- Class A Common Stock".
SHARE_CLASS_RE = re.compile(
    r"\s+-\s.*$|\s+(?:Class\s+[A-Z]\s+)?(?:Common|Ordinary|American\s+Depositary|"
    r"Sponsored\s+ADR|ADR|ADS)\b.*$", re.I)
SUFFIX_RE = re.compile(
    r"(?:,|\s)+(?:Inc|Incorporated|Corp|Corporation|Co|Company|Ltd|Limited|PLC|"
    r"N\.?V|S\.?A|L\.?P|AG|SE|Holdings?|Group|and|&)\.?$", re.I)
TYPE_LABEL = {"P": "🟢 Bought", "S": "🔴 Sold", "S (partial)": "🔴 Sold part",
              "E": "🔁 Exchanged"}


def load_index(year, since=None):
    """Return (reports, last_modified). reports is None if unchanged since `since`."""
    data, last_modified = ga.http_get_conditional(
        f"{BASE}/financial-pdfs/{year}FD.zip", since)
    if data is None:
        return None, last_modified
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml_name = next(n for n in z.namelist() if n.lower().endswith(".xml"))
        root = ET.fromstring(z.read(xml_name))
    out = []
    for m in root.iter("Member"):
        get = lambda tag: (m.findtext(tag) or "").strip()
        if get("FilingType") != "P":  # P = Periodic Transaction Report
            continue
        name = " ".join(p for p in (get("Prefix"), get("First"), get("Last"), get("Suffix")) if p)
        out.append({
            "doc_id": get("DocID"),
            "name": name,
            "last": get("Last"),
            "district": get("StateDst"),
            "filed": get("FilingDate"),
            "year": str(year),
        })
    return out, last_modified


def pdf_text(pdf_bytes):
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return ""


def asset_name(before):
    """The asset text just before its "[ST]" code, which can wrap over a few lines."""
    lines = before.split("\n")
    parts = [lines[-1]]
    for line in reversed(lines[-4:-1] if not lines[-1].strip() else lines[-3:-1]):
        if not line.strip() or NAME_STOP_RE.search(line):
            break
        parts.insert(0, line)
    return ROW_PREFIX_RE.sub("", " ".join(p.strip() for p in parts).strip())


def short_company(name):
    """'AT&T Inc.' -> 'AT&T', 'Alphabet Inc. - Class A Common Stock' -> 'Alphabet'."""
    name = SHARE_CLASS_RE.sub("", re.sub(r"\s+", " ", name)).strip()
    if name.lower().startswith("the "):
        name = name[4:]
    while True:
        shorter = SUFFIX_RE.sub("", name).strip(" ,")
        if shorter == name or not shorter:
            break
        name = shorter
    return name if len(name) <= 40 else name[:39].rstrip() + "…"


def parse_trades(text):
    # Some PDFs pad their small-caps labels with NUL characters ("F\0\0 S\0: New").
    text = text.replace("\x00", "")
    trades = []
    for m in ROW_RE.finditer(text):
        asset, kind, tx_date, _notified, amount = m.groups()
        name = asset_name(text[:m.start()])
        tm = TICKER_RE.search(name)
        ticker = tm.group(1) if tm else ""
        name = (TICKER_RE if tm else CUSIP_RE).sub("", name)
        trades.append({"ticker": ticker, "asset": asset or "", "type": kind.strip(),
                       "company": short_company(name) if name else "",
                       "date": tx_date, "amount": re.sub(r"\s+", " ", amount).strip()})
    return trades


def build_message(report, trades, url, scanned=False):
    """`scanned`: the PDF is a scan. If `trades` came with it, Claude read them."""
    lines = [f"🏛 <b>{ga.esc(report['name'])}</b> ({ga.esc(report['district'])}) "
             f"filed a stock trade report", f"Filed {report['filed']}", ""]
    if trades:
        for t in trades[:20]:
            label = TYPE_LABEL.get(t["type"], t["type"])
            company = t.get("company")
            if t["ticker"]:
                name = f" ({ga.esc(company)})" if company and company != t["ticker"] else ""
                what = f"<b>{ga.esc(t['ticker'])}</b>{name}"
            else:
                kind = ASSET_KIND.get(t["asset"])
                what = f"<b>{ga.esc(company or 'an asset')}</b>" + (f" ({kind})" if kind else "")
            lines.append(f"{label} {what} on {t['date']}, {ga.esc(t['amount'])}")
        if len(trades) > 20:
            lines.append(f"…and {len(trades) - 20} more")
        if scanned:
            lines += ["", "📝 Read by AI from a scanned paper filing. Check the "
                          "report for exact details."]
    elif scanned:
        lines.append("This is a scanned paper filing, so the trades couldn't be "
                     "read automatically. Open the report to see them.")
    else:
        lines.append("Trades couldn't be read automatically. Open the report "
                     "to see them.")
    lines += ["", f'<a href="{ga.esc(url)}">Open the report</a>']
    return "\n".join(lines)


def matches_watchlist(report, watchlist):
    if not watchlist:
        return True
    hay = report["name"].lower()
    return any(w.lower() in hay for w in watchlist)


def run():
    config = ga.load_json(CONFIG_FILE, {"watchlist": []})
    if "house" not in config.get("chambers", ["house", "senate"]):
        print("House alerts are turned off in congress.json")
        return 0
    watchlist = [w for w in config.get("watchlist", []) if w.strip()]
    state = ga.load_json(ga.STATE_FILE, {})
    seen = set(state.get("house_ptr", []))
    first_time = "house_ptr" not in state

    today = dt.date.today()
    years = [today.year] + ([today.year - 1] if today.month == 1 else [])
    modified = state.setdefault("house_index_modified", {})
    reports, changed, complete = [], False, True
    for y in years:
        try:
            got, last_modified = load_index(y, None if first_time else modified.get(str(y)))
        except Exception as e:
            print(f"ERROR loading House index {y}: {e}", file=sys.stderr)
            complete = False
            continue
        if got is None:
            complete = False  # unchanged, not downloaded again
            continue
        changed = True
        reports += got
        if last_modified:
            modified[str(y)] = last_modified
    if not changed:
        print("House index unchanged since last check")
        return 0

    new = [r for r in reports if r["doc_id"] and r["doc_id"] not in seen]
    if first_time:
        # Don't flood you with the whole year on the first run.
        print(f"Started tracking House trade reports ({len(new)} existing reports skipped)")
    else:
        new.sort(key=lambda r: dt.datetime.strptime(r["filed"], "%m/%d/%Y")
                 if re.match(r"\d{2}/\d{2}/\d{4}$", r["filed"]) else dt.datetime.min)
        sent = scans = 0
        for r in new:
            if not matches_watchlist(r, watchlist):
                continue
            if sent >= MAX_REPORTS_PER_RUN:
                print("Reached the per-run limit; the rest will be sent next run.")
                new = new[:new.index(r)]
                break
            url = f"{BASE}/ptr-pdfs/{r['year']}/{r['doc_id']}.pdf"
            try:
                pdf = ga.http_get(url)
                text = pdf_text(pdf)
                trades, scanned = parse_trades(text), not text.strip()
            except Exception as e:
                print(f"Could not read {url}: {e}", file=sys.stderr)
                trades, scanned = [], False
            if scanned and paper_reader.enabled():
                if scans >= MAX_SCANS_PER_RUN:
                    print("Read enough scanned reports this run; the rest will be sent next run.")
                    new = new[:new.index(r)]
                    break
                scans += 1
                trades = [dict(t, company=short_company(t["company"]))
                          for t in paper_reader.read_scanned_report(pdf) or []]
            ga.send_telegram(build_message(r, trades, url, scanned))
            sent += 1
        print(f"Sent {sent} House trade alerts")

    seen.update(r["doc_id"] for r in new)
    if complete:
        # Keep only ids still in the index so the file stays small.
        keep = {r["doc_id"] for r in reports}
        seen &= keep
    for y in list(modified):
        if y not in {str(x) for x in years}:
            del modified[y]
    state["house_ptr"] = sorted(seen)
    with open(ga.STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(run())
