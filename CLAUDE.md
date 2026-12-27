# Notes for Claude

## Every update post has a picture

Every update posted to the Guru Trades channel must come with a picture in
the house style described in `announcements/STYLE.md`: a till receipt, up
close, with one very large number. The user dropped the earlier FT-like
newspaper look, so don't bring it back. The bot refuses to post an update
without its `.png`.

For a new post:

- Make `announcements/<yyyy-mm-dd>-<topic>.html` from `template.html`, with
  real numbers from our own data and a source line.
- Render it with `node announcements/render.js <name>` and look at the PNG
  before showing it to the user.
- Write the text in `announcements/<name>.txt`, then run the workflow with
  that path, only after the user has approved the post.
