// Optional end-to-end check. Run from the project root with Playwright installed.
const { chromium } = require("playwright");
const { spawn } = require("node:child_process");
const assert = require("node:assert/strict");
const { once } = require("node:events");

async function run() {
  const child = spawn(
    ".venv/bin/python",
    ["-m", "apps.sensing.cameras", "--port", "0"],
    { stdio: ["ignore", "pipe", "inherit"] },
  );
  let browser;
  try {
    const [first] = await Promise.race([
      once(child.stdout, "data"),
      once(child, "exit").then(() => {
        throw Error("Server did not start");
      }),
    ]);
    const url = String(first).trim().split(" ").pop();
    assert.match(url, /^http:\/\/127\.0\.0\.1:\d+\/$/);
    browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH || undefined,
    });
    const page = await browser.newPage({
      viewport: { width: 1440, height: 960 },
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (route) => {
      if (route.request().url().startsWith(url)) return route.continue();
      errors.push("unexpected external request");
      return route.abort();
    });
    await page.goto(url);
    const ready = () =>
      page.waitForFunction(
        () =>
          [...document.querySelectorAll("#grid img")].filter(
            (i) => i.naturalWidth === 960,
          ).length === 4,
      );
    await ready();
    await page.waitForFunction(() =>
      [...document.querySelectorAll(".metrics")].every(
        (m) => !m.textContent.includes("—"),
      ),
    );
    if (process.env.SCREEN_DIR)
      await page.screenshot({
        path: process.env.SCREEN_DIR + "/desktop.png",
        fullPage: true,
      });
    await page.getByLabel("Enlarge C246D wide").click();
    await page.waitForFunction(
      () => document.querySelector("#focus img")?.naturalWidth > 0,
    );
    await page.keyboard.press("Escape");
    await page.click("#exercise");
    await page.selectOption("#device", "c246d");
    await page.getByText("Run test", { exact: true }).click();
    await page.waitForFunction(
      () => document.querySelectorAll(".card .offline").length === 2,
    );
    assert.equal(await page.locator("#grid img[src]").count(), 2);
    await page.getByText(/Recovery test passed/).waitFor();
    await ready();
    await page.click("#all");
    assert.equal(await page.locator("#rows .event .offline").count(), 2);
    await page.click("#monitor");
    const download = page.waitForEvent("download");
    await page.click("#export");
    const report = JSON.parse(
      require("node:fs").readFileSync(await (await download).path()),
    );
    assert.equal(report.recovery_test.status, "passed");
    assert.deepEqual(
      report.views.map((v) => v.outages),
      [0, 0, 1, 1],
    );
    await page.click("#pause");
    await page.waitForFunction(
      () => document.querySelectorAll(".card .paused").length === 4,
    );
    assert.equal(await page.locator("#grid img[src]").count(), 0);
    await page.click("#pause");
    await ready();
    for (const width of [320, 390, 768, 1080]) {
      await page.setViewportSize({ width, height: 844 });
      assert(
        await page.evaluate(() => document.body.scrollWidth <= innerWidth),
        "overflow " + width,
      );
      if (width === 390 && process.env.SCREEN_DIR)
        await page.screenshot({ path: process.env.SCREEN_DIR + "/mobile.png" });
    }
    child.kill("SIGINT");
    await page.getByText(/No connection/).waitFor();
    assert.equal(await page.locator("#grid img[src]").count(), 0);
    assert.deepEqual(errors, []);
    console.log("Browser checks passed");
  } finally {
    if (child.exitCode === null && !child.killed) child.kill("SIGINT");
    await browser?.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
