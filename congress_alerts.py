"""Congress trade alerts: watch US House members' stock trade reports
(Periodic Transaction Reports) and send Telegram messages.

Data: the House Clerk's free public disclosure files.
  Index:  https://disclosures-clerk.house.gov/public_disc/financial-pdfs/<YEAR>FD.zip
  Report: https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/<YEAR>/<DocID>.pdf

Members file within 45 days of a trade. Reports are PDFs, so the trades listed
in each alert are read from the PDF on a best-effort basis; every alert links
to the original report.

Optional: list names in congress.json ("watchlist") to only hear about those
members. An empty watchlist means every House member.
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

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "congress.json")
BASE = "https://disclosures-clerk.house.gov/public_disc"
MAX_REPORTS_PER_RUN = 25

TRADE_RE = re.compile(
    r"\(([A-Z][A-Z0-9.\-]{0,6})\)"            # ticker in brackets
    r"[^\n]{0,40}?\[([A-Z]{2})\]\s*"           # asset type, e.g. [ST]
    r"(?:[^\n]{0,60}?\s)?"
    r"(P|S \(partial\)|S|E)\s+"                # purchase / sale / exchange
    r"(\d{2}/\d{2}/\d{4})\s+(\d{2}/\d{2}/\d{4})\s+"
    r"(\$[\d,]+\s*-\s*\$[\d,]+|Over \$[\d,]+|\$[\d,]+ ?\+?)",
    re.S)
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


def parse_trades(text):
    trades = []
    for m in TRADE_RE.finditer(text):
        ticker, asset, kind, tx_date, _notified, amount = m.groups()
        trades.append({"ticker": ticker, "asset": asset, "type": kind.strip(),
                       "date": tx_date, "amount": re.sub(r"\s+", " ", amount).strip()})
    return trades


def build_message(report, trades, url):
    lines = [f"🏛 <b>{ga.esc(report['name'])}</b> ({ga.esc(report['district'])}) "
             f"filed a stock trade report", f"Filed {report['filed']}", ""]
    if trades:
        for t in trades[:20]:
            label = TYPE_LABEL.get(t["type"], t["type"])
            lines.append(f"{label} <b>{ga.esc(t['ticker'])}</b> on {t['date']}, "
                         f"{ga.esc(t['amount'])}")
        if len(trades) > 20:
            lines.append(f"…and {len(trades) - 20} more")
    else:
        lines.append("Trades couldn't be read automatically (often a scanned "
                     "paper filing). Open the report to see them.")
    lines += ["", f'<a href="{ga.esc(url)}">Open the report</a>']
    return "\n".join(lines)


def matches_watchlist(report, watchlist):
    if not watchlist:
        return True
    hay = report["name"].lower()
    return any(w.lower() in hay for w in watchlist)


def run():
    config = ga.load_json(CONFIG_FILE, {"watchlist": []})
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
        sent = 0
        for r in new:
            if not matches_watchlist(r, watchlist):
                continue
            if sent >= MAX_REPORTS_PER_RUN:
                print("Reached the per-run limit; the rest will be sent next run.")
                new = new[:new.index(r)]
                break
            url = f"{BASE}/ptr-pdfs/{r['year']}/{r['doc_id']}.pdf"
            try:
                trades = parse_trades(pdf_text(ga.http_get(url)))
            except Exception as e:
                print(f"Could not read {url}: {e}", file=sys.stderr)
                trades = []
            ga.send_telegram(build_message(r, trades, url))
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
