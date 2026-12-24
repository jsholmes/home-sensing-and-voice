// Self-contained Home Assistant panel or standalone secure phone app.
const icons = {
  wave: '<path d="M2 10v4m4-9v14m4-17v20m4-15v10m4-12v14m4-9v4"/>',
  mic: '<rect x="8" y="2" width="8" height="13" rx="4"/><path d="M4.5 11a7.5 7.5 0 0 0 15 0M12 19v3M9 22h6"/>',
  send: '<path d="m3 3 19 9-19 9 3-9zM6 12h9"/>',
  phone: '<path d="M2 15v-3q10-8 20 0v3l-5 1-1-4q-4-1-8 0l-1 4Z"/>',
  play: '<path d="m7 4 12 8-12 8z"/>',
  file: '<path d="M3 6h7l2 2h9v12H3zM3 12h18"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  mark: '<path d="m5 12 5 5L20 7"/>',
  reply: '<path d="M2 11h20M7 6l-5 5 5 5M17 8l5 5-5 5"/>',
};
const icon = (id) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${icons[id]}</svg>`;
const phases = {
  ready: "Ready",
  playing: "Playing",
  ringing: "Waiting for a double press",
  listening: "Listening for a reply",
  talking: "Replying",
  sent: "Played",
  replied: "Replied",
  quiet: "No reply",
  muted: "Muted",
  offline: "Offline",
  busy: "Busy",
  failed: "Couldn’t confirm playback",
  timeout: "Timed out",
  unavailable: "Unavailable",
  missing: "Unavailable",
  unpaired: "Check assistant",
  cancelled: "Cancelled",
};
const RATE = 16000,
  MAX = RATE * 15;
function grille() {
  let dots = "";
  for (let k = 0; k < 7; k++) {
    let r = 84 + k * 10,
      n = Math.round(r * 0.58);
    dots += `<g style="--ring:${k}">`;
    for (let i = 0; i < n; i++) {
      let a = ((i + (k % 2) * 0.5) * Math.PI * 2) / n;
      dots += `<circle cx="${(150 + r * Math.cos(a)).toFixed(1)}" cy="${(150 + r * Math.sin(a)).toFixed(1)}" r="${2.6 - k * 0.16}"/>`;
    }
    dots += "</g>";
  }
  return `<svg class="grille" aria-hidden="true" viewBox="0 0 300 300">${dots}</svg>`;
}
const template = `<style>
  :host{--paper:#f3f6fb;--ink:#142b47;--muted:#50647c;--blue:#2055ce;--signal:#c03d38;--white:#fff;display:block;height:100%;overflow:auto;overscroll-behavior:contain;font:16px/1.35 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--paper);color:var(--ink);text-align:left;-webkit-tap-highlight-color:transparent}
  *{box-sizing:border-box}
  main{max-width:470px;min-height:min(100%,900px);margin:auto;padding:24px 24px 28px;display:flex;flex-direction:column;align-items:stretch;gap:20px}
  [hidden]{display:none!important}
  button,select,a{font:inherit;touch-action:manipulation;color:inherit;cursor:pointer;border:0}
  button{display:inline-flex;align-items:center;justify-content:center;gap:8px;background:none;font-weight:600;min-height:44px;border-radius:14px;padding:6px 12px}
  button:disabled{cursor:default}
  button:focus-visible,.destination:focus-within,a:focus-visible{outline:3px solid var(--blue);outline-offset:4px}
  svg{width:22px;height:22px;flex:none}
  header,.destination,.line,.actions{display:flex;align-items:center}
  header{gap:11px;font-size:19px;font-weight:650;letter-spacing:-.5px}
  header>svg{color:var(--blue);width:26px;height:26px}
  #menu{padding:0 10px;margin:-10px -5px -10px -9px}
  .status{font-size:13px;color:var(--muted);letter-spacing:0;font-weight:550;display:flex;align-items:center;gap:7px;margin-left:auto}
  .status:before{content:"";width:8px;height:8px;background:currentColor;border-radius:50%}
  .status[data-ok="true"]:before{background:#0c8a6b}
  .destination{background:var(--white);box-shadow:0 1px 3px #1328470d,0 5px 18px #13284706;position:relative;justify-content:space-between;border:1px solid #142b4712;border-radius:20px;padding:16px 18px}
  .destination>span{max-width:88%}
  .destination small{color:var(--muted);font-size:14px;font-weight:550}
  #room{display:block;font:650 clamp(26px,7vw,32px)/1.2 ui-rounded,"Avenir Next",-apple-system,sans-serif;letter-spacing:-1.05px;margin-top:2px;overflow-wrap:anywhere}
  .destination select{opacity:0;position:absolute;inset:0;width:100%;height:100%}
  .mode{display:flex;background:#e1e8f2;border-radius:15px;padding:4px;gap:3px}
  .mode button{width:50%;font-size:15px;color:var(--muted);min-height:40px;border-radius:12px;white-space:nowrap;padding:4px 6px}
  .mode button[aria-pressed=true]{color:var(--ink);background:var(--white);box-shadow:0 1px 5px #142b471a}
  .dial{position:relative;width:min(100%,clamp(202px,36dvh,306px));margin:auto;aspect-ratio:1;display:grid;place-items:center;user-select:none;-webkit-user-select:none}
  .grille{position:absolute;inset:0;width:100%;height:100%;fill:#bfcede;pointer-events:none}
  .grille g{transition:fill .14s}
  .grille g.on{fill:var(--blue)}
  #talk{width:49%;aspect-ratio:1;z-index:1;border-radius:50%;background:var(--blue);color:white;box-shadow:inset 0 2px 0 #fff5,0 5px 0 #173e9a,0 10px 15px #123e9a33;transition:transform .12s}
  #talk svg{width:45%;height:45%;stroke-width:1.65}
  #talk:active:not(:disabled){transform:translateY(3px)}
  #talk:disabled{background:#75869d;box-shadow:0 4px 0 #50647c}
  [data-step="recording"] #talk,[data-step="calling"] #talk{background:var(--signal);box-shadow:inset 0 2px 0 #fff5,0 5px 0 #922a29,0 10px 15px #92323226}
  [data-step="recording"] .grille g.on{fill:var(--signal)}
  [data-step="calling"] .grille g{animation:pulse 1.6s infinite;animation-delay:calc(.12s * var(--ring))}
  @keyframes pulse{0%,80%,100%{fill:#bfcede}26%{fill:#3269ce}}
  section{text-align:center;min-height:91px}
  h1{font:650 25px/1.18 ui-rounded,"Avenir Next",-apple-system,sans-serif;letter-spacing:-.7px;margin:0;overflow-wrap:anywhere}
  p{font-size:15px;font-weight:430;margin:7px auto 0;max-width:320px;color:var(--muted);text-wrap:pretty}
  .actions{justify-content:center;flex-wrap:wrap;gap:10px;margin-top:-12px}
  .actions button,.actions a{color:var(--blue);font-size:15px;text-decoration:none;line-height:1.5}
  .actions a{display:block;font-weight:620;padding:12px;background:var(--white);border-radius:14px}
  .line{justify-content:space-between;gap:10px;font-size:14px;min-height:36px;padding:5px 2px;border-top:1px solid #142b4718;color:var(--muted)}
  .line strong{color:var(--ink)}
  .line button{color:var(--blue);padding:0 4px;font-size:14px}
  @media(max-height:760px){main{gap:14px;padding:18px 20px 20px}.destination{padding:12px 16px}.dial{width:min(88%,33dvh)}section{min-height:65px}}
  @media(max-height:628px){main{gap:12px}.dial{width:min(70%,30dvh)}#room{font-size:24px}}
  @media(prefers-reduced-motion:reduce){*,.grille g{transition:none!important;animation:none!important}}
</style>
<main>
  <header><button id="menu" hidden aria-label="Open menu">${icon("menu")}</button>${icon("wave")}Intercom<span class="status" id="status">Connecting</span></header>
  <label class="destination"><span><small>Send to</small><strong id="room">Choose a room</strong></span>${icon("down")}<select id="rooms" aria-label="Send to" disabled></select></label>
  <div class="mode" role="group" aria-label="Call type"><button id="two" aria-pressed="true">Two-way</button><button id="one" aria-pressed="false">Send only</button></div>
  <div class="dial">${grille()}<button id="talk" disabled aria-label="Talk">${icon("mic")}</button></div>
  <section aria-live="polite"><h1 id="title">Connecting…</h1><p id="hint"></p></section>
  <div class="actions">
    <button hidden id="cancel">Cancel</button>
    <button hidden id="retry">Refresh rooms</button>
    <a hidden id="secure" target="_blank" rel="noopener noreferrer">Open secure intercom ↗</a>
    <button hidden id="file">${icon("file")}Choose audio</button>
    <input hidden id="picker" type="file" accept="audio/*,.m4a,.wav,.mp3">
  </div>
  <div id="results" hidden></div>
</main>`;

function pack(samples) {
  let text = "";
  const bytes = new Uint8Array(
    samples.buffer,
    samples.byteOffset,
    samples.byteLength,
  );
  for (let i = 0; i < bytes.length; i += 8192)
    text += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(text);
}
function unpack(encoded) {
  const text = atob(encoded),
    pcm = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) pcm[i] = text.charCodeAt(i);
  return new Int16Array(pcm.buffer);
}
function resample(source, rate) {
  const step = rate / RATE;
  const out = new Int16Array(Math.min(MAX, Math.floor(source.length / step)));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * step),
      end = Math.max(start + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = start; j < end; j++) sum += source[j];
    out[i] = Math.round(32767 * Math.max(-1, Math.min(1, sum / (end - start))));
  }
  return out;
}
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// A local HTTP web view can receive audio over WebRTC. The Companion app
// owns the microphone and its permission prompt. No remote media servers.
class CompanionInput {
  constructor(app, api, interrupted) {
    this.app = app;
    this.api = api;
    this.interrupted = interrupted;
    this.closed = false;
    this.native = null;
    this.onStop = (event) => {
      if (
        !this.closed &&
        this.session &&
        event.detail?.session_id === this.session
      )
        this.interrupted();
    };
  }
  stopNative(id) {
    if (id)
      this.app.fireMessage({
        type: "webrtc/stream/stop",
        payload: { session_id: id },
      });
  }
  close() {
    if (this.closed) return;
    this.closed = true;
    window.removeEventListener("webrtc-stream-stopped", this.onStop);
    clearTimeout(this.limit);
    try {
      this.stopNative(this.native || this.session);
    } catch {}
    this.pc?.close();
    if (this.ticket)
      this.api({ op: "mic_stop", ticket: this.ticket }).catch(() => {});
  }
  async start() {
    const pc = (this.pc = new RTCPeerConnection({ iceServers: [] }));
    const local = [];
    let track,
      offset = 0,
      answered = false,
      denied = false;
    const incoming = (e) => {
      if (e.track.kind === "audio") track = e.track;
    };
    pc.ontrack = incoming;
    pc.onicecandidate = (e) => {
      if (e.candidate?.candidate.includes(" typ host"))
        local.push(e.candidate.toJSON());
    };
    pc.onconnectionstatechange = () => {
      if (!this.closed && ["failed", "closed"].includes(pc.connectionState))
        this.interrupted();
    };
    window.addEventListener("webrtc-stream-stopped", this.onStop);
    const { ticket, entity } = await this.api({ op: "mic_open" });
    if (this.closed) {
      this.api({ op: "mic_stop", ticket }).catch(() => {});
      throw new Error("Cancelled");
    }
    this.ticket = ticket;
    this.limit = setTimeout(() => {
      if (!this.closed) this.interrupted();
    }, 30000);
    // Completion is asynchronous. Native waits for the offer to be answered.
    this.app
      .sendMessage({
        type: "webrtc/stream/start",
        payload: { stream_type: "microphone", entity_id: entity },
      })
      .then((result) => {
        this.native = result.session_id;
        if (this.closed) this.stopNative(this.native);
      })
      .catch(() => {
        denied = true;
      });
    const until = Date.now() + 13500;
    while (!this.closed && Date.now() < until) {
      if (denied) throw new Error("Native permission or connection denied");
      const signal = await this.api({ op: "mic_signal", ticket, offset });
      if (this.closed) break;
      if (signal.offer && !answered) {
        this.session = signal.session;
        await pc.setRemoteDescription({ type: "offer", sdp: signal.offer });
        await pc.setLocalDescription(await pc.createAnswer());
        await this.api({
          op: "mic_answer",
          ticket,
          session: this.session,
          answer: pc.localDescription.sdp,
        });
        answered = true;
      }
      for (const candidate of signal.candidates) {
        await pc.addIceCandidate(candidate);
        offset++;
      }
      while (answered && local.length && !this.closed) {
        await this.api({
          op: "mic_ice",
          ticket,
          session: this.session,
          candidate: local.shift(),
        });
      }
      if (answered && this.native && this.native !== this.session)
        throw new Error("Wrong session");
      if (
        track &&
        this.native &&
        this.native === this.session &&
        !this.closed
      ) {
        track.onended = () => {
          if (!this.closed) this.interrupted();
        };
        return new MediaStream([track]);
      }
      await wait(85);
    }
    throw new Error("No microphone connected");
  }
}

class HouseIntercom extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).innerHTML = template;
    this.el = Object.fromEntries(
      [...this.shadowRoot.querySelectorAll("[id]")].map((e) => [e.id, e]),
    );
    this.main = this.shadowRoot.querySelector("main");
    this.rings = [...this.shadowRoot.querySelectorAll(".grille g")];
    this.saved = new Map();
    this.sources = new Set();
    this.reply = true;
    this.step = "boot";
    this.serial = 0;
    const e = this.el;
    e.menu.onclick = () =>
      this.dispatchEvent(
        new CustomEvent("hass-toggle-menu", { composed: true, bubbles: true }),
      );
    e.rooms.onchange = () => {
      this.target = e.rooms.value;
      this.reset();
    };
    e.one.onclick = () => {
      this.reply = false;
      this.reset();
    };
    e.two.onclick = () => {
      this.reply = true;
      this.reset();
    };
    e.cancel.onclick = () => this.reset();
    e.retry.onclick = () => this.refresh();
    e.talk.onclick = () => this.act();
    e.file.onclick = () => e.picker.click();
    e.picker.onchange = () => {
      const f = e.picker.files[0];
      e.picker.value = "";
      if (f) this.file(f);
    };
    this.visibility = () => {
      if (document.hidden) this.reset();
      else this.refresh();
    };
    this.hide = () => this.reset();
  }

  set hass(value) {
    this.ha = value;
    this.connect();
  }
  set panel(value) {
    const link = value?.config?.secure_url;
    if (link && link.startsWith("https://")) {
      this.el.secure.href = link;
      this.canLink = true;
    }
  }
  connectedCallback() {
    this.connected = true;
    document.addEventListener("visibilitychange", this.visibility);
    window.addEventListener("pagehide", this.hide);
    this.connect();
  }
  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this.visibility);
    window.removeEventListener("pagehide", this.hide);
    this.reset();
    this.ctx?.close().catch(() => {});
    this.ctx = null;
    this.started = this.connected = false;
    clearInterval(this.timer);
  }
  connect() {
    if (
      !this.connected ||
      this.started ||
      (!this.ha && !this.hasAttribute("standalone"))
    )
      return;
    this.started = true;
    this.el.menu.hidden = !this.ha;
    this.refresh();
    this.timer = setInterval(() => {
      if (!document.hidden && this.step === "idle") this.refresh(true);
    }, 15000);
  }

  async api(payload) {
    if (this.ha) return this.ha.callApi("POST", "jarvis_intercom", payload);
    const ctl = new AbortController(),
      timeout = setTimeout(() => ctl.abort(), 5000);
    try {
      const r = await fetch("/api/intercom", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Intercom": "1" },
        credentials: "omit",
        cache: "no-store",
        referrerPolicy: "no-referrer",
        redirect: "error",
        signal: ctl.signal,
        keepalive: payload.op === "cancel",
        body: JSON.stringify(payload),
      });
      if (!r.ok) throw new Error("Unavailable");
      return await r.json();
    } finally {
      clearTimeout(timeout);
    }
  }
  async refresh(background = false) {
    if (this.refreshing) return;
    this.refreshing = true;
    const serial = this.serial;
    try {
      const { rooms, mode, native } = await this.api({ op: "rooms" });
      if (this.serial !== serial || !this.connected) return;
      this.rooms = rooms;
      this.mode = mode;
      this.hasNative = native;
      if (mode === "send") this.reply = false;
      if (!this.target)
        this.target =
          rooms.find((r) => r.state === "ready")?.key || rooms[0]?.key;
      const e = this.el;
      const choices = rooms.map(
        (r) =>
          new Option(
            r.name + (r.state === "ready" ? "" : " · " + phases[r.state]),
            r.key,
          ),
      );
      choices.push(new Option("All rooms (" + rooms.length + ")", "all"));
      if (!background || this.shadowRoot.activeElement !== e.rooms)
        e.rooms.replaceChildren(...choices);
      e.rooms.value = this.target || "";
      if (!background || !this.saved.size) this.idle();
      else this.availability();
    } catch {
      if (serial === this.serial) {
        this.rooms = [];
        this.idle(
          "Can’t reach the house",
          "Check your connection, then refresh the rooms.",
        );
      }
    } finally {
      this.refreshing = false;
    }
  }
  availability() {
    const list = this.rooms || [],
      e = this.el;
    const all = this.target === "all",
      dest = all ? list : list.filter((r) => r.key === this.target);
    const ok = dest.filter((r) => r.state === "ready").length;
    e.room.textContent = all ? "All rooms" : dest[0]?.name || "Choose a room";
    e.status.textContent = all
      ? `${ok} of ${dest.length} ready`
      : phases[dest[0]?.state] || "Offline";
    e.status.dataset.ok = String(!!ok);
    return ok > 0;
  }
  ui(step, title, hint, symbol, label, disabled = false) {
    const e = this.el,
      locked = step !== "idle";
    this.main.dataset.step = this.step = step;
    e.rooms.disabled = locked || !this.rooms?.length;
    e.two.disabled = locked || this.mode === "send";
    e.one.disabled = locked;
    e.two.setAttribute("aria-pressed", this.reply);
    e.one.setAttribute("aria-pressed", !this.reply);
    e.two.parentElement.hidden = this.mode === "send";
    e.title.textContent = title;
    e.hint.textContent = hint;
    e.talk.innerHTML = icon(symbol);
    e.talk.disabled = disabled;
    e.talk.setAttribute("aria-label", label);
    e.cancel.hidden = !["opening", "recording", "preview"].includes(step);
    e.retry.hidden = locked || !disabled;
    e.secure.hidden = locked || !this.canLink || !!this.mic;
    e.file.hidden = locked || disabled || !this.mic;
  }
  idle(title, hint) {
    const ok = this.availability();
    const direct =
      window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;
    const external = this.ha?.auth?.external;
    this.native =
      !direct &&
      this.hasNative &&
      window.RTCPeerConnection &&
      external?.config?.webrtc?.hasCameraMicrophoneStream
        ? external
        : null;
    this.mic = direct || !!this.native;
    let note = this.reply
      ? this.mode === "button"
        ? "Double-press the speaker button to reply after the tone."
        : "After the chime, anyone in the room can reply once."
      : "Your voice plays once. No reply is requested.";
    if (!this.mic)
      note = this.canLink
        ? "Open the secure intercom to use the microphone, or choose an audio file."
        : "Choose a saved voice memo up to 15 seconds long. Live recording needs HTTPS.";
    this.ui(
      "idle",
      title ||
        (ok
          ? this.mic
            ? "Tap to talk"
            : "Choose a recording"
          : "Room unavailable"),
      hint || (ok ? note : "Check the speaker or choose another room."),
      this.mic ? "mic" : "file",
      this.mic ? "Start talking" : "Choose audio",
      !ok,
    );
  }
  unlock() {
    if (!this.ctx || this.ctx.state === "closed")
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    this.ctx.resume().catch(() => {});
    const src = this.ctx.createBufferSource();
    src.buffer = this.ctx.createBuffer(1, 1, this.ctx.sampleRate);
    src.connect(this.ctx.destination);
    src.start();
  }
  stopInput() {
    this.phone?.close();
    this.phone = null;
    clearTimeout(this.limit);
    if (this.node) {
      this.node.onaudioprocess = null;
      this.node.disconnect();
      this.node = null;
    }
    this.input?.disconnect();
    this.input = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.rings.forEach((g) => g.classList.remove("on"));
  }
  forget() {
    for (const source of this.sources) {
      try {
        source.stop();
      } catch {}
    }
    this.sources.clear();
    this.next = 0;
    this.saved.clear();
    this.el.results.replaceChildren();
    this.el.results.hidden = true;
    this.pending = null;
  }
  release() {
    const call = this.call;
    this.call = null;
    if (call) this.api({ op: "cancel", call }).catch(() => {});
  }
  reset() {
    this.serial++;
    this.buf = null;
    this.stopInput();
    this.release();
    this.forget();
    if (this.rooms) this.idle();
  }
  act() {
    if (this.step === "recording") return this.finish();
    if (this.step === "preview") return this.send(this.pending);
    if (this.step === "calling") {
      this.reset();
      this.idle("Call ended", "Anything already playing may finish.");
      return;
    }
    if (this.step !== "idle") return;
    if (!this.mic) {
      this.el.picker.click();
      return;
    }
    this.record();
  }

  async file(file) {
    this.forget();
    const serial = ++this.serial;
    try {
      this.unlock();
      if (file.size > 8 * 1024 * 1024 || file.type.startsWith("video/"))
        throw new Error("audio");
      const clip = await this.ctx.decodeAudioData(await file.arrayBuffer());
      if (serial !== this.serial) return;
      if (!clip.duration || clip.duration > 15.01 || clip.duration < 0.2)
        throw new Error("length");
      this.pending = resample(clip.getChannelData(0), clip.sampleRate);
      this.ui(
        "preview",
        "Tap to send",
        `${clip.duration.toFixed(1)} seconds to ${this.el.room.textContent}`,
        "send",
        "Send voice memo",
      );
    } catch {
      if (serial === this.serial)
        this.idle(
          "Choose a short audio file",
          "Try a voice memo, WAV or MP3 up to 15 seconds long.",
        );
    }
  }
  async record() {
    const serial = ++this.serial;
    this.forget();
    this.ui(
      "opening",
      "Opening microphone…",
      "Allow microphone access to start speaking.",
      "mic",
      "Opening microphone",
      true,
    );
    try {
      this.unlock();
      if (this.native) {
        this.phone = new CompanionInput(
          this.native,
          (data) => this.api(data),
          () => {
            if (serial !== this.serial) return;
            this.reset();
            this.idle(
              "Microphone stopped",
              "Nothing was sent. Tap to try again.",
            );
          },
        );
      }
      const stream = this.phone
        ? await this.phone.start()
        : await navigator.mediaDevices.getUserMedia({
            audio: {
              channelCount: 1,
              echoCancellation: true,
              noiseSuppression: true,
            },
            video: false,
          });
      if (serial !== this.serial || document.hidden) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      this.stream = stream;
      this.input = this.ctx.createMediaStreamSource(stream);
      await this.ctx.resume();
      if (serial !== this.serial) return;
      const rate = this.ctx.sampleRate;
      this.buf = new Float32Array(rate * 15);
      this.count = 0;
      this.node = this.ctx.createScriptProcessor(2048, 1, 1);
      this.node.onaudioprocess = (event) => {
        if (this.step !== "recording" || serial !== this.serial) return;
        const a = event.inputBuffer
          .getChannelData(0)
          .subarray(0, this.buf.length - this.count);
        this.buf.set(a, this.count);
        this.count += a.length;
        let energy = 0;
        for (const sample of a) energy += sample * sample;
        const volume = 23 * Math.sqrt(energy / Math.max(1, a.length));
        this.rings.forEach((g, i) =>
          g.classList.toggle("on", volume * 7 > i + 0.1),
        );
        const elapsed = this.count / rate;
        this.el.hint.textContent = `${elapsed.toFixed(1)} / 15 s · ${this.el.room.textContent}`;
        if (elapsed >= 15) this.finish(true);
      };
      this.input.connect(this.node);
      this.node.connect(this.ctx.destination);
      this.ui(
        "recording",
        "Tap to send",
        "Speak now · 15 seconds maximum",
        "send",
        "Send recording",
      );
      this.limit = setTimeout(() => {
        if (this.step === "recording") this.finish(true);
      }, 15500);
    } catch (err) {
      if (serial !== this.serial) return;
      this.stopInput();
      this.buf = null;
      this.idle(
        "Microphone unavailable",
        this.native
          ? "Allow Home Assistant microphone access in Settings and try again, or choose a voice memo."
          : err.name === "NotAllowedError"
            ? "Allow the microphone in website settings, then try again."
            : "Close any other call and try again, or choose a voice memo.",
      );
    }
  }
  finish(atLimit = false) {
    this.stopInput();
    const pcm = resample(this.buf.subarray(0, this.count), this.ctx.sampleRate);
    this.buf = null;
    if (pcm.length < RATE / 5 || !pcm.some((v) => Math.abs(v) > 16)) {
      this.idle("Nothing sent", "I didn’t hear a voice. Tap to try again.");
      return;
    }
    if (atLimit) {
      this.pending = pcm;
      this.ui(
        "preview",
        "Tap to send",
        "You reached the 15 second limit.",
        "send",
        "Send recording",
      );
    } else this.send(pcm);
  }
  play(samples, manual = false) {
    if (manual) {
      for (const s of this.sources) {
        try {
          s.stop();
        } catch {}
      }
      this.sources.clear();
      this.next = 0;
      this.unlock();
    }
    const b = this.ctx.createBuffer(1, samples.length, RATE),
      f = b.getChannelData(0);
    for (let i = 0; i < samples.length; i++) f[i] = samples[i] / 32768;
    const src = this.ctx.createBufferSource();
    src.buffer = b;
    src.connect(this.ctx.destination);
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      src.disconnect();
    };
    const when = Math.max(this.next || 0, this.ctx.currentTime + 0.06);
    src.start(when);
    this.next = when + b.duration;
  }
  render(rows, done) {
    const e = this.el;
    e.results.replaceChildren();
    for (const r of rows) {
      const line = document.createElement("div"),
        name = document.createElement("strong"),
        text = document.createElement("span");
      line.className = "line";
      name.textContent = r.name;
      text.textContent = phases[r.phase] || "Waiting";
      line.append(name, text);
      if (done && this.saved.get(r.key)?.length) {
        const replay = document.createElement("button");
        replay.innerHTML = icon("play") + "Replay";
        replay.ariaLabel = "Replay " + r.name;
        replay.onclick = () => this.play(this.saved.get(r.key), true);
        line.append(replay);
      }
      e.results.append(line);
    }
    e.results.hidden = rows.length === 1 && !this.saved.size;
  }
  async send(pcm) {
    this.unlock();
    this.pending = null;
    const serial = ++this.serial;
    const call = (this.call = Array.from(
      crypto.getRandomValues(new Uint8Array(16)),
      (x) => x.toString(16).padStart(2, "0"),
    ).join(""));
    this.ui("calling", "Sending…", "Tap to hang up.", "phone", "Hang up");
    const offsets = {};
    try {
      let next = {
        op: "send",
        call,
        reply: this.reply,
        target: this.target,
        audio: pack(pcm),
      };
      let failures = 0;
      const deadline = Date.now() + 60000;
      while (this.call === call && serial === this.serial) {
        if (Date.now() > deadline) throw new Error("Timeout");
        let status;
        try {
          status = await this.api(next);
          failures = 0;
        } catch (err) {
          if (next.op === "send" || ++failures > 2) throw err;
          await wait(320);
          continue;
        }
        if (this.call !== call || serial !== this.serial) return;
        const { rooms, done } = status;
        for (const row of rooms) {
          if (!row.audio) continue;
          const more = unpack(row.audio),
            current = this.saved.get(row.key) || new Int16Array();
          if (current.byteLength !== row.offset)
            throw new Error("Audio discontinuity");
          const all = new Int16Array(current.length + more.length);
          all.set(current);
          all.set(more, current.length);
          this.saved.set(row.key, all);
          offsets[row.key] = all.byteLength;
          if (rooms.length === 1) this.play(more);
        }
        this.render(rooms, done);
        if (done) {
          this.release();
          const ok = rooms.filter((r) =>
            ["sent", "replied", "quiet"].includes(r.phase),
          ).length;
          if (rooms.length > 1)
            for (const clip of this.saved.values()) this.play(clip);
          const title = this.saved.size
            ? this.saved.size === 1
              ? "Reply received"
              : this.saved.size + " replies"
            : rooms.length === 1
              ? rooms[0].phase === "sent"
                ? "Message played"
                : phases[rooms[0].phase]
              : `${ok} of ${rooms.length} played`;
          this.idle(
            title,
            ok ? "Tap to talk again." : "Check the speaker and try again.",
          );
          return;
        }
        const state =
          rooms.find((r) => r.phase === "talking") ||
          rooms.find((r) => r.phase === "listening") ||
          rooms.find((r) => r.phase === "ringing") ||
          rooms[0];
        this.el.title.textContent = phases[state.phase] || "Sending…";
        this.el.hint.textContent = "Tap to hang up";
        next = { op: "poll", call, offsets };
        await wait(270);
      }
    } catch {
      if (serial !== this.serial) return;
      this.release();
      this.idle(
        "Call interrupted",
        "Couldn’t confirm delivery. Check your connection before trying again.",
      );
    }
  }
}
if (!customElements.get("house-intercom"))
  customElements.define("house-intercom", HouseIntercom);
