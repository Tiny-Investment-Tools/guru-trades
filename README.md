# Guru trade alerts

**Join the free public channel: [t.me/GuruTradeAlerts](https://t.me/GuruTradeAlerts)**

Posts a Telegram message (to your private chat, a public channel, or both) when a famous investor or a member of the US
House of Representatives buys or sells stocks. Data comes free from the SEC
(13F filings) and the House Clerk (trade reports), and it runs free on GitHub
Actions every 5 minutes.

**Note:** funds file 13F reports once a quarter, up to 45 days after the quarter
ends. Most fund alerts arrive in mid-February, May, August and November.
House members report each trade within 45 days, so those alerts come all year.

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
   - `SEC_CONTACT_EMAIL` (optional): an email the SEC can contact about traffic
4. **Test it.** Go to **Actions → Guru trade alerts → Run workflow**, tick
   "Only send a test message", and run. You should get a ✅ message.
5. **Start tracking.** Run the workflow once more without the tick. It records
   each investor's latest filing; from then on you get a message for every new one.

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

Go to **Actions → Guru trade alerts → Run workflow**, type your message in
"Post this update notice to the public channel", and run. It goes to the
channel only (not your private chat) and skips the usual checks for that run.
The message uses Telegram's HTML: `<b>bold</b>`, `\n` for a new line, and
`&amp;` for an `&`.

## Change who is tracked

Edit `gurus.json`. Each investor needs a name and their SEC "CIK" number,
which you can look up at https://www.sec.gov/edgar/search/.

## Choose which Congress members to follow

Edit `congress.json`. Leave `watchlist` empty to hear about every House member,
or add last names, for example `"watchlist": ["Pelosi", "Khanna"]`.

## Roadmap

- **Next: Senate trades.** Add US Senate members' trade reports alongside the
  House (from the Senate's eFD disclosure site).
