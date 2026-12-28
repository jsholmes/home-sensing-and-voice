// Usage: node apps/sensing/behavior/browser.cjs /path/to/standalone.html
// Optional: CHROMIUM_PATH, SCREEN_DIR. Expectations come from the embedded data.
const { chromium } = require("../cameras/node_modules/playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

async function check(browser, url, size, touch) {
  const context = await browser.newContext({ viewport: size, hasTouch: touch, isMobile: touch });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("request", (r) => r.url() !== url && errors.push("request " + r.url()));
  await page.goto(url);
  const shot = (name) =>
    process.env.SCREEN_DIR &&
    page.screenshot({ path: path.join(process.env.SCREEN_DIR, name + ".png"), fullPage: true });
  const data = JSON.parse(await page.locator("#data").textContent());
  const { rows, step } = data;
  const lastRow = rows[rows.length - 1];
  const scrub = page.getByRole("slider", { name: "Replay time" });
  const now = async () => Number(await scrub.getAttribute("aria-valuenow"));
  const estimates = () =>
    page.locator('[data-track="sleep"] .lane, [data-track="feed"] .lane').evaluateAll((n) => n.map((e) => e.innerHTML));
  const before = await estimates();

  const notice = await page.locator(".notice").innerText();
  assert.match(notice, /Provisional[\s\S]*observational only[\s\S]*supervision[\s\S]*feeding guidance/);
  if (process.argv[3] === "learned") {
    assert.match(notice, /learned from synthetic textiles/);
    assert.match(await page.locator(".guide").innerText(), /20 seconds late.*quiet wakefulness.*misses/);
    assert.equal(await now(), 260);
    assert.equal(rows.length, 64);
    for (const [t, sleep, method] of [
      [90, "Asleep", "Unknown"], [380, "Awake", "Bottle"], [480, "Awake", "Uncertain"],
      [550, "Asleep", "Unknown"], [590, "Unknown", "Unknown"], [260, "Asleep", "Breast"],
    ]) {
      const jump = page.locator(`button[data-at="${t}"]`);
      await (touch ? jump.tap() : jump.click());
      assert.equal(await now(), t);
      assert.equal(await jump.getAttribute("aria-current"), "time");
      assert.equal(await page.locator("#state dd").nth(0).innerText(), sleep);
      assert.equal(await page.locator("#state dd").nth(2).innerText(), method);
    }
    assert.equal(await page.locator("#state dd").nth(1).innerText(), "Apparent feed");
  } else {
    assert.match(notice, /simulated geometry/);
    assert.equal(await page.locator(".landmarks").count(), 0);
  }
  assert.equal(await page.locator("tbody tr").count(), rows.length);
  assert.equal(await page.locator("#intervals > li").count(), Math.max(1, data.intervals.length));
  await shot(touch ? "mobile" : "desktop");

  // Every unknown sleep or feed run is striped.
  for (const key of ["sleep", "feed"]) {
    const gaps = rows.filter((r, i) => r[key] === "unknown" && (!i || rows[i - 1][key] !== "unknown" || rows[i - 1].t + step !== r.t));
    const lane = page.locator(`[data-track="${key}"] .seg.gap`);
    assert.equal(await lane.count(), gaps.length);
    if (gaps.length)
      assert.match(await lane.first().evaluate((e) => getComputedStyle(e).backgroundImage), /repeating-linear-gradient/);
  }

  await scrub.focus();
  await page.keyboard.press("Home");
  assert.equal(await now(), rows[0].t);
  assert(await page.locator("#prev").isDisabled());
  await page.keyboard.press("ArrowRight");
  assert.equal(await now(), rows[1].t);
  await page.keyboard.press("End");
  assert.equal(await now(), lastRow.t);
  assert(await page.locator("#next").isDisabled());

  // Pointer selection, the track readout and the inspector agree.
  await scrub.scrollIntoViewIfNeeded();
  const box = await scrub.boundingBox();
  const position = { x: box.width * 0.5, y: 60 };
  await (touch ? scrub.tap({ position }) : scrub.click({ position }));
  const middle = await now();
  assert(middle > rows[0].t && middle < lastRow.t);
  const row = rows.find((r) => r.t === middle);
  assert.equal(await page.locator("#state dd").first().innerText(), await page.locator('[data-track="sleep"] .name b').innerText());
  assert.equal((await page.locator("#state dd").first().innerText()).toLowerCase(), row.sleep);
  if (!touch) {
    await page.mouse.move(box.x + box.width * 0.25, box.y + 60);
    assert(await page.locator("#ghost").isVisible());
    assert.equal(await now(), middle, "hover must not change the selection");
  }

  // Linked evidence marks exactly the rows containing the chosen reason.
  const reasoned = rows.findIndex((r) => r.reasons.length);
  if (reasoned >= 0) {
    await scrub.focus();
    await page.keyboard.press("Home");
    for (let i = 0; i < reasoned; i++) await page.keyboard.press("ArrowRight");
    const reason = rows[reasoned].reasons[0];
    const button = page.locator("#reasons button").first();
    await button.click();
    assert.equal(await button.getAttribute("aria-pressed"), "true");
    const runs = rows.filter((r, i) => r.reasons.includes(reason) && !(i && rows[i - 1].reasons.includes(reason) && rows[i - 1].t + step === r.t));
    assert.equal(await page.locator('[data-track="linked"] .seg').count(), runs.length);
  }

  // Corrections validate, stay separate, can be removed and vanish on reload.
  await page.selectOption("#axis", "feed");
  await page.selectOption("#reading", "none");
  await page.selectOption("#from", String(rows[4].t));
  await page.selectOption("#to", String(rows[1].t + step));
  await page.click("#add");
  assert.match(await page.locator("#message").innerText(), /after the start/);
  await page.selectOption("#to", String(rows[12].t + step));
  await page.click("#add");
  assert.equal(await page.locator("#corrections li").count(), 1);
  assert.equal(await page.locator(".review-mark").count(), 1);
  await page.click("#add");
  assert.match(await page.locator("#message").innerText(), /overlaps/);
  assert.equal(await page.locator("#corrections li").count(), 1);
  await shot(touch ? "mobile-reviewed" : "desktop-reviewed");
  await page.getByRole("button", { name: /^Remove Feeding/ }).click();
  assert.equal(await page.locator("#corrections li, .review-mark").count(), 0);
  await page.click("#add");
  // Segment markup carries label visibility, so compare at an unchanged width.
  assert.deepEqual(await estimates(), before);

  await page.locator("summary").click();
  for (const width of touch ? [size.width, 320, 768] : [size.width, 1101, 1024, 721]) {
    await page.setViewportSize({ width, height: size.height });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), "overflow " + width);
    const small = await page.locator("button:visible").evaluateAll((n) => n.filter((e) => e.getBoundingClientRect().height < 43.5).map((e) => e.textContent));
    assert.deepEqual(small, [], "small touch targets at " + width);
  }
  assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie, location.search + location.hash]), [0, 0, "", ""]);
  await page.reload();
  assert.equal(await page.locator("#corrections li").count(), 0);
  assert.deepEqual(errors, []);
  await context.close();
}

(async () => {
  if (!process.argv[2]) throw Error("Pass the path to the standalone HTML");
  const url = pathToFileURL(path.resolve(process.argv[2])).href;
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    await check(browser, url, { width: 1440, height: 960 }, false);
    await check(browser, url, { width: 390, height: 844 }, true);
    console.log("Behavior timeline browser checks passed");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
