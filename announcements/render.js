// Render announcements/<name>.html to <name>.png at 2x for a channel post. A
// page sets its size with <meta name="canvas" content="1080x1080">, or
// 1200x675 (16:9) for X. Without one it's 1200x840.
// Needs Node and Playwright with Chromium.
//   node announcements/render.js 2026-12-17-paper-filings
// Stops without saving if anything spills off the canvas or into the footer.
const path = require("path");
const { chromium } = require("playwright");
let W = 1200, H = 840;
(async () => {
  const name = process.argv[2];
  if (!name) throw new Error("Give the announcement's name, e.g. 2026-12-17-paper-filings");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
  await page.goto("file://" + path.join(__dirname, name + ".html"));
  const canvas = await page.evaluate(() => document.querySelector('meta[name="canvas"]')?.content);
  if (canvas) {
    const m = /^(\d+)x(\d+)$/.exec(canvas);
    if (!m) throw new Error(`Bad canvas size "${canvas}", want e.g. 1200x675`);
    [W, H] = [+m[1], +m[2]];
    await page.setViewportSize({ width: W, height: H });
  }
  await page.evaluate(() => document.fonts.ready);
  const problems = await page.evaluate(([W, H]) => {
    const out = [];
    const foot = document.querySelector(".foot");
    const footTop = foot ? foot.getBoundingClientRect().top : H;
    for (const el of document.body.querySelectorAll("*")) {
      if (el === foot || (foot && foot.contains(el))) continue;
      let r = el.getBoundingClientRect();
      // Something marked data-bleed runs off the edge on purpose, but the
      // words on it still have to fit.
      const bleeds = el.closest("[data-bleed]");
      if (bleeds) {
        if (el.children.length || !el.textContent.trim()) continue;
        const words = document.createRange();
        words.selectNodeContents(el);
        r = words.getBoundingClientRect();
        if (r.left < 0 || r.top < 0) out.push(`"${el.textContent.trim().slice(0, 40)}" runs off the canvas`);
      }
      if (!r.width && !r.height) continue;
      const what = `<${el.tagName.toLowerCase()}> "${(el.textContent || "").trim().slice(0, 40)}"`;
      if (r.right > W + 0.5 || r.bottom > H + 0.5) out.push(`${what} runs off the canvas`);
      else if (r.bottom > footTop + 0.5) out.push(`${what} runs into the footer`);
      const box = el.parentElement.getBoundingClientRect();
      if (!bleeds && el.children.length === 0 && el.textContent.trim()
          && (r.left < box.left - 1 || r.right > box.right + 1)) out.push(`${what} spills out of its box`);
    }
    return out;
  }, [W, H]);
  if (problems.length) {
    await browser.close();
    console.error("Not saved. Fix the layout first:\n  " + problems.join("\n  "));
    process.exit(1);
  }
  await page.screenshot({ path: path.join(__dirname, name + ".png") });
  await browser.close();
  console.log(`Saved announcements/${name}.png`);
})();
