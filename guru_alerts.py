"""Guru trade alerts: watch famous investors' SEC 13F filings and send
Telegram messages when they buy or sell.

Runs on a schedule in GitHub Actions. Uses only the Python standard library.

Environment variables (set as GitHub Actions secrets):
  TELEGRAM_BOT_TOKEN  token from @BotFather
  TELEGRAM_CHAT_ID    your Telegram user id (from @userinfobot), optional
  TELEGRAM_CHANNEL_ID a public channel's @username, optional
  SEC_CONTACT_EMAIL   an email the SEC can contact (they require one)
"""

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
GURUS_FILE = os.path.join(HERE, "gurus.json")
STATE_FILE = os.path.join(HERE, "state.json")

# Ignore tiny position changes so alerts stay meaningful.
MIN_CHANGE_PCT = 10.0
MAX_LINES_PER_SECTION = 15


# ---------------------------------------------------------------- HTTP helpers

def _user_agent():
    email = os.environ.get("SEC_CONTACT_EMAIL", "").strip()
    return f"GuruTradeAlerts personal project {email}".strip()


def http_get(url, retries=3):
    return http_get_conditional(url, None, retries)[0]


def http_get_conditional(url, since, retries=3):
    """GET a URL. If `since` (a Last-Modified value) is given and the file
    hasn't changed, returns (None, since) without downloading it again."""
    headers = {"User-Agent": _user_agent(), "Accept-Encoding": "identity"}
    if since:
        headers["If-Modified-Since"] = since
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                last_modified = resp.headers.get("Last-Modified")
            time.sleep(0.2)  # SEC allows max 10 requests/second
            return data, last_modified
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return None, since
            if e.code in (429, 503) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


DISCLAIMER = "<i>Public filings only. Not financial advice.</i>"
SEND_ERRORS = []


def destinations():
    """Your private chat and/or the public channel, whichever are set."""
    out = []
    for name in ("TELEGRAM_CHAT_ID", "TELEGRAM_CHANNEL_ID"):
        value = os.environ.get(name, "").strip()
        if value:
            out.append((name, value))
    return out


def send_telegram(text, channel=True):
    """Send to every destination, or with channel=False only to your private
    chat, to try something out first. A failure for one destination is recorded
    in SEND_ERRORS and doesn't stop the others (or the run)."""
    text = text.rstrip("\n") + "\n\n" + DISCLAIMER
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    targets = [t for t in destinations() if channel or t[0] != "TELEGRAM_CHANNEL_ID"]
    if not token or not targets:
        print("[no Telegram secrets set, printing instead]\n" + text + "\n")
        return
    for secret_name, chat_id in targets:
        try:
            _send_one(token, chat_id, text)
        except TelegramError as e:
            msg = f"{secret_name}: {e}"
            print("ERROR " + msg, file=sys.stderr)
            SEND_ERRORS.append(msg)


class TelegramError(Exception):
    pass


def _send_one(token, chat_id, text):
    # Telegram messages max out at 4096 characters.
    for chunk in _chunks(text, 4000):
        body = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        _call(token, "sendMessage", body)


def _send_photo(token, chat_id, path, caption=""):
    """Post a picture, with an optional caption in Telegram HTML."""
    boundary = "guru-trades-" + os.urandom(8).hex()
    parts = []
    for name, value in (("chat_id", chat_id), ("caption", caption), ("parse_mode", "HTML")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                     f'{value}\r\n'.encode())
    with open(path, "rb") as f:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; '
                     f'filename="{os.path.basename(path)}"\r\nContent-Type: image/png\r\n\r\n'.encode()
                     + f.read() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    _call(token, "sendPhoto", b"".join(parts),
          {"Content-Type": f"multipart/form-data; boundary={boundary}"})


def _call(token, method, body, headers=None):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        try:
            reason = json.loads(e.read()).get("description", "")
        except Exception:
            reason = ""
        hint = {
            401: "The bot token is wrong. Re-save TELEGRAM_BOT_TOKEN.",
            404: "The bot token is wrong. Re-save TELEGRAM_BOT_TOKEN.",
            403: ("The bot can't post here. For your private chat, press Start in "
                  "your bot. For the channel, make the bot an admin that can post."),
        }.get(e.code, "")
        if "chat not found" in reason.lower():
            hint = ("Telegram doesn't know this chat. TELEGRAM_CHAT_ID should be your "
                    "number from @userinfobot; TELEGRAM_CHANNEL_ID should be the "
                    "channel's @username. Also check the bot was started or added "
                    "as a channel admin.")
        raise TelegramError(f"Telegram error {e.code}: {reason} {hint}".strip())


