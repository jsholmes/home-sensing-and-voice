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
    p.setDefaultTimeout(15000);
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
            json: [
              {
                id: "first",
                name: "Area A",
                report_age: 0,
                age: online ? 0.02 : 2,
                version: 1,
                limit: 10,
                h: Array.from({ length: 300 }, (_, i) => [
                  i / 10,
                  i >= 60 && i < 160 ? 20 : 3,
                  -50,
                ]),
              },
              {
                id: "second",
                name: "Area B",
                age: 999,
                report_age: 999,
                h: [],
                limit: null,
              },
            ],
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
    assert.equal(await p.locator("#rooms button").count(), 2);
    await p.locator("#rooms button").nth(1).click();
    assert(await p.isDisabled("#start"));
    assert.equal(await p.innerText("#selected"), "Trial sensor · Area B");
    await p.locator("#rooms button").first().click();
    const checks = await p.evaluate(() => {
      const [a, offline] = latest;
      const b = {
        ...a,
        id: "second",
        name: "Area B",
        limit: a.limit * 2,
        h: a.h.map(([t, v, r]) => [t, v * 2, r]),
      };
      const same = compare([a, b]);
      const quiet = { ...b, h: b.h.map(([t, v, r]) => [t, 1, r]) };
      const one = compare([a, quiet]);
      const sparse = compare([a, { ...b, h: b.h.slice(0, 2) }]);
      return [
        same.valid,
        same.shared,
        one.only[0],
        one.shared,
        sparse.valid,
        compare([a, offline]).valid,
        el("top").firstElementChild.textContent,
      ];
    });
    assert.deepStrictEqual(checks, [30, 10, 10, 0, 0, 0, "Area A"]);
    await p.click("#hold");
    assert(await p.isDisabled("#start"));
    await p.locator("#seek").press("ArrowLeft");
    assert(await p.evaluate(() => cursor > 0));
    await p.click("#hold");
    await p.check("#tones");
    for (let i = 0; i < 3; i++) {
      await p.locator("nav button").nth(i).click();
      // Drive a synthetic trial synchronously so a busy browser cannot
      // manufacture an outage between the four simulated phase changes.
      const phases = await p.evaluate(() => {
        render(latest);
        el("start").click();
        return [-2, 1, 11, 16.1].map((u) => {
          band = now() - u;
          render(latest);
          return el("phase").textContent;
        });
      });
      assert.deepStrictEqual(phases, [
        "BEFORE",
        "MOVE NOW",
        "AFTER",
        "TRIAL COMPLETE",
      ]);
      assert((await p.innerText("#results")).includes("Area A"));
      assert.equal(await p.innerText("#cue"), "Stronger during movement");
      await p.click("#flag");
      assert((await p.innerText("#results")).includes("Area A"));
      assert.equal(await p.innerText("#cue"), "Mixed activity");
    }
    await p.evaluate(() => {
      render(latest);
      el("start").click();
    });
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
