# Update pictures

Every update posted to the Guru Trades channel comes with a picture in this
house style: a till receipt, up close. The bot won't post an update without one.

Most people see it on a phone, about as wide as a playing card. So one idea,
few words, and nothing that needs small print. The caption has the details.

## The look

- **The receipt:** white paper, tilted, running off the top and sides, with a
  torn zigzag edge. Printed in IBM Plex Mono: what it is, who did it, a dashed
  line, then one very large number, then one or two details.
- **The number is the picture.** The biggest thing by far, five characters if
  possible: `$4.0M`, `29`, `100%`.
- **The stamp:** blue, at an angle, with the one fact that makes the number
  news, such as "Public the same day".
- **The headline:** Archivo, extra bold, two lines under the torn edge. The
  first half in black, the point in white. Plain and a little cheeky.
- **The background:** one flat colour, red-orange `#ff5a36` unless there's a
  reason to change it (`--back` in the page's own `<style>`).
- **The foot:** "Guru Trades", then the source with its date and "Not financial
  advice."
- **Canvas:** 1080x1080, rendered at 2x.

Never the old newspaper look: no beige paper, serif masthead, columns or
small charts. `house.css` is kept only for the pictures already posted with it.

## What goes on it

- A real number from our own data, never a made-up one. Say where it comes
  from in the comment at the top of the page.
- "Insider" means management to most people, so show a boss's purchase rather
  than a fund's when either would do.
- Names only as they are in the filing, and never a home address.
- Plain words. Say what changed for someone reading the alerts.

## Making one

1. Copy `template.html` to `<yyyy-mm-dd>-<topic>.html` and fill in every
   `[bracketed]` part. Shared styles live in `receipt.css`; put styles for this
   picture only in its own `<style>` block.
2. Run `node announcements/render.js <yyyy-mm-dd>-<topic>` (needs Node and
   Playwright with Chromium). It refuses to save if any words run off the
   canvas, into the footer, or out of their box.
3. Look at the `.png` before posting, also shrunk to phone size: alignment,
   spacing, nothing clipped, nothing too small to read.
4. Write the post's text in `<yyyy-mm-dd>-<topic>.txt` (Telegram HTML, up to
   1,024 visible characters so it fits as the picture's caption).
5. Commit all three, then run the workflow with the `.txt` path.
