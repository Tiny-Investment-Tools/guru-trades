"""Temporary: save the past month's insider trades (SEC Form 4), to see what
alerts about them would look like. Reads only. Posts nothing."""
import datetime as dt, gzip, json, os, re, sys, threading, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

EMAIL = os.environ.get("SEC_CONTACT_EMAIL", "").strip()
if not EMAIL:
    sys.exit("SEC_CONTACT_EMAIL isn't set")
FROM, TO, RATE = dt.date(2026, 11, 27), dt.date(2026, 12, 26), 7.0  # the SEC allows 10 a second
lock, slot, stop = threading.Lock(), [0.0], threading.Event()


def get(path):
    for attempt in range(4):
        if stop.is_set():
            return None
        with lock:
            at = max(time.time(), slot[0]); slot[0] = at + 1 / RATE
        time.sleep(max(0, at - time.time()))
        try:
            req = urllib.request.Request("https://www.sec.gov/Archives/" + path, headers={
                "User-Agent": f"insider filings script {EMAIL}", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=40) as r:
                b = r.read()
                return (gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ""
            if e.code in (403, 429):
                print("refused", e.code, path, flush=True); stop.set(); return None
        except Exception:
            pass
        time.sleep(2 * (attempt + 1))
    return None


def val(node, path):
    x = node.find(path)
    if x is None:
        return None
    v = x.find("value")
    return ((v.text if v is not None else x.text) or "").strip()


def parse(text):
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", text, re.S)
    if not m:
        return None
    d = ET.fromstring(m.group(0))
    at = re.search(r"<ACCEPTANCE-DATETIME>(\d{14})", text)
    out = {"accepted": at.group(1) if at else "", "company": val(d, "issuer/issuerName"), "ticker": val(d, "issuer/issuerTradingSymbol"),
           "cik": val(d, "issuer/issuerCik"), "plan": val(d, "aff10b5One"), "owners": [], "trades": []}
    for o in d.findall("reportingOwner"):
        r = o.find("reportingOwnerRelationship")
        g = lambda k: (val(r, k) if r is not None else "") or ""
        out["owners"].append({"name": val(o, "reportingOwnerId/rptOwnerName"), "cik": val(o, "reportingOwnerId/rptOwnerCik"), "director": g("isDirector"), "officer": g("isOfficer"),
                              "ten": g("isTenPercentOwner"), "title": g("officerTitle")})
    for t in d.findall("nonDerivativeTable/nonDerivativeTransaction"):
        out["trades"].append({"security": val(t, "securityTitle"), "date": val(t, "transactionDate"), "code": val(t, "transactionCoding/transactionCode"),
                              "shares": val(t, "transactionAmounts/transactionShares"), "price": val(t, "transactionAmounts/transactionPricePerShare"),
                              "ad": val(t, "transactionAmounts/transactionAcquiredDisposedCode"), "after": val(t, "postTransactionAmounts/sharesOwnedFollowingTransaction"),
                              "direct": val(t, "ownershipNature/directOrIndirectOwnership"), "how": val(t, "ownershipNature/natureOfOwnership")})
    out["notes"] = " ".join((f.text or "").strip() for f in d.findall("footnotes/footnote"))[:1500]
    return out


files, stakes, day = {}, [], FROM
while day <= TO:
    if day.weekday() < 5:
        q = (day.month + 2) // 3
        idx = get(f"edgar/daily-index/{day.year}/QTR{q}/form.{day:%Y%m%d}.idx") or ""
        for line in idx.splitlines():
            p = re.search(r"(edgar/data/\S+\.txt)\s*$", line)
            if p and re.match(r"4(/A)?\s{3,}", line):
                files.setdefault(p.group(1).rsplit("/", 1)[1], (p.group(1), day.isoformat(), line.startswith("4/A")))
            elif p and "13D" in line[:16]:
                stakes.append(line.strip())
        print(day, "filings so far", len(files), flush=True)
    day += dt.timedelta(1)
codes, kept, failed = {}, [], 0


def one(item):
    acc, (path, filed, amended) = item
    text = get(path)
    if not text:
        return None
    try:
        r = parse(text)
    except ET.ParseError:
        return None
    if r:
        r.update(id=acc[:-4], path=path, filed=filed, amended=amended)
    return r


with ThreadPoolExecutor(6) as ex:
    for i, r in enumerate(ex.map(one, files.items()), 1):
        if not r:
            failed += 1
        else:
            for t in r["trades"]:
                codes[t["code"]] = codes.get(t["code"], 0) + 1
            if any(t["code"] in ("P", "S") for t in r["trades"]):
                kept.append(r)
        if i % 1000 == 0:
            print(i, "read,", len(kept), "with open-market trades", flush=True)
os.makedirs("out", exist_ok=True)
json.dump({"from": FROM.isoformat(), "to": TO.isoformat(), "filings": len(files), "failed": failed, "codes": codes, "reports": kept, "stakes": stakes}, open("out/insiders.json", "w"))
print("done", len(files), "filings,", failed, "failed,", len(kept), "kept", codes)