def _chunks(text, size):
    lines, out, cur = text.split("\n"), [], ""
    for line in lines:
        if len(cur) + len(line) + 1 > size and cur:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        out.append(cur)
    return out


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------- SEC 13F

def latest_13f_filings(cik, count=2):
    """Return the newest original 13F-HR filings, newest first."""
    url = f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
    data = json.loads(http_get(url))
    r = data["filings"]["recent"]
    out = []
    for i, form in enumerate(r["form"]):
        if form == "13F-HR":
            out.append({
                "accession": r["accessionNumber"][i],
                "filed": r["filingDate"][i],
                "period": r["reportDate"][i],
            })
    out.sort(key=lambda f: (f["period"], f["filed"]), reverse=True)
    return out[:count]


def filing_holdings(cik, accession):
    """Download a 13F filing's information table and return holdings."""
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
    index = json.loads(http_get(folder + "/index.json"))
    xml_files = [i["name"] for i in index["directory"]["item"]
                 if i["name"].lower().endswith(".xml")
                 and i["name"].lower() != "primary_doc.xml"]
    if not xml_files:
        raise RuntimeError(f"No information table in {folder}")
    # The info table is the largest XML file in the filing.
    sizes = {i["name"]: int(i.get("size") or 0) for i in index["directory"]["item"]}
    xml_files.sort(key=lambda n: sizes.get(n, 0), reverse=True)
    return parse_info_table(http_get(f"{folder}/{xml_files[0]}"))


def _strip_ns(root):
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def parse_info_table(xml_bytes):
    """Return {key: {"name", "shares", "value"}} keyed by CUSIP (+ put/call)."""
    root = _strip_ns(ET.fromstring(xml_bytes))
    holdings = {}
    for row in root.iter("infoTable"):
        name = (row.findtext("nameOfIssuer") or "").strip()
        cusip = (row.findtext("cusip") or "").strip().upper()
        put_call = (row.findtext("putCall") or "").strip().upper()
        value = float(row.findtext("value") or 0)
        shares = float(row.findtext("shrsOrPrnAmt/sshPrnamt") or 0)
        key = cusip + (f" {put_call}" if put_call else "")
        label = name.title() + (f" ({put_call.lower()} options)" if put_call else "")
        h = holdings.setdefault(key, {"name": label, "shares": 0.0, "value": 0.0})
        h["shares"] += shares
        h["value"] += value
    return holdings


def compare(old, new):
    """Return lists of (name, detail) for new buys, sells, adds and trims."""
    bought, sold, added, trimmed = [], [], [], []
    for key, h in new.items():
        if key not in old:
            bought.append((h["name"], h["value"], f"{_fmt_shares(h['shares'])} shares, {_fmt_money(h['value'])}"))
        else:
            before = old[key]["shares"]
            if before <= 0:
                continue
            pct = (h["shares"] - before) / before * 100
            if pct >= MIN_CHANGE_PCT:
                added.append((h["name"], h["value"], f"+{pct:.0f}% to {_fmt_shares(h['shares'])} shares"))
            elif pct <= -MIN_CHANGE_PCT:
                trimmed.append((h["name"], h["value"], f"{pct:.0f}% to {_fmt_shares(h['shares'])} shares"))
    for key, h in old.items():
        if key not in new:
            sold.append((h["name"], h["value"], f"sold all {_fmt_shares(h['shares'])} shares"))
    # Biggest positions first.
    for lst in (bought, sold, added, trimmed):
        lst.sort(key=lambda x: x[1], reverse=True)
    strip = lambda lst: [(n, d) for n, _, d in lst]
    return strip(bought), strip(sold), strip(added), strip(trimmed)


def _fmt_shares(n):
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return f"{n / div:.1f}{suf}"
    return f"{n:.0f}"


def _fmt_money(v):
    # Since 2023 the SEC requires values in whole dollars.
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"${v / div:.1f}{suf}"
    return f"${v:.0f}"


