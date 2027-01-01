// Usage: CHROMIUM_PATH=/path/to/chrome node apps/sensing/radar/browser.cjs [screenshot-dir]
// Checks artifacts/radar-explorer.html headlessly. Needs Node 22+ and no packages.
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const shots = process.argv[2];
const url = pathToFileURL(path.resolve("artifacts/radar-explorer.html")).href;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "radar-check-"));
assert(process.env.CHROMIUM_PATH, "Set CHROMIUM_PATH to a Chrome or Chromium binary");
const chrome = spawn(process.env.CHROMIUM_PATH, [
  "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--disable-background-networking", "--disable-component-update", "--disable-sync",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });

async function connect() {
  const address = await new Promise((resolve, reject) => {
    let log = "";
    chrome.on("error", reject);
    chrome.on("exit", () => reject(new Error("browser exited early")));
    chrome.stderr.on("data", (chunk) => {
      const found = /ws:\/\/\S+/.exec((log += chunk));
      if (found) resolve(found[0]);
    });
  });
  const pages = await (await fetch(`http://${new URL(address).host}/json/list`)).json();
  const socket = new WebSocket(pages.find((p) => p.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  const waiting = new Map();
  const problems = [];
  let id = 0;
  socket.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.id) {
      const { resolve, reject } = waiting.get(m.id);
      waiting.delete(m.id);
      return m.error ? reject(new Error(m.error.message)) : resolve(m.result);
    }
    if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.text);
    if (m.method === "Log.entryAdded" && m.params.entry.level === "error") problems.push(m.params.entry.text);
    if (m.method === "Network.requestWillBeSent" && !m.params.request.url.startsWith(url)) problems.push("unexpected request");
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    waiting.set(++id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
  return { send, problems };
}

async function main() {
  const { send, problems } = await connect();
  for (const domain of ["Page", "Runtime", "Log", "Network"]) await send(domain + ".enable");
  const run = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert(!r.exceptionDetails, r.exceptionDetails?.exception?.description);
    return r.result.value;
  };
  const text = (id) => run(`document.getElementById("${id}").textContent`);
  const click = (id) => run(`document.getElementById("${id}").click()`);
  const count = (selector) => run(`document.querySelectorAll("${selector}").length`);
  const settle = () => run("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))");
  const open = async (hash) => {
    await run(`location.hash = "${hash}"; new Promise((r) => setTimeout(r, 50))`);
    await settle();
  };
  const press = async (key, code) => {
    for (const type of ["rawKeyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode: code });
    await settle();
  };

  for (const width of [1280, 768, 390, 320]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: width < 700 ? 780 : 900, deviceScaleFactor: 1, mobile: width < 700 });
    await send("Page.navigate", { url });
    for (let i = 0; i < 100 && !(await run('location.protocol === "file:" && document.readyState === "complete" && !!document.getElementById("headline")?.textContent')); i++)
      await new Promise((r) => setTimeout(r, 50));
    await settle();

    // Plot state must match the words, and hollow points must never look current.
    for (const [hash, headline, zone, solid, hollow, hatched] of [
      ["walk@8", "Fresh frame, 14 points", "Points inside", 14, 0, false],
      ["empty@6", "Fresh frame, no points", "No points inside", 0, 0, false],
      ["empty@12", "Unknown: last frame is stale", "Unknown", 0, 0, true],
      ["dropped@8", "Unknown: last frame is stale", "Unknown", 0, 14, true],
      ["delayed@8", "Unknown: last frame is stale", "Unknown", 0, 14, true],
      ["restarted@8.25", "Fresh frame, 14 points", "Points inside", 14, 0, false],
      ["invalid@8", "Unknown: last frame is stale", "Unknown", 0, 14, true],
      ["missing@8", "Unknown: no frame received", "Unknown", 0, 0, true],
    ]) {
      await open(hash);
      assert.equal(await text("headline"), headline, hash);
      assert((await text("facts")).includes("Doorway zone" + zone), hash);
      for (const plot of ["plan", "front"]) {
        assert.equal(await count(`#${plot} .point:not(.old)`), solid, hash);
        assert.equal(await count(`#${plot} .point.old`), hollow, hash);
        assert.equal((await count(`#${plot} .hatch`)) > 0, hatched, hash);
      }
      assert.equal(await run("document.documentElement.scrollWidth <= innerWidth"), true, `overflow at ${width}`);
      if (shots) {
        fs.mkdirSync(shots, { recursive: true });
        // A sticky bar would cover the plots in a full-page capture.
        await run('document.querySelector(".transport").style.position = "static"');
        const { data } = await send("Page.captureScreenshot", { captureBeyondViewport: true });
        fs.writeFileSync(path.join(shots, `${width}-${hash}.png`), Buffer.from(data, "base64"));
        await run('document.querySelector(".transport").style.position = ""');
      }
    }

    await open("empty@0");
    await click("change");
    assert.deepEqual([await text("clock"), await text("headline")], ["0.25 s", "Fresh frame, 5 points"]);
    await click("change");
    assert.deepEqual([await text("clock"), await text("headline")], ["4.25 s", "Fresh frame, no points"]);
    await click("change");
    assert.deepEqual([await text("clock"), await text("headline")], ["10.00 s", "Unknown: last frame is stale"]);
    assert.match(await text("live"), /stale/);
    await run('document.getElementById("time").focus()');
    await press("ArrowLeft", 37);
    assert.equal(await text("clock"), "9.75 s");
    await press("End", 35);
    assert.equal(await text("clock"), "16.00 s");
    assert.equal(await text("play"), "Replay");
    await click("play");
    await run("new Promise((r) => setTimeout(r, 700))");
    assert.equal(await text("play"), "Pause");
    await click("play");
    assert.notEqual(await text("clock"), "0.00 s");
    await run('document.getElementById("scene-walk").focus()');
    await press("ArrowRight", 39);
    assert.equal(await run('document.getElementById("scene-empty").checked'), true);
    const small = await run('[...document.querySelectorAll("button, .scenes label")].filter((e) => { const r = e.getBoundingClientRect(); return r.width < 44 || r.height < 44; }).length');
    assert.equal(small, 0, "touch targets");
    const overlap = await run('(() => { const r = [...document.querySelector(".buttons").children].map((e) => e.getBoundingClientRect()); return r.some((a, i) => i && a.left < r[i - 1].right) || document.getElementById("clock").scrollWidth > document.getElementById("clock").clientWidth + 1; })()');
    assert.equal(overlap, false, `transport overlap at ${width}`);
    if (shots) {
      await open("dropped@8");
      await run('document.querySelector(".plan").scrollIntoView()');
      const { data } = await send("Page.captureScreenshot");
      fs.writeFileSync(path.join(shots, `${width}-viewport.png`), Buffer.from(data, "base64"));
    }
  }
  assert.deepEqual(problems, []);
  console.log("Radar explorer passed at 1280, 768, 390 and 320 px. No page errors or requests.");
}

main().catch((error) => { console.error(error); process.exitCode = 1; }).finally(() => {
  chrome.once("close", () => fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5 }));
  chrome.kill();
  setTimeout(() => process.exit(), 1500).unref();
});
