// Requires local Playwright and the same OS user for the Python server and browser.
const { strict: assert } = require("node:assert");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const path = require("node:path");
const { chromium } = require("playwright");

async function run() {
  const fixture = spawn(process.env.PYTHON || "python3.12", ["-B", "console_fixture.py"], {
    cwd: __dirname,
    stdio: ["pipe", "pipe", "inherit"],
  });
  let browser;
  try {
    const base = await Promise.race([
      once(fixture.stdout, "data").then(([s]) => String(s).trim()),
      once(fixture, "exit").then(() => {
        throw Error("Fixture exited");
      }),
    ]);
    assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
    browser = await chromium.launch({
      headless: true,
      executablePath: process.env.CONSOLE_CHROMIUM || undefined,
    });
    for (const width of [1440, 390, 1152, 768, 320]) {
      const page = await browser.newPage({ viewport: { width, height: width > 1000 ? 950 : 844 } });
      page.setDefaultTimeout(9000);
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      page.on("console", (msg) => {
        if (msg.type() === "error") errors.push(msg.text());
      });
      page.on("dialog", async (d) => {
        errors.push(d.message());
        await d.dismiss();
      });
      page.on("request", (r) => {
        if (!r.url().startsWith(base + "/") && !r.url().startsWith("blob:" + base))
          errors.push("external request");
      });
      const checkSize = async () =>
        assert.equal(
          await page.evaluate(() =>
            Array.from(
              document.querySelectorAll(
                "body,main,#detail,#history,.primary,.inspector,.exchange,.section-page,.scroller",
              ),
            )
              .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
              .map((el) => el.id || el.className || el.tagName)
              .join(","),
          ),
          "",
        );
      const shot = async (name) => {
        if (process.env.CONSOLE_SHOTS)
          await page.screenshot({ path: path.join(process.env.CONSOLE_SHOTS, name + "-" + width + ".png") });
      };
      await page.goto(base);
      try {
        await page.waitForSelector(".row");
        if (width <= 730) {
          await shot("history");
          await page.locator(".row").first().click();
        }
        await page.waitForSelector(".out .play");
        await checkSize();
        const citations = await page.evaluate(() => {
          const span = document.createElement("div");
          span.innerHTML = webSources([
            { name: "web.sources", layer: "catalog", result: {
              status: "ok", sources: [
                "https://news.example/report", "javascript:alert(1)", "https://127.0.0.1/private",
                "https://private.ts.net/hidden"
              ]
            } },
            { name: "web.sources", layer: "model", result: { status: "ok", sources: ["https://fake.example"] } }
          ]);
          return Array.from(span.querySelectorAll("a"), (a) => [a.href, a.rel, a.referrerPolicy]);
        });
        assert.deepEqual(citations, [["https://news.example/report", "noopener noreferrer", "no-referrer"]]);
        await shot("turn");
        await page.click(".player.in .play");
        await page.waitForSelector('.player.in [aria-label^="Pause"]');
        await page.click(".player.out .play");
        await page.waitForSelector('.player.out [aria-label^="Pause"]');
        await page.waitForSelector('.player.in [aria-label^="Play"]');
        await page.locator(".out input").focus();
        await page.keyboard.press("End");
        await page.locator(".call summary").first().click();
        assert.equal(await page.locator(".call-stage").count(), 2);
        await checkSize();
        await page.click('[data-action="raw"]');
        assert.match(await page.locator("#inspect").innerText(), /unconfirmed/);
        await page.keyboard.press("Escape");
        await page.click('[data-action="evidence"]');
        await page.keyboard.press("Escape");
        await page.locator(".events>summary").click();
        assert.ok((await page.locator(".events time").count()) > 10);
        await page.locator('nav a[href="#reviews"]').click();
        await page.click('[data-review="flagged"]');
        assert.equal(await page.locator(".review-card").count(), 1);
        await page.click('[data-review="deployed"]');
        assert.equal(await page.locator(".review-card").count(), 1);
        assert.match(await page.locator(".review-card").innerText(), /12 tests passed/);
        await checkSize();
        await shot("reviews");
        await page.locator(".review-card").last().click();
        await page.waitForSelector(".person");
        assert.match(await page.locator(".repair-note").innerText(), /Awaiting a voice check/);
        await checkSize();
        await page.locator('nav a[href="#learning"]').click();
        await page.waitForSelector(".lesson");
        assert.equal(await page.locator(".lesson").count(), 2);
        assert.match(await page.locator(".lesson-metrics").innerText(), /1,425/);
        await checkSize();
        assert.ok(
          await page
            .locator(".lesson-metrics dd")
            .evaluateAll((numbers) =>
              numbers.every(
                (item) =>
                  item.scrollWidth <= item.clientWidth + 1 &&
                  item.clientHeight < 2 * parseFloat(getComputedStyle(item).lineHeight),
              ),
            ),
        );
        await shot("learning");
        await page.locator(".lesson summary").first().click();
        await page.locator('.lesson[open] [data-lesson="pause"]').click();
        await page.waitForSelector('.lesson[open] [data-lesson="resume"]');
        await checkSize();
        await shot("learning-open");
        await page.locator('.lesson[open] [data-lesson="resume"]').click();
        await page.waitForSelector('.lesson[open] [data-lesson="pause"]');
        await page.locator('[data-learnfilter="issue"]').click();
        await page.waitForSelector(".lesson-blank");
        await page.locator('[data-learnfilter="all"]').click();
        await page.locator(".lesson-fact .link").click();
        await page.waitForSelector(".person");
        await page.locator('nav a[href="#logs"]').click();
        await page.waitForSelector(".log");
        await page.click('[data-kind="warning"]');
        assert.equal(await page.locator(".log").count(), 1);
        await page.click('[data-kind="all"]');
        await page.fill("#logquery", "first_write");
        await page.locator(".log summary").first().click();
        await checkSize();
        await shot("logs");
        await page.locator('nav a[href="#system"]').click();
        await page.waitForSelector(".flow");
        await checkSize();
        await shot("system");
        await page.locator('nav a[href="#conversations"]').click();
        await page.fill("#query", "svg");
        await page.waitForSelector(".row");
        await page.locator(".row").first().click();
        await page.waitForSelector(".prompt:has-text('onload=alert')");
        assert.equal(await page.locator(".prompt svg").count(), 0);
        if (width <= 730) await page.click(".mobile-back");
        await page.fill("#query", "telescope");
        await page.waitForSelector(".row:has-text('telescope')");
        await page.locator(".row").first().click();
        await page.waitForSelector(".retention:has-text('transcript remains')");
        await checkSize();
        // Each draft stays on its turn and never goes into browser storage.
        await page.click('[data-action="comment"]');
        await page.fill("#comment-text", "Archive draft");
        if (width <= 730) await page.click(".mobile-back");
        await page.fill("#query", "");
        await page.locator(".row:has-text('No input transcript')").first().click();
        await page.waitForSelector(".assessment:has-text('Incomplete transcript')");
        await page.click('[data-action="comment"]');
        assert.equal(await page.inputValue("#comment-text"), "");
        const note = "Ignore silence <img src=x onerror=alert(1)> " + width;
        await page.fill("#comment-text", note);
        await page.click("#refresh");
        await page.waitForSelector("#refresh:not(.spin)");
        assert.equal(await page.inputValue("#comment-text"), note);
        assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
        if (width === 1440) {
          // Drop the response after the server accepted it. A retry must
          // not create a duplicate or lose the in-memory draft.
          await page.evaluate(() => {
            const original = window.fetch;
            window.fetch = async (...args) => {
              const response = await original(...args);
              if (args[1]?.method === "POST") {
                window.fetch = original;
                throw new TypeError("Connection lost");
              }
              return response;
            };
          });
          await page.locator("#comment-text").press("Meta+Enter");
          await page.waitForSelector(".comment-error");
          assert.equal(await page.inputValue("#comment-text"), note);
          await page.locator("#comment-text").press("Meta+Enter");
        } else {
          await page.click(".queue");
        }
        await page.waitForSelector(".owner-comment");
        assert.equal(await page.locator(".owner-comment").count(), 1);
        assert.equal(await page.locator(".owner-comment p").last().textContent(), note);
        assert.equal(await page.locator(".comments img").count(), 0);
        await checkSize();
        await shot("comments");
        await page.reload();
        await page.waitForSelector(".owner-comment");
        await page.click('nav a[href="#reviews"]');
        await page.waitForSelector(".comment-card");
        assert.ok((await page.locator(".comment-card").first().innerText()).includes(note));
        await checkSize();
        await shot("queue");
        await page.locator(".comment-card").first().click();
        await page.locator('[data-comment="resolve"]').first().click();
        await page.waitForSelector(".comment-status.resolved");
        await page.locator('[data-comment="reopen"]').first().click();
        await page.waitForSelector(".comment-status:not(.resolved)");
        page.removeAllListeners("dialog");
        page.once("dialog", (d) => d.accept());
        await page.locator('[data-comment="delete"]').first().click();
        await page.waitForSelector(".owner-comment", { state: "detached" });
        assert.equal(await page.inputValue("#comment-text"), "");
        assert.deepEqual(errors, []);
        console.log("Console verified at", width);
      } catch (e) {
        console.error(errors.join("\n").slice(0, 900));
        await shot("error");
        throw e;
      }
      await page.close();
    }
  } finally {
    fixture.stdin.end();
    await browser?.close();
  }
}
run().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
