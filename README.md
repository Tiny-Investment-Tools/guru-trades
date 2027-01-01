# Guru trade alerts

**Join the free public channel: [t.me/GuruTradeAlerts](https://t.me/GuruTradeAlerts)**

Posts a Telegram message (to your private chat, a public channel, or both) when a famous investor or a member of the US
Congress (House or Senate) buys or sells stocks, or when a company's insiders buy
its shares. Data comes free from the SEC
(13F filings), the House Clerk and the Senate's eFD site (trade reports), and
it runs free on GitHub Actions every 5 minutes.

**Note:** funds file 13F reports once a quarter, up to 45 days after the quarter
ends. Most fund alerts arrive in mid-February, May, August and November.
Members of Congress report each trade within 45 days, so those alerts come all year.
Senate alerts skip dividend reinvestments, which are automatic rather than a
decision to buy.

## Setup (one time)

1. **Create the bot.** In Telegram, message @BotFather, send `/newbot`, and
   follow the steps. Copy the token it gives you. Open your new bot and press
   **Start**.
2. **Find your chat ID.** Message @userinfobot in Telegram. It replies with
   your `Id` (a number).
3. **Save three secrets in GitHub.** In this repo go to
   **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `TELEGRAM_BOT_TOKEN`: the token from step 1
   - `TELEGRAM_CHAT_ID`: the number from step 2
   - `SEC_CONTACT_EMAIL`: an email the SEC can contact about traffic. The SEC
     refuses scripts without one, so the fund and insider alerts need it.
4. **Test it.** Go to **Actions → Guru trade alerts → Run workflow**, tick
   "Only send a test message", and run. You should get a ✅ message.
5. **Start tracking.** Run the workflow once more without the tick. It records
   each investor's latest filing; from then on you get a message for every new one.

## Insider purchases

Company insiders (executives, directors and owners of more than 10%) must tell
the SEC about a trade within two business days, with its date, price and number
of shares. That's far sooner than Congress (up to 45 days) or the funds' 13F
filings (up to 45 days after the quarter ends).

`insider_alerts.py` reads each new Form 4, about 600 a day, and sends an alert when:

- 🐋 one investor buys $10 million or more,
- 👔 a chief executive, finance chief, chairman or president buys $250,000 or more, or
- 👥 three or more insiders of one company buy within ten days, $250,000 or more together.

In December 2026 that would have been about two alerts a business day. It leaves
out share awards, purchases planned in advance, share offerings, purchases
reported more than a week late, funds and companies worth under $300 million. A smaller top-up by the same person within
ten days isn't sent again.

If other insiders of the same company sold within three days of the purchase,
and their sales come to at least half of it, the alert says so (⚖️). When the
sale is only reported after the alert, a follow-up is sent. Sales planned in
advance, and sales under $250,000, are left out. Sales alone never make an alert.

The amounts are in `insiders.json`. `"channel": true` there posts these alerts
to the public channel as well as your private chat. Set it to `false` to send
them **only to your private chat**.

It needs the `SEC_CONTACT_EMAIL` secret, because the SEC refuses scripts that
don't give an email. Company sizes come from the
[stock calculators' data](https://tinyinvestmenttools.xyz/calculators/companies.json).
A purchase isn't advice: insiders buy for many reasons, and are often wrong.

## Read scanned paper filings (optional)

Some House members still file on paper: a handwritten or typed form, scanned
to a PDF with no text in it. Without help, those alerts only link to the
report. Add an Anthropic API key and Claude reads the scan instead, so the
alert lists the trades like any other, with a note that AI read them.

1. Create an API key at https://platform.claude.com (Settings → API keys) and
   add a payment method.
2. Add it as a repository secret named `ANTHROPIC_API_KEY`.

About 1 in 8 House reports is a scan (68 in 2026). Each costs roughly 5 to 15
cents to read, so expect about $1 a month. Up to 3 scans are read per run; any
others wait for the next run. Reports over 100 pages aren't read.

## Post to a public channel

1. In Telegram, create a **New Channel**, make it **Public**, and pick a link
   such as `t.me/your_channel`.
2. In the channel, open **Administrators → Add Admin**, search for your bot,
   and allow it to **post messages**.
3. Add a secret `TELEGRAM_CHANNEL_ID` with the channel's username, including
   the `@` (for example `@your_channel`).
4. Run the test again. The ✅ message goes to your private chat and the channel.

Remove `TELEGRAM_CHAT_ID` if you only want the channel. Every alert ends with a
short "Not financial advice" line.

## Post an update notice

Every update posted to the channel comes with a picture in the house style
(see `announcements/STYLE.md`). The bot won't post one without it.

1. Make the picture: copy `announcements/template.html` to
   `announcements/<yyyy-mm-dd>-<topic>.html`, fill it in and run
   `node announcements/render.js <yyyy-mm-dd>-<topic>` (needs Node and
   Playwright with Chromium). That saves the `.png` next to it.
2. Write the text in `announcements/<yyyy-mm-dd>-<topic>.txt`, in Telegram
   HTML (`<b>bold</b>`, `&amp;` for an `&`) with real line breaks.
3. Commit all three, go to **Actions → Guru trade alerts → Run workflow**,
   put the `.txt` path in the update box and run. It goes to the channel only
   (not your private chat) and skips the usual checks for that run.

The picture is posted with the text as its caption. If the text is over
Telegram's 1,024-character caption limit, the text follows as a second
message.

## Change who is tracked

Edit `gurus.json`. Each investor needs a name and their SEC "CIK" number,
which you can look up at https://www.sec.gov/edgar/search/.

## Choose which Congress members to follow

Edit `congress.json`. Leave `watchlist` empty to hear about every member of
the House and Senate, or add last names, for example
`"watchlist": ["Pelosi", "Khanna", "Tuberville"]`. To follow only one chamber,
set `"chambers": ["house"]` or `"chambers": ["senate"]`.

To search the Senate's site, the script ticks its "I understand the
prohibitions" box for you each run, the same box you'd tick at
https://efdsearch.senate.gov. The prohibitions are federal law (the Ethics in
Government Act): you may not use the reports for any unlawful purpose, for a
commercial purpose (news media sharing them with the public is allowed), to
set anyone's credit rating, or to ask for money for political, charitable or
other causes. Breaking them can bring a fine of up to $10,000. Read them on
the site before you run your own copy.
