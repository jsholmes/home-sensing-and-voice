// Synthetic browser acceptance test. Supply Playwright via NODE_PATH.
const { strict: assert } = require("node:assert");
const path = require("node:path");
const fs = require("node:fs");
const { webkit, chromium } = require(
  process.env.PLAYWRIGHT_PATH || "playwright",
);
const client = fs.readFileSync(
  path.join(
    __dirname,
    "home_assistant/custom_components/jarvis_input/intercom.js",
  ),
  "utf8",
);
async function companion(browser) {
  const p = await browser.newPage({ viewport: { width: 390, height: 844 } });
  p.setDefaultTimeout(9500);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  await p.route("**/*", async (r) => {
    if (r.request().url().endsWith("/client.js"))
      return r.fulfill({ contentType: "application/javascript", body: client });
    return r.fulfill({
      contentType: "text/html",
      body: '<meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{height:100%;margin:0}</style><house-intercom></house-intercom><script src="/client.js"></script>',
    });
  });
  await p.goto("http://phone.invalid/");
  await p.evaluate(() => {
    const panel = document.querySelector("house-intercom");
    let offer, pc, audio, ice, session, close, appSuccess;
    const s = (window.testState = {
      sends: 0,
      native: 0,
      stops: 0,
      wrong: false,
    });
    const app = {
      config: { webrtc: { hasCameraMicrophoneStream: true } },
      async sendMessage(req) {
        if (
          req.type !== "webrtc/stream/start" ||
          req.payload.stream_type !== "microphone" ||
          req.payload.entity_id !== "camera.intercom_audio"
        )
          throw Error("not an audio offer");
        s.native++;
        audio = new AudioContext();
        await audio.resume();
        const source = audio.createOscillator(),
          dest = audio.createMediaStreamDestination();
        source.connect(dest);
        source.start();
        pc = new RTCPeerConnection({ iceServers: [] });
        pc.addTransceiver(dest.stream.getAudioTracks()[0], {
          direction: "sendonly",
          streams: [dest.stream],
        });
        pc.onicecandidate = (e) => {
          if (e.candidate && e.candidate.candidate.includes(" typ host"))
            ice.push(e.candidate.toJSON());
        };
        const ready = new Promise((resolve) => {
          appSuccess = resolve;
        });
        pc.onconnectionstatechange = () => {
          if (pc.connectionState === "connected")
            appSuccess({ session_id: s.wrong ? "other" : session });
        };
        close = () => {
          pc.close();
          source.stop();
          audio.close();
        };
        await pc.setLocalDescription(await pc.createOffer());
        offer = pc.localDescription.sdp;
        return ready;
      },
      fireMessage(req) {
        if (req.type === "webrtc/stream/stop" && req.payload.session_id) {
          s.stops++;
          close();
        }
      },
    };
    panel.hass = {
      auth: { external: app },
      callApi: async (method, url, m) => {
        if (method !== "POST" || url !== "jarvis_intercom")
          throw Error("invalid action");
        const room = { name: "Study", key: "demo", state: "ready" };
        if (m.op === "rooms")
          return { native: true, mode: "chime", rooms: [room] };
        if (m.op === "mic_open") {
          offer = null;
          ice = [];
          session = "n" + (s.native + 1);
          return { ticket: "test", entity: "camera.intercom_audio" };
        }
        if (m.op === "mic_stop" || m.op === "cancel") return {};
        if (m.op === "mic_signal")
          return { session, offer, candidates: ice.slice(m.offset) };
        if (m.op === "mic_answer") {
          await pc.setRemoteDescription({ type: "answer", sdp: m.answer });
          return {};
        }
        if (m.op === "mic_ice") {
          await pc.addIceCandidate(m.candidate);
          return {};
        }
        if (m.op === "send") {
          s.sends++;
          s.bytes = atob(m.audio).length;
          if (m.reply) {
            if (m.target !== "all") throw Error("expected hands-free broadcast");
            const audio = btoa("\0".repeat(8000));
            return {
              done: true,
              rooms: [{ ...room, phase: "replied", offset: 0, audio }],
            };
          }
          return { done: true, rooms: [{ ...room, phase: "sent" }] };
        }
        throw Error("unexpected command");
      },
    };
  });
  const title = async (word) =>
    p.waitForFunction(
      (t) =>
        document
          .querySelector("house-intercom")
          ?.shadowRoot?.querySelector("#title")?.textContent === t,
      word,
    );
  try {
    await title("Tap to talk");
    assert.equal(await p.evaluate(() => window.isSecureContext), false);
    assert.match(await p.locator("#hint").textContent(), /after the chime/i);
    await p.locator("#one").click();
    await p.locator("#talk").click();
    await title("Tap to send");
    await p.waitForFunction(
      () => document.querySelector("house-intercom").count > 29500,
    );
    await p.locator("#talk").click();
    await title("Message played");
    const state = await p.evaluate(() => window.testState);
    assert.equal(state.sends, 1);
    assert.equal(state.stops, 1);
    assert.ok(state.bytes > 6800);
    await p.locator("#rooms").selectOption("all");
    await p.locator("#two").click();
    await p.locator("#talk").click();
    await title("Tap to send");
    await p.waitForFunction(
      () => document.querySelector("house-intercom").count > 29500,
    );
    await p.locator("#talk").click();
    await title("Reply received");
    assert.equal(await p.evaluate(() => window.testState.stops), 2);
    await p.locator(".line button").click();
    await p.evaluate(() => {
      window.testState.wrong = true;
    });
    await p.locator("#talk").click();
    await title("Microphone unavailable");
    assert.equal(await p.evaluate(() => window.testState.sends), 2);
    assert.deepEqual(errors, []);
    console.log(
      "WebKit HTTP native audio handoff, real RTCPeerConnection, mic stop, chime reply, replay and session mismatch passed",
    );
  } catch (e) {
    console.log(
      "Native test",
      await p.evaluate(() => [
        window.testState,
        document
          .querySelector("house-intercom")
          .shadowRoot.querySelector("#title").textContent,
      ]),
      errors.slice(0, 2),
    );
    throw e;
  } finally {
    await p.close();
  }
}
async function test(engine, file) {
  const browser = await engine.launch({
    headless: true,
    ...(file ? { executablePath: file } : {}),
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    page.setDefaultTimeout(4500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    let sent = [],
      polls = 0,
      cancels = 0;
    await page.route("**/*", async (route) => {
      const req = route.request();
      const pathname = new URL(req.url()).pathname;
      if (pathname === "/")
        return route.fulfill({
          contentType: "text/html",
          body: '<meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body{height:100%;margin:0}</style><house-intercom standalone></house-intercom><script src="/client.js"></script>',
        });
      if (pathname === "/client.js")
        return route.fulfill({
          contentType: "application/javascript",
          body: client,
        });
      if (pathname !== "/api/intercom") return route.abort();
      const msg = req.postDataJSON();
      const rooms = [
        { name: "Study", key: "one", state: "ready" },
        { name: "Studio", key: "two", state: "busy" },
      ];
      if (msg.op === "rooms")
        return route.fulfill({ json: { rooms, mode: "button" } });
      if (msg.op === "cancel") {
        cancels++;
        return route.fulfill({ json: { done: true } });
      }
      if (msg.op === "send") {
        sent.push(msg);
        polls = 0;
      }
      const broadcast = sent.at(-1).target === "all";
      if (msg.op === "poll") polls++;
      const response = [
        {
          ...rooms[0],
          phase: polls >= 2 ? "replied" : polls === 1 ? "talking" : "playing",
          offset: msg.offsets?.one || 0,
        },
      ];
      if (polls === 1)
        response[0].audio = Buffer.alloc(8000, 1).toString("base64");
      if (broadcast) response.push({ ...rooms[1], phase: "busy", offset: 0 });
      if (!sent.at(-1).reply) {
        response[0].phase = "sent";
        return route.fulfill({ json: { done: true, rooms: response } });
      }
      return route.fulfill({ json: { done: polls >= 2, rooms: response } });
    });
    await page.addInitScript(() => {
      // The only input is a quiet mathematical tone. No request for permission or real capture.
      window.inputs = [];
      Object.defineProperty(navigator, "mediaDevices", {
        value: {
          getUserMedia: async () => {
            const context = new AudioContext(),
              osc = context.createOscillator(),
              sink = context.createMediaStreamDestination();
            osc.connect(sink);
            osc.start();
            await context.resume();
            const t = sink.stream.getTracks()[0],
              stop = t.stop.bind(t);
            window.inputs.push(t);
            t.stop = () => {
              stop();
              osc.stop();
              context.close();
            };
            return sink.stream;
          },
        },
      });
      // Keep the synthetic reply inaudible.
      const start = AudioBufferSourceNode.prototype.start;
      AudioBufferSourceNode.prototype.start = function (...args) {
        this.disconnect();
        return start.apply(this, args);
      };
    });
    await page.goto("https://fixture.invalid/");
    const $ = (s) => page.locator(s);
    const text = async (word) => {
      await page.waitForFunction(
        (t) =>
          document
            .querySelector("house-intercom")
            ?.shadowRoot?.querySelector("#title")?.textContent === t,
        word,
      );
    };
    await text("Tap to talk");
    assert.equal(await $("#room").innerText(), "Study");
    if (process.env.PHONE_PREVIEW)
      await page.screenshot({
        path: process.env.PHONE_PREVIEW + "-" + engine.name() + ".png",
      });
    for (const [width, height] of [
      [320, 568],
      [375, 667],
      [390, 844],
      [430, 932],
    ]) {
      await page.setViewportSize({ width, height });
      const box = await $("#talk").boundingBox();
      assert.ok(box.width > 70 && box.y + box.height < height);
      assert.ok(
        await page.evaluate(
          () =>
            document.querySelector("house-intercom").scrollWidth <=
            innerWidth + 1,
        ),
      );
    }
    await $("#talk").click();
    await text("Tap to send");
    await $("#cancel").click();
    await text("Tap to talk");
    assert.deepEqual(
      await page.evaluate(() => window.inputs.map((t) => t.readyState)),
      ["ended"],
    );
    assert.equal(sent.length, 0);
    const speak = async () => {
      await $("#talk").click();
      await text("Tap to send");
      await page.waitForFunction(
        () => document.querySelector("house-intercom").count > 18000,
      );
      await $("#talk").click();
    };
    await speak();
    await text("Reply received");
    assert.equal(sent[0].target, "one");
    assert.equal(sent[0].reply, true);
    assert.ok(Buffer.from(sent[0].audio, "base64").length > 6400);
    assert.deepEqual(
      await page.evaluate(() => window.inputs.map((t) => t.readyState)),
      ["ended", "ended"],
    );
    await $(".line button").click();
    await $("#rooms").selectOption("all");
    await $("#one").click();
    await speak();
    await text("1 of 2 played");
    assert.equal(sent[1].target, "all");
    assert.equal(sent[1].reply, false);
    await $("#two").click();
    await speak();
    await text("Playing");
    await $("#talk").click();
    await text("Call ended");
    await page.waitForTimeout(500);
    assert.equal(cancels, 3);
    // HTTP Companion app fallback. A file needs a deliberate second tap.
    await page.evaluate(() => {
      Object.defineProperty(window, "isSecureContext", { value: false });
      document.querySelector("house-intercom").reset();
    });
    await text("Choose a recording");
    const wav = Buffer.alloc(44 + 16000, 1);
    wav.write("RIFF");
    wav.writeUInt32LE(wav.length - 8, 4);
    wav.write("WAVEfmt ", 8);
    wav.writeUInt32LE(16, 16);
    wav.writeUInt16LE(1, 20);
    wav.writeUInt16LE(1, 22);
    wav.writeUInt32LE(16000, 24);
    wav.writeUInt32LE(32000, 28);
    wav.writeUInt16LE(2, 32);
    wav.writeUInt16LE(16, 34);
    wav.write("data", 36);
    wav.writeUInt32LE(16000, 40);
    await $("#one").click();
    await $("#rooms").selectOption("one");
    await $("#picker").setInputFiles({
      buffer: wav,
      name: "generated.wav",
      mimeType: "audio/wav",
    });
    await text("Tap to send");
    assert.equal(sent.length, 3);
    await $("#talk").click();
    await text("Message played");
    assert.equal(sent[3].reply, false);
    assert.deepEqual(errors, []);
    if (engine === webkit) await companion(browser);
    console.log(
      engine.name(),
      "passed: sizes, cancel, microphone stop, reply, replay, all rooms, send-only, hang up, memo upload",
    );
  } finally {
    await browser.close();
  }
}
(async () => {
  await test(chromium, process.env.CHROMIUM);
  await test(webkit, process.env.WEBKIT);
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
