// Render announcements/<name>.html to <name>.png (1200x780 at 2x) for a
// channel post. Needs Node and Playwright with Chromium.
//   node announcements/render.js 2026-12-17-paper-filings
const path = require("path");
const { chromium } = require("playwright");
(async () => {
  const name = process.argv[2];
  if (!name) throw new Error("Give the announcement's name, e.g. 2026-12-17-paper-filings");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1200, height: 780 }, deviceScaleFactor: 2 });
  await page.goto("file://" + path.join(__dirname, name + ".html"));
  await page.screenshot({ path: path.join(__dirname, name + ".png") });
  await browser.close();
  console.log(`Saved announcements/${name}.png`);
})();
