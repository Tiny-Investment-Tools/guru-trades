"""Read the trades in a scanned paper House trade report with Claude.

Some members still file their Periodic Transaction Report on paper: a printed
form filled in by hand or typewriter, scanned to a PDF with no text in it.
pypdf can't read those, so Claude reads the page images instead and returns
the trades in the same shape congress_alerts.parse_trades() gives.

Needs the ANTHROPIC_API_KEY secret. Without it, or if anything goes wrong,
read_scanned_report() returns None and the alert just links to the report.
Cost: roughly 5 to 15 cents for a typical one or two page filing.
"""

import base64
import json
import os
import sys

MODEL = "claude-opus-5-5"
MAX_PAGES = 100           # a longer scan is skipped rather than read
MAX_OUTPUT_TOKENS = 64000
TIMEOUT_SECONDS = 240

# The form's amount columns A-K, written the way electronic reports write them.
AMOUNTS = ["$1,001 - $15,000", "$15,001 - $50,000", "$50,001 - $100,000",
           "$100,001 - $250,000", "$250,001 - $500,000", "$500,001 - $1,000,000",
           "$1,000,001 - $5,000,000", "$5,000,001 - $25,000,000",
           "$25,000,001 - $50,000,000", "Over $50,000,000",
           "Spouse/DC Over $1,000,000"]
# What the asset is, and the House asset-type code congress_alerts uses for it.
KINDS = {"stock": "ST", "option": "OP", "government bond": "GS",
         "corporate bond": "CS", "fund": "MF", "crypto": "CT", "other": "OT"}

PROMPT = f"""This PDF is a scanned US House of Representatives Periodic Transaction \
Report: the paper form a member of Congress files to report stock and other \
trades. It may be handwritten or typed, and may have extra pages such as a \
cover letter or a brokerage statement.

List every transaction the member reports. For each one:
- company: the asset's name as written (the company, fund or bond), without \
share-class words like "Common Stock".
- ticker: the stock ticker if the form gives one, or if the asset is a well \
known US-listed company whose ticker you are sure of. Otherwise "".
- kind: what the asset is.
- type: P for a purchase, S for a sale, "S (partial)" for a partial sale, E \
for an exchange (the ticked box under "Type of transaction").
- date: the transaction date as MM/DD/YYYY ("" if you can't read it).
- amount: the amount column that is ticked or marked with an X. Columns A to \
K are, in order: {"; ".join(f"{chr(65 + i)} = {a}" for i, a in enumerate(AMOUNTS))}. \
Use "" if no column is marked or you can't tell which.

Skip the printed example row ("Example Mega Corp Common Stock") and any row \
that is blank or crossed out. If a value is too unclear to read, use "" rather \
than guessing. If the document reports no transactions, return an empty list."""

SCHEMA = {
    "type": "object",
    "properties": {
        "trades": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "company": {"type": "string"},
                    "ticker": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "type": {"type": "string", "enum": ["P", "S", "S (partial)", "E"]},
                    "date": {"type": "string"},
                    "amount": {"type": "string", "enum": AMOUNTS + [""]},
                },
                "required": ["company", "ticker", "kind", "type", "date", "amount"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["trades"],
    "additionalProperties": False,
}


def enabled():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def page_count(pdf_bytes):
    try:
        from pypdf import PdfReader
        import io
        return len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        return 0


def ask_claude(pdf_bytes, client=None):
    """Send the PDF to Claude; return its JSON answer as a dict, or None."""
    if client is None:
        import anthropic
        client = anthropic.Anthropic(timeout=TIMEOUT_SECONDS, max_retries=1)
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=MAX_OUTPUT_TOKENS,
        # Reading handwriting and ticked boxes rewards care over speed.
        output_config={"effort": "high",
                       "format": {"type": "json_schema", "schema": SCHEMA}},
        # If Claude declines (a false positive is possible on any request),
        # the API retries on the model Anthropic recommends instead.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
            {"type": "text", "text": PROMPT},
        ]}],
    ) as stream:
        message = stream.get_final_message()
    if message.stop_reason != "end_turn":
        print(f"Claude stopped with {message.stop_reason} "
              f"(request {getattr(message, '_request_id', '?')})", file=sys.stderr)
        return None
    text = next((b.text for b in message.content if b.type == "text"), "")
    return json.loads(text)


def to_trades(answer):
    """Claude's answer -> trade dicts like congress_alerts.parse_trades()."""
    trades = []
    for t in answer.get("trades", []):
        company = " ".join(t.get("company", "").split())
        ticker = t.get("ticker", "").strip().upper().lstrip("$")
        if not company and not ticker:
            continue
        trades.append({"ticker": ticker, "company": company,
                       "asset": KINDS.get(t.get("kind"), "OT"),
                       "type": t.get("type", "P"),
                       "date": t.get("date", "").strip() or "an unreadable date",
                       "amount": t.get("amount") or "amount unreadable"})
    return trades


def read_scanned_report(pdf_bytes, client=None):
    """Trades read from a scanned report, or None if they couldn't be read."""
    if client is None and not enabled():
        return None
    pages = page_count(pdf_bytes)
    if pages > MAX_PAGES:
        print(f"Scanned report has {pages} pages; not reading it", file=sys.stderr)
        return None
    try:
        answer = ask_claude(pdf_bytes, client)
    except Exception as e:
        print(f"Claude couldn't read the scanned report: {e}", file=sys.stderr)
        return None
    trades = to_trades(answer) if answer else []
    return trades or None