def build_message(guru, filing, changes):
    bought, sold, added, trimmed = changes
    if not any(changes):
        return None
    link = (f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany"
            f"&CIK={int(guru['cik'])}&type=13F-HR")
    lines = [f"<b>{esc(guru['name'])}</b> filed a new 13F",
             f"Quarter ending {filing['period']}, filed {filing['filed']}", ""]
    for title, items in (("🟢 New buys", bought), ("🔴 Sold out", sold),
                         ("⬆️ Added to", added), ("⬇️ Trimmed", trimmed)):
        if not items:
            continue
        lines.append(f"<b>{title}</b>")
        for name, detail in items[:MAX_LINES_PER_SECTION]:
            lines.append(f"• {esc(name)}: {esc(detail)}")
        if len(items) > MAX_LINES_PER_SECTION:
            lines.append(f"• …and {len(items) - MAX_LINES_PER_SECTION} more")
        lines.append("")
    lines.append(f'<a href="{esc(link)}">See filings on SEC.gov</a>')
    return "\n".join(lines)


# ---------------------------------------------------------------- main loop

def load_json(path, default):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return default


def run():
    gurus = load_json(GURUS_FILE, [])
    state = load_json(STATE_FILE, {})
    seen = state.setdefault("13f", {})
    errors = []

    for guru in gurus:
        cik = str(int(guru["cik"]))
        try:
            filings = latest_13f_filings(cik)
            if not filings:
                continue
            newest = filings[0]
            if seen.get(cik) == newest["accession"]:
                continue  # nothing new
            first_time = cik not in seen
            if len(filings) > 1 and not first_time:
                old = filing_holdings(cik, filings[1]["accession"])
                new = filing_holdings(cik, newest["accession"])
                msg = build_message(guru, newest, compare(old, new))
                if msg:
                    send_telegram(msg)
            seen[cik] = newest["accession"]
            print(f"{guru['name']}: {'started tracking' if first_time else 'new filing'} "
                  f"{newest['accession']} ({newest['period']})")
        except Exception as e:  # keep going for the other gurus
            errors.append(f"{guru['name']}: {e}")
            print(f"ERROR {guru['name']}: {e}", file=sys.stderr)

    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")

    # Errors stay in the run log (not Telegram), so a public channel never
    # sees them and an outage doesn't send a message every 5 minutes.
    if errors and len(errors) == len(gurus):
        return 1
    return 0


def test_message():
    send_telegram("✅ Guru trade alerts are connected. Messages will appear here "
                  "when a tracked investor or member of Congress buys or sells.")
    if SEND_ERRORS:
        raise SystemExit("\n".join(SEND_ERRORS))
    print("Sent to: " + ", ".join(n for n, _ in destinations()))


ANNOUNCEMENT_FILE_RE = re.compile(r"announcements/[\w.-]+\.txt")
CAPTION_LIMIT = 1024  # Telegram's limit for a photo caption, in visible characters


def load_announcement(value):
    """The text and picture of a channel update post. `value` is the path of
    its text in announcements/, such as announcements/2026-12-17-paper-filings.txt.
    Every update post carries a picture: the .png of the same name."""
    value = value.strip()
    if not ANNOUNCEMENT_FILE_RE.fullmatch(value):
        raise SystemExit(
            "Give the path of the announcement's text, such as "
            "announcements/2026-12-17-paper-filings.txt. Every update post needs "
            "a picture: see announcements/STYLE.md.")
    path = os.path.join(HERE, value)
    if not os.path.isfile(path):
        raise SystemExit(f"There is no file {value} in the repo.")
    image = os.path.splitext(path)[0] + ".png"
    if not os.path.isfile(image):
        raise SystemExit(
            f"{os.path.relpath(image, HERE)} is missing. Every update post needs a "
            "picture: see announcements/STYLE.md.")
    with open(path, encoding="utf-8") as f:
        return f.read().strip(), image


def visible_length(text):
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def announce():
    """Post an update to the public channel only: its picture, with the text
    (Telegram HTML) as the caption."""
    text, image = load_announcement(os.environ.get("ANNOUNCEMENT", ""))
    channel = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip()
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not text:
        raise SystemExit("The announcement is empty.")
    if not channel:
        raise SystemExit("Set the TELEGRAM_CHANNEL_ID secret to post announcements.")
    if not token:
        raise SystemExit("Set the TELEGRAM_BOT_TOKEN secret to post announcements.")
    # One post when the text fits as the picture's caption; else picture, then text.
    fits = visible_length(text) <= CAPTION_LIMIT
    try:
        _send_photo(token, channel, image, text if fits else "")
        if not fits:
            _send_one(token, channel, text)
    except TelegramError as e:
        raise SystemExit(f"TELEGRAM_CHANNEL_ID: {e}")
    print(f"Posted the announcement and {os.path.basename(image)} to {channel}")


if __name__ == "__main__":
    if "--test" in sys.argv:
        test_message()
    elif "--announce" in sys.argv:
        announce()
    else:
        sys.exit(run())
