const { chromium } = require("../cameras/node_modules/playwright");
const assert = require("assert"),
  fs = require("fs");
(async () => {
  let b = await chromium.launch(
    process.env.CHROMIUM_PATH
      ? { executablePath: process.env.CHROMIUM_PATH }
      : { channel: "chrome" },
  );
  try {
    let p = await b.newPage();
    p.setDefaultTimeout(3000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    let online = true;
    await p.route("**/*", (r) =>
      r.request().url().endsWith("/")
        ? r.fulfill({
            body: fs.readFileSync(__dirname + "/watch.html"),
            contentType: "text/html",
          })
        : r.fulfill({
            json: {
              age: online ? 0.02 : 2,
              version: 1,
              limit: 10,
              h: Array.from({ length: 300 }, (_, i) => [
                i / 10,
                i >= 60 && i < 160 ? 20 : 3,
                -50,
              ]),
            },
          }),
    );
    await p.goto("http://localhost:50271/");
    await p.waitForFunction(() => !el("start").disabled);
    for (let width of [320, 390, 1280]) {
      await p.setViewportSize({ width, height: 800 });
      assert(
        await p.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      );
    }
    await p.check("#tones");
    for (let i = 0; i < 3; i++) {
      await p.locator("nav button").nth(i).click();
      await p.click("#start");
      for (let [u, expected] of [
        [-2, "BEFORE"],
        [1, "MOVE NOW"],
        [11, "AFTER"],
        [16.1, "TRIAL COMPLETE"],
      ]) {
        await p.evaluate((u) => {
          band = now() - u;
        }, u);
        await p.waitForFunction((v) => el("phase").textContent === v, expected);
      }
      assert.equal(await p.innerText("#cue"), "Stronger during movement");
      await p.click("#flag");
      assert.equal(await p.innerText("#cue"), "Mixed activity");
    }
    await p.click("#start");
    online = false;
    await p.waitForFunction(
      () => el("cue").textContent === "Signal interrupted",
    );
    assert(await p.isDisabled("#start"));
    assert.deepStrictEqual(errors, []);
    console.log("PASS");
  } finally {
    await b.close();
  }
})();
