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
    await page.goto(url + "#demo");
    assert.equal(page.url(), url);
    await page.getByText(/3 devices · 4 views/).waitFor();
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
    const wide = url + "frame/wide",
      status = url + "status";
    await page.route(wide, (route) => route.fulfill({ status: 204 }));
    await page.waitForFunction(
      () => !document.querySelector("#focus img[src]"),
    );
    assert.equal(
      await page.locator("#focus .screen span").textContent(),
      "Preview unavailable",
    );
    assert.equal(
      await page.locator("#card-wide .state").textContent(),
      "Unknown",
    );
    await page.unroute(wide);
    await ready();
    await page.route(wide, async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        headers: { "X-Preview-Age-Ms": "2001" },
      });
    });
    await page.locator("#focus").getByText("Preview unavailable").waitFor();
    assert.equal(
      await page.locator("#card-wide img[src], #focus img[src]").count(),
      0,
    );
    await page.unroute(wide);
    await ready();

    // Model a missed sub-second outage and a failed lens without real endpoints.
    await page.route(status, async (route) => {
      const json = await (await route.fetch()).json();
      const [a, b, c, d] = json.views;
      Object.assign(a, { state: "offline", reason: "auth_failed" });
      Object.assign(b, { state: "offline", reason: "redirect_blocked" });
      Object.assign(c, { age_ms: 2001 });
      d.pts_status = "discontinuity";
      d.history.push(
        [json.elapsed_s - 0.4, "offline"],
        [json.elapsed_s - 0.2, "online"],
      );
      await route.fulfill({ json });
    });
    await page.getByText("Authentication failed").waitFor();
    await page.getByText("Redirect blocked").waitFor();
    await page.getByText("PTS discontinuity").waitFor();
    assert.equal(
      await page.locator("#grid img[src], #focus img[src]").count(),
      0,
    );
    assert.match(
      await page.locator("#focus .screen span").innerText(),
      /unknown/,
    );
    assert.deepEqual(
      await page
        .locator("#trace-tele")
        .evaluate((canvas) => [
          ...canvas.getContext("2d").getImageData(591, 1, 1, 1).data,
        ]),
      [227, 104, 78, 255],
    );
    await page.unroute(status);
    await ready();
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
    assert.deepEqual(
      report.views.map((v) => v.reconnects),
      [0, 0, 1, 1],
    );
    assert.equal(await page.locator("#reconnects").innerText(), "2");
    // Hold the pause POST across multiple polling intervals. Release a
    // pre-pause status and image while the server still reports online.
    const hold = (path) =>
      new Promise((resolve) => {
        page.route(
          path,
          async (route) => {
            const response = await route.fetch();
            resolve(() => route.fulfill({ response }));
          },
          { times: 1 },
        );
      });
    const delayed = await Promise.all([hold(status), hold(wide)]);
    let release;
    await page.route(url + "control/pause", (route) => {
      release = () => route.continue();
    });
    const post = page.waitForRequest(url + "control/pause");
    await page.click("#pause");
    await post;
    for (const send of delayed) await send();
    await page.waitForTimeout(1000);
    assert.equal(await page.locator("#grid img[src]").count(), 0);
    assert(await page.locator("#pause").isDisabled());
    await release();
    await page.waitForFunction(
      () => document.querySelectorAll(".card .paused").length === 4,
    );
    assert.equal(await page.locator("#grid img[src]").count(), 0);
    await page.click("#pause");
    await ready();
    for (const width of [1080, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      assert(
        await page.evaluate(() => document.body.scrollWidth <= innerWidth),
        "overflow " + width,
      );
      if (width === 390 && process.env.SCREEN_DIR)
        await page.screenshot({ path: process.env.SCREEN_DIR + "/mobile.png" });
    }
    assert(
      await page
        .getByText("No recording by this app")
        .evaluate((el) => parseFloat(getComputedStyle(el).fontSize) >= 11),
    );
    // The media-query change handler moves the button after resize.
    await page.locator("nav #pause").waitFor({ state: "visible", timeout: 2500 });
    assert(await page.locator("nav #pause").isVisible());
    for (const id of ["wide", "tele"]) {
      await page.click("#exercise");
      await page.selectOption("#device", id);
      assert(
        await page
          .locator("#test")
          .evaluate((el) => el.scrollWidth <= el.clientWidth),
      );
      await page.getByText("Run test", { exact: true }).click();
      await page.locator("#card-" + id + " .offline").waitFor();
      assert.equal(await page.locator("#grid img[src]").count(), 3);
      await page.getByText(/Recovery test passed/).waitFor();
      await ready();
    }
    await page.getByLabel("Enlarge C246D telephoto").click();
    assert(
      await page
        .locator("#focus")
        .evaluate((el) => el.scrollWidth <= el.clientWidth),
    );
    assert.match(await page.locator("#details").innerText(), /Retry attempts/);
    const send = await hold(status);
    let requests = 0;
    await page.route(status, (route) => {
      requests++;
      return route.fulfill({ status: 503 });
    });
    await page.waitForTimeout(1000);
    assert.equal(requests, 0, "status requests must be serial");
    await page.getByText(/No connection/).waitFor();
    await send();
    await page.waitForResponse((r) => r.url() === status && r.status() === 503);
    assert.equal(
      await page.locator("img[src], .event, #focus[open], .trace").count(),
      0,
    );
    assert.equal(await page.locator("#clock").innerText(), "—");
    await page.unroute(status);
    await ready();
    await page.click("#events");
    await page.locator("#rows .event").first().waitFor();
    await page.click("#monitor");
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
