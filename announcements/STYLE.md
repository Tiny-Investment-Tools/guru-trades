# Update pictures

Every update posted to the Guru Trades channel comes with a picture in this
house style: a financial newspaper's front page, like the FT's, but plainly
our own. The bot won't post an update without one.

## The look

- **Paper:** warm beige newsprint, `#f4e8d8`. Never the FT's salmon pink.
- **Ink:** near-black `#1e1a16` for text, warm grey `#5d544a` for secondary text.
- **Accent:** teal `#1f6c75` for the kicker, the key bar and highlights.
  Stone `#b8ab9b` is for "before" or secondary bars. Never claret or FT blue.
- **Type:** a serif for the masthead, headline and deck (Bitstream Charter,
  then Charter or Georgia); Inter for labels, charts and the footer. Never the
  FT's own fonts (Financier, Metric) or anything made to look like them.
- **Masthead:** "Guru Trades" in bold serif, then a short italic edition name
  that fits the story ("Paper edition" for paper filings), a double rule
  under it, and the date and "Price: free" on the right. No FT logo, wordmark
  or "FT" lettering anywhere.
- **Canvas:** 1200×840, rendered at 2x by `render.js`. Pictures for X are
  16:9 so X doesn't crop them: add `<meta name="canvas" content="1200x675">`
  and set the body height to 675px.

## What goes on it

Top to bottom: masthead, kicker ("SECTION · UPDATE"), headline, a one- or
two-sentence deck, a rule, then one or two columns of evidence, and the
footer with the channel link and "Public filings only. Not financial advice."

The evidence is what makes it a picture worth posting rather than a headline
on beige:

- At least one real number from our own data, with a source line saying
  where it comes from and over what dates. No made-up figures.
- A simple chart (bars from `house.css`) or a small diagram of the thing that
  changed, like the paper-form sketch in `2026-12-17-paper-filings.html`.
- Plain words. Say what changed for someone reading the alerts.

## Making one

1. Copy `template.html` to `<yyyy-mm-dd>-<topic>.html` and fill in every
   `[bracketed]` part. Styles shared by all pictures live in `house.css`;
   put styles for this picture only in its own `<style>` block.
2. Run `node announcements/render.js <yyyy-mm-dd>-<topic>` (needs Node and
   Playwright with Chromium). It refuses to save if anything runs off the
   canvas, into the footer, or out of its box.
3. Look at the `.png` before posting: alignment, spacing, nothing clipped.
4. Write the post's text in `<yyyy-mm-dd>-<topic>.txt` (Telegram HTML, up to
   1,024 visible characters so it fits as the picture's caption).
5. Commit all three, then run the workflow with the `.txt` path.
